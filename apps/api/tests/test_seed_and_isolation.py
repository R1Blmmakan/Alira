from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import GENESIS_PREV_HASH, append_audit_log, verify_audit_chain
from app.config import Settings, get_settings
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
from app.schemas import (
    AgentRunResponse,
    AnalyzeIncidentRequest,
    AuditVerifyResponse,
    ResolveHitlRequest,
    ResolveHitlResponse,
    StateResponse,
    TraceResponse,
)
from app.seed import (
    ensure_workspace_seeded,
    get_fleet_by_code,
    prune_idle_workspaces,
    reset_workspace,
)


@pytest.mark.asyncio
async def test_seed_creates_exact_jabodetabek_topology(db_session: AsyncSession) -> None:
    ws = await ensure_workspace_seeded(db_session, "ws-topology")
    assert ws.id == "ws-topology"
    assert ws.created_at.tzinfo is not None
    assert ws.last_active_at.tzinfo is not None

    fleets = list(
        (
            await db_session.execute(
                select(Fleet).where(Fleet.workspace_id == "ws-topology").order_by(Fleet.code)
            )
        ).scalars()
    )
    assert len(fleets) == 6
    by_code = {f.code: f for f in fleets}

    assert by_code["TRK-01"].plate_number == "B-9101-KLA"
    assert by_code["TRK-01"].driver_name == "Budi Santoso"
    assert by_code["TRK-01"].temp_zone == "CHILLED"
    assert by_code["TRK-01"].chilled_temp_c == Decimal("2.10")
    assert by_code["TRK-01"].frozen_temp_c is None
    assert by_code["TRK-01"].capacity_kg == Decimal("500.00")
    assert by_code["TRK-01"].used_load_kg == Decimal("240.00")

    assert by_code["TRK-02"].temp_zone == "FROZEN"
    assert by_code["TRK-02"].frozen_temp_c == Decimal("-16.50")
    assert by_code["TRK-02"].capacity_kg - by_code["TRK-02"].used_load_kg == Decimal("350.00")

    assert by_code["TRK-03"].temp_zone == "CHILLED"
    assert by_code["TRK-03"].chilled_temp_c == Decimal("2.80")
    assert by_code["TRK-03"].capacity_kg == Decimal("450.00")
    assert by_code["TRK-03"].used_load_kg == Decimal("180.00")

    assert by_code["TRK-04"].temp_zone == "DUAL_ZONE"
    assert by_code["TRK-04"].frozen_temp_c == Decimal("-13.50")
    assert by_code["TRK-04"].chilled_temp_c == Decimal("2.40")
    assert by_code["TRK-04"].capacity_kg == Decimal("600.00")
    assert by_code["TRK-04"].used_load_kg == Decimal("280.00")
    assert by_code["TRK-04"].status == "ACTIVE"

    assert by_code["TRK-05"].temp_zone == "DUAL_ZONE"
    assert by_code["TRK-05"].frozen_temp_c == Decimal("-15.80")
    assert by_code["TRK-05"].chilled_temp_c == Decimal("2.20")
    assert by_code["TRK-05"].capacity_kg - by_code["TRK-05"].used_load_kg == Decimal("290.00")

    assert by_code["TRK-06"].temp_zone == "CHILLED"
    assert by_code["TRK-06"].capacity_kg - by_code["TRK-06"].used_load_kg == Decimal("40.00")

    handoffs = list(
        (
            await db_session.execute(
                select(HandoffPoint).where(HandoffPoint.workspace_id == "ws-topology")
            )
        ).scalars()
    )
    assert len(handoffs) == 7
    hp_by_code = {h.code: h for h in handoffs}
    assert set(hp_by_code) == {
        "CH-CBR",
        "CH-BKS",
        "CH-DPK",
        "RA-KM21",
        "RA-KM19",
        "RA-KM14",
        "EX-PLT",
    }
    assert hp_by_code["CH-CBR"].point_type == "COLD_HUB"
    assert hp_by_code["CH-CBR"].cold_storage_capacity_kg == Decimal("2000.00")
    assert hp_by_code["CH-BKS"].cold_storage_capacity_kg == Decimal("2500.00")
    assert hp_by_code["CH-DPK"].cold_storage_capacity_kg == Decimal("1500.00")
    assert hp_by_code["RA-KM21"].point_type == "REST_AREA"
    assert hp_by_code["EX-PLT"].point_type == "TOLL_EXIT"
    assert all(h.handoff_duration_min == 15 for h in handoffs)
    assert all(h.supported_zones == ["FROZEN", "CHILLED", "AMBIENT"] for h in handoffs)

    shipments = list(
        (
            await db_session.execute(
                select(Shipment).where(Shipment.workspace_id == "ws-topology")
            )
        ).scalars()
    )
    assert len(shipments) == 12
    shp_by_code = {s.tracking_code: s for s in shipments}

    # Exact TRK-04 exposure check: Rp 14,200,000.00
    trk04_shipments = [s for s in shipments if s.fleet_id == by_code["TRK-04"].id]
    assert {s.tracking_code for s in trk04_shipments} == {"SHP-JGR-401", "SHP-JGR-402"}
    trk04_exposure = sum(
        (s.cargo_value_idr + s.sla_penalty_idr for s in trk04_shipments),
        Decimal("0.00"),
    )
    assert trk04_exposure == Decimal("14200000.00")

    # Verify unassigned surge shipment SHP-VAC-099
    vac = shp_by_code["SHP-VAC-099"]
    assert vac.fleet_id is None
    assert vac.pickup_handoff_id == hp_by_code["CH-DPK"].id
    assert vac.temp_zone == "CHILLED"
    assert vac.weight_kg == Decimal("45.00")
    assert vac.max_safe_temp_c == Decimal("8.00")
    assert vac.sla_deadline_minutes_from_now == 45
    assert vac.cargo_value_idr == Decimal("5500000.00")
    assert vac.sla_penalty_idr == Decimal("9500000.00")
    assert vac.status == "UNASSIGNED"

    # Verify every fleet's used_load_kg matches the exact sum of its shipments
    for fleet in fleets:
        load_sum = sum(
            (s.weight_kg for s in shipments if s.fleet_id == fleet.id),
            Decimal("0.00"),
        )
        assert load_sum == fleet.used_load_kg, f"Load mismatch on {fleet.code}"

    # Verify relative SLA deadlines are UTC-aware and in the future
    now = datetime.now(timezone.utc)
    for s in shipments:
        assert s.sla_deadline_at.tzinfo is not None
        assert s.sla_deadline_at > now

    audit_status = await verify_audit_chain(db_session, "ws-topology")
    assert audit_status.valid is True
    assert audit_status.total_entries == 1
    assert audit_status.latest_hash is not None
    assert len(audit_status.latest_hash) == 64

    genesis = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.workspace_id == "ws-topology")
        )
    ).scalar_one()
    assert genesis.prev_hash == GENESIS_PREV_HASH
    assert genesis.actor == "SYSTEM_GENESIS"


@pytest.mark.asyncio
async def test_ensure_workspace_seeded_is_idempotent(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-idem")
    await ensure_workspace_seeded(db_session, "ws-idem")

    fleet_count = await db_session.scalar(
        select(func.count()).select_from(Fleet).where(Fleet.workspace_id == "ws-idem")
    )
    shipment_count = await db_session.scalar(
        select(func.count()).select_from(Shipment).where(Shipment.workspace_id == "ws-idem")
    )
    audit_count = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == "ws-idem")
    )
    assert fleet_count == 6
    assert shipment_count == 12
    assert audit_count == 1


@pytest.mark.asyncio
async def test_workspace_isolation_and_reset(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-judge")
    await ensure_workspace_seeded(db_session, "ws-voter")

    fleet = await get_fleet_by_code(db_session, "ws-judge", "TRK-04")
    assert fleet is not None
    assert await get_fleet_by_code(db_session, "ws-judge", "TRK-99") is None

    fleet.status = "DISRUPTED"
    await append_audit_log(db_session, "ws-judge", "AGENT_SYSTEM", "TEST_MUTATION", {"ok": True})
    await db_session.commit()

    # Resetting ws-voter must NOT affect ws-judge
    await reset_workspace(db_session, "ws-voter")
    judge_fleet = await get_fleet_by_code(db_session, "ws-judge", "TRK-04")
    assert judge_fleet is not None
    assert judge_fleet.status == "DISRUPTED"
    judge_audit = await verify_audit_chain(db_session, "ws-judge")
    assert judge_audit.valid is True
    assert judge_audit.total_entries == 2

    # Resetting ws-judge restores genesis chain (1 entry) & TRK-04 ACTIVE
    await reset_workspace(db_session, "ws-judge")
    reset_fleet = await get_fleet_by_code(db_session, "ws-judge", "TRK-04")
    assert reset_fleet is not None
    assert reset_fleet.status == "ACTIVE"
    assert reset_fleet.temp_zone == "DUAL_ZONE"
    assert reset_fleet.frozen_temp_c == Decimal("-13.50")
    assert reset_fleet.chilled_temp_c == Decimal("2.40")
    reset_audit = await verify_audit_chain(db_session, "ws-judge")
    assert reset_audit.valid is True
    assert reset_audit.total_entries == 1


@pytest.mark.asyncio
async def test_reset_workspace_clears_runs_incidents_and_traces(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-a")
    await ensure_workspace_seeded(db_session, "ws-b")

    for ws_id in ("ws-a", "ws-b"):
        inc = Incident(
            workspace_id=ws_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3650,
            lng=106.8950,
        )
        db_session.add(inc)
        await db_session.flush()
        run = AgentRun(
            workspace_id=ws_id,
            incident_id=inc.id,
            status="PAUSED_AWAITING_HITL",
            agent_reasoning_summary="Waiting for dispatcher",
            idempotency_key="same-key-across-workspaces",
        )
        db_session.add(run)
        await db_session.flush()
        db_session.add(
            ToolExecutionTrace(
                workspace_id=ws_id,
                run_id=run.id,
                step_index=1,
                step_type="PLAN",
                summary="Initial plan",
            )
        )
    await db_session.commit()

    await reset_workspace(db_session, "ws-a")

    assert (
        await db_session.scalar(
            select(func.count()).select_from(Incident).where(Incident.workspace_id == "ws-a")
        )
        == 0
    )
    assert (
        await db_session.scalar(
            select(func.count()).select_from(AgentRun).where(AgentRun.workspace_id == "ws-a")
        )
        == 0
    )
    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(ToolExecutionTrace)
            .where(ToolExecutionTrace.workspace_id == "ws-a")
        )
        == 0
    )
    # ws-b remains completely intact
    assert (
        await db_session.scalar(
            select(func.count()).select_from(AgentRun).where(AgentRun.workspace_id == "ws-b")
        )
        == 1
    )
    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(ToolExecutionTrace)
            .where(ToolExecutionTrace.workspace_id == "ws-b")
        )
        == 1
    )


@pytest.mark.asyncio
async def test_prune_idle_workspaces_cascades_children(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-stale")
    await ensure_workspace_seeded(db_session, "ws-fresh")

    stale = await db_session.get(Workspace, "ws-stale")
    assert stale is not None
    stale.last_active_at = datetime.now(timezone.utc) - timedelta(hours=25)
    await db_session.commit()

    pruned = await prune_idle_workspaces(db_session, max_age_hours=24)
    assert pruned == 1

    assert await db_session.get(Workspace, "ws-stale") is None
    assert (
        await db_session.scalar(
            select(func.count()).select_from(Fleet).where(Fleet.workspace_id == "ws-stale")
        )
        == 0
    )
    assert (
        await db_session.scalar(
            select(func.count()).select_from(Shipment).where(Shipment.workspace_id == "ws-stale")
        )
        == 0
    )
    assert (
        await db_session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == "ws-stale")
        )
        == 0
    )

    assert await db_session.get(Workspace, "ws-fresh") is not None
    fresh_audit = await verify_audit_chain(db_session, "ws-fresh")
    assert fresh_audit.valid is True
    assert fresh_audit.total_entries == 1


@pytest.mark.asyncio
async def test_audit_chain_detects_tampering_and_links_entries(db_session: AsyncSession) -> None:
    empty = await verify_audit_chain(db_session, "ws-missing")
    assert empty.valid is True
    assert empty.total_entries == 0
    assert empty.latest_hash is None

    await ensure_workspace_seeded(db_session, "ws-tamper")
    e2 = await append_audit_log(
        db_session,
        "ws-tamper",
        "DISPATCHER_HUMAN",
        "APPROVE",
        {"saved": Decimal("13790000.00"), "ref": uuid.uuid4()},
    )
    e3 = await append_audit_log(
        db_session,
        "ws-tamper",
        "AGENT_SYSTEM",
        "MANIFEST_READY",
        {"ok": True},
    )
    await db_session.commit()

    assert e3.prev_hash == e2.entry_hash
    valid_res = await verify_audit_chain(db_session, "ws-tamper")
    assert valid_res.valid is True
    assert valid_res.total_entries == 3
    assert valid_res.latest_hash == e3.entry_hash

    # Tamper payload directly in DB
    e2.payload_json = {"saved": "99999999.00"}
    await db_session.commit()
    res = await verify_audit_chain(db_session, "ws-tamper")
    assert res.valid is False
    assert res.broken_at_id == e2.id


@pytest.mark.asyncio
async def test_audit_chain_detects_prev_hash_tampering(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-prev-tamper")
    e2 = await append_audit_log(db_session, "ws-prev-tamper", "AGENT_SYSTEM", "STEP", {"n": 1})
    await db_session.commit()

    e2.prev_hash = "f" * 64
    await db_session.commit()
    res = await verify_audit_chain(db_session, "ws-prev-tamper")
    assert res.valid is False
    assert res.broken_at_id == e2.id


@pytest.mark.asyncio
async def test_audit_chain_detects_envelope_metadata_tampering(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-meta-tamper")
    inc = Incident(
        workspace_id="ws-meta-tamper",
        raw_report_text="Test",
        incident_type="CUSTOM_DISRUPTION",
        lat=-6.20,
        lng=106.82,
    )
    db_session.add(inc)
    await db_session.flush()
    run = AgentRun(workspace_id="ws-meta-tamper", incident_id=inc.id, status="REJECTED_ESCALATED")
    db_session.add(run)
    await db_session.flush()

    e2 = await append_audit_log(
        db_session,
        "ws-meta-tamper",
        "AGENT_SYSTEM",
        "REJECT",
        {"reason": "No compatible truck"},
        run_id=run.id,
    )
    await db_session.commit()
    assert (await verify_audit_chain(db_session, "ws-meta-tamper")).valid is True

    # Tamper actor
    e2.actor = "DISPATCHER_HUMAN"
    await db_session.commit()
    res_actor = await verify_audit_chain(db_session, "ws-meta-tamper")
    assert res_actor.valid is False
    assert res_actor.broken_at_id == e2.id
    e2.actor = "AGENT_SYSTEM"
    await db_session.commit()

    # Tamper action
    e2.action = "APPROVE"
    await db_session.commit()
    res_action = await verify_audit_chain(db_session, "ws-meta-tamper")
    assert res_action.valid is False
    assert res_action.broken_at_id == e2.id
    e2.action = "REJECT"
    await db_session.commit()

    # Tamper run_id
    e2.run_id = None
    await db_session.commit()
    res_run = await verify_audit_chain(db_session, "ws-meta-tamper")
    assert res_run.valid is False
    assert res_run.broken_at_id == e2.id
    e2.run_id = run.id
    await db_session.commit()

    # Tamper workspace_id (move genesis entry to an otherwise empty workspace)
    db_session.add(Workspace(id="ws-meta-target"))
    await db_session.flush()
    genesis = (
        await db_session.execute(
            select(AuditLog)
            .where(AuditLog.workspace_id == "ws-meta-tamper")
            .order_by(AuditLog.id.asc())
            .limit(1)
        )
    ).scalar_one()
    genesis.workspace_id = "ws-meta-target"
    await db_session.commit()
    res_ws = await verify_audit_chain(db_session, "ws-meta-target")
    assert res_ws.valid is False
    assert res_ws.broken_at_id == genesis.id


@pytest.mark.asyncio
async def test_audit_log_prevents_forking_via_unique_prev_hash(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-fork")
    genesis = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.workspace_id == "ws-fork")
        )
    ).scalar_one()
    await append_audit_log(db_session, "ws-fork", "AGENT_SYSTEM", "FIRST_BRANCH", {"ok": True})
    await db_session.commit()

    # Attempting to insert a second row with the same (workspace_id, prev_hash) must fail
    fork_row = AuditLog(
        workspace_id="ws-fork",
        run_id=None,
        actor="AGENT_SYSTEM",
        action="FORKED_BRANCH",
        payload_json={"ok": False},
        prev_hash=genesis.entry_hash,
        entry_hash="a" * 64,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(fork_row)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    res = await verify_audit_chain(db_session, "ws-fork")
    assert res.valid is True
    assert res.total_entries == 2


@pytest.mark.asyncio
async def test_append_audit_log_retries_on_prev_hash_race(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ensure_workspace_seeded(db_session, "ws-race")
    genesis = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.workspace_id == "ws-race")
        )
    ).scalar_one()
    competitor = await append_audit_log(
        db_session, "ws-race", "AGENT_SYSTEM", "COMPETITOR_ENTRY", {"n": 1}
    )
    await db_session.commit()

    # Keep a pending mutation on the caller session to confirm savepoint rollback preserves it.
    fleet = await get_fleet_by_code(db_session, "ws-race", "TRK-04")
    assert fleet is not None
    fleet.status = "RESCUE_ASSIGNED"

    # Simulate a stale read snapshot on attempt 1 returning genesis instead of competitor.
    real_execute = db_session.execute
    stale_returned = {"done": False}

    class _StaleScalarResult:
        def scalar_one_or_none(self):
            return genesis

    async def stale_first_execute(statement, *args, **kwargs):
        sql = str(statement)
        if not stale_returned["done"] and "audit_logs" in sql and "ORDER BY" in sql:
            stale_returned["done"] = True
            return _StaleScalarResult()
        return await real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", stale_first_execute)
    entry = await append_audit_log(
        db_session, "ws-race", "DISPATCHER_HUMAN", "RETRIED_ENTRY", {"n": 2}
    )
    await db_session.commit()

    assert stale_returned["done"] is True
    assert entry.prev_hash == competitor.entry_hash
    reloaded_fleet = await get_fleet_by_code(db_session, "ws-race", "TRK-04")
    assert reloaded_fleet is not None
    assert reloaded_fleet.status == "RESCUE_ASSIGNED"

    res = await verify_audit_chain(db_session, "ws-race")
    assert res.valid is True
    assert res.total_entries == 3


@pytest.mark.asyncio
async def test_append_audit_log_does_not_swallow_non_prev_hash_integrity_error(
    db_session: AsyncSession,
) -> None:
    await ensure_workspace_seeded(db_session, "ws-fk-fail")
    # Missing workspace_id raises FK IntegrityError and must NOT loop forever or be swallowed.
    with pytest.raises(IntegrityError):
        await append_audit_log(
            db_session, "ws-does-not-exist", "AGENT_SYSTEM", "BAD_WS", {"ok": False}
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_agent_run_partial_unique_idempotency_index(db_session: AsyncSession) -> None:
    await ensure_workspace_seeded(db_session, "ws-idx")
    inc = Incident(
        workspace_id="ws-idx",
        raw_report_text="Test",
        incident_type="CUSTOM_DISRUPTION",
        lat=-6.20,
        lng=106.82,
    )
    db_session.add(inc)
    await db_session.flush()

    # Multiple NULL idempotency_key rows are allowed
    db_session.add(
        AgentRun(workspace_id="ws-idx", incident_id=inc.id, status="RUNNING", idempotency_key=None)
    )
    db_session.add(
        AgentRun(workspace_id="ws-idx", incident_id=inc.id, status="RUNNING", idempotency_key=None)
    )
    await db_session.commit()

    # Duplicate non-NULL idempotency_key in same workspace must fail
    db_session.add(
        AgentRun(
            workspace_id="ws-idx",
            incident_id=inc.id,
            status="PAUSED_AWAITING_HITL",
            idempotency_key="dup-key",
        )
    )
    await db_session.commit()

    db_session.add(
        AgentRun(
            workspace_id="ws-idx",
            incident_id=inc.id,
            status="PAUSED_AWAITING_HITL",
            idempotency_key="dup-key",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


def test_config_and_schemas_smoke() -> None:
    settings = get_settings()
    assert isinstance(settings, Settings)
    assert settings.external_api_timeout_seconds == 3.0
    assert settings.default_workspace_id == "public-sandbox"
    assert "gemini-2.5" not in settings.gemini_primary_model
    assert "gemini-2.5" not in settings.gemini_fallback_model

    verify = AuditVerifyResponse(valid=True, total_entries=1, latest_hash="0" * 64)
    assert verify.valid is True
    req = AnalyzeIncidentRequest(scenario_key="breakdown_thermal")
    assert req.scenario_key == "breakdown_thermal"
    hitl = ResolveHitlRequest(decision="APPROVE", selected_option_id="PLAN_A", idempotency_key="k1")
    assert hitl.decision == "APPROVE"
    # Ensure exported schema classes are instantiable
    assert StateResponse.model_fields.keys() >= {
        "workspace_id",
        "fleets",
        "handoff_points",
        "shipments",
        "latest_run",
        "weather",
    }
    assert ResolveHitlResponse.model_fields.keys() >= {
        "run_id",
        "status",
        "selected_option_id",
        "dispatch_webhook_json",
        "audit_hash",
    }
    assert AgentRunResponse.model_fields.keys() >= {"id", "status", "rescue_options_json"}
    assert TraceResponse.model_fields.keys() >= {"id", "step_index", "step_type", "is_fallback"}


@pytest.mark.asyncio
async def test_reset_workspace_locks_workspace_for_update_on_postgresql() -> None:
    from unittest.mock import AsyncMock, MagicMock, patch

    executed_sql: list[str] = []
    mock_session = MagicMock()
    mock_bind = MagicMock()
    mock_bind.dialect.name = "postgresql"
    mock_session.get_bind.return_value = mock_bind

    async def _record_execute(stmt, *args, **kwargs):
        executed_sql.append(str(stmt))
        return MagicMock()

    mock_session.execute = AsyncMock(side_effect=_record_execute)
    mock_session.flush = AsyncMock()
    mock_session.commit = AsyncMock()

    fake_ws = Workspace(id="ws-pg-lock")
    with patch("app.seed._populate_workspace", AsyncMock(return_value=fake_ws)):
        result = await reset_workspace(mock_session, "ws-pg-lock")

    assert result is fake_ws
    assert executed_sql, "Expected SQL statements to be executed"
    first_stmt = executed_sql[0].upper()
    assert "SELECT" in first_stmt
    assert "WORKSPACES" in first_stmt
    assert "FOR UPDATE" in first_stmt
    assert any("DELETE FROM AUDIT_LOGS" in sql.upper() for sql in executed_sql[1:])
    assert "AUDIT_LOGS" not in first_stmt


def test_normalize_async_database_url_for_neon_and_railway() -> None:
    from app.database import _normalize_async_database_url

    neon_raw = (
        "postgresql://user:pass@ep-cool-host.ap-southeast-1.aws.neon.tech/alira"
        "?sslmode=require&channel_binding=require"
    )
    normalized = _normalize_async_database_url(neon_raw)
    assert normalized == (
        "postgresql+asyncpg://user:pass@ep-cool-host.ap-southeast-1.aws.neon.tech/alira"
        "?ssl=require"
    )

    railway_raw = "postgres://user:pass@host:5432/db?sslmode=disable"
    assert _normalize_async_database_url(railway_raw) == (
        "postgresql+asyncpg://user:pass@host:5432/db?ssl=disable"
    )

    sqlite_url = "sqlite+aiosqlite:///./alira_local.db"
    assert _normalize_async_database_url(sqlite_url) == sqlite_url
