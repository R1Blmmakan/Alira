from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import logging
import time
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import delete, inspect as sa_inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_adapter import (
    AllProvidersExhaustedError,
    MultiProviderLLMClient,
    build_default_llm_client,
    sanitize_exception,
)
from app.agent.prompts import SYSTEM_PROMPT, build_initial_user_prompt
from app.audit import append_audit_log
from app.config import get_settings
from app.models import AgentRun, Fleet, Incident, Shipment, ToolExecutionTrace, Workspace
from app.tools.registry import TOOL_DEFINITIONS, ToolContext, execute_tool

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 8
ALL_PROVIDERS_EXHAUSTED_MESSAGE = (
    "Antrean layanan AI sedang penuh di seluruh provider. "
    "Silakan klik Coba Lagi dalam beberapa detik."
)
NO_HITL_CALL_MESSAGE = (
    "Agen berhenti sebelum mengajukan opsi ke gerbang persetujuan HITL. "
    "Silakan coba jalankan analisis ulang."
)
MAX_ITERATIONS_MESSAGE = (
    "Analisis agen melampaui batas iterasi maksimum sebelum mencapai "
    "gerbang persetujuan HITL. Silakan coba lagi."
)


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _compact_for_llm(value: Any) -> Any:
    """Strip heavyweight GeoJSON arrays and duplicate sub-structures from LLM tool context."""
    if isinstance(value, dict):
        has_handoff_points = "handoff_points" in value
        compacted: dict[str, Any] = {}
        for key, item in value.items():
            if key == "cold_hubs" and has_handoff_points and isinstance(item, list):
                # cold_hubs duplicates point_type == 'COLD_HUB' entries already in handoff_points.
                continue
            if key == "stop_etas" and isinstance(item, list):
                # stop_etas inside each route duplicates top-level stop_schedule.
                continue
            if key == "excluded_fleets" and isinstance(item, list):
                compacted[key] = [
                    {
                        k: v
                        for k, v in entry.items()
                        if k in {"code", "temp_zone", "free_capacity_kg", "distance_km", "reason"}
                    }
                    if isinstance(entry, dict)
                    else entry
                    for entry in item
                ]
                continue
            if (
                key in {"geometry", "active_route_geojson", "hazard_polygon_geojson"}
                and isinstance(item, dict)
                and "coordinates" in item
            ):
                coords = item.get("coordinates")
                count = len(coords) if isinstance(coords, list) else 0
                compacted[key] = {
                    "type": item.get("type", "GeoJSON"),
                    "point_count": count,
                    "omitted_for_llm_context": True,
                }
            else:
                compacted[key] = _compact_for_llm(item)
        return compacted
    if isinstance(value, list):
        return [_compact_for_llm(item) for item in value]
    return value


def _serialize_trace(trace: ToolExecutionTrace) -> dict[str, Any]:
    return {
        "id": str(trace.id),
        "run_id": str(trace.run_id),
        "step_index": trace.step_index,
        "step_type": trace.step_type,
        "tool_name": trace.tool_name,
        "summary": trace.summary,
        "input_json": trace.input_json,
        "output_json": trace.output_json,
        "duration_ms": trace.duration_ms,
        "is_fallback": trace.is_fallback,
        "created_at": trace.created_at.isoformat(),
    }


class RunStreamBroker:
    """In-memory async pub-sub broker for live SSE fanout keyed by run_id."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any] | None]]] = {}

    async def publish(self, run_id: UUID | str, event_dict: dict[str, Any]) -> None:
        key = str(run_id)
        queues = list(self._subscribers.get(key, ()))
        for queue in queues:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event_dict)
            except asyncio.QueueFull:
                logger.warning("Dropping SSE event for slow subscriber on run %s", key)

    def register(self, run_id: UUID | str) -> asyncio.Queue[dict[str, Any] | None]:
        """Synchronously subscribe a queue before DB replay so close() cannot be missed."""
        key = str(run_id)
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
            maxsize=self._max_queue_size
        )
        self._subscribers.setdefault(key, []).append(queue)
        return queue

    def unregister(
        self, run_id: UUID | str, queue: asyncio.Queue[dict[str, Any] | None]
    ) -> None:
        key = str(run_id)
        subs = self._subscribers.get(key)
        if subs and queue in subs:
            subs.remove(queue)
            if not subs:
                self._subscribers.pop(key, None)

    async def subscribe(self, run_id: UUID | str) -> AsyncIterator[dict[str, Any]]:
        queue = self.register(run_id)
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            self.unregister(run_id, queue)

    async def close(self, run_id: UUID | str) -> None:
        key = str(run_id)
        queues = self._subscribers.pop(key, [])
        for queue in queues:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass


async def _persist_and_publish_trace(
    session: AsyncSession,
    broker: RunStreamBroker | None,
    *,
    workspace_id: str,
    run_id: UUID,
    step_index: int,
    step_type: str,
    tool_name: str | None,
    summary: str,
    input_json: dict[str, Any] | None = None,
    output_json: dict[str, Any] | None = None,
    duration_ms: int = 0,
    is_fallback: bool = False,
) -> ToolExecutionTrace:
    trace = ToolExecutionTrace(
        workspace_id=workspace_id,
        run_id=run_id,
        step_index=step_index,
        step_type=step_type,
        tool_name=tool_name,
        summary=summary,
        input_json=_json_safe(input_json) if input_json is not None else None,
        output_json=_json_safe(output_json) if output_json is not None else None,
        duration_ms=duration_ms,
        is_fallback=is_fallback,
    )
    session.add(trace)
    await session.flush()
    event = {
        "event": "trace",
        "step_index": trace.step_index,
        "step_type": trace.step_type,
        "data": _serialize_trace(trace),
    }
    await session.commit()
    if broker is not None:
        await broker.publish(run_id, event)
    return trace


def _build_status_event(run: AgentRun) -> dict[str, Any]:
    return {
        "event": "status",
        "status": run.status,
        "data": {
            "run_id": str(run.id),
            "status": run.status,
            "llm_provider_used": run.llm_provider_used,
            "recommended_option_id": run.recommended_option_id,
            "error_message": run.error_message,
        },
    }


async def _publish_status(
    broker: RunStreamBroker | None,
    status_event: dict[str, Any],
) -> None:
    if broker is None:
        return
    run_id = status_event["data"]["run_id"]
    await broker.publish(run_id, status_event)


async def _restore_pre_hitl_mutations(
    session: AsyncSession,
    ctx: ToolContext,
) -> None:
    """Undo pre-HITL mutations captured during Turn 1 inside the caller's transaction."""
    journal = ctx.rollback_journal
    for fleet_id, (prev_status, prev_load, prev_lat, prev_lng) in journal.fleets.items():
        fleet = (
            await session.execute(
                select(Fleet).where(
                    Fleet.workspace_id == ctx.workspace_id,
                    Fleet.id == fleet_id,
                )
            )
        ).scalar_one_or_none()
        if fleet is not None:
            fleet.status = prev_status
            fleet.used_load_kg = prev_load
            fleet.lat = prev_lat
            fleet.lng = prev_lng

    for shipment_id, prev_status in journal.shipments.items():
        shipment = (
            await session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == ctx.workspace_id,
                    Shipment.id == shipment_id,
                )
            )
        ).scalar_one_or_none()
        if shipment is not None:
            shipment.status = prev_status

    if journal.synthesized_shipment_ids:
        await session.execute(
            delete(Shipment).where(
                Shipment.workspace_id == ctx.workspace_id,
                Shipment.id.in_(journal.synthesized_shipment_ids),
            )
        )


async def _fail_run(
    session: AsyncSession,
    broker: RunStreamBroker | None,
    *,
    workspace_id: str,
    run_id: UUID,
    step_index: int,
    user_error_message: str,
    trace_summary: str,
    trace_output: dict[str, Any],
    audit_payload: dict[str, Any],
    ctx: ToolContext | None = None,
) -> None:
    await session.rollback()

    # Keep PostgreSQL lock ordering strictly Workspace -> children to avoid 40P01 deadlocks.
    bind = session.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        await session.execute(
            select(Workspace.id)
            .where(Workspace.id == workspace_id)
            .with_for_update()
        )

    run = (
        await session.execute(
            select(AgentRun).where(
                AgentRun.workspace_id == workspace_id,
                AgentRun.id == run_id,
            )
        )
    ).scalar_one_or_none()
    if run is None or run.status != "RUNNING":
        return

    if ctx is not None:
        await _restore_pre_hitl_mutations(session, ctx)

    run.status = "FAILED"
    run.error_message = user_error_message

    trace = ToolExecutionTrace(
        workspace_id=workspace_id,
        run_id=run_id,
        step_index=step_index,
        step_type="ERROR",
        tool_name=None,
        summary=trace_summary,
        input_json=None,
        output_json=_json_safe(trace_output),
        duration_ms=0,
        is_fallback=False,
    )
    session.add(trace)
    await session.flush()

    trace_event = {
        "event": "trace",
        "step_index": trace.step_index,
        "step_type": trace.step_type,
        "data": _serialize_trace(trace),
    }
    status_event = _build_status_event(run)

    await append_audit_log(
        session=session,
        workspace_id=workspace_id,
        actor="AGENT",
        action="AGENT_RUN_FAILED",
        payload=audit_payload,
        run_id=run_id,
    )
    # Single atomic commit covering pre-HITL rollback, FAILED status, ERROR trace, and audit log.
    await session.commit()

    if broker is not None:
        await broker.publish(run_id, trace_event)
    await _publish_status(broker, status_event)


async def run_agent_for_incident(
    run_id: UUID,
    workspace_id: str,
    session_factory: async_sessionmaker[AsyncSession],
    llm_client: MultiProviderLLMClient | None = None,
    broker: RunStreamBroker | None = None,
    http_client: httpx.AsyncClient | None = None,
    max_iterations: int = MAX_ITERATIONS,
) -> None:
    """Execute the adaptive multi-turn tool loop for an AgentRun until HITL pause or fail-closed."""
    settings = get_settings()
    owns_llm_client = llm_client is None
    active_llm = llm_client or build_default_llm_client(settings)
    owns_http_client = http_client is None
    active_http = http_client or httpx.AsyncClient(timeout=settings.external_api_timeout_seconds)

    secrets = active_llm._collect_secrets() if hasattr(active_llm, "_collect_secrets") else []
    step_counter = 0

    def next_step() -> int:
        nonlocal step_counter
        step_counter += 1
        return step_counter

    try:
        async with session_factory() as session:
            run = (
                await session.execute(
                    select(AgentRun).where(
                        AgentRun.workspace_id == workspace_id,
                        AgentRun.id == run_id,
                    )
                )
            ).scalar_one_or_none()
            if run is None:
                logger.warning("AgentRun %s not found in workspace %s", run_id, workspace_id)
                return

            incident = (
                await session.execute(
                    select(Incident).where(
                        Incident.workspace_id == workspace_id,
                        Incident.id == run.incident_id,
                    )
                )
            ).scalar_one_or_none()
            if incident is None:
                await _fail_run(
                    session,
                    broker,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    step_index=next_step(),
                    user_error_message="Data insiden tidak ditemukan untuk dijalankan.",
                    trace_summary="Incident record missing for AgentRun.",
                    trace_output={"error": "incident_not_found"},
                    audit_payload={"run_id": str(run_id), "reason": "incident_not_found"},
                )
                return

            ctx = ToolContext(
                session=session,
                workspace_id=workspace_id,
                run_id=run_id,
                incident=incident,
                http_client=active_http,
            )

            try:
                plan_summary = (
                    f"Memulai analisis adaptif untuk insiden {incident.incident_type} "
                    f"({incident.scenario_key or 'custom'})."
                )
                plan_input_json = {
                    "incident_id": str(incident.id),
                    "incident_type": incident.incident_type,
                    "scenario_key": incident.scenario_key,
                    "lat": incident.lat,
                    "lng": incident.lng,
                }
                initial_user_prompt = build_initial_user_prompt(incident)

                await _persist_and_publish_trace(
                    session,
                    broker,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    step_index=next_step(),
                    step_type="PLAN",
                    tool_name=None,
                    summary=plan_summary,
                    input_json=plan_input_json,
                )

                messages: list[dict[str, Any]] = [
                    {"role": "user", "content": initial_user_prompt}
                ]

                for _iteration in range(1, max_iterations + 1):
                    response = await active_llm.chat_with_tools(
                        messages=messages,
                        tools=TOOL_DEFINITIONS,
                        system_instruction=SYSTEM_PROMPT,
                    )

                    run.llm_provider_used = response.provider_label
                    await session.commit()

                    assistant_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": response.text,
                    }
                    if response.tool_calls:
                        assistant_msg["tool_calls"] = [
                            {
                                "id": tc.id,
                                "name": tc.name,
                                "arguments": tc.arguments,
                                "thought_signature": tc.thought_signature,
                            }
                            for tc in response.tool_calls
                        ]
                    messages.append(assistant_msg)

                    if not response.tool_calls:
                        if ctx.halt_for_hitl:
                            break
                        await _fail_run(
                            session,
                            broker,
                            workspace_id=workspace_id,
                            run_id=run_id,
                            step_index=next_step(),
                            user_error_message=NO_HITL_CALL_MESSAGE,
                            trace_summary=(
                                "LLM finished turn with zero tool calls before opening HITL gate."
                            ),
                            trace_output={
                                "error": "stopped_without_hitl_gate",
                                "provider": response.provider_label,
                                "collected_options_count": len(ctx.collected_options),
                            },
                            audit_payload={
                                "run_id": str(run_id),
                                "provider": response.provider_label,
                                "reason": "stopped_without_hitl_gate",
                            },
                            ctx=ctx,
                        )
                        return

                    # Execute tool batch sequentially on this AsyncSession (SQLAlchemy AsyncSession
                    # is not safe for concurrent asyncio.gather operations on the same session).
                    for tc in response.tool_calls:
                        await _persist_and_publish_trace(
                            session,
                            broker,
                            workspace_id=workspace_id,
                            run_id=run_id,
                            step_index=next_step(),
                            step_type="TOOL_CALL",
                            tool_name=tc.name,
                            summary=f"Memanggil tool {tc.name}.",
                            input_json=tc.arguments,
                        )

                        started = time.monotonic()
                        try:
                            if sa_inspect(ctx.incident).expired:
                                await session.refresh(ctx.incident)
                            outcome = await execute_tool(ctx, tc.name, tc.arguments)
                            elapsed_ms = int((time.monotonic() - started) * 1000)
                        except Exception as tool_exc:
                            elapsed_ms = int((time.monotonic() - started) * 1000)
                            await session.rollback()
                            await session.refresh(run)
                            await session.refresh(ctx.incident)
                            safe_err = sanitize_exception(tool_exc, extra_secrets=secrets)
                            await _persist_and_publish_trace(
                                session,
                                broker,
                                workspace_id=workspace_id,
                                run_id=run_id,
                                step_index=next_step(),
                                step_type="ERROR",
                                tool_name=tc.name,
                                summary=f"Tool {tc.name} gagal: {safe_err}",
                                input_json=tc.arguments,
                                output_json={"error": safe_err},
                                duration_ms=elapsed_ms,
                            )
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": tc.id,
                                    "name": tc.name,
                                    "content": json.dumps({"error": safe_err}),
                                }
                            )
                            continue

                        if outcome.halt_for_hitl:
                            step_type = "HITL_PAUSE"
                        elif outcome.is_adaptive_branch:
                            step_type = "ADAPTIVE_BRANCH"
                        else:
                            step_type = "TOOL_RESULT"

                        await _persist_and_publish_trace(
                            session,
                            broker,
                            workspace_id=workspace_id,
                            run_id=run_id,
                            step_index=next_step(),
                            step_type=step_type,
                            tool_name=tc.name,
                            summary=outcome.summary or f"Tool {tc.name} selesai.",
                            input_json=tc.arguments,
                            output_json=outcome.data,
                            duration_ms=elapsed_ms,
                            is_fallback=outcome.is_fallback,
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "content": json.dumps(_compact_for_llm(_json_safe(outcome.data))),
                            }
                        )

                        if ctx.halt_for_hitl:
                            await session.refresh(run)
                            run_status = run.status
                            if run_status != "PAUSED_AWAITING_HITL":
                                raise RuntimeError(
                                    f"Expected PAUSED_AWAITING_HITL after HITL gate, got {run_status!r}"
                                )
                            run_pk = run.id
                            provider_used = run.llm_provider_used
                            rec_option_id = run.recommended_option_id
                            options_count = len(run.rescue_options_json or [])
                            status_event = _build_status_event(run)
                            await append_audit_log(
                                session=session,
                                workspace_id=workspace_id,
                                actor="AGENT",
                                action="HITL_GATE_OPENED",
                                payload={
                                    "run_id": str(run_pk),
                                    "llm_provider_used": provider_used,
                                    "recommended_option_id": rec_option_id,
                                    "options_count": options_count,
                                },
                                run_id=run_pk,
                            )
                            await session.commit()
                            await _publish_status(broker, status_event)
                            return

                await _fail_run(
                    session,
                    broker,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    step_index=next_step(),
                    user_error_message=MAX_ITERATIONS_MESSAGE,
                    trace_summary=f"Exceeded max_iterations={max_iterations} without HITL pause.",
                    trace_output={
                        "error": "max_iterations_exceeded",
                        "max_iterations": max_iterations,
                        "collected_options_count": len(ctx.collected_options),
                    },
                    audit_payload={
                        "run_id": str(run_id),
                        "reason": "max_iterations_exceeded",
                        "max_iterations": max_iterations,
                    },
                    ctx=ctx,
                )
            except AllProvidersExhaustedError as exc:
                safe_error = sanitize_exception(exc, extra_secrets=secrets)
                logger.warning("AgentRun %s failed due to LLM outage: %s", run_id, safe_error)
                await _fail_run(
                    session,
                    broker,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    step_index=next_step(),
                    user_error_message=ALL_PROVIDERS_EXHAUSTED_MESSAGE,
                    trace_summary="Seluruh provider LLM sedang tidak tersedia atau terkena limit.",
                    trace_output={
                        "error": safe_error,
                        "failures": [
                            {"provider": label, "reason": reason}
                            for label, reason in exc.failures
                        ],
                    },
                    audit_payload={
                        "run_id": str(run_id),
                        "reason": "all_providers_exhausted",
                        "provider_count": len(exc.failures),
                    },
                    ctx=ctx,
                )
            except Exception as exc:
                safe_error = sanitize_exception(exc, extra_secrets=secrets)
                logger.error("Unexpected error in AgentRun %s: %s", run_id, safe_error)
                await _fail_run(
                    session,
                    broker,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    step_index=next_step(),
                    user_error_message=(
                        "Terjadi kesalahan sistem saat menjalankan analisis agen. "
                        "Silakan coba lagi."
                    ),
                    trace_summary=f"Kesalahan orkestrator: {safe_error}",
                    trace_output={"error": safe_error},
                    audit_payload={
                        "run_id": str(run_id),
                        "reason": "unexpected_orchestrator_error",
                    },
                    ctx=ctx,
                )
    finally:
        if owns_llm_client:
            await active_llm.aclose()
        if owns_http_client:
            await active_http.aclose()
        if broker is not None:
            await broker.close(run_id)
