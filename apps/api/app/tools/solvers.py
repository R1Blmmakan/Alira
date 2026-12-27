from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.external.gazetteer import haversine_km
from app.external.routing import compute_road_route
from app.models import Fleet, HandoffPoint, Shipment
from app.seed import get_fleet_by_code
from app.tools.discovery import (
    compute_shipment_thermal_window,
    fmt2,
    fmt3,
    is_zone_compatible,
    point_inside_hazard,
    q2,
    q3,
    to_decimal,
)

if TYPE_CHECKING:
    from app.tools.registry import ToolContext, ToolExecutionOutcome

FUEL_RATE_PER_KM = Decimal("4500.00")
DEFAULT_HANDOFF_MIN = 15
COLD_HUB_REDISPATCH_BUFFER_MIN = Decimal("30.00")
EXPRESS_DISPATCH_BUFFER_MIN = Decimal("15.00")
DEDICATED_RESERVE_DISPATCH_FEE_IDR = Decimal("350000.00")
PARTIAL_EXPRESS_FEE_IDR = Decimal("250000.00")
_FALLBACK_ROAD_FACTOR = Decimal("1.35")
_FALLBACK_SPEED_KMH = Decimal("32.0")


def _validate_speed_multiplier(raw: float | Decimal) -> Decimal:
    mult = to_decimal(raw, field_name="effective_speed_multiplier")
    if mult <= Decimal("0") or mult > Decimal("2"):
        raise ValueError(f"effective_speed_multiplier must be in (0, 2], got {mult}")
    return mult


def _adjust_duration(duration_min: Decimal, speed_multiplier: Decimal) -> Decimal:
    return q2(duration_min / speed_multiplier)


def _estimate_leg_minutes(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    speed_multiplier: Decimal,
) -> Decimal:
    dist_km = haversine_km(lat1, lng1, lat2, lng2) * _FALLBACK_ROAD_FACTOR
    base_min = (dist_km / _FALLBACK_SPEED_KMH) * Decimal("60")
    return _adjust_duration(base_min, speed_multiplier)


def _ambient_from_ctx(ctx: ToolContext) -> Decimal:
    if ctx.weather_snapshot and ctx.weather_snapshot.get("ambient_temp_c") is not None:
        return q2(to_decimal(ctx.weather_snapshot["ambient_temp_c"], field_name="ambient_temp_c"))
    return Decimal("30.00")


def _next_option_id(ctx: ToolContext) -> str:
    used = {opt.get("option_id") for opt in ctx.collected_options}
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        candidate = f"PLAN_{letter}"
        if candidate not in used:
            return candidate
    return f"PLAN_{len(ctx.collected_options) + 1}"


def _merge_geometries(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    coords1 = list(first.get("coordinates", []))
    coords2 = list(second.get("coordinates", []))
    if coords1 and coords2 and coords1[-1] == coords2[0]:
        merged = coords1 + coords2[1:]
    else:
        merged = coords1 + coords2
    return {"type": "LineString", "coordinates": merged}


def _proportional_stop_etas(
    start_point: tuple[float, float],
    stops: list[Shipment],
    total_drive_min: Decimal,
    start_elapsed_min: Decimal,
) -> list[tuple[Shipment, Decimal]]:
    if not stops:
        return []
    leg_distances: list[Decimal] = []
    prev_lat, prev_lng = start_point
    for shp in stops:
        d = haversine_km(prev_lat, prev_lng, shp.dest_lat, shp.dest_lng)
        leg_distances.append(d)
        prev_lat, prev_lng = shp.dest_lat, shp.dest_lng

    total_dist = sum(leg_distances, Decimal("0.000"))
    results: list[tuple[Shipment, Decimal]] = []
    cumulative_drive = Decimal("0.00")
    for idx, (shp, leg_d) in enumerate(zip(stops, leg_distances, strict=True)):
        if idx == len(stops) - 1:
            cumulative_drive = total_drive_min
        elif total_dist > Decimal("0"):
            cumulative_drive = q2(cumulative_drive + (total_drive_min * leg_d / total_dist))
        else:
            share = total_drive_min / Decimal(len(stops))
            cumulative_drive = q2(cumulative_drive + share)
        results.append((shp, q2(start_elapsed_min + cumulative_drive)))
    return results


async def _load_active_shipments(ctx: ToolContext, fleet_id: Any) -> list[Shipment]:
    return list(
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


async def _load_handoff_by_code(ctx: ToolContext, code: str) -> HandoffPoint:
    hp = (
        await ctx.session.execute(
            select(HandoffPoint).where(
                HandoffPoint.workspace_id == ctx.workspace_id,
                HandoffPoint.code == code.strip().upper(),
            )
        )
    ).scalar_one_or_none()
    if hp is None:
        raise ValueError(f"Handoff point {code!r} not found in workspace.")
    return hp


def _assign_shipments_to_candidates(
    shipments: list[Shipment],
    candidates: list[Fleet],
    handoff: HandoffPoint,
) -> dict[str, list[Shipment]]:
    """Assign each shipment to a thermal-compatible fleet with backtracking fallback."""
    if not shipments:
        raise ValueError("No active shipments found on disrupted fleet.")
    if not candidates:
        raise ValueError("No eligible candidate rescue fleets provided.")

    remaining: dict[str, Decimal] = {
        f.code: max(Decimal("0.00"), f.capacity_kg - f.used_load_kg) for f in candidates
    }
    ordered = sorted(
        shipments,
        key=lambda s: (
            0 if s.temp_zone == "FROZEN" else 1 if s.temp_zone == "CHILLED" else 2,
            -s.weight_kg,
            s.sla_deadline_minutes_from_now,
            s.tracking_code,
        ),
    )

    def _ordered_choices(shp: Shipment) -> list[Fleet]:
        zone = shp.temp_zone.strip().upper()
        compatible = [f for f in candidates if is_zone_compatible(zone, f.temp_zone)]
        # Prefer specialist compartment match first, then nearest to handoff point.
        return sorted(
            compatible,
            key=lambda f: (
                0 if f.temp_zone.strip().upper() == zone else 1,
                haversine_km(f.lat, f.lng, handoff.lat, handoff.lng),
                -remaining[f.code],
                f.code,
            ),
        )

    # Pre-check that each shipment has at least one compatible candidate for crisp errors.
    for shp in ordered:
        if not any(is_zone_compatible(shp.temp_zone, f.temp_zone) for f in candidates):
            raise ValueError(
                f"No thermal-compatible candidate fleet for {shp.tracking_code} "
                f"({shp.temp_zone}); provided {[f.code + ':' + f.temp_zone for f in candidates]}."
            )

    assignment: dict[str, list[Shipment]] = {f.code: [] for f in candidates}

    def _backtrack(idx: int) -> bool:
        if idx == len(ordered):
            return True
        shp = ordered[idx]
        for flt in _ordered_choices(shp):
            if remaining[flt.code] >= shp.weight_kg:
                remaining[flt.code] -= shp.weight_kg
                assignment[flt.code].append(shp)
                if _backtrack(idx + 1):
                    return True
                assignment[flt.code].pop()
                remaining[flt.code] += shp.weight_kg
        return False

    if not _backtrack(0):
        raise ValueError(
            "Candidate fleets lack sufficient thermal-compatible free capacity "
            "to absorb all disrupted shipments."
        )

    return {code: items for code, items in assignment.items() if items}


async def solve_split_load_rescue(
    ctx: ToolContext,
    *,
    disrupted_fleet_code: str,
    candidate_fleet_codes: list[str],
    handoff_point_code: str,
    effective_speed_multiplier: float = 1.0,
    is_thermal_failure: bool | None = None,
) -> ToolExecutionOutcome:
    """Tool 5: Deterministic split-load rescue with thermal gating & ripple-effect SLA check."""
    from app.tools.registry import ToolExecutionOutcome

    speed_mult = _validate_speed_multiplier(effective_speed_multiplier)
    if is_thermal_failure is None:
        inc_type = (ctx.incident.incident_type or "").strip().upper()
        if inc_type == "BREAKDOWN_THERMAL":
            thermal_failure_active = True
        elif inc_type == "WEATHER_FLOOD":
            thermal_failure_active = False
        else:
            report_lower = (ctx.incident.raw_report_text or "").lower()
            thermal_failure_active = any(
                kw in report_lower
                for kw in (
                    "kompresor",
                    "compressor",
                    "thermal",
                    "pendingin",
                    "reefer",
                    "suhu",
                    "chiller",
                    "freezer",
                    "overheat",
                )
            )
    else:
        thermal_failure_active = bool(is_thermal_failure)
    disrupted = await get_fleet_by_code(
        ctx.session, ctx.workspace_id, disrupted_fleet_code.strip().upper()
    )
    if disrupted is None:
        raise ValueError(f"Disrupted fleet {disrupted_fleet_code!r} not found.")

    handoff = await _load_handoff_by_code(ctx, handoff_point_code)
    if point_inside_hazard(handoff.lat, handoff.lng, ctx.incident.hazard_polygon_geojson):
        raise ValueError(f"Handoff point {handoff.code} lies inside active hazard polygon.")

    deduped_codes = list(
        dict.fromkeys(c.strip().upper() for c in candidate_fleet_codes if c and c.strip())
    )
    candidates: list[Fleet] = []
    for code in deduped_codes:
        if code == disrupted.code:
            continue
        flt = await get_fleet_by_code(ctx.session, ctx.workspace_id, code)
        if flt is None:
            raise ValueError(f"Candidate fleet {code!r} not found.")
        if flt.status == "DISRUPTED":
            continue
        candidates.append(flt)

    disrupted_shipments = await _load_active_shipments(ctx, disrupted.id)
    assignments_by_fleet = _assign_shipments_to_candidates(
        disrupted_shipments, candidates, handoff
    )

    total_exposure = sum(
        (s.cargo_value_idr + s.sla_penalty_idr for s in disrupted_shipments),
        Decimal("0.00"),
    )
    ambient_temp_c = _ambient_from_ctx(ctx)
    handoff_min = Decimal(handoff.handoff_duration_min or DEFAULT_HANDOFF_MIN)
    hazard_polygon = ctx.incident.hazard_polygon_geojson

    spoilage_loss = Decimal("0.00")
    sla_penalty_incurred = Decimal("0.00")
    total_distance = Decimal("0.000")
    extra_distance = Decimal("0.000")
    late_shipments_count = 0
    existing_shipments_delayed = 0
    max_handoff_complete_min = Decimal("0.00")
    max_delivery_eta_min = Decimal("0.00")
    any_fallback = False
    any_avoided_hazard = False

    routes_out: list[dict[str, Any]] = []
    assignments_out: list[dict[str, Any]] = []
    stop_schedule: list[dict[str, Any]] = []
    fleet_map = {f.code: f for f in candidates}

    for fleet_code, new_shipments in assignments_by_fleet.items():
        rescue_fleet = fleet_map[fleet_code]
        existing_shipments = await _load_active_shipments(ctx, rescue_fleet.id)
        ordered_new = sorted(
            new_shipments,
            key=lambda s: (s.sla_deadline_minutes_from_now, s.tracking_code),
        )
        all_stops = [*ordered_new, *existing_shipments]

        baseline_distance = Decimal("0.000")
        if existing_shipments:
            baseline_waypoints = [
                (rescue_fleet.lat, rescue_fleet.lng),
                *[(s.dest_lat, s.dest_lng) for s in existing_shipments],
            ]
            baseline_route = await compute_road_route(
                baseline_waypoints,
                hazard_polygon=hazard_polygon,
                client=ctx.http_client,
            )
            baseline_distance = baseline_route.distance_km
            any_fallback = any_fallback or baseline_route.is_fallback

        to_handoff_route = await compute_road_route(
            [(rescue_fleet.lat, rescue_fleet.lng), (handoff.lat, handoff.lng)],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        delivery_waypoints = [
            (handoff.lat, handoff.lng),
            *[(s.dest_lat, s.dest_lng) for s in all_stops],
        ]
        delivery_route = await compute_road_route(
            delivery_waypoints,
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        any_fallback = (
            any_fallback or to_handoff_route.is_fallback or delivery_route.is_fallback
        )
        any_avoided_hazard = (
            any_avoided_hazard
            or to_handoff_route.avoided_hazard
            or delivery_route.avoided_hazard
        )

        to_handoff_min = _adjust_duration(to_handoff_route.duration_min, speed_mult)
        handoff_complete_min = q2(to_handoff_min + handoff_min)
        delivery_drive_min = _adjust_duration(delivery_route.duration_min, speed_mult)
        fleet_total_dist = q3(to_handoff_route.distance_km + delivery_route.distance_km)
        fleet_extra_dist = max(Decimal("0.000"), q3(fleet_total_dist - baseline_distance))

        total_distance += fleet_total_dist
        extra_distance += fleet_extra_dist
        max_handoff_complete_min = max(max_handoff_complete_min, handoff_complete_min)

        stop_etas = _proportional_stop_etas(
            (handoff.lat, handoff.lng),
            all_stops,
            delivery_drive_min,
            handoff_complete_min,
        )
        new_codes = {s.tracking_code for s in ordered_new}
        fleet_stop_records: list[dict[str, Any]] = []

        for seq, (shp, eta_min) in enumerate(stop_etas, start=1):
            is_new = shp.tracking_code in new_codes
            is_late = eta_min > Decimal(shp.sla_deadline_minutes_from_now)
            spoiled = False

            if is_new:
                max_delivery_eta_min = max(max_delivery_eta_min, eta_min)
                _, _, min_to_spoil = compute_shipment_thermal_window(
                    shp,
                    disrupted,
                    ambient_temp_c,
                    is_thermal_failure=thermal_failure_active,
                )
                if min_to_spoil is not None and handoff_complete_min > min_to_spoil:
                    spoiled = True
                    spoilage_loss += shp.cargo_value_idr
                assignments_out.append(
                    {
                        "tracking_code": shp.tracking_code,
                        "target_type": "FLEET",
                        "target_code": fleet_code,
                        "new_stop_sequence": seq,
                        "handoff_point_code": handoff.code,
                        "is_existing": False,
                    }
                )
            else:
                assignments_out.append(
                    {
                        "tracking_code": shp.tracking_code,
                        "target_type": "FLEET",
                        "target_code": fleet_code,
                        "new_stop_sequence": seq,
                        "handoff_point_code": handoff.code,
                        "is_existing": True,
                    }
                )

            if is_late:
                late_shipments_count += 1
                sla_penalty_incurred += shp.sla_penalty_idr
                if not is_new:
                    existing_shipments_delayed += 1

            record = {
                "tracking_code": shp.tracking_code,
                "fleet_code": fleet_code,
                "stop_sequence": seq,
                "is_rescued_cargo": is_new,
                "eta_min": fmt2(eta_min),
                "sla_deadline_min": shp.sla_deadline_minutes_from_now,
                "is_late": is_late,
                "delay_min": fmt2(max(Decimal("0.00"), eta_min - Decimal(shp.sla_deadline_minutes_from_now))),
                "spoiled": spoiled,
            }
            fleet_stop_records.append(record)
            stop_schedule.append(record)

        merged_geometry = _merge_geometries(to_handoff_route.geometry, delivery_route.geometry)
        routes_out.append(
            {
                "fleet_code": fleet_code,
                "role": "RESCUE_SPLIT_LOAD",
                "handoff_point_code": handoff.code,
                "assigned_tracking_codes": [s.tracking_code for s in ordered_new],
                "all_tracking_codes": [s.tracking_code for s in all_stops],
                "distance_km": fmt3(fleet_total_dist),
                "extra_distance_km": fmt3(fleet_extra_dist),
                "duration_min": fmt2(q2(handoff_complete_min + delivery_drive_min)),
                "handoff_complete_min": fmt2(handoff_complete_min),
                "geometry": merged_geometry,
                "stop_etas": fleet_stop_records,
                "is_fallback": to_handoff_route.is_fallback or delivery_route.is_fallback,
                "avoided_hazard": to_handoff_route.avoided_hazard or delivery_route.avoided_hazard,
            }
        )

    extra_fuel_cost = q2(extra_distance * FUEL_RATE_PER_KM)
    net_saved = q2(total_exposure - spoilage_loss - sla_penalty_incurred - extra_fuel_cost)
    option_id = _next_option_id(ctx)
    assigned_fleets = list(assignments_by_fleet.keys())

    option: dict[str, Any] = {
        "option_id": option_id,
        "strategy_type": "SPLIT_LOAD_RESCUE",
        "title": f"Split-Load Rescue di {handoff.name}",
        "summary": (
            f"Memindahkan muatan {disrupted.code} ke {', '.join(assigned_fleets)} "
            f"di titik aman {handoff.code} (transfer {int(handoff_min)} mnt)."
        ),
        "handoff_point_code": handoff.code,
        "handoff_point_name": handoff.name,
        "handoff_duration_min": int(handoff_min),
        "assigned_fleets": assigned_fleets,
        "assignments": assignments_out,
        "routes": routes_out,
        "stop_schedule": stop_schedule,
        "estimated_handoff_complete_min": fmt2(max_handoff_complete_min),
        "estimated_total_min": fmt2(max_delivery_eta_min),
        "distance_km": fmt3(total_distance),
        "extra_distance_km": fmt3(extra_distance),
        "extra_fuel_cost_idr": fmt2(extra_fuel_cost),
        "spoilage_loss_idr": fmt2(spoilage_loss),
        "sla_penalty_incurred_idr": fmt2(sla_penalty_incurred),
        "total_exposure_idr": fmt2(total_exposure),
        "net_rupiah_saved_idr": fmt2(net_saved),
        "late_shipments_count": late_shipments_count,
        "existing_shipments_delayed": existing_shipments_delayed,
        "is_fallback": any_fallback,
        "avoided_hazard": any_avoided_hazard,
        "driver_instructions": "",
        "client_notice_draft": "",
    }
    ctx.collected_options.append(option)

    return ToolExecutionOutcome(
        data=option,
        is_fallback=any_fallback,
        summary=(
            f"{option_id} SPLIT_LOAD_RESCUE via {handoff.code} -> {assigned_fleets}: "
            f"spoilage Rp {fmt2(spoilage_loss)}, late={late_shipments_count}, "
            f"saved Rp {fmt2(net_saved)}."
        ),
    )


async def _build_full_staging_option(
    ctx: ToolContext,
    *,
    option_id: str,
    strategy_type: str,
    disrupted: Fleet,
    cold_hub: HandoffPoint,
    disrupted_shipments: list[Shipment],
    speed_mult: Decimal,
    total_exposure: Decimal,
) -> tuple[dict[str, Any], bool]:
    hazard_polygon = ctx.incident.hazard_polygon_geojson
    route = await compute_road_route(
        [(disrupted.lat, disrupted.lng), (cold_hub.lat, cold_hub.lng)],
        hazard_polygon=hazard_polygon,
        client=ctx.http_client,
    )
    handoff_min = Decimal(cold_hub.handoff_duration_min or DEFAULT_HANDOFF_MIN)
    hub_drive_min = _adjust_duration(route.duration_min, speed_mult)
    staging_complete_min = q2(hub_drive_min + handoff_min)

    late_count = 0
    sla_penalty_incurred = Decimal("0.00")
    max_eta_min = staging_complete_min
    stop_schedule: list[dict[str, Any]] = []
    assignments_out: list[dict[str, Any]] = []

    for seq, shp in enumerate(disrupted_shipments, start=1):
        onward_min = _estimate_leg_minutes(
            cold_hub.lat, cold_hub.lng, shp.dest_lat, shp.dest_lng, speed_mult
        )
        eta_min = q2(staging_complete_min + COLD_HUB_REDISPATCH_BUFFER_MIN + onward_min)
        max_eta_min = max(max_eta_min, eta_min)
        is_late = eta_min > Decimal(shp.sla_deadline_minutes_from_now)
        if is_late:
            late_count += 1
            sla_penalty_incurred += shp.sla_penalty_idr

        assignments_out.append(
            {
                "tracking_code": shp.tracking_code,
                "target_type": "COLD_HUB",
                "target_code": cold_hub.code,
                "new_stop_sequence": seq,
                "handoff_point_code": cold_hub.code,
                "is_existing": False,
            }
        )
        stop_schedule.append(
            {
                "tracking_code": shp.tracking_code,
                "fleet_code": disrupted.code,
                "stop_sequence": seq,
                "is_rescued_cargo": True,
                "eta_min": fmt2(eta_min),
                "sla_deadline_min": shp.sla_deadline_minutes_from_now,
                "is_late": is_late,
                "delay_min": fmt2(max(Decimal("0.00"), eta_min - Decimal(shp.sla_deadline_minutes_from_now))),
                "spoiled": False,
            }
        )

    extra_fuel_cost = q2(route.distance_km * FUEL_RATE_PER_KM)
    net_saved = q2(total_exposure - sla_penalty_incurred - extra_fuel_cost)
    route_entry = {
        "fleet_code": disrupted.code,
        "role": strategy_type,
        "handoff_point_code": cold_hub.code,
        "assigned_tracking_codes": [s.tracking_code for s in disrupted_shipments],
        "all_tracking_codes": [s.tracking_code for s in disrupted_shipments],
        "distance_km": fmt3(route.distance_km),
        "extra_distance_km": fmt3(route.distance_km),
        "duration_min": fmt2(staging_complete_min),
        "handoff_complete_min": fmt2(staging_complete_min),
        "geometry": route.geometry,
        "stop_etas": stop_schedule,
        "is_fallback": route.is_fallback,
        "avoided_hazard": route.avoided_hazard,
    }

    option: dict[str, Any] = {
        "option_id": option_id,
        "strategy_type": strategy_type,
        "title": f"Staging Darurat di {cold_hub.name}",
        "summary": (
            f"Mengalihkan seluruh muatan {disrupted.code} ke cold storage {cold_hub.code} "
            f"(0% kerusakan suhu, rute bypass bahaya)."
        ),
        "handoff_point_code": cold_hub.code,
        "handoff_point_name": cold_hub.name,
        "handoff_duration_min": int(handoff_min),
        "assigned_fleets": [cold_hub.code],
        "assignments": assignments_out,
        "routes": [route_entry],
        "stop_schedule": stop_schedule,
        "estimated_handoff_complete_min": fmt2(staging_complete_min),
        "estimated_total_min": fmt2(max_eta_min),
        "distance_km": fmt3(route.distance_km),
        "extra_distance_km": fmt3(route.distance_km),
        "extra_fuel_cost_idr": fmt2(extra_fuel_cost),
        "spoilage_loss_idr": "0.00",
        "sla_penalty_incurred_idr": fmt2(sla_penalty_incurred),
        "total_exposure_idr": fmt2(total_exposure),
        "net_rupiah_saved_idr": fmt2(net_saved),
        "late_shipments_count": late_count,
        "existing_shipments_delayed": 0,
        "is_fallback": route.is_fallback,
        "avoided_hazard": route.avoided_hazard,
        "driver_instructions": "",
        "client_notice_draft": "",
    }
    return option, route.is_fallback


async def _build_partial_salvage_option(
    ctx: ToolContext,
    *,
    option_id: str,
    disrupted: Fleet,
    cold_hub: HandoffPoint,
    disrupted_shipments: list[Shipment],
    speed_mult: Decimal,
    total_exposure: Decimal,
    partial_salvage_fleet_code: str | None,
) -> tuple[dict[str, Any], bool]:
    hazard_polygon = ctx.incident.hazard_polygon_geojson
    handoff_min = Decimal(cold_hub.handoff_duration_min or DEFAULT_HANDOFF_MIN)

    to_hub_route = await compute_road_route(
        [(disrupted.lat, disrupted.lng), (cold_hub.lat, cold_hub.lng)],
        hazard_polygon=hazard_polygon,
        client=ctx.http_client,
    )
    hub_drive_min = _adjust_duration(to_hub_route.duration_min, speed_mult)
    staging_complete_min = q2(hub_drive_min + handoff_min)
    any_fallback = to_hub_route.is_fallback
    any_avoided = to_hub_route.avoided_hazard

    by_priority = sorted(
        disrupted_shipments,
        key=lambda s: (-s.sla_penalty_idr, s.weight_kg, s.tracking_code),
    )
    priority_shipment = by_priority[0]
    remainder_shipments = by_priority[1:]

    salvage_fleet: Fleet | None = None
    if partial_salvage_fleet_code:
        candidate = await get_fleet_by_code(
            ctx.session, ctx.workspace_id, partial_salvage_fleet_code.strip().upper()
        )
        if candidate is None or candidate.status == "DISRUPTED" or candidate.id == disrupted.id:
            raise ValueError(
                f"Partial salvage fleet {partial_salvage_fleet_code!r} is unavailable."
            )
        free_cap = candidate.capacity_kg - candidate.used_load_kg
        if not is_zone_compatible(priority_shipment.temp_zone, candidate.temp_zone):
            raise ValueError(
                f"Partial salvage fleet {candidate.code} ({candidate.temp_zone}) "
                f"is incompatible with {priority_shipment.temp_zone}."
            )
        if free_cap < priority_shipment.weight_kg:
            raise ValueError(
                f"Partial salvage fleet {candidate.code} lacks free capacity "
                f"({fmt2(free_cap)} kg < {fmt2(priority_shipment.weight_kg)} kg)."
            )
        salvage_fleet = candidate

    total_dist = to_hub_route.distance_km
    extra_dist = to_hub_route.distance_km
    dispatch_surcharge = Decimal("0.00")
    existing_delayed = 0
    late_count = 0
    sla_penalty_incurred = Decimal("0.00")
    max_eta_min = staging_complete_min
    routes_out: list[dict[str, Any]] = [
        {
            "fleet_code": disrupted.code,
            "role": "TO_COLD_HUB_STAGING",
            "handoff_point_code": cold_hub.code,
            "assigned_tracking_codes": [s.tracking_code for s in disrupted_shipments],
            "all_tracking_codes": [s.tracking_code for s in disrupted_shipments],
            "distance_km": fmt3(to_hub_route.distance_km),
            "extra_distance_km": fmt3(to_hub_route.distance_km),
            "duration_min": fmt2(staging_complete_min),
            "handoff_complete_min": fmt2(staging_complete_min),
            "geometry": to_hub_route.geometry,
            "stop_etas": [],
            "is_fallback": to_hub_route.is_fallback,
            "avoided_hazard": to_hub_route.avoided_hazard,
        }
    ]
    assignments_out: list[dict[str, Any]] = []
    stop_schedule: list[dict[str, Any]] = []

    if salvage_fleet is not None:
        existing_on_salvage = await _load_active_shipments(ctx, salvage_fleet.id)
        salvage_baseline_dist = Decimal("0.000")
        if existing_on_salvage:
            salvage_base = await compute_road_route(
                [(salvage_fleet.lat, salvage_fleet.lng), *[(s.dest_lat, s.dest_lng) for s in existing_on_salvage]],
                hazard_polygon=hazard_polygon,
                client=ctx.http_client,
            )
            salvage_baseline_dist = salvage_base.distance_km
            any_fallback = any_fallback or salvage_base.is_fallback

        to_pickup = await compute_road_route(
            [(salvage_fleet.lat, salvage_fleet.lng), (cold_hub.lat, cold_hub.lng)],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        all_salvage_stops = [priority_shipment, *existing_on_salvage]
        delivery_route = await compute_road_route(
            [(cold_hub.lat, cold_hub.lng), *[(s.dest_lat, s.dest_lng) for s in all_salvage_stops]],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        any_fallback = any_fallback or to_pickup.is_fallback or delivery_route.is_fallback
        any_avoided = any_avoided or to_pickup.avoided_hazard or delivery_route.avoided_hazard

        pickup_arrival = q2(_adjust_duration(to_pickup.duration_min, speed_mult))
        ready_to_depart = q2(max(staging_complete_min, pickup_arrival + handoff_min))
        delivery_drive_min = _adjust_duration(delivery_route.duration_min, speed_mult)
        salvage_etas = _proportional_stop_etas(
            (cold_hub.lat, cold_hub.lng), all_salvage_stops, delivery_drive_min, ready_to_depart
        )
        salvage_total_dist = q3(to_pickup.distance_km + delivery_route.distance_km)
        salvage_extra_dist = max(Decimal("0.000"), q3(salvage_total_dist - salvage_baseline_dist))
        total_dist = q3(total_dist + salvage_total_dist)
        extra_dist = q3(extra_dist + salvage_extra_dist)

        salvage_stop_records: list[dict[str, Any]] = []
        for seq, (shp, eta_min) in enumerate(salvage_etas, start=1):
            is_new = shp.tracking_code == priority_shipment.tracking_code
            is_late = eta_min > Decimal(shp.sla_deadline_minutes_from_now)
            if is_new:
                max_eta_min = max(max_eta_min, eta_min)
            if is_late:
                late_count += 1
                sla_penalty_incurred += shp.sla_penalty_idr
                if not is_new:
                    existing_delayed += 1
            assignments_out.append(
                {
                    "tracking_code": shp.tracking_code,
                    "target_type": "FLEET",
                    "target_code": salvage_fleet.code,
                    "new_stop_sequence": seq,
                    "handoff_point_code": cold_hub.code,
                    "is_existing": not is_new,
                }
            )
            rec = {
                "tracking_code": shp.tracking_code,
                "fleet_code": salvage_fleet.code,
                "stop_sequence": seq,
                "is_rescued_cargo": is_new,
                "eta_min": fmt2(eta_min),
                "sla_deadline_min": shp.sla_deadline_minutes_from_now,
                "is_late": is_late,
                "delay_min": fmt2(max(Decimal("0.00"), eta_min - Decimal(shp.sla_deadline_minutes_from_now))),
                "spoiled": False,
            }
            salvage_stop_records.append(rec)
            stop_schedule.append(rec)

        routes_out.append(
            {
                "fleet_code": salvage_fleet.code,
                "role": "PARTIAL_PRIORITY_SALVAGE",
                "handoff_point_code": cold_hub.code,
                "assigned_tracking_codes": [priority_shipment.tracking_code],
                "all_tracking_codes": [s.tracking_code for s in all_salvage_stops],
                "distance_km": fmt3(salvage_total_dist),
                "extra_distance_km": fmt3(salvage_extra_dist),
                "duration_min": fmt2(q2(ready_to_depart + delivery_drive_min)),
                "handoff_complete_min": fmt2(ready_to_depart),
                "geometry": _merge_geometries(to_pickup.geometry, delivery_route.geometry),
                "stop_etas": salvage_stop_records,
                "is_fallback": to_pickup.is_fallback or delivery_route.is_fallback,
                "avoided_hazard": to_pickup.avoided_hazard or delivery_route.avoided_hazard,
            }
        )
        assigned_fleets = [salvage_fleet.code, cold_hub.code]
    else:
        express_route = await compute_road_route(
            [(cold_hub.lat, cold_hub.lng), (priority_shipment.dest_lat, priority_shipment.dest_lng)],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        any_fallback = any_fallback or express_route.is_fallback
        any_avoided = any_avoided or express_route.avoided_hazard
        express_drive_min = _adjust_duration(express_route.duration_min, speed_mult)
        express_eta = q2(staging_complete_min + EXPRESS_DISPATCH_BUFFER_MIN + express_drive_min)
        max_eta_min = max(max_eta_min, express_eta)
        is_late = express_eta > Decimal(priority_shipment.sla_deadline_minutes_from_now)
        if is_late:
            late_count += 1
            sla_penalty_incurred += priority_shipment.sla_penalty_idr

        dispatch_surcharge = PARTIAL_EXPRESS_FEE_IDR
        total_dist = q3(total_dist + express_route.distance_km)
        extra_dist = q3(extra_dist + express_route.distance_km)
        reserve_code = f"HUB-EXPRESS-{cold_hub.code}"

        assignments_out.append(
            {
                "tracking_code": priority_shipment.tracking_code,
                "target_type": "HUB_RESERVE",
                "target_code": reserve_code,
                "new_stop_sequence": 1,
                "handoff_point_code": cold_hub.code,
                "is_existing": False,
            }
        )
        rec = {
            "tracking_code": priority_shipment.tracking_code,
            "fleet_code": reserve_code,
            "stop_sequence": 1,
            "is_rescued_cargo": True,
            "eta_min": fmt2(express_eta),
            "sla_deadline_min": priority_shipment.sla_deadline_minutes_from_now,
            "is_late": is_late,
            "delay_min": fmt2(
                max(Decimal("0.00"), express_eta - Decimal(priority_shipment.sla_deadline_minutes_from_now))
            ),
            "spoiled": False,
        }
        stop_schedule.append(rec)
        routes_out.append(
            {
                "fleet_code": reserve_code,
                "role": "PARTIAL_PRIORITY_SALVAGE",
                "handoff_point_code": cold_hub.code,
                "assigned_tracking_codes": [priority_shipment.tracking_code],
                "all_tracking_codes": [priority_shipment.tracking_code],
                "distance_km": fmt3(express_route.distance_km),
                "extra_distance_km": fmt3(express_route.distance_km),
                "duration_min": fmt2(express_eta),
                "handoff_complete_min": fmt2(staging_complete_min),
                "geometry": express_route.geometry,
                "stop_etas": [rec],
                "is_fallback": express_route.is_fallback,
                "avoided_hazard": express_route.avoided_hazard,
            }
        )
        assigned_fleets = [reserve_code, cold_hub.code]

    # Stage lower-priority remainder safely inside cold storage with proactive delay notice.
    for seq, shp in enumerate(remainder_shipments, start=1):
        onward_min = _estimate_leg_minutes(
            cold_hub.lat, cold_hub.lng, shp.dest_lat, shp.dest_lng, speed_mult
        )
        rem_eta = q2(staging_complete_min + COLD_HUB_REDISPATCH_BUFFER_MIN + onward_min)
        max_eta_min = max(max_eta_min, rem_eta)
        is_late = rem_eta > Decimal(shp.sla_deadline_minutes_from_now)
        if is_late:
            late_count += 1
            sla_penalty_incurred += shp.sla_penalty_idr
        assignments_out.append(
            {
                "tracking_code": shp.tracking_code,
                "target_type": "COLD_HUB",
                "target_code": cold_hub.code,
                "new_stop_sequence": seq,
                "handoff_point_code": cold_hub.code,
                "is_existing": False,
            }
        )
        stop_schedule.append(
            {
                "tracking_code": shp.tracking_code,
                "fleet_code": cold_hub.code,
                "stop_sequence": seq,
                "is_rescued_cargo": True,
                "eta_min": fmt2(rem_eta),
                "sla_deadline_min": shp.sla_deadline_minutes_from_now,
                "is_late": is_late,
                "delay_min": fmt2(max(Decimal("0.00"), rem_eta - Decimal(shp.sla_deadline_minutes_from_now))),
                "spoiled": False,
            }
        )

    extra_fuel_cost = q2(extra_dist * FUEL_RATE_PER_KM + dispatch_surcharge)
    net_saved = q2(total_exposure - sla_penalty_incurred - extra_fuel_cost)
    option: dict[str, Any] = {
        "option_id": option_id,
        "strategy_type": "PARTIAL_PRIORITY_SALVAGE",
        "title": f"Penyelamatan Prioritas + Staging di {cold_hub.name}",
        "summary": (
            f"Mengirim segera batch penalti tertinggi ({priority_shipment.tracking_code}) "
            f"melalui jalur bypass dan mengamankan sisa muatan di {cold_hub.code}."
        ),
        "handoff_point_code": cold_hub.code,
        "handoff_point_name": cold_hub.name,
        "handoff_duration_min": int(handoff_min),
        "assigned_fleets": assigned_fleets,
        "assignments": assignments_out,
        "routes": routes_out,
        "stop_schedule": stop_schedule,
        "estimated_handoff_complete_min": fmt2(staging_complete_min),
        "estimated_total_min": fmt2(max_eta_min),
        "distance_km": fmt3(total_dist),
        "extra_distance_km": fmt3(extra_dist),
        "extra_fuel_cost_idr": fmt2(extra_fuel_cost),
        "spoilage_loss_idr": "0.00",
        "sla_penalty_incurred_idr": fmt2(sla_penalty_incurred),
        "total_exposure_idr": fmt2(total_exposure),
        "net_rupiah_saved_idr": fmt2(net_saved),
        "late_shipments_count": late_count,
        "existing_shipments_delayed": existing_delayed,
        "is_fallback": any_fallback,
        "avoided_hazard": any_avoided,
        "driver_instructions": "",
        "client_notice_draft": "",
    }
    return option, any_fallback


async def solve_cold_hub_emergency_staging(
    ctx: ToolContext,
    *,
    disrupted_fleet_code: str,
    cold_hub_code: str,
    effective_speed_multiplier: float = 1.0,
    partial_salvage_fleet_code: str | None = None,
) -> ToolExecutionOutcome:
    """Tool 6: Cold-Hub staging (primary adaptive branch generating 2 plans, or secondary Plan B)."""
    from app.tools.registry import ToolExecutionOutcome

    speed_mult = _validate_speed_multiplier(effective_speed_multiplier)
    disrupted = await get_fleet_by_code(
        ctx.session, ctx.workspace_id, disrupted_fleet_code.strip().upper()
    )
    if disrupted is None:
        raise ValueError(f"Disrupted fleet {disrupted_fleet_code!r} not found.")

    cold_hub = await _load_handoff_by_code(ctx, cold_hub_code)
    if cold_hub.point_type != "COLD_HUB":
        raise ValueError(
            f"Node {cold_hub.code} has point_type={cold_hub.point_type}; COLD_HUB required."
        )

    disrupted_shipments = await _load_active_shipments(ctx, disrupted.id)
    if not disrupted_shipments:
        raise ValueError(f"No active shipments found on {disrupted.code}.")

    total_weight = sum((s.weight_kg for s in disrupted_shipments), Decimal("0.00"))
    if cold_hub.cold_storage_capacity_kg < total_weight:
        raise ValueError(
            f"Cold-Hub {cold_hub.code} capacity ({fmt2(cold_hub.cold_storage_capacity_kg)} kg) "
            f"is insufficient for {fmt2(total_weight)} kg."
        )

    total_exposure = sum(
        (s.cargo_value_idr + s.sla_penalty_idr for s in disrupted_shipments),
        Decimal("0.00"),
    )

    # Adaptive primary branch (Scenario 2): split-load was skipped, generate PLAN_A + PLAN_B.
    if len(ctx.collected_options) == 0:
        plan_a, fb_a = await _build_full_staging_option(
            ctx,
            option_id="PLAN_A",
            strategy_type="COLD_HUB_EMERGENCY_STAGING",
            disrupted=disrupted,
            cold_hub=cold_hub,
            disrupted_shipments=disrupted_shipments,
            speed_mult=speed_mult,
            total_exposure=total_exposure,
        )
        plan_b, fb_b = await _build_partial_salvage_option(
            ctx,
            option_id="PLAN_B",
            disrupted=disrupted,
            cold_hub=cold_hub,
            disrupted_shipments=disrupted_shipments,
            speed_mult=speed_mult,
            total_exposure=total_exposure,
            partial_salvage_fleet_code=partial_salvage_fleet_code,
        )
        ctx.collected_options.extend([plan_a, plan_b])
        any_fallback = fb_a or fb_b
        return ToolExecutionOutcome(
            data={
                "is_adaptive_branch": True,
                "primary_plan": plan_a,
                "secondary_plan": plan_b,
                "plans_generated": [plan_a, plan_b],
            },
            is_fallback=any_fallback,
            is_adaptive_branch=True,
            summary=(
                f"ADAPTIVE_BRANCH: generated PLAN_A (COLD_HUB_EMERGENCY_STAGING at {cold_hub.code}) "
                f"and PLAN_B (PARTIAL_PRIORITY_SALVAGE); spoilage Rp 0.00."
            ),
        )

    # Secondary fuel-saving option alongside an existing PLAN_A (Scenario 1).
    option_id = _next_option_id(ctx)
    plan, is_fb = await _build_full_staging_option(
        ctx,
        option_id=option_id,
        strategy_type="COLD_HUB_STAGING",
        disrupted=disrupted,
        cold_hub=cold_hub,
        disrupted_shipments=disrupted_shipments,
        speed_mult=speed_mult,
        total_exposure=total_exposure,
    )
    ctx.collected_options.append(plan)
    return ToolExecutionOutcome(
        data=plan,
        is_fallback=is_fb,
        is_adaptive_branch=False,
        summary=(
            f"{option_id} COLD_HUB_STAGING at {cold_hub.code}: "
            f"fuel Rp {plan['extra_fuel_cost_idr']}, late={plan['late_shipments_count']}."
        ),
    )


async def solve_surge_order_absorption(
    ctx: ToolContext,
    *,
    surge_tracking_code: str,
    candidate_fleet_codes: list[str],
    effective_speed_multiplier: float = 1.0,
) -> ToolExecutionOutcome:
    """Tool 7: Multi-stop insertion evaluator for unassigned priority surge orders."""
    from app.tools.registry import ToolExecutionOutcome

    speed_mult = _validate_speed_multiplier(effective_speed_multiplier)
    surge = (
        await ctx.session.execute(
            select(Shipment).where(
                Shipment.workspace_id == ctx.workspace_id,
                Shipment.tracking_code == surge_tracking_code.strip().upper(),
            )
        )
    ).scalar_one_or_none()
    if surge is None:
        raise ValueError(f"Surge shipment {surge_tracking_code!r} not found.")

    pickup_hub: HandoffPoint | None = None
    if surge.pickup_handoff_id is not None:
        pickup_hub = (
            await ctx.session.execute(
                select(HandoffPoint).where(
                    HandoffPoint.workspace_id == ctx.workspace_id,
                    HandoffPoint.id == surge.pickup_handoff_id,
                )
            )
        ).scalar_one_or_none()
    if pickup_hub is None:
        pickup_hub = await _load_handoff_by_code(ctx, "CH-DPK")

    handoff_min = Decimal(pickup_hub.handoff_duration_min or DEFAULT_HANDOFF_MIN)
    total_exposure = q2(surge.cargo_value_idr + surge.sla_penalty_idr)
    hazard_polygon = ctx.incident.hazard_polygon_geojson

    deduped_codes = list(
        dict.fromkeys(c.strip().upper() for c in candidate_fleet_codes if c and c.strip())
    )
    rejected: list[dict[str, str]] = []
    evaluated: list[tuple[tuple[Any, ...], dict[str, Any], bool]] = []

    for code in deduped_codes:
        flt = await get_fleet_by_code(ctx.session, ctx.workspace_id, code)
        if flt is None:
            rejected.append({"fleet_code": code, "reason": "not_found"})
            continue
        if flt.status == "DISRUPTED":
            rejected.append({"fleet_code": code, "reason": "disrupted"})
            continue
        if not is_zone_compatible(surge.temp_zone, flt.temp_zone):
            rejected.append({"fleet_code": code, "reason": "incompatible_temp_zone"})
            continue
        free_cap = max(Decimal("0.00"), flt.capacity_kg - flt.used_load_kg)
        if free_cap < surge.weight_kg:
            rejected.append({"fleet_code": code, "reason": "insufficient_capacity"})
            continue

        existing = await _load_active_shipments(ctx, flt.id)
        all_stops = [surge, *existing]

        baseline_dist = Decimal("0.000")
        any_fb = False
        any_avoided = False
        if existing:
            base_route = await compute_road_route(
                [(flt.lat, flt.lng), *[(s.dest_lat, s.dest_lng) for s in existing]],
                hazard_polygon=hazard_polygon,
                client=ctx.http_client,
            )
            baseline_dist = base_route.distance_km
            any_fb = any_fb or base_route.is_fallback

        to_pickup = await compute_road_route(
            [(flt.lat, flt.lng), (pickup_hub.lat, pickup_hub.lng)],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        delivery_route = await compute_road_route(
            [(pickup_hub.lat, pickup_hub.lng), *[(s.dest_lat, s.dest_lng) for s in all_stops]],
            hazard_polygon=hazard_polygon,
            client=ctx.http_client,
        )
        any_fb = any_fb or to_pickup.is_fallback or delivery_route.is_fallback
        any_avoided = any_avoided or to_pickup.avoided_hazard or delivery_route.avoided_hazard

        pickup_complete_min = q2(_adjust_duration(to_pickup.duration_min, speed_mult) + handoff_min)
        delivery_drive_min = _adjust_duration(delivery_route.duration_min, speed_mult)
        total_dist = q3(to_pickup.distance_km + delivery_route.distance_km)
        extra_dist = max(Decimal("0.000"), q3(total_dist - baseline_dist))
        extra_fuel = q2(extra_dist * FUEL_RATE_PER_KM)

        etas = _proportional_stop_etas(
            (pickup_hub.lat, pickup_hub.lng), all_stops, delivery_drive_min, pickup_complete_min
        )
        late_count = 0
        existing_delayed = 0
        sla_penalty_incurred = Decimal("0.00")
        surge_eta = pickup_complete_min
        stop_schedule: list[dict[str, Any]] = []
        assignments_out: list[dict[str, Any]] = []

        for seq, (shp, eta_min) in enumerate(etas, start=1):
            is_surge = shp.tracking_code == surge.tracking_code
            is_late = eta_min > Decimal(shp.sla_deadline_minutes_from_now)
            if is_surge:
                surge_eta = eta_min
            if is_late:
                late_count += 1
                sla_penalty_incurred += shp.sla_penalty_idr
                if not is_surge:
                    existing_delayed += 1
            assignments_out.append(
                {
                    "tracking_code": shp.tracking_code,
                    "target_type": "FLEET",
                    "target_code": flt.code,
                    "new_stop_sequence": seq,
                    "handoff_point_code": pickup_hub.code,
                    "is_existing": not is_surge,
                }
            )
            stop_schedule.append(
                {
                    "tracking_code": shp.tracking_code,
                    "fleet_code": flt.code,
                    "stop_sequence": seq,
                    "is_rescued_cargo": is_surge,
                    "eta_min": fmt2(eta_min),
                    "sla_deadline_min": shp.sla_deadline_minutes_from_now,
                    "is_late": is_late,
                    "delay_min": fmt2(max(Decimal("0.00"), eta_min - Decimal(shp.sla_deadline_minutes_from_now))),
                    "spoiled": False,
                }
            )

        net_saved = q2(total_exposure - sla_penalty_incurred - extra_fuel)
        option_data: dict[str, Any] = {
            "option_id": "",
            "strategy_type": "IN_ROUTE_SURGE_ABSORPTION",
            "title": f"Sisip Rute Darurat ke {flt.code}",
            "summary": (
                f"Menyisipkan pickup {pickup_hub.code} dan pengantaran {surge.tracking_code} "
                f"ke rute aktif {flt.code} ({existing_delayed} muatan eksisting terdampak)."
            ),
            "handoff_point_code": pickup_hub.code,
            "handoff_point_name": pickup_hub.name,
            "handoff_duration_min": int(handoff_min),
            "assigned_fleets": [flt.code],
            "assignments": assignments_out,
            "routes": [
                {
                    "fleet_code": flt.code,
                    "role": "IN_ROUTE_SURGE_ABSORPTION",
                    "handoff_point_code": pickup_hub.code,
                    "assigned_tracking_codes": [surge.tracking_code],
                    "all_tracking_codes": [s.tracking_code for s in all_stops],
                    "distance_km": fmt3(total_dist),
                    "extra_distance_km": fmt3(extra_dist),
                    "duration_min": fmt2(q2(pickup_complete_min + delivery_drive_min)),
                    "handoff_complete_min": fmt2(pickup_complete_min),
                    "geometry": _merge_geometries(to_pickup.geometry, delivery_route.geometry),
                    "stop_etas": stop_schedule,
                    "is_fallback": to_pickup.is_fallback or delivery_route.is_fallback,
                    "avoided_hazard": any_avoided,
                }
            ],
            "stop_schedule": stop_schedule,
            "estimated_handoff_complete_min": fmt2(pickup_complete_min),
            "estimated_total_min": fmt2(surge_eta),
            "distance_km": fmt3(total_dist),
            "extra_distance_km": fmt3(extra_dist),
            "extra_fuel_cost_idr": fmt2(extra_fuel),
            "spoilage_loss_idr": "0.00",
            "sla_penalty_incurred_idr": fmt2(sla_penalty_incurred),
            "total_exposure_idr": fmt2(total_exposure),
            "net_rupiah_saved_idr": fmt2(net_saved),
            "late_shipments_count": late_count,
            "existing_shipments_delayed": existing_delayed,
            "is_fallback": any_fb,
            "avoided_hazard": any_avoided,
            "driver_instructions": "",
            "client_notice_draft": "",
        }
        rank_key = (late_count, existing_delayed, sla_penalty_incurred, extra_fuel, flt.code)
        evaluated.append((rank_key, option_data, any_fb))

    evaluated.sort(key=lambda item: item[0])

    # Always compute DEDICATED_HUB_RESERVE so dispatchers keep a zero-ripple,
    # hub-backed fallback option even when >= 2 active fleets pass capacity/zone gates.
    reserve_route = await compute_road_route(
        [(pickup_hub.lat, pickup_hub.lng), (surge.dest_lat, surge.dest_lng)],
        hazard_polygon=hazard_polygon,
        client=ctx.http_client,
    )
    reserve_drive_min = _adjust_duration(reserve_route.duration_min, speed_mult)
    reserve_eta = q2(handoff_min + reserve_drive_min)
    reserve_late = 1 if reserve_eta > Decimal(surge.sla_deadline_minutes_from_now) else 0
    reserve_penalty = surge.sla_penalty_idr if reserve_late else Decimal("0.00")
    reserve_cost = q2(
        reserve_route.distance_km * FUEL_RATE_PER_KM + DEDICATED_RESERVE_DISPATCH_FEE_IDR
    )
    reserve_saved = q2(total_exposure - reserve_penalty - reserve_cost)
    reserve_code = f"HUB-RESERVE-{pickup_hub.code}"

    reserve_stop = {
        "tracking_code": surge.tracking_code,
        "fleet_code": reserve_code,
        "stop_sequence": 1,
        "is_rescued_cargo": True,
        "eta_min": fmt2(reserve_eta),
        "sla_deadline_min": surge.sla_deadline_minutes_from_now,
        "is_late": bool(reserve_late),
        "delay_min": fmt2(
            max(Decimal("0.00"), reserve_eta - Decimal(surge.sla_deadline_minutes_from_now))
        ),
        "spoiled": False,
    }
    reserve_summary_tail = (
        f"tanpa mengubah rute {evaluated[0][1]['assigned_fleets'][0]} (0 detour armada aktif)."
        if evaluated
        else "karena tidak ada armada aktif yang memenuhi syarat (0 detour armada aktif)."
    )
    reserve_plan: dict[str, Any] = {
        "option_id": "",
        "strategy_type": "DEDICATED_HUB_RESERVE",
        "title": f"Armada Cadangan Khusus dari {pickup_hub.name}",
        "summary": f"Menurunkan unit cadangan khusus dari {pickup_hub.code} {reserve_summary_tail}",
        "handoff_point_code": pickup_hub.code,
        "handoff_point_name": pickup_hub.name,
        "handoff_duration_min": int(handoff_min),
        "assigned_fleets": [reserve_code],
        "assignments": [
            {
                "tracking_code": surge.tracking_code,
                "target_type": "HUB_RESERVE",
                "target_code": reserve_code,
                "new_stop_sequence": 1,
                "handoff_point_code": pickup_hub.code,
                "is_existing": False,
            }
        ],
        "routes": [
            {
                "fleet_code": reserve_code,
                "role": "DEDICATED_HUB_RESERVE",
                "handoff_point_code": pickup_hub.code,
                "assigned_tracking_codes": [surge.tracking_code],
                "all_tracking_codes": [surge.tracking_code],
                "distance_km": fmt3(reserve_route.distance_km),
                "extra_distance_km": fmt3(reserve_route.distance_km),
                "duration_min": fmt2(reserve_eta),
                "handoff_complete_min": fmt2(handoff_min),
                "geometry": reserve_route.geometry,
                "stop_etas": [reserve_stop],
                "is_fallback": reserve_route.is_fallback,
                "avoided_hazard": reserve_route.avoided_hazard,
            }
        ],
        "stop_schedule": [reserve_stop],
        "estimated_handoff_complete_min": fmt2(handoff_min),
        "estimated_total_min": fmt2(reserve_eta),
        "distance_km": fmt3(reserve_route.distance_km),
        "extra_distance_km": fmt3(reserve_route.distance_km),
        "extra_fuel_cost_idr": fmt2(reserve_cost),
        "spoilage_loss_idr": "0.00",
        "sla_penalty_incurred_idr": fmt2(reserve_penalty),
        "total_exposure_idr": fmt2(total_exposure),
        "net_rupiah_saved_idr": fmt2(reserve_saved),
        "late_shipments_count": reserve_late,
        "existing_shipments_delayed": 0,
        "is_fallback": reserve_route.is_fallback,
        "avoided_hazard": reserve_route.avoided_hazard,
        "driver_instructions": "",
        "client_notice_draft": "",
    }

    alternative_active_candidates: list[dict[str, Any]] = []
    if evaluated:
        _, plan_a, fb_a = evaluated[0]
        primary_id = _next_option_id(ctx)
        plan_a["option_id"] = primary_id
        ctx.collected_options.append(plan_a)

        secondary_id = _next_option_id(ctx)
        reserve_plan["option_id"] = secondary_id
        plan_b = reserve_plan
        ctx.collected_options.append(plan_b)

        for alt_idx, (_, alt_opt, _) in enumerate(evaluated[1:], start=1):
            alt_copy = dict(alt_opt)
            alt_copy["option_id"] = f"ALT_{alt_idx}"
            alternative_active_candidates.append(alt_copy)

        plans_generated = [plan_a, plan_b]
        recommended_plan = min(
            plans_generated,
            key=lambda opt: (
                int(opt["late_shipments_count"]),
                int(opt["existing_shipments_delayed"]),
                -Decimal(str(opt["net_rupiah_saved_idr"])),
                opt["option_id"],
            ),
        )
        recommended_id = recommended_plan["option_id"]
        any_fallback = fb_a or reserve_route.is_fallback
        summary = (
            f"Generated {primary_id} (IN_ROUTE_SURGE_ABSORPTION on {plan_a['assigned_fleets'][0]}, "
            f"ripple={plan_a['existing_shipments_delayed']}, late={plan_a['late_shipments_count']}) "
            f"and {secondary_id} (DEDICATED_HUB_RESERVE, late={plan_b['late_shipments_count']}); "
            f"recommended={recommended_id}, alternatives={len(alternative_active_candidates)}."
        )
    else:
        primary_id = _next_option_id(ctx)
        reserve_plan["option_id"] = primary_id
        plan_a = reserve_plan
        plan_b = None
        ctx.collected_options.append(plan_a)
        plans_generated = [plan_a]
        recommended_id = primary_id
        any_fallback = reserve_route.is_fallback
        summary = (
            f"No active fleet qualified for {surge.tracking_code}; generated {primary_id} "
            f"(DEDICATED_HUB_RESERVE, late={plan_a['late_shipments_count']})."
        )

    return ToolExecutionOutcome(
        data={
            "primary_plan": plan_a,
            "secondary_plan": plan_b,
            "plans_generated": plans_generated,
            "recommended_option_id": recommended_id,
            "alternative_active_candidates": alternative_active_candidates,
            "rejected_candidates": rejected,
        },
        is_fallback=any_fallback,
        summary=summary,
    )
