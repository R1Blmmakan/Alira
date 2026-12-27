from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import append_audit_log
from app.models import (
    AgentRun,
    AuditLog,
    Fleet,
    HandoffPoint,
    Incident,
    Shipment,
    ToolExecutionTrace,
    Workspace,
)
from app.schemas import ResolveHitlRequest, ResolveHitlResponse

RESOLVED_STATUSES = frozenset({"APPROVED_DISPATCHED", "REJECTED_ESCALATED"})


class HitlError(Exception):
    """Base domain error for HITL resolution failures."""


class RunNotFoundError(HitlError):
    """Raised when an AgentRun does not exist inside the caller's workspace."""


class HitlConflictError(HitlError):
    """Raised when a run cannot accept the requested resolution state transition."""


class HitlValidationError(HitlError):
    """Raised when a resolution payload fails semantic validation."""


async def _find_run_audit_hash(
    session: AsyncSession, workspace_id: str, run_id: UUID
) -> str | None:
    entry_hash = (
        await session.execute(
            select(AuditLog.entry_hash)
            .where(
                AuditLog.workspace_id == workspace_id,
                AuditLog.run_id == run_id,
                AuditLog.action.in_(("APPROVE_DISPATCH", "REJECT_ESCALATE")),
            )
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if entry_hash is not None:
        return entry_hash
    return (
        await session.execute(
            select(AuditLog.entry_hash)
            .where(AuditLog.workspace_id == workspace_id)
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _build_replay_response(
    session: AsyncSession,
    workspace_id: str,
    run: AgentRun,
    req: ResolveHitlRequest,
) -> ResolveHitlResponse:
    committed_decision = "APPROVE" if run.status == "APPROVED_DISPATCHED" else "REJECT"
    if req.decision != committed_decision:
        raise HitlConflictError(
            "Idempotency key sudah digunakan untuk keputusan berbeda pada run ini."
        )
    if committed_decision == "APPROVE" and req.selected_option_id != run.selected_option_id:
        raise HitlConflictError(
            "Idempotency key sudah digunakan untuk opsi rencana berbeda pada run ini."
        )

    audit_hash = await _find_run_audit_hash(session, workspace_id, run.id)
    return ResolveHitlResponse(
        run_id=run.id,
        status=run.status,
        selected_option_id=run.selected_option_id,
        hitl_notes=run.hitl_notes,
        dispatch_webhook_json=run.dispatch_webhook_json,
        audit_hash=audit_hash,
        idempotent_replay=True,
    )


async def _next_step_index(session: AsyncSession, workspace_id: str, run_id: UUID) -> int:
    current_max = (
        await session.execute(
            select(func.max(ToolExecutionTrace.step_index)).where(
                ToolExecutionTrace.workspace_id == workspace_id,
                ToolExecutionTrace.run_id == run_id,
            )
        )
    ).scalar_one_or_none()
    return int(current_max or 0) + 1


def _find_selected_option(
    rescue_options: list[dict[str, Any]] | None, option_id: str | None
) -> dict[str, Any]:
    if not option_id:
        raise HitlValidationError(
            "selected_option_id wajib diisi ketika keputusan adalah APPROVE."
        )
    for opt in rescue_options or []:
        if opt.get("option_id") == option_id:
            return opt
    raise HitlValidationError(
        f"Opsi rencana {option_id!r} tidak ditemukan pada run ini."
    )


async def _apply_approved_plan_mutations(
    session: AsyncSession,
    workspace_id: str,
    incident: Incident | None,
    selected_option: dict[str, Any],
    now: datetime,
) -> None:
    fleets = list(
        (
            await session.execute(
                select(Fleet).where(Fleet.workspace_id == workspace_id)
            )
        ).scalars()
    )
    fleets_by_code = {f.code.upper(): f for f in fleets}
    fleets_by_id = {f.id: f for f in fleets}

    handoffs = list(
        (
            await session.execute(
                select(HandoffPoint).where(HandoffPoint.workspace_id == workspace_id)
            )
        ).scalars()
    )
    handoffs_by_code = {hp.code.upper(): hp for hp in handoffs}

    shipments = list(
        (
            await session.execute(
                select(Shipment).where(Shipment.workspace_id == workspace_id)
            )
        ).scalars()
    )
    shipments_by_code = {s.tracking_code.upper(): s for s in shipments}

    disrupted_fleet_id = incident.disrupted_fleet_id if incident is not None else None
    assignments = list(selected_option.get("assignments") or [])

    # Phase 1: Validate every assignment and re-check fleet capacities BEFORE mutating any ORM row.
    planned_ops: list[tuple[Shipment, str, Fleet | None, HandoffPoint | None, int | None]] = []
    seen_tracking_codes: set[str] = set()
    added_load_by_fleet: dict[UUID, Decimal] = {}
    removed_load_by_fleet: dict[UUID, Decimal] = {}

    for assignment in assignments:
        tracking_code = str(assignment.get("tracking_code") or "").strip().upper()
        if not tracking_code:
            raise HitlConflictError("Assignment tidak memiliki tracking_code yang valid.")
        if tracking_code in seen_tracking_codes:
            raise HitlConflictError(
                f"Duplikasi assignment untuk muatan {tracking_code!r} pada rencana."
            )
        seen_tracking_codes.add(tracking_code)

        shipment = shipments_by_code.get(tracking_code)
        if shipment is None:
            raise HitlConflictError(
                f"Muatan {tracking_code!r} tidak ditemukan di workspace saat persetujuan."
            )

        target_type = str(assignment.get("target_type") or "").strip().upper()
        target_code = str(assignment.get("target_code") or "").strip().upper()
        handoff_code = str(assignment.get("handoff_point_code") or "").strip().upper()
        handoff = handoffs_by_code.get(handoff_code) if handoff_code else None
        raw_seq = assignment.get("new_stop_sequence")
        new_seq = int(raw_seq) if raw_seq is not None else None
        old_fleet_id = shipment.fleet_id

        if target_type == "FLEET":
            target_fleet = fleets_by_code.get(target_code)
            if target_fleet is None:
                raise HitlConflictError(
                    f"Armada target {target_code!r} tidak ditemukan di workspace."
                )
            if target_fleet.status == "DISRUPTED":
                raise HitlConflictError(
                    f"Armada target {target_code!r} sedang berstatus DISRUPTED "
                    "dan tidak dapat menerima penugasan muatan."
                )
            if old_fleet_id != target_fleet.id:
                if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                    removed_load_by_fleet[old_fleet_id] = (
                        removed_load_by_fleet.get(old_fleet_id, Decimal("0.00"))
                        + shipment.weight_kg
                    )
                added_load_by_fleet[target_fleet.id] = (
                    added_load_by_fleet.get(target_fleet.id, Decimal("0.00"))
                    + shipment.weight_kg
                )
            planned_ops.append((shipment, target_type, target_fleet, handoff, new_seq))
        elif target_type == "COLD_HUB":
            target_hub = handoffs_by_code.get(target_code)
            if target_hub is None or target_hub.point_type != "COLD_HUB":
                raise HitlConflictError(
                    f"Cold-Hub target {target_code!r} tidak ditemukan di workspace."
                )
            if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                removed_load_by_fleet[old_fleet_id] = (
                    removed_load_by_fleet.get(old_fleet_id, Decimal("0.00"))
                    + shipment.weight_kg
                )
            planned_ops.append((shipment, target_type, None, handoff or target_hub, new_seq))
        elif target_type == "HUB_RESERVE":
            if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                removed_load_by_fleet[old_fleet_id] = (
                    removed_load_by_fleet.get(old_fleet_id, Decimal("0.00"))
                    + shipment.weight_kg
                )
            planned_ops.append((shipment, target_type, None, handoff, new_seq))
        else:
            raise HitlConflictError(
                f"Tipe target assignment tidak valid: {target_type!r}."
            )

    for fleet_id, added_load in added_load_by_fleet.items():
        fleet = fleets_by_id[fleet_id]
        base_load = max(
            Decimal("0.00"),
            fleet.used_load_kg - removed_load_by_fleet.get(fleet_id, Decimal("0.00")),
        )
        projected_load = base_load + added_load
        if projected_load > fleet.capacity_kg:
            raise HitlConflictError(
                f"Kapasitas armada {fleet.code} tidak mencukupi saat persetujuan "
                f"({projected_load:.2f} kg > {fleet.capacity_kg:.2f} kg). "
                "Kemungkinan sudah terisi oleh persetujuan lain."
            )

    # Phase 2: All checks passed — apply mutations atomically.
    touched_fleets: set[UUID] = set()
    for shipment, target_type, target_fleet, handoff, new_seq in planned_ops:
        if new_seq is not None:
            shipment.stop_sequence = new_seq
        old_fleet_id = shipment.fleet_id

        if target_type == "FLEET" and target_fleet is not None:
            if old_fleet_id != target_fleet.id:
                if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                    old_fleet = fleets_by_id[old_fleet_id]
                    old_fleet.used_load_kg = max(
                        Decimal("0.00"), old_fleet.used_load_kg - shipment.weight_kg
                    )
                    touched_fleets.add(old_fleet.id)
                target_fleet.used_load_kg = target_fleet.used_load_kg + shipment.weight_kg
                shipment.fleet_id = target_fleet.id
                shipment.status = "REROUTED"
            target_fleet.status = "RESCUE_ASSIGNED"
            touched_fleets.add(target_fleet.id)
        elif target_type == "COLD_HUB":
            if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                old_fleet = fleets_by_id[old_fleet_id]
                old_fleet.used_load_kg = max(
                    Decimal("0.00"), old_fleet.used_load_kg - shipment.weight_kg
                )
                touched_fleets.add(old_fleet.id)
            shipment.fleet_id = None
            if handoff is not None:
                shipment.pickup_handoff_id = handoff.id
            shipment.status = "STAGED_AT_HUB"
        elif target_type == "HUB_RESERVE":
            if old_fleet_id is not None and old_fleet_id in fleets_by_id:
                old_fleet = fleets_by_id[old_fleet_id]
                old_fleet.used_load_kg = max(
                    Decimal("0.00"), old_fleet.used_load_kg - shipment.weight_kg
                )
                touched_fleets.add(old_fleet.id)
            shipment.fleet_id = None
            if handoff is not None:
                shipment.pickup_handoff_id = handoff.id
            shipment.status = "REROUTED"

    for route_entry in selected_option.get("routes") or []:
        fleet_code = str(route_entry.get("fleet_code") or "").strip().upper()
        fleet = fleets_by_code.get(fleet_code)
        if fleet is None:
            continue
        geometry = route_entry.get("geometry")
        if isinstance(geometry, dict):
            fleet.active_route_geojson = geometry
            touched_fleets.add(fleet.id)
        if fleet.id != disrupted_fleet_id:
            fleet.status = "RESCUE_ASSIGNED"
            touched_fleets.add(fleet.id)

    for fleet_id in touched_fleets:
        fleets_by_id[fleet_id].updated_at = now


async def resolve_hitl_run(
    session: AsyncSession,
    workspace_id: str,
    run_id: UUID,
    req: ResolveHitlRequest,
) -> ResolveHitlResponse:
    """Atomically and idempotently resolve a PAUSED_AWAITING_HITL agent run."""
    idem_key = req.idempotency_key.strip()
    if not idem_key:
        raise HitlValidationError("idempotency_key tidak boleh kosong.")

    bind = session.get_bind()
    use_row_lock = bind is not None and bind.dialect.name != "sqlite"

    try:
        # Lock workspace row FIRST on PostgreSQL so lock ordering with append_audit_log
        # stays strictly deadlock-free.
        if use_row_lock:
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
        if run is None:
            raise RunNotFoundError(f"AgentRun {run_id} tidak ditemukan.")

        if run.idempotency_key == idem_key and run.status in RESOLVED_STATUSES:
            return await _build_replay_response(session, workspace_id, run, req)

        if run.status in RESOLVED_STATUSES:
            raise HitlConflictError(
                f"Run sudah diputuskan dengan status {run.status}."
            )

        if run.status != "PAUSED_AWAITING_HITL":
            raise HitlConflictError(
                f"Run belum siap diputuskan (status saat ini: {run.status})."
            )

        other_with_key = (
            await session.execute(
                select(AgentRun.id).where(
                    AgentRun.workspace_id == workspace_id,
                    AgentRun.idempotency_key == idem_key,
                    AgentRun.id != run_id,
                )
            )
        ).scalar_one_or_none()
        if other_with_key is not None:
            raise HitlConflictError(
                "Idempotency key sudah digunakan oleh run lain di workspace ini."
            )

        incident = (
            await session.execute(
                select(Incident).where(
                    Incident.workspace_id == workspace_id,
                    Incident.id == run.incident_id,
                )
            )
        ).scalar_one_or_none()

        now = datetime.now(timezone.utc)
        next_step = await _next_step_index(session, workspace_id, run.id)

        if req.decision == "APPROVE":
            selected_option = _find_selected_option(
                run.rescue_options_json, req.selected_option_id
            )
            await _apply_approved_plan_mutations(
                session, workspace_id, incident, selected_option, now
            )

            dispatch_webhook: dict[str, Any] = {
                "event": "alira.dispatch.approved",
                "run_id": str(run.id),
                "workspace_id": workspace_id,
                "incident_id": str(run.incident_id),
                "approved_at": now.isoformat(),
                "option_id": selected_option["option_id"],
                "strategy_type": selected_option.get("strategy_type"),
                "title": selected_option.get("title"),
                "handoff_point": {
                    "code": selected_option.get("handoff_point_code"),
                    "name": selected_option.get("handoff_point_name"),
                    "duration_min": selected_option.get("handoff_duration_min"),
                },
                "assigned_fleets": list(selected_option.get("assigned_fleets") or []),
                "assignments": list(selected_option.get("assignments") or []),
                "driver_instructions": selected_option.get("driver_instructions") or "",
                "client_notification": selected_option.get("client_notice_draft") or "",
                "net_rupiah_saved_idr": str(
                    selected_option.get("net_rupiah_saved_idr", "0.00")
                ),
                "extra_fuel_cost_idr": str(
                    selected_option.get("extra_fuel_cost_idr", "0.00")
                ),
                "spoilage_loss_idr": str(
                    selected_option.get("spoilage_loss_idr", "0.00")
                ),
                "sla_penalty_incurred_idr": str(
                    selected_option.get("sla_penalty_incurred_idr", "0.00")
                ),
                "late_shipments_count": int(
                    selected_option.get("late_shipments_count", 0)
                ),
                "dispatcher_notes": req.notes,
            }

            run.status = "APPROVED_DISPATCHED"
            run.selected_option_id = selected_option["option_id"]
            run.hitl_notes = req.notes
            run.idempotency_key = idem_key
            run.dispatch_webhook_json = dispatch_webhook
            run.updated_at = now

            trace = ToolExecutionTrace(
                workspace_id=workspace_id,
                run_id=run.id,
                step_index=next_step,
                step_type="DISPATCH_EXEC",
                tool_name="resolve_hitl_dispatch",
                summary=(
                    f"Dispatcher menyetujui {selected_option['option_id']} "
                    f"({selected_option.get('strategy_type', 'PLAN')}); jadwal armada diperbarui."
                ),
                input_json={
                    "decision": "APPROVE",
                    "selected_option_id": selected_option["option_id"],
                    "idempotency_key": idem_key,
                    "notes": req.notes,
                },
                output_json=dispatch_webhook,
                duration_ms=0,
                is_fallback=False,
            )
            session.add(trace)
            await session.flush()

            audit_entry = await append_audit_log(
                session=session,
                workspace_id=workspace_id,
                actor="DISPATCHER_HUMAN",
                action="APPROVE_DISPATCH",
                payload={
                    "run_id": str(run.id),
                    "selected_option_id": selected_option["option_id"],
                    "strategy_type": selected_option.get("strategy_type"),
                    "idempotency_key": idem_key,
                    "net_rupiah_saved_idr": dispatch_webhook["net_rupiah_saved_idr"],
                    "assigned_fleets": dispatch_webhook["assigned_fleets"],
                    "notes": req.notes,
                },
                run_id=run.id,
            )
        else:
            run.status = "REJECTED_ESCALATED"
            run.selected_option_id = None
            run.hitl_notes = req.notes
            run.idempotency_key = idem_key
            run.dispatch_webhook_json = None
            run.updated_at = now

            reject_payload: dict[str, Any] = {
                "run_id": str(run.id),
                "decision": "REJECT",
                "idempotency_key": idem_key,
                "notes": req.notes,
                "escalated_at": now.isoformat(),
            }
            trace = ToolExecutionTrace(
                workspace_id=workspace_id,
                run_id=run.id,
                step_index=next_step,
                step_type="DISPATCH_EXEC",
                tool_name="resolve_hitl_dispatch",
                summary=(
                    "Dispatcher menolak rencana agen dan mengeskalasi insiden secara manual; "
                    "jadwal armada tidak diubah."
                ),
                input_json={
                    "decision": "REJECT",
                    "idempotency_key": idem_key,
                    "notes": req.notes,
                },
                output_json=reject_payload,
                duration_ms=0,
                is_fallback=False,
            )
            session.add(trace)
            await session.flush()

            audit_entry = await append_audit_log(
                session=session,
                workspace_id=workspace_id,
                actor="DISPATCHER_HUMAN",
                action="REJECT_ESCALATE",
                payload=reject_payload,
                run_id=run.id,
            )

        await session.commit()
        return ResolveHitlResponse(
            run_id=run.id,
            status=run.status,
            selected_option_id=run.selected_option_id,
            hitl_notes=run.hitl_notes,
            dispatch_webhook_json=run.dispatch_webhook_json,
            audit_hash=audit_entry.entry_hash,
            idempotent_replay=False,
        )
    except HitlError:
        await session.rollback()
        raise
    except IntegrityError as exc:
        # Handle concurrent duplicate submission cleanly on dialects without row locks (e.g., SQLite).
        await session.rollback()
        reread = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.workspace_id == workspace_id,
                    AgentRun.id == run_id,
                )
            )
        ).scalar_one_or_none()
        if reread is not None and reread.idempotency_key == idem_key and reread.status in RESOLVED_STATUSES:
            return await _build_replay_response(session, workspace_id, reread, req)
        raise HitlConflictError(
            "Konflik konkurensi saat menyimpan keputusan HITL. Silakan coba lagi."
        ) from exc
