from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from sqlalchemy import (
    Boolean,
    Double,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, BigIntPK, ExactDecimal, JSONBCompat, UTCDateTime


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow, nullable=False)
    last_active_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class Fleet(Base):
    __tablename__ = "fleets"
    __table_args__ = (UniqueConstraint("workspace_id", "code", name="uq_fleets_workspace_code"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    plate_number: Mapped[str] = mapped_column(String(32), nullable=False)
    driver_name: Mapped[str] = mapped_column(String(120), nullable=False)
    temp_zone: Mapped[str] = mapped_column(String(24), nullable=False)
    frozen_temp_c: Mapped[Decimal | None] = mapped_column(ExactDecimal(5, 2), nullable=True)
    chilled_temp_c: Mapped[Decimal | None] = mapped_column(ExactDecimal(5, 2), nullable=True)
    capacity_kg: Mapped[Decimal] = mapped_column(ExactDecimal(8, 2), nullable=False)
    used_load_kg: Mapped[Decimal] = mapped_column(ExactDecimal(8, 2), nullable=False)
    lat: Mapped[float] = mapped_column(Double(), nullable=False)
    lng: Mapped[float] = mapped_column(Double(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    active_route_geojson: Mapped[dict[str, Any] | None] = mapped_column(JSONBCompat, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class HandoffPoint(Base):
    __tablename__ = "handoff_points"
    __table_args__ = (
        UniqueConstraint("workspace_id", "code", name="uq_handoff_points_workspace_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    point_type: Mapped[str] = mapped_column(String(24), nullable=False)
    lat: Mapped[float] = mapped_column(Double(), nullable=False)
    lng: Mapped[float] = mapped_column(Double(), nullable=False)
    supported_zones: Mapped[list[str]] = mapped_column(JSONBCompat, nullable=False, default=list)
    cold_storage_capacity_kg: Mapped[Decimal] = mapped_column(
        ExactDecimal(8, 2), nullable=False, default=Decimal("0.00")
    )
    handoff_duration_min: Mapped[int] = mapped_column(Integer(), nullable=False, default=15)


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("workspace_id", "tracking_code", name="uq_shipments_workspace_tracking"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tracking_code: Mapped[str] = mapped_column(String(32), nullable=False)
    fleet_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("fleets.id", ondelete="SET NULL"), nullable=True
    )
    pickup_handoff_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("handoff_points.id", ondelete="SET NULL"), nullable=True
    )
    stop_sequence: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    cargo_name: Mapped[str] = mapped_column(String(200), nullable=False)
    temp_zone: Mapped[str] = mapped_column(String(24), nullable=False)
    weight_kg: Mapped[Decimal] = mapped_column(ExactDecimal(8, 2), nullable=False)
    max_safe_temp_c: Mapped[Decimal] = mapped_column(ExactDecimal(5, 2), nullable=False)
    sla_deadline_minutes_from_now: Mapped[int] = mapped_column(Integer(), nullable=False)
    sla_deadline_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    sla_penalty_idr: Mapped[Decimal] = mapped_column(ExactDecimal(14, 2), nullable=False)
    cargo_value_idr: Mapped[Decimal] = mapped_column(ExactDecimal(14, 2), nullable=False)
    dest_name: Mapped[str] = mapped_column(String(160), nullable=False)
    dest_lat: Mapped[float] = mapped_column(Double(), nullable=False)
    dest_lng: Mapped[float] = mapped_column(Double(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="IN_TRANSIT")


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scenario_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    raw_report_text: Mapped[str] = mapped_column(Text(), nullable=False)
    disrupted_fleet_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("fleets.id", ondelete="SET NULL"), nullable=True
    )
    surge_shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True
    )
    incident_type: Mapped[str] = mapped_column(String(40), nullable=False)
    hazard_polygon_geojson: Mapped[dict[str, Any] | None] = mapped_column(
        JSONBCompat, nullable=True
    )
    hazard_speed_override: Mapped[Decimal | None] = mapped_column(ExactDecimal(4, 2), nullable=True)
    lat: Mapped[float] = mapped_column(Double(), nullable=False)
    lng: Mapped[float] = mapped_column(Double(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow, nullable=False)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index(
            "uq_agent_runs_workspace_idempotency",
            "workspace_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RUNNING")
    llm_provider_used: Mapped[str | None] = mapped_column(String(120), nullable=True)
    agent_reasoning_summary: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    weather_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONBCompat, nullable=True
    )
    rescue_options_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONBCompat, nullable=True
    )
    recommended_option_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    selected_option_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hitl_notes: Mapped[str | None] = mapped_column(Text(), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dispatch_webhook_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONBCompat, nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ToolExecutionTrace(Base):
    __tablename__ = "tool_execution_traces"
    __table_args__ = (Index("ix_traces_run_step", "run_id", "step_index"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    step_index: Mapped[int] = mapped_column(Integer(), nullable=False)
    step_type: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    summary: Mapped[str] = mapped_column(Text(), nullable=False)
    input_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBCompat, nullable=True)
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBCompat, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    is_fallback: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "prev_hash", name="uq_audit_logs_workspace_prev_hash"),
        Index("ix_audit_logs_workspace_id_seq", "workspace_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONBCompat, nullable=False, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow, nullable=False)
