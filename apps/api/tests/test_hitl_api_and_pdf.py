from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
import json
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agent.llm_adapter import LLMResponse, MultiProviderLLMClient, ToolCallRequest
from app.audit import verify_audit_chain
from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db
from app.models import AgentRun, AuditLog, Fleet, Incident, Shipment, ToolExecutionTrace


class _ScriptedProvider:
    """Deterministic multi-turn scripted LLM provider for API integration tests."""

    def __init__(self, turns: list[LLMResponse], label: str = "fake-gemini:gemini-helium") -> None:
        self._turns = list(turns)
        self._index = 0
        self.label = label
        self._api_key = "AQ.SUPER_SECRET_SHOULD_NEVER_LEAK_12345"

    async def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        system_instruction: str,
    ) -> LLMResponse:
        if self._index >= len(self._turns):
            raise RuntimeError("Scripted provider ran out of turns")
        resp = self._turns[self._index]
        self._index += 1
        return resp

    async def aclose(self) -> None:
        return None


def _build_weather_mock_client() -> httpx.AsyncClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        if "open-meteo.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "current": {
                        "time": "2026-12-26T09:00",
                        "temperature_2m": 31.2,
                        "precipitation": 0.0,
                        "rain": 0.0,
                        "wind_speed_10m": 10.5,
                        "weather_code": 2,
                    }
                },
            )
        # Force deterministic routing fallback quickly without external network I/O.
        return httpx.Response(503, text="mock offline osrm")

    return httpx.AsyncClient(transport=httpx.MockTransport(_handler))


def _breakdown_script() -> list[LLMResponse]:
    return [
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="tc_1",
                    name="resolve_incident_context",
                    arguments={"incident_type": "BREAKDOWN_THERMAL", "fleet_code": "TRK-04"},
                ),
                ToolCallRequest(
                    id="tc_2",
                    name="fetch_live_weather_risk",
                    arguments={"lat": -6.365, "lng": 106.895},
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="tc_3",
                    name="inspect_cargo_and_thermal_exposure",
                    arguments={
                        "fleet_code": "TRK-04",
                        "ambient_temp_c": 31.2,
                        "is_thermal_failure": True,
                    },
                ),
                ToolCallRequest(
                    id="tc_4",
                    name="find_rescue_candidates_and_safe_handoffs",
                    arguments={
                        "lat": -6.365,
                        "lng": 106.895,
                        "required_temp_zones": ["FROZEN", "CHILLED"],
                        "total_weight_kg": 280.0,
                        "search_radius_km": 18.0,
                    },
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="tc_5",
                    name="solve_split_load_rescue",
                    arguments={
                        "disrupted_fleet_code": "TRK-04",
                        "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                        "handoff_point_code": "RA-KM21",
                        "effective_speed_multiplier": 1.0,
                        "is_thermal_failure": True,
                    },
                ),
                ToolCallRequest(
                    id="tc_6",
                    name="solve_cold_hub_emergency_staging",
                    arguments={
                        "disrupted_fleet_code": "TRK-04",
                        "cold_hub_code": "CH-CBR",
                        "effective_speed_multiplier": 1.0,
                    },
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="tc_7",
                    name="request_hitl_dispatch_gate",
                    arguments={
                        "recommended_option_id": "PLAN_A",
                        "reasoning_summary": (
                            "Split-load ke TRK-02 & TRK-05 di RA-KM21 menjaga suhu aman "
                            "serta meminimalkan risiko penalti SLA."
                        ),
                        "driver_instructions_by_plan": {
                            "PLAN_A": "Segera merapat ke Rest Area KM 21 untuk serah terima muatan.",
                            "PLAN_B": "Alihkan seluruh muatan ke Cibubur Cold-Hub (CH-CBR).",
                        },
                        "client_notice_draft": (
                            "Yth. Pelanggan, kami melakukan pengalihan armada cold-chain "
                            "proaktif guna menjaga mutu suhu pengiriman Anda."
                        ),
                    },
                ),
            ],
        ),
    ]


def _surge_script() -> list[LLMResponse]:
    return [
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="s_1",
                    name="resolve_incident_context",
                    arguments={"incident_type": "PRIORITY_SURGE"},
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="s_2",
                    name="solve_surge_order_absorption",
                    arguments={
                        "surge_tracking_code": "SHP-VAC-099",
                        "candidate_fleet_codes": ["TRK-05", "TRK-01"],
                        "effective_speed_multiplier": 1.0,
                    },
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="s_3",
                    name="request_hitl_dispatch_gate",
                    arguments={
                        "recommended_option_id": "PLAN_A",
                        "reasoning_summary": "Sisip rute vaksin SHP-VAC-099 ke armada kompatibel.",
                        "driver_instructions_by_plan": {
                            "PLAN_A": "Ambil vaksin di CH-DPK dan antar segera ke RS UI Depok.",
                            "PLAN_B": "Gunakan armada alternatif untuk distribusi vaksin.",
                        },
                        "client_notice_draft": "Vaksin darurat sedang dijadwalkan pengirimannya.",
                    },
                ),
            ],
        ),
    ]


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    event_name = "message"
    data_lines: list[str] = []
    for line in raw_body.splitlines():
        if line.startswith(":"):
            continue
        if not line:
            if data_lines:
                events.append((event_name, json.loads("\n".join(data_lines))))
            event_name = "message"
            data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    if data_lines:
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def _wait_for_run_status(
    client: AsyncClient,
    run_id: str,
    workspace_id: str,
    target_statuses: set[str],
    timeout_s: float = 5.0,
) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(
            f"/api/runs/{run_id}",
            headers={"X-Workspace-Id": workspace_id},
        )
        assert resp.status_code == 200
        payload = resp.json()
        if payload["status"] in target_statuses:
            return payload
        await asyncio.sleep(0.05)
    raise AssertionError(f"Run {run_id} did not reach {target_statuses} within {timeout_s}s")


@pytest_asyncio.fixture
async def api_env(tmp_path) -> AsyncIterator[tuple[AsyncEngine, async_sessionmaker[AsyncSession], httpx.AsyncClient, dict]]:
    from app.agent.rate_limit import ConcurrencyGuard, SlidingWindowRateLimiter
    from app.main import create_app

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'alira_api_test.db').as_posix()}"
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    await init_db(engine)
    http_client = _build_weather_mock_client()
    state_holder: dict = {"provider": _ScriptedProvider(_breakdown_script())}

    class _DynamicClient(MultiProviderLLMClient):
        def __init__(self) -> None:
            super().__init__([state_holder["provider"]])

        @property
        def configured_labels(self) -> list[str]:
            return [state_holder["provider"].label]

        async def chat_with_tools(self, messages, tools, system_instruction):
            return await state_holder["provider"].chat_with_tools(
                messages=messages,
                tools=tools,
                system_instruction=system_instruction,
            )

    llm_client = _DynamicClient()
    test_settings = Settings(
        app_env="test",
        database_url=db_url,
        rate_limit_max_requests=4,
        rate_limit_window_seconds=60,
        max_concurrent_runs=3,
    )
    app = create_app(
        settings=test_settings,
        session_factory=session_factory,
        engine=engine,
        llm_client=llm_client,
        http_client=http_client,
        rate_limiter=SlidingWindowRateLimiter(max_requests=4, window_seconds=60),
        concurrency_guard=ConcurrencyGuard(max_concurrent=3),
    )

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            try:
                yield engine, session_factory, client, state_holder
            finally:
                pass
    await http_client.aclose()
    await engine.dispose()

@pytest.mark.asyncio
async def test_health_state_workspace_isolation_and_demo_reset(api_env) -> None:
    _, session_factory, client, _ = api_env

    health = await client.get("/api/health")
    assert health.status_code == 200
    health_data = health.json()
    assert health_data["status"] == "ok"
    assert health_data["database"] == "connected"
    assert health_data["database_ok"] is True
    assert health_data["llm_providers_configured"] == ["fake-gemini:gemini-helium"]
    assert "SUPER_SECRET" not in health.text
    assert "AQ." not in health.text

    state_a = await client.get("/api/state", headers={"X-Workspace-Id": "ws-alpha"})
    assert state_a.status_code == 200
    data_a = state_a.json()
    assert data_a["workspace_id"] == "ws-alpha"
    assert len(data_a["fleets"]) == 6
    assert len(data_a["handoff_points"]) == 7
    assert len(data_a["shipments"]) == 12
    assert data_a["latest_run"] is None
    assert data_a["audit"]["valid"] is True
    assert data_a["audit"]["total_entries"] == 1
    assert data_a["weather"]["ambient_temp_c"] == "31.20"

    # Mutate ws-alpha fleet directly, verify ws-beta stays isolated
    async with session_factory() as session:
        trk = (
            await session.execute(
                select(Fleet).where(Fleet.workspace_id == "ws-alpha", Fleet.code == "TRK-04")
            )
        ).scalar_one()
        trk.status = "DISRUPTED"
        await session.commit()

    state_b = await client.get("/api/state", headers={"X-Workspace-Id": "ws-beta"})
    assert state_b.status_code == 200
    trk_b = next(f for f in state_b.json()["fleets"] if f["code"] == "TRK-04")
    assert trk_b["status"] == "ACTIVE"

    # Reset ws-alpha -> TRK-04 restored to ACTIVE, genesis audit total_entries == 1
    reset_a = await client.post("/api/demo/reset", headers={"X-Workspace-Id": "ws-alpha"})
    assert reset_a.status_code == 200
    reset_data = reset_a.json()
    assert reset_data["workspace_id"] == "ws-alpha"
    trk_a = next(f for f in reset_data["fleets"] if f["code"] == "TRK-04")
    assert trk_a["status"] == "ACTIVE"
    assert reset_data["audit"]["valid"] is True
    assert reset_data["audit"]["total_entries"] == 1

    # Verify /api/audit/verify endpoint
    audit_resp = await client.get("/api/audit/verify", headers={"X-Workspace-Id": "ws-alpha"})
    assert audit_resp.status_code == 200
    assert audit_resp.json()["valid"] is True
    assert audit_resp.json()["total_entries"] == 1


@pytest.mark.asyncio
async def test_analyze_stream_approve_idempotency_conflict_and_manifest_pdf(api_env) -> None:
    _, session_factory, client, state_holder = api_env
    ws = "ws-e2e-flow"
    state_holder["provider"] = _ScriptedProvider(_breakdown_script())

    analyze = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": ws},
        json={"scenario_key": "breakdown_thermal"},
    )
    assert analyze.status_code == 202
    analyze_data = analyze.json()
    run_id = analyze_data["run_id"]
    assert analyze_data["status"] == "RUNNING"
    assert analyze_data["workspace_id"] == ws

    # Cross-workspace read MUST fail with 404
    cross = await client.get(f"/api/runs/{run_id}", headers={"X-Workspace-Id": "other-ws"})
    assert cross.status_code == 404

    paused_run = await _wait_for_run_status(client, run_id, ws, {"PAUSED_AWAITING_HITL"})
    assert paused_run["recommended_option_id"] == "PLAN_A"
    assert len(paused_run["rescue_options_json"]) >= 2
    assert paused_run["llm_provider_used"] == "fake-gemini:gemini-helium"

    # SSE stream via query param fallback replays persisted traces cleanly & emits run_state
    stream_qp = await client.get(f"/api/runs/{run_id}/stream?workspace_id={ws}")
    assert stream_qp.status_code == 200
    assert "text/event-stream" in stream_qp.headers["content-type"]
    events_qp = _parse_sse_events(stream_qp.text)
    trace_steps = [ev[1]["step_index"] for ev in events_qp if ev[0] == "trace"]
    assert trace_steps == sorted(trace_steps)
    assert len(trace_steps) == len(paused_run["traces"])
    assert events_qp[-1][0] == "run_state"
    assert events_qp[-1][1]["status"] == "PAUSED_AWAITING_HITL"

    # SSE stream via X-Workspace-Id header works identically
    stream_hdr = await client.get(
        f"/api/runs/{run_id}/stream",
        headers={"X-Workspace-Id": ws},
    )
    assert stream_hdr.status_code == 200
    assert _parse_sse_events(stream_hdr.text)[-1][1]["status"] == "PAUSED_AWAITING_HITL"

    # Manifest PDF on unapproved run MUST return 409
    pdf_early = await client.get(f"/api/runs/{run_id}/manifest.pdf?workspace_id={ws}")
    assert pdf_early.status_code == 409

    # Whitespace-only idempotency_key MUST return 422
    blank_key = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "   \t  ",
        },
    )
    assert blank_key.status_code == 422

    # APPROVE with unknown option MUST return 422
    bad_opt = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_UNKNOWN",
            "idempotency_key": "key-bad-opt",
        },
    )
    assert bad_opt.status_code == 422

    # APPROVE valid PLAN_A atomically
    approve_payload = {
        "decision": "APPROVE",
        "selected_option_id": "PLAN_A",
        "idempotency_key": "  idem-approve-001  ",
        "notes": "Setujui segera untuk menjaga rantai dingin.",
    }
    res_approve = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json=approve_payload,
    )
    assert res_approve.status_code == 200
    approved = res_approve.json()
    assert approved["status"] == "APPROVED_DISPATCHED"
    assert approved["selected_option_id"] == "PLAN_A"
    assert approved["idempotent_replay"] is False
    assert approved["dispatch_webhook_json"]["event"] == "alira.dispatch.approved"
    assert approved["audit_hash"]

    # Check atomic DB state: audit chain = GENESIS + HITL_GATE_OPENED + APPROVE_DISPATCH = 3
    async with session_factory() as session:
        audit_check = await verify_audit_chain(session, ws)
        assert audit_check.valid is True
        assert audit_check.total_entries == 3

        trk04 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-04"))
        ).scalar_one()
        assert trk04.used_load_kg == Decimal("0.00")

        rescued_shps = list(
            (
                await session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == ws,
                        Shipment.tracking_code.in_(["SHP-JGR-401", "SHP-JGR-402"]),
                    )
                )
            ).scalars()
        )
        assert all(s.status == "REROUTED" for s in rescued_shps)
        assert all(s.fleet_id != trk04.id for s in rescued_shps)

        rescue_fleets = list(
            (
                await session.execute(
                    select(Fleet).where(Fleet.workspace_id == ws, Fleet.status == "RESCUE_ASSIGNED")
                )
            ).scalars()
        )
        assert len(rescue_fleets) >= 1
        assert all(f.active_route_geojson is not None for f in rescue_fleets)

    # Exact duplicate idempotency_key replays 200 with zero duplicate audit rows
    res_replay = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json=approve_payload,
    )
    assert res_replay.status_code == 200
    replay = res_replay.json()
    assert replay["idempotent_replay"] is True
    assert replay["audit_hash"] == approved["audit_hash"]
    assert replay["dispatch_webhook_json"] == approved["dispatch_webhook_json"]

    async with session_factory() as session:
        audit_after = await verify_audit_chain(session, ws)
        assert audit_after.total_entries == 3

    # Conflicting decision on already-resolved run MUST return 409 Conflict
    res_conflict = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "REJECT",
            "idempotency_key": "idem-conflict-002",
            "notes": "Coba batalkan setelah disetujui",
        },
    )
    assert res_conflict.status_code == 409

    # Same idempotency_key with different decision MUST return 409 Conflict
    res_key_conflict = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_B",
            "idempotency_key": "idem-approve-001",
        },
    )
    assert res_key_conflict.status_code == 409

    # Download Manifest PDF via query param fallback
    pdf_resp = await client.get(f"/api/runs/{run_id}/manifest.pdf?workspace_id={ws}")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert f"alira-manifest-{run_id[:8]}.pdf" in pdf_resp.headers["content-disposition"]
    assert pdf_resp.content.startswith(b"%PDF-")
    assert len(pdf_resp.content) > 1500
    assert b"SUPER_SECRET" not in pdf_resp.content


@pytest.mark.asyncio
async def test_reject_flow_leaves_fleets_and_shipments_untouched(api_env) -> None:
    _, session_factory, client, state_holder = api_env
    ws = "ws-reject-flow"
    state_holder["provider"] = _ScriptedProvider(_surge_script())

    analyze = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": ws},
        json={"scenario_key": "priority_surge"},
    )
    assert analyze.status_code == 202
    run_id = analyze.json()["run_id"]
    await _wait_for_run_status(client, run_id, ws, {"PAUSED_AWAITING_HITL"})

    # Snapshot fleets/shipments before reject
    async with session_factory() as session:
        before_fleets = {
            f.code: (f.status, f.used_load_kg)
            for f in (await session.execute(select(Fleet).where(Fleet.workspace_id == ws))).scalars()
        }
        before_vac = (
            await session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == ws, Shipment.tracking_code == "SHP-VAC-099"
                )
            )
        ).scalar_one()
        before_vac_state = (before_vac.status, before_vac.fleet_id)

    reject_resp = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "REJECT",
            "idempotency_key": "idem-reject-001",
            "notes": "Eskalasi manual ke manajer shift.",
        },
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["status"] == "REJECTED_ESCALATED"

    async with session_factory() as session:
        after_fleets = {
            f.code: (f.status, f.used_load_kg)
            for f in (await session.execute(select(Fleet).where(Fleet.workspace_id == ws))).scalars()
        }
        after_vac = (
            await session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == ws, Shipment.tracking_code == "SHP-VAC-099"
                )
            )
        ).scalar_one()
        assert after_fleets == before_fleets
        assert (after_vac.status, after_vac.fleet_id) == before_vac_state

    # Manifest PDF on rejected run MUST return 409
    pdf_resp = await client.get(f"/api/runs/{run_id}/manifest.pdf?workspace_id={ws}")
    assert pdf_resp.status_code == 409


@pytest.mark.asyncio
async def test_rate_limiter_returns_429_on_fifth_rapid_request(api_env) -> None:
    _, _, client, state_holder = api_env
    ws = "ws-rate-limit"

    # trust_proxy_headers defaults to False: rotating spoofed X-Forwarded-For must NOT bypass limit.
    for i in range(4):
        state_holder["provider"] = _ScriptedProvider(_surge_script())
        resp = await client.post(
            "/api/incidents/analyze",
            headers={"X-Workspace-Id": ws, "X-Forwarded-For": f"198.51.100.{i + 1}"},
            json={"scenario_key": "priority_surge"},
        )
        assert resp.status_code == 202, f"Request {i + 1} failed: {resp.text}"
        await _wait_for_run_status(client, resp.json()["run_id"], ws, {"PAUSED_AWAITING_HITL", "FAILED"})

    fifth = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": ws, "X-Forwarded-For": "203.0.113.99"},
        json={"scenario_key": "priority_surge"},
    )
    assert fifth.status_code == 429
    assert "Retry-After" in fifth.headers
    assert int(fifth.headers["Retry-After"]) >= 1
    assert "coba lagi" in fifth.json()["detail"].lower()


@pytest.mark.asyncio
async def test_manifest_pdf_direct_builder_and_custom_incident_validation(api_env) -> None:
    from app.services.hitl import resolve_hitl_run
    from app.services.manifest_pdf import build_manifest_pdf_bytes
    from app.schemas import ResolveHitlRequest

    _, session_factory, client, state_holder = api_env

    # Custom mode without report text -> 422
    bad_custom = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": "ws-custom"},
        json={"scenario_key": "custom", "raw_report_text": "   "},
    )
    assert bad_custom.status_code == 422

    # Approve via service directly with special XML chars in notes using a real flood/Cold-Hub script
    ws = "ws-pdf-escape"
    flood_script = [
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="f_1",
                    name="resolve_incident_context",
                    arguments={"incident_type": "WEATHER_FLOOD", "fleet_code": "TRK-03"},
                ),
                ToolCallRequest(
                    id="f_2",
                    name="fetch_live_weather_risk",
                    arguments={"lat": -6.265, "lng": 107.125},
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="f_3",
                    name="solve_cold_hub_emergency_staging",
                    arguments={
                        "disrupted_fleet_code": "TRK-03",
                        "cold_hub_code": "CH-BKS",
                        "effective_speed_multiplier": 0.58,
                    },
                ),
            ],
        ),
        LLMResponse(
            provider_label="fake-gemini:gemini-helium",
            text=None,
            tool_calls=[
                ToolCallRequest(
                    id="f_4",
                    name="request_hitl_dispatch_gate",
                    arguments={
                        "recommended_option_id": "PLAN_A",
                        "reasoning_summary": "Staging darurat di Bekasi Cold-Hub menghindari zona banjir.",
                        "driver_instructions_by_plan": {
                            "PLAN_A": "Lewati jalur bypass menuju CH-BKS.",
                            "PLAN_B": "Kirim prioritas lalu staging sisa muatan.",
                        },
                        "client_notice_draft": "Muatan diamankan sementara di Cold-Hub Bekasi.",
                    },
                ),
            ],
        ),
    ]
    state_holder["provider"] = _ScriptedProvider(flood_script)
    analyze = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": ws},
        json={"scenario_key": "weather_flood"},
    )
    assert analyze.status_code == 202
    run_id = uuid.UUID(analyze.json()["run_id"])
    await _wait_for_run_status(client, str(run_id), ws, {"PAUSED_AWAITING_HITL"})

    async with session_factory() as session:
        run = (await session.execute(select(AgentRun).where(AgentRun.id == run_id))).scalar_one()
        res = await resolve_hitl_run(
            session,
            ws,
            run_id,
            ResolveHitlRequest(
                decision="APPROVE",
                selected_option_id="PLAN_A",
                idempotency_key="pdf-escape-001",
                notes="Catatan <kritis> & suhu > batas aman",
            ),
        )
        assert res.status == "APPROVED_DISPATCHED"
        trk03 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-03"))
        ).scalar_one()
        assert trk03.used_load_kg == Decimal("0.00")
        assert trk03.active_route_geojson is not None
        staged_shps = list(
            (
                await session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == ws,
                        Shipment.tracking_code.in_(["SHP-BKS-301", "SHP-BKS-302"]),
                    )
                )
            ).scalars()
        )
        assert all(s.status == "STAGED_AT_HUB" for s in staged_shps)
        assert all(s.fleet_id is None for s in staged_shps)

        incident = (
            await session.execute(select(Incident).where(Incident.id == run.incident_id))
        ).scalar_one()
        fleets = list((await session.execute(select(Fleet).where(Fleet.workspace_id == ws))).scalars())
        shipments = list(
            (await session.execute(select(Shipment).where(Shipment.workspace_id == ws))).scalars()
        )
        audit = await verify_audit_chain(session, ws)
        from app.models import HandoffPoint

        handoffs = list(
            (await session.execute(select(HandoffPoint).where(HandoffPoint.workspace_id == ws))).scalars()
        )
        pdf_bytes = build_manifest_pdf_bytes(
            run=run,
            incident=incident,
            fleets=fleets,
            shipments=shipments,
            handoff_points=handoffs,
            latest_audit_hash=audit.latest_hash or "",
            audit_valid=audit.valid,
        )
        assert pdf_bytes.startswith(b"%PDF-")
        assert len(pdf_bytes) > 1500


@pytest.mark.asyncio
async def test_live_sse_streaming_dedup_surge_approval_and_concurrency_cap() -> None:
    from app.agent.rate_limit import ConcurrencyGuard, SlidingWindowRateLimiter
    from app.main import create_app

    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    await init_db(engine)
    http_client = _build_weather_mock_client()
    gate = asyncio.Event()
    started = asyncio.Event()

    class _GatedSurgeProvider:
        def __init__(self) -> None:
            self._turns = _surge_script()
            self._index = 0
            self.label = "fake-gemini:gemini-helium"
            self._api_key = "AQ.NEVER_EXPOSE_THIS"

        async def chat_with_tools(self, messages, tools, system_instruction):
            if self._index == 1:
                started.set()
                await gate.wait()
            resp = self._turns[self._index]
            self._index += 1
            return resp

        async def aclose(self) -> None:
            return None

    app = create_app(
        settings=Settings(
            app_env="test",
            database_url="sqlite+aiosqlite:///:memory:",
            rate_limit_max_requests=10,
            rate_limit_window_seconds=60,
            max_concurrent_runs=1,
        ),
        session_factory=session_factory,
        engine=engine,
        llm_client=MultiProviderLLMClient([_GatedSurgeProvider()]),
        http_client=http_client,
        rate_limiter=SlidingWindowRateLimiter(max_requests=10, window_seconds=60),
        concurrency_guard=ConcurrencyGuard(max_concurrent=1),
    )

    ws = "ws-live-sse"
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # Invalid workspace id header rejected with 400
            bad_ws = await client.get("/api/state", headers={"X-Workspace-Id": "bad/ws id!"})
            assert bad_ws.status_code == 400

            analyze = await client.post(
                "/api/incidents/analyze",
                headers={"X-Workspace-Id": ws},
                json={"scenario_key": "priority_surge"},
            )
            assert analyze.status_code == 202
            run_id = analyze.json()["run_id"]
            await asyncio.wait_for(started.wait(), timeout=2.0)

            # Second concurrent run hits ConcurrencyGuard cap -> 429
            second = await client.post(
                "/api/incidents/analyze",
                headers={"X-Workspace-Id": ws},
                json={"scenario_key": "priority_surge"},
            )
            assert second.status_code == 429
            assert "Retry-After" in second.headers

            # Resolve on RUNNING run returns 409
            early_resolve = await client.post(
                f"/api/runs/{run_id}/resolve",
                headers={"X-Workspace-Id": ws},
                json={
                    "decision": "APPROVE",
                    "selected_option_id": "PLAN_A",
                    "idempotency_key": "too-early-key",
                },
            )
            assert early_resolve.status_code == 409

            async def _read_stream() -> str:
                async with client.stream(
                    "GET", f"/api/runs/{run_id}/stream?workspace_id={ws}"
                ) as resp:
                    assert resp.status_code == 200
                    chunks = [chunk async for chunk in resp.aiter_text()]
                    return "".join(chunks)

            stream_task = asyncio.create_task(_read_stream())
            await asyncio.sleep(0.05)
            gate.set()
            raw_sse = await asyncio.wait_for(stream_task, timeout=5.0)
            events = _parse_sse_events(raw_sse)
            steps = [ev[1]["step_index"] for ev in events if ev[0] == "trace"]
            assert len(steps) == len(set(steps)), f"Duplicate SSE step_index detected: {steps}"
            assert steps == sorted(steps)
            assert events[-1][0] == "run_state"
            assert events[-1][1]["status"] == "PAUSED_AWAITING_HITL"

            # Approve surge order and confirm SHP-VAC-099 becomes REROUTED on assigned fleet
            resolved = await client.post(
                f"/api/runs/{run_id}/resolve",
                headers={"X-Workspace-Id": ws},
                json={
                    "decision": "APPROVE",
                    "selected_option_id": "PLAN_A",
                    "idempotency_key": "surge-approve-001",
                },
            )
            assert resolved.status_code == 200
            assert resolved.json()["status"] == "APPROVED_DISPATCHED"

            async with session_factory() as session:
                vac = (
                    await session.execute(
                        select(Shipment).where(
                            Shipment.workspace_id == ws, Shipment.tracking_code == "SHP-VAC-099"
                        )
                    )
                ).scalar_one()
                assert vac.status == "REROUTED"
                assert vac.fleet_id is not None

    await http_client.aclose()
    await engine.dispose()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    import base64
    import re
    import zlib

    chunks: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, re.DOTALL):
        raw = match.group(1).strip()
        decoded = raw
        try:
            decoded = zlib.decompress(decoded)
        except zlib.error:
            try:
                decoded = zlib.decompress(base64.a85decode(decoded, adobe=True))
            except Exception:
                pass
        chunks.append(decoded)
    return b"\n".join(chunks).decode("latin-1", errors="ignore")


@pytest.mark.asyncio
async def test_cors_exposes_retry_after_and_content_disposition(api_env) -> None:
    _, _, client, _ = api_env
    resp = await client.get(
        "/api/health",
        headers={"Origin": "http://localhost:3000"},
    )
    assert resp.status_code == 200
    exposed = {
        h.strip().lower()
        for h in resp.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    assert "retry-after" in exposed
    assert "content-disposition" in exposed


@pytest.mark.asyncio
async def test_manifest_pdf_reflects_tampered_audit_chain(api_env) -> None:
    _, session_factory, client, state_holder = api_env
    ws = "ws-pdf-tamper"
    state_holder["provider"] = _ScriptedProvider(_breakdown_script())

    analyze = await client.post(
        "/api/incidents/analyze",
        headers={"X-Workspace-Id": ws},
        json={"scenario_key": "breakdown_thermal"},
    )
    assert analyze.status_code == 202
    run_id = analyze.json()["run_id"]
    await _wait_for_run_status(client, run_id, ws, {"PAUSED_AWAITING_HITL"})

    approve = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "tamper-approve-001",
        },
    )
    assert approve.status_code == 200

    valid_pdf = await client.get(f"/api/runs/{run_id}/manifest.pdf?workspace_id={ws}")
    assert valid_pdf.status_code == 200
    valid_text = _extract_pdf_text(valid_pdf.content)
    assert "HASH CHAIN VERIFIED" in valid_text
    assert "INTEGRITY CHECK FAILED" not in valid_text

    # Tamper with an audit log entry in the database
    async with session_factory() as session:
        entry = (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.workspace_id == ws)
                .order_by(AuditLog.id.asc())
                .limit(1)
            )
        ).scalar_one()
        entry.payload_json = {**entry.payload_json, "tampered": True}
        await session.commit()

    tampered_pdf = await client.get(f"/api/runs/{run_id}/manifest.pdf?workspace_id={ws}")
    assert tampered_pdf.status_code == 200
    tampered_text = _extract_pdf_text(tampered_pdf.content)
    assert "HASH CHAIN VERIFIED" not in tampered_text
    assert "HASH CHAIN WARNING" in tampered_text
    assert "INTEGRITY CHECK FAILED" in tampered_text


@pytest.mark.asyncio
async def test_trust_proxy_headers_uses_rightmost_forwarded_ip() -> None:
    from app.agent.rate_limit import ConcurrencyGuard, SlidingWindowRateLimiter
    from app.main import create_app

    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    await init_db(engine)
    http_client = _build_weather_mock_client()

    # Hold a single fresh provider per run via index lookup on prompt
    run_providers: dict[str, _ScriptedProvider] = {}

    class _RoutingProvider:
        label = "fake-gemini:gemini-helium"

        async def chat_with_tools(self, messages, tools, system_instruction):
            key = messages[0]["content"]
            provider = run_providers.setdefault(key, _ScriptedProvider(_surge_script()))
            return await provider.chat_with_tools(messages, tools, system_instruction)

        async def aclose(self) -> None:
            return None

    app = create_app(
        settings=Settings(
            app_env="test",
            database_url="sqlite+aiosqlite:///:memory:",
            rate_limit_max_requests=2,
            rate_limit_window_seconds=60,
            max_concurrent_runs=3,
            trust_proxy_headers=True,
        ),
        session_factory=session_factory,
        engine=engine,
        llm_client=MultiProviderLLMClient([_RoutingProvider()]),
        http_client=http_client,
        rate_limiter=SlidingWindowRateLimiter(max_requests=2, window_seconds=60),
        concurrency_guard=ConcurrencyGuard(max_concurrent=3),
    )

    ws = "ws-proxy-xff"
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # Two requests with spoofed leftmost IPs but SAME rightmost proxy hop share a bucket.
            for idx in range(2):
                r = await client.post(
                    "/api/incidents/analyze",
                    headers={
                        "X-Workspace-Id": ws,
                        "X-Forwarded-For": f"10.0.0.{idx + 1}, 203.0.113.77",
                    },
                    json={"scenario_key": "priority_surge"},
                )
                assert r.status_code == 202
                await _wait_for_run_status(
                    client, r.json()["run_id"], ws, {"PAUSED_AWAITING_HITL", "FAILED"}
                )

            blocked = await client.post(
                "/api/incidents/analyze",
                headers={
                    "X-Workspace-Id": ws,
                    "X-Forwarded-For": "10.0.0.99, 203.0.113.77",
                },
                json={"scenario_key": "priority_surge"},
            )
            assert blocked.status_code == 429

            # Different rightmost proxy hop gets its own rate-limit bucket.
            allowed_other = await client.post(
                "/api/incidents/analyze",
                headers={
                    "X-Workspace-Id": ws,
                    "X-Forwarded-For": "10.0.0.99, 198.51.100.55",
                },
                json={"scenario_key": "priority_surge"},
            )
            assert allowed_other.status_code == 202
            await _wait_for_run_status(
                client, allowed_other.json()["run_id"], ws, {"PAUSED_AWAITING_HITL", "FAILED"}
            )

    await http_client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_post_lock_capacity_revalidation_and_missing_target_rollback(api_env) -> None:
    _, session_factory, client, _ = api_env
    ws = "ws-capacity-race"

    # Seed workspace first
    st = await client.get("/api/state", headers={"X-Workspace-Id": ws})
    assert st.status_code == 200

    # Create two competing PAUSED_AWAITING_HITL runs that both target TRK-01 (500 kg cap, 240 kg used).
    # Each run attempts to add 220 kg -> first succeeds (460 kg), second overflows (680 > 500) -> 409!
    async with session_factory() as session:
        trk04 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-04"))
        ).scalar_one()
        trk02 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-02"))
        ).scalar_one()
        shp_1 = Shipment(
            workspace_id=ws,
            tracking_code="SHP-RACE-1",
            fleet_id=trk04.id,
            stop_sequence=9,
            cargo_name="Muatan Lomba 1",
            temp_zone="CHILLED",
            weight_kg=Decimal("220.00"),
            max_safe_temp_c=Decimal("5.00"),
            sla_deadline_minutes_from_now=60,
            sla_deadline_at=(await session.execute(select(Shipment.sla_deadline_at).where(Shipment.workspace_id == ws).limit(1))).scalar_one(),
            sla_penalty_idr=Decimal("1000000.00"),
            cargo_value_idr=Decimal("2000000.00"),
            dest_name="Hub Uji 1",
            dest_lat=-6.25,
            dest_lng=106.85,
            status="AT_RISK",
        )
        shp_2 = Shipment(
            workspace_id=ws,
            tracking_code="SHP-RACE-2",
            fleet_id=trk02.id,
            stop_sequence=9,
            cargo_name="Muatan Lomba 2",
            temp_zone="CHILLED",
            weight_kg=Decimal("220.00"),
            max_safe_temp_c=Decimal("5.00"),
            sla_deadline_minutes_from_now=60,
            sla_deadline_at=shp_1.sla_deadline_at,
            sla_penalty_idr=Decimal("1000000.00"),
            cargo_value_idr=Decimal("2000000.00"),
            dest_name="Hub Uji 2",
            dest_lat=-6.26,
            dest_lng=106.86,
            status="AT_RISK",
        )
        session.add_all([shp_1, shp_2])
        inc1 = Incident(
            workspace_id=ws,
            scenario_key="custom",
            raw_report_text="Race 1",
            disrupted_fleet_id=trk04.id,
            incident_type="CUSTOM_DISRUPTION",
            lat=-6.36,
            lng=106.89,
        )
        inc2 = Incident(
            workspace_id=ws,
            scenario_key="custom",
            raw_report_text="Race 2",
            disrupted_fleet_id=trk02.id,
            incident_type="CUSTOM_DISRUPTION",
            lat=-6.38,
            lng=106.87,
        )
        inc_bad = Incident(
            workspace_id=ws,
            scenario_key="custom",
            raw_report_text="Missing target",
            disrupted_fleet_id=trk04.id,
            incident_type="CUSTOM_DISRUPTION",
            lat=-6.36,
            lng=106.89,
        )
        session.add_all([inc1, inc2, inc_bad])
        await session.flush()

        def _make_option(code: str, target_code: str) -> dict:
            return {
                "option_id": "PLAN_A",
                "strategy_type": "SPLIT_LOAD_RESCUE",
                "title": f"Move {code} to {target_code}",
                "handoff_point_code": "CH-CBR",
                "handoff_point_name": "Cibubur Cold-Hub",
                "handoff_duration_min": 15,
                "assigned_fleets": [target_code],
                "assignments": [
                    {
                        "tracking_code": code,
                        "target_type": "FLEET",
                        "target_code": target_code,
                        "new_stop_sequence": 1,
                        "handoff_point_code": "CH-CBR",
                        "is_existing": False,
                    }
                ],
                "routes": [],
                "net_rupiah_saved_idr": "1000000.00",
            }

        run1 = AgentRun(
            workspace_id=ws,
            incident_id=inc1.id,
            status="PAUSED_AWAITING_HITL",
            rescue_options_json=[_make_option("SHP-RACE-1", "TRK-01")],
            recommended_option_id="PLAN_A",
        )
        run2 = AgentRun(
            workspace_id=ws,
            incident_id=inc2.id,
            status="PAUSED_AWAITING_HITL",
            rescue_options_json=[_make_option("SHP-RACE-2", "TRK-01")],
            recommended_option_id="PLAN_A",
        )
        run_bad = AgentRun(
            workspace_id=ws,
            incident_id=inc_bad.id,
            status="PAUSED_AWAITING_HITL",
            rescue_options_json=[
                {
                    "option_id": "PLAN_A",
                    "strategy_type": "SPLIT_LOAD_RESCUE",
                    "assigned_fleets": ["TRK-99"],
                    "assignments": [
                        {
                            "tracking_code": "SHP-RACE-2",
                            "target_type": "FLEET",
                            "target_code": "TRK-01",
                            "new_stop_sequence": 1,
                            "handoff_point_code": "CH-CBR",
                            "is_existing": False,
                        },
                        {
                            "tracking_code": "SHP-MISSING",
                            "target_type": "FLEET",
                            "target_code": "TRK-99",
                            "new_stop_sequence": 2,
                            "handoff_point_code": "CH-CBR",
                            "is_existing": False,
                        },
                    ],
                    "routes": [],
                }
            ],
            recommended_option_id="PLAN_A",
        )
        session.add_all([run1, run2, run_bad])
        await session.commit()
        run1_id, run2_id, run_bad_id = str(run1.id), str(run2.id), str(run_bad.id)

    # First approval succeeds: TRK-01 goes from 240 -> 460 / 500 kg
    ok1 = await client.post(
        f"/api/runs/{run1_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "race-key-1",
        },
    )
    assert ok1.status_code == 200

    # Second approval competing for TRK-01 capacity MUST return 409 and NOT overfill
    conflict2 = await client.post(
        f"/api/runs/{run2_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "race-key-2",
        },
    )
    assert conflict2.status_code == 409
    assert "kapasitas" in conflict2.json()["detail"].lower()

    # Missing tracking_code/target MUST return 409 with zero partial mutation to SHP-RACE-2
    bad_resp = await client.post(
        f"/api/runs/{run_bad_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "race-key-bad",
        },
    )
    assert bad_resp.status_code == 409

    async with session_factory() as session:
        trk01 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-01"))
        ).scalar_one()
        assert trk01.used_load_kg == Decimal("460.00")

        r2 = (await session.execute(select(AgentRun).where(AgentRun.id == uuid.UUID(run2_id)))).scalar_one()
        assert r2.status == "PAUSED_AWAITING_HITL"

        shp2 = (
            await session.execute(
                select(Shipment).where(Shipment.workspace_id == ws, Shipment.tracking_code == "SHP-RACE-2")
            )
        ).scalar_one()
        assert shp2.status == "AT_RISK"
        trk02 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-02"))
        ).scalar_one()
        assert shp2.fleet_id == trk02.id


@pytest.mark.asyncio
async def test_hitl_approve_returns_409_when_target_fleet_is_disrupted(api_env) -> None:
    from app.seed import ensure_workspace_seeded

    _engine, session_factory, client, _state = api_env
    ws = "ws-hitl-disrupted-target"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, ws)
        trk01 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-01"))
        ).scalar_one()
        trk04 = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-04"))
        ).scalar_one()
        trk01.status = "DISRUPTED"
        trk04.status = "DISRUPTED"
        orig_load = trk01.used_load_kg

        inc = Incident(
            workspace_id=ws,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 gangguan pendingin",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=trk04.lat,
            lng=trk04.lng,
        )
        session.add(inc)
        await session.flush()

        run = AgentRun(
            workspace_id=ws,
            incident_id=inc.id,
            status="PAUSED_AWAITING_HITL",
            recommended_option_id="PLAN_A",
            rescue_options_json=[
                {
                    "option_id": "PLAN_A",
                    "strategy_type": "SPLIT_LOAD_RESCUE",
                    "assigned_fleets": ["TRK-01"],
                    "assignments": [
                        {
                            "tracking_code": "SHP-JGR-402",
                            "target_type": "FLEET",
                            "target_code": "TRK-01",
                            "new_stop_sequence": 3,
                            "handoff_point_code": "CH-CBR",
                            "is_existing": False,
                        }
                    ],
                    "routes": [],
                }
            ],
        )
        session.add(run)
        await session.commit()
        run_id = str(run.id)

    resp = await client.post(
        f"/api/runs/{run_id}/resolve",
        headers={"X-Workspace-Id": ws},
        json={
            "decision": "APPROVE",
            "selected_option_id": "PLAN_A",
            "idempotency_key": "disrupted-target-001",
        },
    )
    assert resp.status_code == 409
    assert "disrupted" in resp.json()["detail"].lower()

    async with session_factory() as session:
        refreshed_run = await session.get(AgentRun, uuid.UUID(run_id))
        assert refreshed_run is not None
        assert refreshed_run.status == "PAUSED_AWAITING_HITL"
        trk01_after = (
            await session.execute(select(Fleet).where(Fleet.workspace_id == ws, Fleet.code == "TRK-01"))
        ).scalar_one()
        assert trk01_after.used_load_kg == orig_load
