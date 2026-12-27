from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import re
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import select

from app.external.gazetteer import haversine_km, polyline_intersects_polygon, resolve_jabodetabek_landmark
from app.external.weather import fetch_open_meteo_weather
from app.models import Fleet, HandoffPoint, Shipment
from app.seed import get_fleet_by_code

if TYPE_CHECKING:
    from app.tools.registry import ToolContext, ToolExecutionOutcome

_TWO_DP = Decimal("0.01")
_THREE_DP = Decimal("0.001")

_COMPATIBLE_TARGETS: dict[str, frozenset[str]] = {
    "FROZEN": frozenset({"FROZEN", "DUAL_ZONE"}),
    "CHILLED": frozenset({"CHILLED", "DUAL_ZONE"}),
    "AMBIENT": frozenset({"FROZEN", "CHILLED", "DUAL_ZONE", "AMBIENT"}),
}

_MAX_SAFE_TEMP_DEFAULTS: dict[str, Decimal] = {
    "FROZEN": Decimal("-10.00"),
    "CHILLED": Decimal("5.00"),
    "AMBIENT": Decimal("35.00"),
}

_DEFAULT_COMPARTMENT_TEMP: dict[str, Decimal] = {
    "FROZEN": Decimal("-15.00"),
    "CHILLED": Decimal("2.50"),
}

# Baseline heat-ingress rates (deg C / min) calibrated for Jabodetabek thermal breakdown.
_FROZEN_BASE_INGRESS = Decimal("0.10")
_FROZEN_BASE_DELTA_C = Decimal("43.5")
_FROZEN_MIN_INGRESS = Decimal("0.04")

_CHILLED_BASE_INGRESS = Decimal("0.08")
_CHILLED_BASE_DELTA_C = Decimal("27.6")
_CHILLED_MIN_INGRESS = Decimal("0.03")

_CORRIDOR_CENTER_LAT = -6.2600
_CORRIDOR_CENTER_LNG = 106.8500
_JAKARTA_HUB_DEST = ("Hub Jakarta Pusat", -6.2088, 106.8456)
_SYNTH_CARGO_VALUE_PER_KG = Decimal("50000.00")
_SYNTH_SLA_PENALTY_IDR = Decimal("3000000.00")
_SYNTH_SLA_MINUTES = 60

_FLEET_CODE_PATTERN = re.compile(r"\bTRK[- ]?(\d{2})\b", re.IGNORECASE)


def to_decimal(value: Decimal | int | float | str, *, field_name: str = "value") -> Decimal:
    """Parse a finite non-boolean numeric value into Decimal."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric, got bool")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal for {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return dec


def q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def q3(value: Decimal) -> Decimal:
    return value.quantize(_THREE_DP, rounding=ROUND_HALF_UP)


def fmt2(value: Decimal) -> str:
    return f"{q2(value):.2f}"


def fmt3(value: Decimal) -> str:
    return f"{q3(value):.3f}"


def is_zone_compatible(cargo_zone: str, target_zone: str) -> bool:
    """Authoritative cold-chain thermal compatibility matrix (fail-closed)."""
    if not cargo_zone or not target_zone:
        return False
    allowed = _COMPATIBLE_TARGETS.get(cargo_zone.strip().upper())
    if allowed is None:
        return False
    return target_zone.strip().upper() in allowed


def point_inside_hazard(
    lat: float, lng: float, hazard_polygon: dict[str, Any] | None
) -> bool:
    if not hazard_polygon:
        return False
    return polyline_intersects_polygon([[lng, lat]], hazard_polygon)


def segment_crosses_hazard(
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
    hazard_polygon: dict[str, Any] | None,
) -> bool:
    if not hazard_polygon:
        return False
    return polyline_intersects_polygon(
        [[start_lng, start_lat], [end_lng, end_lat]],
        hazard_polygon,
    )


def compute_shipment_thermal_window(
    shipment: Shipment,
    fleet: Fleet | None,
    ambient_temp_c: Decimal,
    is_thermal_failure: bool,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """Return (current_temp_c, ingress_rate_c_per_min, minutes_to_spoilage) using pure Decimal math."""
    zone = shipment.temp_zone.strip().upper()
    if zone == "FROZEN":
        current_temp = (
            fleet.frozen_temp_c
            if fleet is not None and fleet.frozen_temp_c is not None
            else _DEFAULT_COMPARTMENT_TEMP["FROZEN"]
        )
    elif zone == "CHILLED":
        current_temp = (
            fleet.chilled_temp_c
            if fleet is not None and fleet.chilled_temp_c is not None
            else _DEFAULT_COMPARTMENT_TEMP["CHILLED"]
        )
    else:
        return None, None, None

    if not is_thermal_failure:
        return q2(current_temp), None, None

    delta_t = ambient_temp_c - current_temp
    if zone == "FROZEN":
        rate = max(
            _FROZEN_MIN_INGRESS,
            _FROZEN_BASE_INGRESS * delta_t / _FROZEN_BASE_DELTA_C,
        )
    else:
        rate = max(
            _CHILLED_MIN_INGRESS,
            _CHILLED_BASE_INGRESS * delta_t / _CHILLED_BASE_DELTA_C,
        )

    margin = shipment.max_safe_temp_c - current_temp
    minutes_to_spoilage = max(Decimal("0"), margin / rate)
    return q2(current_temp), q3(rate), q2(minutes_to_spoilage)


def serialize_fleet(fleet: Fleet) -> dict[str, Any]:
    free_cap = max(Decimal("0.00"), fleet.capacity_kg - fleet.used_load_kg)
    return {
        "code": fleet.code,
        "plate_number": fleet.plate_number,
        "driver_name": fleet.driver_name,
        "temp_zone": fleet.temp_zone,
        "frozen_temp_c": fmt2(fleet.frozen_temp_c) if fleet.frozen_temp_c is not None else None,
        "chilled_temp_c": fmt2(fleet.chilled_temp_c) if fleet.chilled_temp_c is not None else None,
        "capacity_kg": fmt2(fleet.capacity_kg),
        "used_load_kg": fmt2(fleet.used_load_kg),
        "free_capacity_kg": fmt2(free_cap),
        "lat": fleet.lat,
        "lng": fleet.lng,
        "status": fleet.status,
    }


def serialize_handoff(hp: HandoffPoint, *, distance_km: Decimal | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": hp.code,
        "name": hp.name,
        "point_type": hp.point_type,
        "lat": hp.lat,
        "lng": hp.lng,
        "supported_zones": list(hp.supported_zones),
        "cold_storage_capacity_kg": fmt2(hp.cold_storage_capacity_kg),
        "handoff_duration_min": hp.handoff_duration_min,
    }
    if distance_km is not None:
        payload["distance_km"] = fmt3(distance_km)
    return payload


def serialize_shipment(shipment: Shipment) -> dict[str, Any]:
    exposure = shipment.cargo_value_idr + shipment.sla_penalty_idr
    return {
        "tracking_code": shipment.tracking_code,
        "stop_sequence": shipment.stop_sequence,
        "cargo_name": shipment.cargo_name,
        "temp_zone": shipment.temp_zone,
        "weight_kg": fmt2(shipment.weight_kg),
        "max_safe_temp_c": fmt2(shipment.max_safe_temp_c),
        "sla_deadline_minutes_from_now": shipment.sla_deadline_minutes_from_now,
        "cargo_value_idr": fmt2(shipment.cargo_value_idr),
        "sla_penalty_idr": fmt2(shipment.sla_penalty_idr),
        "exposure_idr": fmt2(exposure),
        "dest_name": shipment.dest_name,
        "dest_lat": shipment.dest_lat,
        "dest_lng": shipment.dest_lng,
        "status": shipment.status,
    }


def _extract_fleet_code(text: str) -> str | None:
    match = _FLEET_CODE_PATTERN.search(text or "")
    if not match:
        return None
    return f"TRK-{match.group(1)}"


async def _load_active_shipments_for_fleet(
    ctx: ToolContext, fleet_id: uuid.UUID
) -> list[Shipment]:
    rows = list(
        (
            await ctx.session.execute(
                select(Shipment)
                .where(
                    Shipment.workspace_id == ctx.workspace_id,
                    Shipment.fleet_id == fleet_id,
                    Shipment.status != "DELIVERED",
                )
                .order_by(Shipment.stop_sequence.asc(), Shipment.tracking_code.asc())
            )
        ).scalars()
    )
    return rows


async def resolve_incident_context(
    ctx: ToolContext,
    *,
    incident_type: str,
    fleet_code: str | None = None,
    raw_location_hint: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    custom_cargo_spec: dict[str, Any] | None = None,
) -> ToolExecutionOutcome:
    """Tool 1: Resolve affected fleet/surge order, coordinates, and optional custom cargo."""
    from app.tools.registry import ToolExecutionOutcome

    normalized_type = incident_type.strip().upper()
    if normalized_type == "PRIORITY_SURGE":
        surge_shipment: Shipment | None = None
        if ctx.incident.surge_shipment_id is not None:
            surge_shipment = (
                await ctx.session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == ctx.workspace_id,
                        Shipment.id == ctx.incident.surge_shipment_id,
                    )
                )
            ).scalar_one_or_none()
        if surge_shipment is None:
            surge_shipment = (
                await ctx.session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == ctx.workspace_id,
                        Shipment.tracking_code == "SHP-VAC-099",
                    )
                )
            ).scalar_one_or_none()
        if surge_shipment is None:
            raise ValueError("Unassigned priority surge shipment not found in workspace.")

        pickup_handoff: HandoffPoint | None = None
        if surge_shipment.pickup_handoff_id is not None:
            pickup_handoff = (
                await ctx.session.execute(
                    select(HandoffPoint).where(
                        HandoffPoint.workspace_id == ctx.workspace_id,
                        HandoffPoint.id == surge_shipment.pickup_handoff_id,
                    )
                )
            ).scalar_one_or_none()
        if pickup_handoff is None:
            pickup_handoff = (
                await ctx.session.execute(
                    select(HandoffPoint).where(
                        HandoffPoint.workspace_id == ctx.workspace_id,
                        HandoffPoint.code == "CH-DPK",
                    )
                )
            ).scalar_one_or_none()
        if pickup_handoff is None:
            raise ValueError("Pickup cold-hub for surge shipment not found in workspace.")

        ctx.incident.surge_shipment_id = surge_shipment.id
        await ctx.session.flush()

        data = {
            "incident_type": normalized_type,
            "surge_shipment": serialize_shipment(surge_shipment),
            "pickup_handoff": serialize_handoff(pickup_handoff),
            "resolved_lat": pickup_handoff.lat,
            "resolved_lng": pickup_handoff.lng,
            "location_label": pickup_handoff.name,
            "location_resolution": "pickup_cold_hub",
            "is_synthesized_cargo": False,
            "hazard_polygon_active": ctx.incident.hazard_polygon_geojson is not None,
        }
        return ToolExecutionOutcome(
            data=data,
            is_fallback=False,
            summary=(
                f"Resolved surge order {surge_shipment.tracking_code} "
                f"({fmt2(surge_shipment.weight_kg)} kg {surge_shipment.temp_zone}) "
                f"at {pickup_handoff.code}."
            ),
        )

    # Resolve fleet for BREAKDOWN_THERMAL, WEATHER_FLOOD, or CUSTOM_DISRUPTION.
    fleet: Fleet | None = None
    inferred_code = fleet_code.strip().upper() if fleet_code else None
    if inferred_code:
        fleet = await get_fleet_by_code(ctx.session, ctx.workspace_id, inferred_code)
    if fleet is None and ctx.incident.disrupted_fleet_id is not None:
        fleet = (
            await ctx.session.execute(
                select(Fleet).where(
                    Fleet.workspace_id == ctx.workspace_id,
                    Fleet.id == ctx.incident.disrupted_fleet_id,
                )
            )
        ).scalar_one_or_none()
    if fleet is None:
        extracted = _extract_fleet_code(raw_location_hint or "") or _extract_fleet_code(
            ctx.incident.raw_report_text
        )
        if extracted:
            fleet = await get_fleet_by_code(ctx.session, ctx.workspace_id, extracted)
    if fleet is None:
        ref_lat = float(lat) if lat is not None else ctx.incident.lat
        ref_lng = float(lng) if lng is not None else ctx.incident.lng
        all_fleets = list(
            (
                await ctx.session.execute(
                    select(Fleet).where(Fleet.workspace_id == ctx.workspace_id)
                )
            ).scalars()
        )
        active_fleets = [f for f in all_fleets if f.status != "DISRUPTED"] or all_fleets
        if active_fleets:
            fleet = min(
                active_fleets,
                key=lambda f: (haversine_km(ref_lat, ref_lng, f.lat, f.lng), f.code),
            )
    if fleet is None:
        raise ValueError("Unable to resolve affected fleet in workspace.")

    # Resolve location with explicit precedence.
    is_fallback = False
    has_explicit_coords = lat is not None and lng is not None
    if (lat is None) != (lng is None):
        raise ValueError("Both lat and lng must be provided together.")

    pinned_preset = _is_preset_pinned(ctx, normalized_type)
    hint_text = (raw_location_hint or "").strip()
    landmark_match = None
    if not pinned_preset and not has_explicit_coords:
        if hint_text:
            landmark_match = resolve_jabodetabek_landmark(hint_text)
        elif normalized_type == "CUSTOM_DISRUPTION":
            landmark_match = resolve_jabodetabek_landmark(ctx.incident.raw_report_text)

    if pinned_preset:
        resolved_lat = fleet.lat
        resolved_lng = fleet.lng
        location_label = f"{fleet.code} seeded position"
        location_resolution = "seeded_fleet_coordinates"
    elif has_explicit_coords:
        resolved_lat = float(lat)  # type: ignore[arg-type]
        resolved_lng = float(lng)  # type: ignore[arg-type]
        location_label = f"{resolved_lat:.4f}, {resolved_lng:.4f}"
        location_resolution = "explicit_coordinates"
    elif landmark_match is not None:
        resolved_lat, resolved_lng, location_label = landmark_match
        location_resolution = "gazetteer_landmark"
    elif normalized_type == "CUSTOM_DISRUPTION":
        resolved_lat = _CORRIDOR_CENTER_LAT
        resolved_lng = _CORRIDOR_CENTER_LNG
        location_label = "Jabodetabek Corridor Center (fallback)"
        location_resolution = "fallback_corridor_center"
        is_fallback = True
    else:
        resolved_lat = fleet.lat
        resolved_lng = fleet.lng
        location_label = f"{fleet.code} seeded position"
        location_resolution = "seeded_fleet_coordinates"

    # Validate custom_cargo_spec up front before mutating any ORM rows.
    parsed_custom_cargo: tuple[str, Decimal, str] | None = None
    if custom_cargo_spec:
        cargo_name = str(custom_cargo_spec.get("cargo_name") or "").strip()
        if not cargo_name:
            raise ValueError("custom_cargo_spec.cargo_name must be non-empty.")
        weight_kg = q2(to_decimal(custom_cargo_spec["weight_kg"], field_name="weight_kg"))
        if weight_kg <= Decimal("0"):
            raise ValueError("custom_cargo_spec.weight_kg must be greater than zero.")
        temp_zone = str(custom_cargo_spec.get("temp_zone") or "CHILLED").strip().upper()
        if temp_zone not in _MAX_SAFE_TEMP_DEFAULTS:
            raise ValueError(f"Unsupported custom cargo temp_zone: {temp_zone!r}")
        parsed_custom_cargo = (cargo_name, weight_kg, temp_zone)

    existing_shipments = await _load_active_shipments_for_fleet(ctx, fleet.id)

    # Snapshot pre-HITL state before mutating fleet or shipment rows so failed runs roll back cleanly.
    ctx.rollback_journal.record_fleet(fleet)
    for shp in existing_shipments:
        ctx.rollback_journal.record_shipment(shp)

    fleet_relocated = False
    if normalized_type == "CUSTOM_DISRUPTION" and (
        abs(fleet.lat - resolved_lat) > 1e-6 or abs(fleet.lng - resolved_lng) > 1e-6
    ):
        fleet.lat = resolved_lat
        fleet.lng = resolved_lng
        ctx.incident.lat = resolved_lat
        ctx.incident.lng = resolved_lng
        fleet_relocated = True

    fleet.status = "DISRUPTED"
    ctx.incident.disrupted_fleet_id = fleet.id

    for shp in existing_shipments:
        shp.status = "AT_RISK"

    synthesized_shipment: Shipment | None = None
    is_synthesized = False

    if parsed_custom_cargo is not None:
        cargo_name, weight_kg, temp_zone = parsed_custom_cargo
        next_stop = max((s.stop_sequence for s in existing_shipments), default=0) + 1
        now = datetime.now(timezone.utc)
        tracking_code = f"SHP-CST-{uuid.uuid4().hex[:6].upper()}"
        fleet.used_load_kg = q2(fleet.used_load_kg + weight_kg)
        synthesized_shipment = Shipment(
            workspace_id=ctx.workspace_id,
            tracking_code=tracking_code,
            fleet_id=fleet.id,
            pickup_handoff_id=None,
            stop_sequence=next_stop,
            cargo_name=cargo_name,
            temp_zone=temp_zone,
            weight_kg=weight_kg,
            max_safe_temp_c=_MAX_SAFE_TEMP_DEFAULTS[temp_zone],
            sla_deadline_minutes_from_now=_SYNTH_SLA_MINUTES,
            sla_deadline_at=now + timedelta(minutes=_SYNTH_SLA_MINUTES),
            sla_penalty_idr=_SYNTH_SLA_PENALTY_IDR,
            cargo_value_idr=q2(weight_kg * _SYNTH_CARGO_VALUE_PER_KG),
            dest_name=_JAKARTA_HUB_DEST[0],
            dest_lat=_JAKARTA_HUB_DEST[1],
            dest_lng=_JAKARTA_HUB_DEST[2],
            status="AT_RISK",
        )
        ctx.session.add(synthesized_shipment)
        await ctx.session.flush()
        ctx.rollback_journal.record_synthesized_shipment(synthesized_shipment.id)
        shipments_out = [*existing_shipments, synthesized_shipment]
        is_synthesized = True
    else:
        await ctx.session.flush()
        shipments_out = existing_shipments

    data = {
        "incident_type": normalized_type,
        "fleet": serialize_fleet(fleet),
        "fleet_relocated": fleet_relocated,
        "resolved_lat": resolved_lat,
        "resolved_lng": resolved_lng,
        "location_label": location_label,
        "location_resolution": location_resolution,
        "shipments": [serialize_shipment(s) for s in shipments_out],
        "is_synthesized_cargo": is_synthesized,
        "synthesized_shipment": (
            serialize_shipment(synthesized_shipment) if synthesized_shipment is not None else None
        ),
        "hazard_polygon_active": ctx.incident.hazard_polygon_geojson is not None,
    }
    return ToolExecutionOutcome(
        data=data,
        is_fallback=is_fallback,
        summary=(
            f"Resolved {fleet.code} as DISRUPTED at {location_label} "
            f"({len(shipments_out)} shipments, synthesized={is_synthesized})."
        ),
    )


_PRESET_SCENARIO_KEYS = frozenset({"breakdown_thermal", "weather_flood", "priority_surge"})


def _is_preset_pinned(ctx: ToolContext, normalized_type: str | None = None) -> bool:
    """Return True when the incident belongs to a preset scenario pinned to seeded DB coords."""
    inc_type = (
        normalized_type if normalized_type is not None else ctx.incident.incident_type
    ).strip().upper()
    return ctx.incident.scenario_key in _PRESET_SCENARIO_KEYS and inc_type != "CUSTOM_DISRUPTION"


def _resolve_tool_coords(ctx: ToolContext, lat: float, lng: float) -> tuple[float, float]:
    """Keep preset scenarios pinned to authoritative DB coordinates (prevents LLM sign flips)."""
    if _is_preset_pinned(ctx):
        return float(ctx.incident.lat), float(ctx.incident.lng)
    return float(lat), float(lng)


async def fetch_live_weather_risk(
    ctx: ToolContext,
    *,
    lat: float,
    lng: float,
    hazard_speed_override: float | None = None,
) -> ToolExecutionOutcome:
    """Tool 2: Query Open-Meteo (3s timeout w/ fallback) and apply incident hazard overlay."""
    from app.tools.registry import ToolExecutionOutcome

    target_lat, target_lng = _resolve_tool_coords(ctx, lat, lng)
    reading = await fetch_open_meteo_weather(target_lat, target_lng, client=ctx.http_client)
    override_candidates: list[Decimal] = []
    for raw_val in (hazard_speed_override, ctx.incident.hazard_speed_override):
        if raw_val is not None:
            parsed = q2(to_decimal(raw_val, field_name="hazard_speed_override"))
            if parsed <= Decimal("0") or parsed > Decimal("1"):
                raise ValueError("hazard_speed_override must be in (0, 1].")
            override_candidates.append(parsed)

    override_dec: Decimal | None = min(override_candidates) if override_candidates else None

    effective_multiplier = (
        q2(min(reading.speed_multiplier, override_dec))
        if override_dec is not None
        else q2(reading.speed_multiplier)
    )
    hazard_overlay_active = override_dec is not None

    snapshot: dict[str, Any] = {
        "lat": reading.lat,
        "lng": reading.lng,
        "ambient_temp_c": fmt2(reading.ambient_temp_c),
        "precipitation_mm": fmt2(reading.precipitation_mm),
        "rain_mm": fmt2(reading.rain_mm),
        "wind_speed_kmh": fmt2(reading.wind_speed_kmh),
        "weather_code": reading.weather_code,
        "condition_label": reading.condition_label,
        "risk_level": reading.risk_level,
        "speed_multiplier": fmt2(effective_multiplier),
        "live_speed_multiplier": fmt2(reading.speed_multiplier),
        "hazard_speed_override": fmt2(override_dec) if override_dec is not None else None,
        "effective_speed_multiplier": fmt2(effective_multiplier),
        "hazard_overlay_active": hazard_overlay_active,
        "is_fallback": reading.is_fallback,
        "observed_at": reading.observed_at,
    }
    ctx.weather_snapshot = snapshot

    overlay_note = " with hazard overlay" if hazard_overlay_active else ""
    return ToolExecutionOutcome(
        data=snapshot,
        is_fallback=reading.is_fallback,
        summary=(
            f"Weather {reading.risk_level} ({fmt2(reading.ambient_temp_c)}°C, "
            f"{reading.condition_label}); effective speed {fmt2(effective_multiplier)}x{overlay_note}."
        ),
    )


async def inspect_cargo_and_thermal_exposure(
    ctx: ToolContext,
    *,
    fleet_code: str | None = None,
    surge_tracking_code: str | None = None,
    ambient_temp_c: float = 30.0,
    is_thermal_failure: bool = False,
) -> ToolExecutionOutcome:
    """Tool 3: Pure-Decimal thermal spoilage window and Rupiah exposure audit."""
    from app.tools.registry import ToolExecutionOutcome

    ambient_dec = q2(to_decimal(ambient_temp_c, field_name="ambient_temp_c"))
    fleet: Fleet | None = None
    shipments: list[Shipment] = []

    if surge_tracking_code:
        shp = (
            await ctx.session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == ctx.workspace_id,
                    Shipment.tracking_code == surge_tracking_code.strip().upper(),
                )
            )
        ).scalar_one_or_none()
        if shp is None:
            raise ValueError(f"Surge shipment {surge_tracking_code!r} not found.")
        shipments = [shp]
    elif fleet_code:
        fleet = await get_fleet_by_code(ctx.session, ctx.workspace_id, fleet_code.strip().upper())
        if fleet is None:
            raise ValueError(f"Fleet {fleet_code!r} not found.")
        shipments = await _load_active_shipments_for_fleet(ctx, fleet.id)
    elif ctx.incident.surge_shipment_id is not None:
        shp = (
            await ctx.session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == ctx.workspace_id,
                    Shipment.id == ctx.incident.surge_shipment_id,
                )
            )
        ).scalar_one_or_none()
        if shp is None:
            raise ValueError("Incident surge shipment not found.")
        shipments = [shp]
    elif ctx.incident.disrupted_fleet_id is not None:
        fleet = (
            await ctx.session.execute(
                select(Fleet).where(
                    Fleet.workspace_id == ctx.workspace_id,
                    Fleet.id == ctx.incident.disrupted_fleet_id,
                )
            )
        ).scalar_one_or_none()
        if fleet is None:
            raise ValueError("Incident disrupted fleet not found.")
        shipments = await _load_active_shipments_for_fleet(ctx, fleet.id)
    else:
        raise ValueError("Either fleet_code or surge_tracking_code must be provided.")

    total_weight = Decimal("0.00")
    total_cargo_value = Decimal("0.00")
    total_sla_penalty = Decimal("0.00")
    min_spoilage: Decimal | None = None
    required_zones: set[str] = set()
    serialized_shipments: list[dict[str, Any]] = []

    for shp in shipments:
        current_temp, ingress_rate, minutes_to_spoilage = compute_shipment_thermal_window(
            shp, fleet, ambient_dec, is_thermal_failure
        )
        total_weight += shp.weight_kg
        total_cargo_value += shp.cargo_value_idr
        total_sla_penalty += shp.sla_penalty_idr
        required_zones.add(shp.temp_zone.strip().upper())
        if minutes_to_spoilage is not None:
            min_spoilage = (
                minutes_to_spoilage
                if min_spoilage is None
                else min(min_spoilage, minutes_to_spoilage)
            )

        item = serialize_shipment(shp)
        item["current_temp_c"] = fmt2(current_temp) if current_temp is not None else None
        item["heat_ingress_rate_c_per_min"] = fmt3(ingress_rate) if ingress_rate is not None else None
        item["minutes_to_spoilage"] = (
            fmt2(minutes_to_spoilage) if minutes_to_spoilage is not None else None
        )
        serialized_shipments.append(item)

    total_exposure = total_cargo_value + total_sla_penalty
    data = {
        "fleet_code": fleet.code if fleet is not None else None,
        "surge_tracking_code": surge_tracking_code.strip().upper() if surge_tracking_code else None,
        "ambient_temp_c": fmt2(ambient_dec),
        "is_thermal_failure": is_thermal_failure,
        "shipments": serialized_shipments,
        "required_temp_zones": sorted(required_zones),
        "total_weight_kg": fmt2(total_weight),
        "total_cargo_value_idr": fmt2(total_cargo_value),
        "total_sla_penalty_idr": fmt2(total_sla_penalty),
        "total_exposure_idr": fmt2(total_exposure),
        "min_minutes_to_spoilage": fmt2(min_spoilage) if min_spoilage is not None else None,
    }
    spoilage_label = (
        f", min spoilage {fmt2(min_spoilage)} min"
        if min_spoilage is not None
        else ", refrigeration intact"
    )
    return ToolExecutionOutcome(
        data=data,
        summary=(
            f"Audited {len(shipments)} shipment(s): exposure Rp {fmt2(total_exposure)}"
            f"{spoilage_label}."
        ),
    )


def _can_assign_shipments_to_fleets(
    shipments: list[Shipment],
    fleets: list[tuple[Fleet, Decimal]],
) -> bool:
    """Return True if any 1- or 2-truck combination can carry every shipment compatibly."""
    if not shipments:
        return False

    def _pair_feasible(candidates: list[tuple[Fleet, Decimal]]) -> bool:
        ordered = sorted(
            shipments,
            key=lambda s: (0 if s.temp_zone == "FROZEN" else 1 if s.temp_zone == "CHILLED" else 2, -s.weight_kg),
        )
        caps = [cap for _, cap in candidates]

        def _backtrack(idx: int) -> bool:
            if idx == len(ordered):
                return True
            shp = ordered[idx]
            for j, (flt, _) in enumerate(candidates):
                if caps[j] >= shp.weight_kg and is_zone_compatible(shp.temp_zone, flt.temp_zone):
                    caps[j] -= shp.weight_kg
                    if _backtrack(idx + 1):
                        return True
                    caps[j] += shp.weight_kg
            return False

        return _backtrack(0)

    for single in fleets:
        if _pair_feasible([single]):
            return True
    for i in range(len(fleets)):
        for j in range(i + 1, len(fleets)):
            if _pair_feasible([fleets[i], fleets[j]]):
                return True
    return False


def _can_cover_zones_abstract(
    zones: list[str],
    total_weight_kg: Decimal,
    fleets: list[tuple[Fleet, Decimal]],
) -> bool:
    if not zones:
        return False
    norm_zones = [z.strip().upper() for z in zones]
    for flt, cap in fleets:
        if cap >= total_weight_kg and all(is_zone_compatible(z, flt.temp_zone) for z in norm_zones):
            return True
    for i in range(len(fleets)):
        f1, c1 = fleets[i]
        for j in range(i + 1, len(fleets)):
            f2, c2 = fleets[j]
            if c1 + c2 < total_weight_kg:
                continue
            if all(
                is_zone_compatible(z, f1.temp_zone) or is_zone_compatible(z, f2.temp_zone)
                for z in norm_zones
            ):
                return True
    return False


async def find_rescue_candidates_and_safe_handoffs(
    ctx: ToolContext,
    *,
    lat: float,
    lng: float,
    required_temp_zones: list[str],
    total_weight_kg: float,
    search_radius_km: float = 18.0,
) -> ToolExecutionOutcome:
    """Tool 4: Find safe handoff nodes and compatible rescue fleets with hazard checks."""
    from app.tools.registry import ToolExecutionOutcome

    target_lat, target_lng = _resolve_tool_coords(ctx, lat, lng)
    radius_dec = q3(to_decimal(search_radius_km, field_name="search_radius_km"))
    weight_dec = q2(to_decimal(total_weight_kg, field_name="total_weight_kg"))
    if radius_dec <= Decimal("0"):
        raise ValueError("search_radius_km must be positive.")
    if weight_dec < Decimal("0"):
        raise ValueError("total_weight_kg cannot be negative.")

    norm_zones = sorted({z.strip().upper() for z in required_temp_zones if z and z.strip()})
    hazard_polygon = ctx.incident.hazard_polygon_geojson

    all_handoffs = list(
        (
            await ctx.session.execute(
                select(HandoffPoint).where(HandoffPoint.workspace_id == ctx.workspace_id)
            )
        ).scalars()
    )
    safe_handoffs: list[tuple[HandoffPoint, Decimal]] = []
    hazard_blocked_handoffs: list[dict[str, Any]] = []

    for hp in all_handoffs:
        dist = haversine_km(target_lat, target_lng, hp.lat, hp.lng)
        if dist > radius_dec:
            continue
        inside = point_inside_hazard(hp.lat, hp.lng, hazard_polygon)
        if inside:
            item = serialize_handoff(hp, distance_km=dist)
            item["is_inside_hazard"] = True
            hazard_blocked_handoffs.append(item)
        else:
            safe_handoffs.append((hp, dist))

    safe_handoffs.sort(key=lambda pair: (pair[1], pair[0].code))
    hazard_blocked_handoffs.sort(key=lambda d: (Decimal(d["distance_km"]), d["code"]))

    handoff_dicts: list[dict[str, Any]] = []
    cold_hub_dicts: list[dict[str, Any]] = []
    for hp, dist in safe_handoffs:
        item = serialize_handoff(hp, distance_km=dist)
        item["is_inside_hazard"] = False
        handoff_dicts.append(item)
        if hp.point_type == "COLD_HUB":
            cold_hub_dicts.append(item)

    all_fleets = list(
        (
            await ctx.session.execute(
                select(Fleet).where(Fleet.workspace_id == ctx.workspace_id)
            )
        ).scalars()
    )
    disrupted_shipments: list[Shipment] = []
    if ctx.incident.disrupted_fleet_id is not None:
        disrupted_shipments = await _load_active_shipments_for_fleet(
            ctx, ctx.incident.disrupted_fleet_id
        )

    min_shipment_weight = (
        min((s.weight_kg for s in disrupted_shipments), default=weight_dec)
        if disrupted_shipments
        else weight_dec
    )

    compatible_fleets: list[dict[str, Any]] = []
    excluded_fleets: list[dict[str, Any]] = []
    eligible_for_split: list[tuple[Fleet, Decimal, set[str]]] = []

    for flt in sorted(all_fleets, key=lambda f: (haversine_km(target_lat, target_lng, f.lat, f.lng), f.code)):
        if flt.status == "DISRUPTED" or flt.id == ctx.incident.disrupted_fleet_id:
            continue
        dist = haversine_km(target_lat, target_lng, flt.lat, flt.lng)
        free_cap = max(Decimal("0.00"), flt.capacity_kg - flt.used_load_kg)
        compat_zones = [z for z in norm_zones if is_zone_compatible(z, flt.temp_zone)]

        if dist > radius_dec:
            excluded_fleets.append(
                {**serialize_fleet(flt), "distance_km": fmt3(dist), "reason": "out_of_radius"}
            )
            continue
        if not compat_zones:
            excluded_fleets.append(
                {
                    **serialize_fleet(flt),
                    "distance_km": fmt3(dist),
                    "reason": "incompatible_temp_zone",
                }
            )
            continue
        if free_cap < min_shipment_weight:
            excluded_fleets.append(
                {
                    **serialize_fleet(flt),
                    "distance_km": fmt3(dist),
                    "reason": "insufficient_capacity",
                }
            )
            continue

        reachable_codes = [
            hp.code
            for hp, _ in safe_handoffs
            if not segment_crosses_hazard(flt.lat, flt.lng, hp.lat, hp.lng, hazard_polygon)
        ]
        blocked = bool(safe_handoffs) and len(reachable_codes) == 0
        if blocked:
            excluded_fleets.append(
                {
                    **serialize_fleet(flt),
                    "distance_km": fmt3(dist),
                    "reason": "blocked_by_hazard",
                }
            )
            continue

        item = serialize_fleet(flt)
        item["distance_km"] = fmt3(dist)
        item["compatible_zones"] = compat_zones
        item["blocked_by_hazard"] = False
        item["can_carry_all_weight"] = free_cap >= weight_dec
        item["reachable_handoff_codes"] = reachable_codes
        compatible_fleets.append(item)
        eligible_for_split.append((flt, free_cap, set(reachable_codes)))

    found_handoffs = len(safe_handoffs)
    is_adaptive_branch = radius_dec > Decimal("18.000")
    suggested_action: str | None = None

    if found_handoffs == 0 and radius_dec < Decimal("35.000"):
        suggested_action = "WIDEN_RADIUS_TO_35KM"

    if ctx.incident.incident_type == "PRIORITY_SURGE":
        split_load_feasible = False
        has_surge_fleet = any(
            cap >= weight_dec and all(is_zone_compatible(z, flt.temp_zone) for z in norm_zones)
            for flt, cap, _ in eligible_for_split
        )
        recommended_branch = (
            "solve_surge_order_absorption" if has_surge_fleet else "MANUAL_ESCALATION"
        )
    else:
        split_load_feasible = False
        if found_handoffs > 0 and eligible_for_split:
            for hp, _ in safe_handoffs:
                hp_fleets = [
                    (flt, cap)
                    for flt, cap, reachable in eligible_for_split
                    if hp.code in reachable
                ]
                if not hp_fleets:
                    continue
                if disrupted_shipments:
                    if _can_assign_shipments_to_fleets(disrupted_shipments, hp_fleets):
                        split_load_feasible = True
                        break
                elif _can_cover_zones_abstract(norm_zones, weight_dec, hp_fleets):
                    split_load_feasible = True
                    break

        has_viable_cold_hub = any(
            Decimal(hub["cold_storage_capacity_kg"]) >= weight_dec for hub in cold_hub_dicts
        )
        if split_load_feasible:
            recommended_branch = "solve_split_load_rescue"
        elif has_viable_cold_hub:
            recommended_branch = "solve_cold_hub_emergency_staging"
        else:
            recommended_branch = "MANUAL_ESCALATION"

    data: dict[str, Any] = {
        "search_radius_km": fmt3(radius_dec),
        "required_temp_zones": norm_zones,
        "total_weight_kg": fmt2(weight_dec),
        "found_handoffs": found_handoffs,
        "handoff_points": handoff_dicts,
        "cold_hubs": cold_hub_dicts,
        "hazard_blocked_handoffs": hazard_blocked_handoffs,
        "compatible_fleets": compatible_fleets,
        "excluded_fleets": excluded_fleets,
        "split_load_feasible": split_load_feasible,
        "recommended_solver_branch": recommended_branch,
        "suggested_action": suggested_action,
    }
    summary = (
        f"Found {found_handoffs} safe handoff(s) and {len(compatible_fleets)} compatible fleet(s) "
        f"within {fmt3(radius_dec)} km; branch={recommended_branch}."
    )
    if suggested_action:
        summary += f" Suggested action: {suggested_action}."
    return ToolExecutionOutcome(
        data=data,
        is_adaptive_branch=is_adaptive_branch,
        summary=summary,
    )
