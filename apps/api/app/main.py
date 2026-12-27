from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
import json
import logging
import re
import time
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agent.llm_adapter import MultiProviderLLMClient, build_default_llm_client
from app.agent.orchestrator import RunStreamBroker, _serialize_trace, run_agent_for_incident
from app.agent.rate_limit import ConcurrencyGuard, SlidingWindowRateLimiter
from app.audit import verify_audit_chain
from app.config import Settings, get_settings
from app.database import create_engine_and_sessionmaker, init_db
from app.external.gazetteer import BEKASI_FLOOD_POLYGON, resolve_jabodetabek_landmark
from app.external.weather import fetch_open_meteo_weather
from app.models import (
    AgentRun,
    Fleet,
    HandoffPoint,
    Incident,
    Shipment,
    ToolExecutionTrace,
)
from app.schemas import (
    AgentRunResponse,
    AnalyzeIncidentRequest,
    AuditVerifyResponse,
    FleetResponse,
    HandoffPointResponse,
    HealthResponse,
    IncidentResponse,
    ResolveHitlRequest,
    ResolveHitlResponse,
    ShipmentResponse,
    StateResponse,
    TraceResponse,
)
from app.seed import (
    ensure_workspace_seeded,
    get_fleet_by_code,
    prune_idle_workspaces,
    reset_workspace,
)
from app.services.hitl import (
    HitlConflictError,
    HitlValidationError,
    RunNotFoundError,
    resolve_hitl_run,
)
from app.services.manifest_pdf import build_manifest_pdf_bytes

logger = logging.getLogger(__name__)

_WORKSPACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TERMINAL_OR_PAUSED_STATUSES = frozenset(
    {"PAUSED_AWAITING_HITL", "APPROVED_DISPATCHED", "REJECTED_ESCALATED", "FAILED"}
)
_PRUNE_INTERVAL_SECONDS = 1800.0
_CORRIDOR_CENTER_LAT = -6.2600
_CORRIDOR_CENTER_LNG = 106.8500


def _normalize_workspace_id(raw: str | None, default_id: str) -> str:
    candidate = (raw or "").strip()
    if not candidate:
        return default_id
    if not _WORKSPACE_ID_PATTERN.match(candidate):
        raise HTTPException(
            status_code=400,
            detail="X-Workspace-Id tidak valid (gunakan 1-64 karakter alfanumerik, '.', '_', atau '-').",
        )
    return candidate


def _resolve_client_ip(request: Request, *, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded_for = request.headers.get("x-forwarded-for", "")
        if forwarded_for:
            hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
            if hops:
                return hops[-1]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _run_state_payload(run: AgentRun) -> dict[str, Any]:
    return {
        "run_id": str(run.id),
        "status": run.status,
        "llm_provider_used": run.llm_provider_used,
        "recommended_option_id": run.recommended_option_id,
        "selected_option_id": run.selected_option_id,
        "error_message": run.error_message,
    }


async def _load_run_response(
    session: AsyncSession, workspace_id: str, run: AgentRun
) -> AgentRunResponse:
    traces = list(
        (
            await session.execute(
                select(ToolExecutionTrace)
                .where(
                    ToolExecutionTrace.workspace_id == workspace_id,
                    ToolExecutionTrace.run_id == run.id,
                )
                .order_by(ToolExecutionTrace.step_index.asc())
            )
        ).scalars()
    )
    incident = (
        await session.execute(
            select(Incident).where(
                Incident.workspace_id == workspace_id,
                Incident.id == run.incident_id,
            )
        )
    ).scalar_one_or_none()
    return AgentRunResponse(
        id=run.id,
        incident_id=run.incident_id,
        status=run.status,
        llm_provider_used=run.llm_provider_used,
        agent_reasoning_summary=run.agent_reasoning_summary,
        weather_snapshot_json=run.weather_snapshot_json,
        rescue_options_json=run.rescue_options_json,
        recommended_option_id=run.recommended_option_id,
        selected_option_id=run.selected_option_id,
        hitl_notes=run.hitl_notes,
        idempotency_key=run.idempotency_key,
        dispatch_webhook_json=run.dispatch_webhook_json,
        error_message=run.error_message,
        created_at=run.created_at,
        updated_at=run.updated_at,
        traces=[TraceResponse.model_validate(t) for t in traces],
        incident=IncidentResponse.model_validate(incident) if incident is not None else None,
    )


async def _build_state_response(
    session: AsyncSession,
    workspace_id: str,
    http_client: httpx.AsyncClient,
) -> StateResponse:
    fleets = list(
        (
            await session.execute(
                select(Fleet)
                .where(Fleet.workspace_id == workspace_id)
                .order_by(Fleet.code.asc())
            )
        ).scalars()
    )
    handoff_points = list(
        (
            await session.execute(
                select(HandoffPoint)
                .where(HandoffPoint.workspace_id == workspace_id)
                .order_by(HandoffPoint.code.asc())
            )
        ).scalars()
    )
    shipments = list(
        (
            await session.execute(
                select(Shipment)
                .where(Shipment.workspace_id == workspace_id)
                .order_by(Shipment.tracking_code.asc())
            )
        ).scalars()
    )
    latest_run_row = (
        await session.execute(
            select(AgentRun)
            .where(AgentRun.workspace_id == workspace_id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    latest_run = (
        await _load_run_response(session, workspace_id, latest_run_row)
        if latest_run_row is not None
        else None
    )
    if latest_run is not None and latest_run.weather_snapshot_json is not None:
        weather_data: dict[str, Any] = latest_run.weather_snapshot_json
    else:
        weather_reading = await fetch_open_meteo_weather(
            _CORRIDOR_CENTER_LAT,
            _CORRIDOR_CENTER_LNG,
            client=http_client,
        )
        weather_data = weather_reading.model_dump(mode="json")

    audit = await verify_audit_chain(session, workspace_id)
    return StateResponse(
        workspace_id=workspace_id,
        fleets=[FleetResponse.model_validate(f) for f in fleets],
        handoff_points=[HandoffPointResponse.model_validate(hp) for hp in handoff_points],
        shipments=[ShipmentResponse.model_validate(s) for s in shipments],
        latest_run=latest_run,
        weather=weather_data,
        audit=audit,
    )


def create_app(
    *,
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    engine: AsyncEngine | None = None,
    llm_client: MultiProviderLLMClient | None = None,
    http_client: httpx.AsyncClient | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    concurrency_guard: ConcurrencyGuard | None = None,
    broker: RunStreamBroker | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_engine = False
        active_engine = engine
        active_session_factory = session_factory
        if active_session_factory is None:
            active_engine, active_session_factory = create_engine_and_sessionmaker(
                cfg.database_url
            )
            owns_engine = True
        if active_engine is not None:
            await init_db(active_engine)

        owns_llm = llm_client is None
        active_llm = llm_client or build_default_llm_client(cfg)

        owns_http = http_client is None
        active_http = http_client or httpx.AsyncClient(
            timeout=cfg.external_api_timeout_seconds
        )

        app.state.settings = cfg
        app.state.engine = active_engine
        app.state.session_factory = active_session_factory
        app.state.llm_client = active_llm
        app.state.http_client = active_http
        app.state.rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            max_requests=cfg.rate_limit_max_requests,
            window_seconds=cfg.rate_limit_window_seconds,
        )
        app.state.concurrency_guard = concurrency_guard or ConcurrencyGuard(
            max_concurrent=cfg.max_concurrent_runs
        )
        app.state.broker = broker or RunStreamBroker()
        app.state.background_tasks = set()
        app.state.last_prune_at = 0.0

        try:
            yield
        finally:
            pending_tasks: list[asyncio.Task[Any]] = list(app.state.background_tasks)
            for task in pending_tasks:
                if not task.done():
                    task.cancel()
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)

            if owns_llm:
                await active_llm.aclose()
            if owns_http:
                await active_http.aclose()
            if owns_engine and active_engine is not None:
                await active_engine.dispose()

    app = FastAPI(
        title="Alira Cold-Chain Disruption Re-Routing API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Workspace-Id"],
        expose_headers=["Retry-After", "Content-Disposition"],
    )

    async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
        factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
        async with factory() as session:
            yield session

    def get_header_workspace_id(
        x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    ) -> str:
        return _normalize_workspace_id(x_workspace_id, cfg.default_workspace_id)

    def get_header_or_query_workspace_id(
        x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
        workspace_id: str | None = Query(default=None),
    ) -> str:
        raw = x_workspace_id if (x_workspace_id and x_workspace_id.strip()) else workspace_id
        return _normalize_workspace_id(raw, cfg.default_workspace_id)

    @app.get("/api/health", response_model=HealthResponse)
    async def health_check(
        request: Request,
        session: AsyncSession = Depends(get_db_session),
    ) -> JSONResponse | HealthResponse:
        db_ok = True
        try:
            await session.execute(text("SELECT 1"))
        except Exception:
            logger.exception("Database health check failed")
            db_ok = False

        llm: MultiProviderLLMClient = request.app.state.llm_client
        payload = HealthResponse(
            status="ok" if db_ok else "degraded",
            database="connected" if db_ok else "error",
            database_ok=db_ok,
            llm_providers_configured=list(llm.configured_labels),
            app_env=cfg.app_env,
        )
        if not db_ok:
            return JSONResponse(status_code=503, content=payload.model_dump(mode="json"))
        return payload

    @app.get("/api/state", response_model=StateResponse)
    async def get_state(
        request: Request,
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> StateResponse:
        await ensure_workspace_seeded(session, workspace_id)

        now_mono = time.monotonic()
        if now_mono - request.app.state.last_prune_at >= _PRUNE_INTERVAL_SECONDS:
            request.app.state.last_prune_at = now_mono
            try:
                await prune_idle_workspaces(session, cfg.workspace_idle_ttl_hours)
            except Exception:
                await session.rollback()
                logger.warning("Idle workspace pruning skipped due to error", exc_info=True)

        return await _build_state_response(
            session, workspace_id, request.app.state.http_client
        )

    @app.post("/api/demo/reset", response_model=StateResponse)
    async def demo_reset(
        request: Request,
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> StateResponse:
        await reset_workspace(session, workspace_id)
        return await _build_state_response(
            session, workspace_id, request.app.state.http_client
        )

    @app.post("/api/incidents/analyze", status_code=202)
    async def analyze_incident(
        req: AnalyzeIncidentRequest,
        request: Request,
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> JSONResponse:
        limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
        client_ip = _resolve_client_ip(
            request, trust_proxy_headers=cfg.trust_proxy_headers
        )
        if not limiter.allow(client_ip):
            retry_after = max(1, limiter.retry_after_seconds(client_ip))
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "detail": (
                        f"Terlalu banyak permintaan analisis dari IP Anda. "
                        f"Silakan coba lagi dalam {retry_after} detik."
                    )
                },
            )

        guard: ConcurrencyGuard = request.app.state.concurrency_guard
        if not guard.try_acquire():
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": "5"},
                content={
                    "detail": (
                        "Antrean analisis bersamaan sedang penuh. "
                        "Silakan coba lagi dalam beberapa detik."
                    )
                },
            )

        try:
            await ensure_workspace_seeded(session, workspace_id)

            scenario = req.scenario_key or "custom"
            disrupted_fleet_id: UUID | None = None
            surge_shipment_id: UUID | None = None
            hazard_polygon: dict[str, Any] | None = None
            hazard_speed_override: Decimal | None = None
            lat: float = _CORRIDOR_CENTER_LAT
            lng: float = _CORRIDOR_CENTER_LNG

            if scenario == "breakdown_thermal":
                incident_type = "BREAKDOWN_THERMAL"
                fleet = await get_fleet_by_code(session, workspace_id, "TRK-04")
                if fleet is not None:
                    disrupted_fleet_id = fleet.id
                    lat, lng = fleet.lat, fleet.lng
                else:
                    lat, lng = -6.3650, 106.8950
                raw_report_text = (req.raw_report_text or "").strip() or (
                    "TRK-04 mengalami gangguan kompresor pendingin di KM 19 Tol Jagorawi. "
                    "Suhu ruang beku naik ke -13.5°C dan chilled 2.4°C; segera jadwalkan "
                    "penyelamatan sebelum batas aman terlewati."
                )
            elif scenario == "weather_flood":
                incident_type = "WEATHER_FLOOD"
                fleet = await get_fleet_by_code(session, workspace_id, "TRK-03")
                if fleet is not None:
                    disrupted_fleet_id = fleet.id
                    lat, lng = fleet.lat, fleet.lng
                else:
                    lat, lng = -6.2650, 107.1250
                hazard_polygon = BEKASI_FLOOD_POLYGON
                hazard_speed_override = Decimal("0.58")
                raw_report_text = (req.raw_report_text or "").strip() or (
                    "Banjir koridor Bekasi–Cikarang menutup jalur utama Tol Jakarta–Cikampek. "
                    "TRK-03 tertahan membawa muatan susu dan yogurt dingin; alihkan ke rute bypass "
                    "dan Cold-Hub aman."
                )
            elif scenario == "priority_surge":
                incident_type = "PRIORITY_SURGE"
                surge = (
                    await session.execute(
                        select(Shipment).where(
                            Shipment.workspace_id == workspace_id,
                            Shipment.tracking_code == "SHP-VAC-099",
                        )
                    )
                ).scalar_one_or_none()
                if surge is not None:
                    surge_shipment_id = surge.id
                hub = (
                    await session.execute(
                        select(HandoffPoint).where(
                            HandoffPoint.workspace_id == workspace_id,
                            HandoffPoint.code == "CH-DPK",
                        )
                    )
                ).scalar_one_or_none()
                if hub is not None:
                    lat, lng = hub.lat, hub.lng
                else:
                    lat, lng = -6.3920, 106.8240
                raw_report_text = (req.raw_report_text or "").strip() or (
                    "Permintaan darurat vaksin cold-chain SHP-VAC-099 (45 kg, CHILLED) "
                    "dari Depok Medical Cold-Hub ke RS UI Depok dengan batas SLA ketat 45 menit."
                )
            else:
                incident_type = "CUSTOM_DISRUPTION"
                raw_report_text = (req.raw_report_text or "").strip()
                if not raw_report_text:
                    raise HTTPException(
                        status_code=422,
                        detail="raw_report_text wajib diisi untuk laporan insiden kustom.",
                    )
                if (req.lat is None) != (req.lng is None):
                    raise HTTPException(
                        status_code=422,
                        detail="Koordinat lat dan lng harus diisi berpasangan.",
                    )
                selected_fleet: Fleet | None = None
                if req.fleet_code and req.fleet_code.strip():
                    selected_fleet = await get_fleet_by_code(
                        session, workspace_id, req.fleet_code.strip().upper()
                    )
                    if selected_fleet is not None:
                        disrupted_fleet_id = selected_fleet.id
                if req.lat is not None and req.lng is not None:
                    lat, lng = req.lat, req.lng
                else:
                    landmark = resolve_jabodetabek_landmark(raw_report_text)
                    if landmark is not None:
                        lat, lng, _ = landmark
                    elif selected_fleet is not None:
                        lat, lng = selected_fleet.lat, selected_fleet.lng

            incident = Incident(
                workspace_id=workspace_id,
                scenario_key=scenario,
                raw_report_text=raw_report_text,
                disrupted_fleet_id=disrupted_fleet_id,
                surge_shipment_id=surge_shipment_id,
                incident_type=incident_type,
                hazard_polygon_geojson=hazard_polygon,
                hazard_speed_override=hazard_speed_override,
                lat=lat,
                lng=lng,
            )
            session.add(incident)
            await session.flush()

            run = AgentRun(
                workspace_id=workspace_id,
                incident_id=incident.id,
                status="RUNNING",
            )
            session.add(run)
            await session.commit()

            run_id = run.id
            incident_id = incident.id
        except BaseException:
            await session.rollback()
            guard.release()
            raise

        session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
        llm: MultiProviderLLMClient = request.app.state.llm_client
        http_client_state: httpx.AsyncClient = request.app.state.http_client
        broker_state: RunStreamBroker = request.app.state.broker
        tasks: set[asyncio.Task[Any]] = request.app.state.background_tasks

        async def _execute_run() -> None:
            try:
                await run_agent_for_incident(
                    run_id=run_id,
                    workspace_id=workspace_id,
                    session_factory=session_factory,
                    llm_client=llm,
                    broker=broker_state,
                    http_client=http_client_state,
                )
            finally:
                guard.release()

        task = asyncio.create_task(_execute_run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

        return JSONResponse(
            status_code=202,
            content={
                "run_id": str(run_id),
                "incident_id": str(incident_id),
                "status": "RUNNING",
                "workspace_id": workspace_id,
            },
        )

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(
        run_id: UUID,
        request: Request,
        workspace_id: str = Depends(get_header_or_query_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> StreamingResponse:
        exists = (
            await session.execute(
                select(AgentRun.id).where(
                    AgentRun.workspace_id == workspace_id,
                    AgentRun.id == run_id,
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan di workspace ini.")

        session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
        broker_state: RunStreamBroker = request.app.state.broker

        async def event_generator() -> AsyncIterator[str]:
            # Subscribe synchronously BEFORE querying DB status/traces so a concurrent
            # broker.close(run_id) can never be missed.
            queue = broker_state.register(run_id)
            seen_steps: set[int] = set()
            try:
                async with session_factory() as replay_session:
                    run_row = (
                        await replay_session.execute(
                            select(AgentRun).where(
                                AgentRun.workspace_id == workspace_id,
                                AgentRun.id == run_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if run_row is None:
                        return
                    traces = list(
                        (
                            await replay_session.execute(
                                select(ToolExecutionTrace)
                                .where(
                                    ToolExecutionTrace.workspace_id == workspace_id,
                                    ToolExecutionTrace.run_id == run_id,
                                )
                                .order_by(ToolExecutionTrace.step_index.asc())
                            )
                        ).scalars()
                    )
                    for trace in traces:
                        seen_steps.add(trace.step_index)
                        yield _format_sse("trace", _serialize_trace(trace))

                    if run_row.status in _TERMINAL_OR_PAUSED_STATUSES:
                        yield _format_sse("run_state", _run_state_payload(run_row))
                        return

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue

                    if item is None:
                        async with session_factory() as final_session:
                            final_traces = list(
                                (
                                    await final_session.execute(
                                        select(ToolExecutionTrace)
                                        .where(
                                            ToolExecutionTrace.workspace_id == workspace_id,
                                            ToolExecutionTrace.run_id == run_id,
                                        )
                                        .order_by(ToolExecutionTrace.step_index.asc())
                                    )
                                ).scalars()
                            )
                            for trace in final_traces:
                                if trace.step_index not in seen_steps:
                                    seen_steps.add(trace.step_index)
                                    yield _format_sse("trace", _serialize_trace(trace))
                            final_run = (
                                await final_session.execute(
                                    select(AgentRun).where(
                                        AgentRun.workspace_id == workspace_id,
                                        AgentRun.id == run_id,
                                    )
                                )
                            ).scalar_one_or_none()
                            if final_run is not None:
                                yield _format_sse("run_state", _run_state_payload(final_run))
                        break

                    event_type = item.get("event")
                    if event_type == "trace":
                        step_idx = int(item["step_index"])
                        if step_idx not in seen_steps:
                            seen_steps.add(step_idx)
                            yield _format_sse("trace", item["data"])
                    elif event_type == "status":
                        status_data = dict(item.get("data") or {})
                        status_data.setdefault("selected_option_id", None)
                        yield _format_sse("run_state", status_data)
                        if status_data.get("status") in _TERMINAL_OR_PAUSED_STATUSES:
                            break
            finally:
                broker_state.unregister(run_id, queue)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/runs/{run_id}", response_model=AgentRunResponse)
    async def get_run(
        run_id: UUID,
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> AgentRunResponse:
        run = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.workspace_id == workspace_id,
                    AgentRun.id == run_id,
                )
            )
        ).scalar_one_or_none()
        if run is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan di workspace ini.")
        return await _load_run_response(session, workspace_id, run)

    @app.post("/api/runs/{run_id}/resolve", response_model=ResolveHitlResponse)
    async def resolve_run(
        run_id: UUID,
        req: ResolveHitlRequest,
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> ResolveHitlResponse:
        try:
            return await resolve_hitl_run(session, workspace_id, run_id, req)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except HitlConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except HitlValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/runs/{run_id}/manifest.pdf")
    async def download_manifest_pdf(
        run_id: UUID,
        workspace_id: str = Depends(get_header_or_query_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> Response:
        run = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.workspace_id == workspace_id,
                    AgentRun.id == run_id,
                )
            )
        ).scalar_one_or_none()
        if run is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan di workspace ini.")
        if run.status != "APPROVED_DISPATCHED":
            raise HTTPException(
                status_code=409,
                detail="Manifest PDF hanya tersedia untuk run dengan status APPROVED_DISPATCHED.",
            )

        incident = (
            await session.execute(
                select(Incident).where(
                    Incident.workspace_id == workspace_id,
                    Incident.id == run.incident_id,
                )
            )
        ).scalar_one_or_none()
        if incident is None:
            raise HTTPException(status_code=404, detail="Data insiden tidak ditemukan.")

        fleets = list(
            (
                await session.execute(
                    select(Fleet)
                    .where(Fleet.workspace_id == workspace_id)
                    .order_by(Fleet.code.asc())
                )
            ).scalars()
        )
        shipments = list(
            (
                await session.execute(
                    select(Shipment)
                    .where(Shipment.workspace_id == workspace_id)
                    .order_by(Shipment.tracking_code.asc())
                )
            ).scalars()
        )
        handoff_points = list(
            (
                await session.execute(
                    select(HandoffPoint)
                    .where(HandoffPoint.workspace_id == workspace_id)
                    .order_by(HandoffPoint.code.asc())
                )
            ).scalars()
        )
        audit = await verify_audit_chain(session, workspace_id)
        pdf_bytes = build_manifest_pdf_bytes(
            run=run,
            incident=incident,
            fleets=fleets,
            shipments=shipments,
            handoff_points=handoff_points,
            latest_audit_hash=audit.latest_hash or "",
            audit_valid=audit.valid,
        )
        short_id = str(run.id)[:8]
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="alira-manifest-{short_id}.pdf"'
            },
        )

    @app.get("/api/audit/verify", response_model=AuditVerifyResponse)
    async def audit_verify(
        workspace_id: str = Depends(get_header_workspace_id),
        session: AsyncSession = Depends(get_db_session),
    ) -> AuditVerifyResponse:
        return await verify_audit_chain(session, workspace_id)

    return app


app = create_app()
