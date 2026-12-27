from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AgentRun, Fleet, Incident, Shipment
from app.tools.discovery import (
    fetch_live_weather_risk,
    find_rescue_candidates_and_safe_handoffs,
    inspect_cargo_and_thermal_exposure,
    resolve_incident_context,
)
from app.tools.solvers import (
    solve_cold_hub_emergency_staging,
    solve_split_load_rescue,
    solve_surge_order_absorption,
)


@dataclass
class PreHitlRollbackJournal:
    """Tracks original DB state of rows touched during Turn 1 before HITL approval."""

    fleets: dict[uuid.UUID, tuple[str, Decimal, float, float]] = field(default_factory=dict)
    shipments: dict[uuid.UUID, str] = field(default_factory=dict)
    synthesized_shipment_ids: list[uuid.UUID] = field(default_factory=list)

    def record_fleet(self, fleet: Fleet) -> None:
        if fleet.id not in self.fleets:
            self.fleets[fleet.id] = (
                fleet.status,
                fleet.used_load_kg,
                fleet.lat,
                fleet.lng,
            )

    def record_shipment(self, shipment: Shipment) -> None:
        if shipment.id not in self.shipments:
            self.shipments[shipment.id] = shipment.status

    def record_synthesized_shipment(self, shipment_id: uuid.UUID) -> None:
        if shipment_id not in self.synthesized_shipment_ids:
            self.synthesized_shipment_ids.append(shipment_id)


@dataclass
class ToolContext:
    session: AsyncSession
    workspace_id: str
    run_id: uuid.UUID
    incident: Incident
    http_client: httpx.AsyncClient | None = None
    collected_options: list[dict[str, Any]] = field(default_factory=list)
    weather_snapshot: dict[str, Any] | None = None
    halt_for_hitl: bool = False
    rollback_journal: PreHitlRollbackJournal = field(default_factory=PreHitlRollbackJournal)


@dataclass
class ToolExecutionOutcome:
    data: dict[str, Any]
    is_fallback: bool = False
    is_adaptive_branch: bool = False
    halt_for_hitl: bool = False
    summary: str = ""


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "resolve_incident_context",
        "description": "Resolve affected fleet/surge order, coordinates, and optional custom cargo.",
        "parameters": {
            "type": "object",
            "properties": {
                "incident_type": {
                    "type": "string",
                    "enum": [
                        "BREAKDOWN_THERMAL",
                        "WEATHER_FLOOD",
                        "PRIORITY_SURGE",
                        "CUSTOM_DISRUPTION",
                    ],
                },
                "fleet_code": {"type": "string"},
                "raw_location_hint": {"type": "string"},
                "lat": {"type": "number"},
                "lng": {"type": "number"},
                "custom_cargo_spec": {
                    "type": "object",
                    "properties": {
                        "cargo_name": {"type": "string"},
                        "weight_kg": {"type": "number"},
                        "temp_zone": {
                            "type": "string",
                            "enum": ["FROZEN", "CHILLED", "AMBIENT"],
                        },
                    },
                    "required": ["cargo_name", "weight_kg", "temp_zone"],
                },
            },
            "required": ["incident_type"],
        },
    },
    {
        "name": "fetch_live_weather_risk",
        "description": "Fetch live Open-Meteo weather (3s timeout + fallback) and combine hazard_speed_override.",
        "parameters": {
            "type": "object",
            "properties": {
                "lat": {"type": "number"},
                "lng": {"type": "number"},
                "hazard_speed_override": {"type": "number"},
            },
            "required": ["lat", "lng"],
        },
    },
    {
        "name": "inspect_cargo_and_thermal_exposure",
        "description": "Compute Decimal thermal spoilage window, cargo value, and SLA exposure.",
        "parameters": {
            "type": "object",
            "properties": {
                "fleet_code": {"type": "string"},
                "surge_tracking_code": {"type": "string"},
                "ambient_temp_c": {"type": "number"},
                "is_thermal_failure": {"type": "boolean"},
            },
            "required": ["ambient_temp_c", "is_thermal_failure"],
        },
    },
    {
        "name": "find_rescue_candidates_and_safe_handoffs",
        "description": "Find safe handoffs and compatible fleets within search_radius_km (suggests 35 km if empty).",
        "parameters": {
            "type": "object",
            "properties": {
                "lat": {"type": "number"},
                "lng": {"type": "number"},
                "required_temp_zones": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "total_weight_kg": {"type": "number"},
                "search_radius_km": {"type": "number", "default": 18.0},
            },
            "required": ["lat", "lng", "required_temp_zones", "total_weight_kg"],
        },
    },
    {
        "name": "solve_split_load_rescue",
        "description": "Solve split-load transfer at a Rest Area/Toll Exit with 15-min handoff and SLA ripple.",
        "parameters": {
            "type": "object",
            "properties": {
                "disrupted_fleet_code": {"type": "string"},
                "candidate_fleet_codes": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "handoff_point_code": {"type": "string"},
                "effective_speed_multiplier": {"type": "number", "default": 1.0},
                "is_thermal_failure": {"type": "boolean"},
            },
            "required": [
                "disrupted_fleet_code",
                "candidate_fleet_codes",
                "handoff_point_code",
            ],
        },
    },
    {
        "name": "solve_cold_hub_emergency_staging",
        "description": "Stage cargo at a Cold-Hub avoiding hazard polygons (auto PLAN_A+PLAN_B if primary).",
        "parameters": {
            "type": "object",
            "properties": {
                "disrupted_fleet_code": {"type": "string"},
                "cold_hub_code": {"type": "string"},
                "effective_speed_multiplier": {"type": "number", "default": 1.0},
                "partial_salvage_fleet_code": {"type": "string"},
            },
            "required": ["disrupted_fleet_code", "cold_hub_code"],
        },
    },
    {
        "name": "solve_surge_order_absorption",
        "description": "Evaluate surge order multi-stop insertion (PLAN_A) vs dedicated reserve van (PLAN_B).",
        "parameters": {
            "type": "object",
            "properties": {
                "surge_tracking_code": {"type": "string"},
                "candidate_fleet_codes": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "effective_speed_multiplier": {"type": "number", "default": 1.0},
            },
            "required": ["surge_tracking_code", "candidate_fleet_codes"],
        },
    },
    {
        "name": "request_hitl_dispatch_gate",
        "description": "Persist rescue options as PAUSED_AWAITING_HITL and halt before mutating fleets.",
        "parameters": {
            "type": "object",
            "properties": {
                "recommended_option_id": {"type": "string"},
                "reasoning_summary": {"type": "string"},
                "driver_instructions_by_plan": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
                "client_notice_draft": {"type": "string"},
            },
            "required": [
                "recommended_option_id",
                "reasoning_summary",
                "driver_instructions_by_plan",
                "client_notice_draft",
            ],
        },
    },
]


async def request_hitl_dispatch_gate(
    ctx: ToolContext,
    *,
    recommended_option_id: str,
    reasoning_summary: str,
    driver_instructions_by_plan: dict[str, str],
    client_notice_draft: str,
) -> ToolExecutionOutcome:
    """Tool 8: Persist PAUSED_AWAITING_HITL checkpoint without mutating fleet or shipment rows."""
    if not ctx.collected_options:
        raise ValueError("Cannot open HITL gate with zero collected rescue options.")

    valid_ids = {opt["option_id"] for opt in ctx.collected_options}
    rec_id = recommended_option_id.strip()
    if rec_id not in valid_ids:
        raise ValueError(
            f"recommended_option_id {rec_id!r} not in collected options {sorted(valid_ids)}."
        )

    run = (
        await ctx.session.execute(
            select(AgentRun).where(
                AgentRun.workspace_id == ctx.workspace_id,
                AgentRun.id == ctx.run_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise ValueError(f"AgentRun {ctx.run_id} not found in workspace {ctx.workspace_id}.")

    enriched_options: list[dict[str, Any]] = []
    for opt in ctx.collected_options:
        copy = dict(opt)
        opt_id = copy["option_id"]
        copy["driver_instructions"] = driver_instructions_by_plan.get(
            opt_id, copy.get("driver_instructions", "")
        )
        copy["client_notice_draft"] = client_notice_draft
        enriched_options.append(copy)

    run.rescue_options_json = enriched_options
    run.recommended_option_id = rec_id
    run.agent_reasoning_summary = reasoning_summary
    run.weather_snapshot_json = ctx.weather_snapshot
    run.status = "PAUSED_AWAITING_HITL"
    run_id_str = str(run.id)
    run_status = run.status
    await ctx.session.commit()

    ctx.halt_for_hitl = True
    return ToolExecutionOutcome(
        data={
            "run_id": run_id_str,
            "status": run_status,
            "recommended_option_id": rec_id,
            "option_ids": [o["option_id"] for o in enriched_options],
            "rescue_options_count": len(enriched_options),
        },
        halt_for_hitl=True,
        summary=(
            f"Paused at HITL dispatch gate ({run_status}); recommending {rec_id} "
            f"from {len(enriched_options)} option(s)."
        ),
    )


async def execute_tool(
    ctx: ToolContext,
    tool_name: str,
    arguments: dict[str, Any],
) -> ToolExecutionOutcome:
    """Dispatch a canonical Alira tool call strictly inside the caller's workspace."""
    args = arguments or {}
    if tool_name == "resolve_incident_context":
        return await resolve_incident_context(ctx, **args)
    if tool_name == "fetch_live_weather_risk":
        return await fetch_live_weather_risk(ctx, **args)
    if tool_name == "inspect_cargo_and_thermal_exposure":
        return await inspect_cargo_and_thermal_exposure(ctx, **args)
    if tool_name == "find_rescue_candidates_and_safe_handoffs":
        return await find_rescue_candidates_and_safe_handoffs(ctx, **args)
    if tool_name == "solve_split_load_rescue":
        return await solve_split_load_rescue(ctx, **args)
    if tool_name == "solve_cold_hub_emergency_staging":
        return await solve_cold_hub_emergency_staging(ctx, **args)
    if tool_name == "solve_surge_order_absorption":
        return await solve_surge_order_absorption(ctx, **args)
    if tool_name == "request_hitl_dispatch_gate":
        return await request_hitl_dispatch_gate(ctx, **args)
    raise ValueError(f"Unknown tool: {tool_name!r}")
