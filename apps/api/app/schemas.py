from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AuditVerifyResponse(BaseModel):
    valid: bool
    total_entries: int
    latest_hash: str | None = None
    broken_at_id: int | None = None
    message: str | None = None


class FleetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    plate_number: str
    driver_name: str
    temp_zone: str
    frozen_temp_c: Decimal | None = None
    chilled_temp_c: Decimal | None = None
    capacity_kg: Decimal
    used_load_kg: Decimal
    lat: float
    lng: float
    status: str
    active_route_geojson: dict[str, Any] | None = None
    updated_at: datetime


class HandoffPointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    point_type: str
    lat: float
    lng: float
    supported_zones: list[str]
    cold_storage_capacity_kg: Decimal
    handoff_duration_min: int


class ShipmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tracking_code: str
    fleet_id: uuid.UUID | None = None
    pickup_handoff_id: uuid.UUID | None = None
    stop_sequence: int
    cargo_name: str
    temp_zone: str
    weight_kg: Decimal
    max_safe_temp_c: Decimal
    sla_deadline_minutes_from_now: int
    sla_deadline_at: datetime
    sla_penalty_idr: Decimal
    cargo_value_idr: Decimal
    dest_name: str
    dest_lat: float
    dest_lng: float
    status: str


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scenario_key: str | None = None
    raw_report_text: str
    disrupted_fleet_id: uuid.UUID | None = None
    surge_shipment_id: uuid.UUID | None = None
    incident_type: str
    hazard_polygon_geojson: dict[str, Any] | None = None
    hazard_speed_override: Decimal | None = None
    lat: float
    lng: float
    created_at: datetime


class TraceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    step_index: int
    step_type: str
    tool_name: str | None = None
    summary: str
    input_json: dict[str, Any] | None = None
    output_json: dict[str, Any] | None = None
    duration_ms: int
    is_fallback: bool
    created_at: datetime


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    status: str
    llm_provider_used: str | None = None
    agent_reasoning_summary: str
    weather_snapshot_json: dict[str, Any] | None = None
    rescue_options_json: list[dict[str, Any]] | None = None
    recommended_option_id: str | None = None
    selected_option_id: str | None = None
    hitl_notes: str | None = None
    idempotency_key: str | None = None
    dispatch_webhook_json: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    traces: list[TraceResponse] = Field(default_factory=list)
    incident: IncidentResponse | None = None


class StateResponse(BaseModel):
    workspace_id: str
    fleets: list[FleetResponse]
    handoff_points: list[HandoffPointResponse]
    shipments: list[ShipmentResponse]
    latest_run: AgentRunResponse | None = None
    weather: dict[str, Any] | None = None
    audit: AuditVerifyResponse | None = None


class AnalyzeIncidentRequest(BaseModel):
    scenario_key: Literal["breakdown_thermal", "weather_flood", "priority_surge", "custom"] | None = None
    raw_report_text: str | None = Field(default=None, max_length=2000)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    fleet_code: str | None = Field(default=None, max_length=32)


class ResolveHitlRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    selected_option_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str = Field(..., min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def _strip_idempotency_key(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("idempotency_key must not be blank or whitespace-only.")
            return stripped
        return value

    @field_validator("selected_option_id", "notes", mode="before")
    @classmethod
    def _strip_optional_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class ResolveHitlResponse(BaseModel):
    run_id: uuid.UUID
    status: str
    selected_option_id: str | None = None
    hitl_notes: str | None = None
    dispatch_webhook_json: dict[str, Any] | None = None
    audit_hash: str | None = None
    idempotent_replay: bool = False


class HealthResponse(BaseModel):
    status: str
    database: str
    database_ok: bool
    llm_providers_configured: list[str]
    app_env: str
