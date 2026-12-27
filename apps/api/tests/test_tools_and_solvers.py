from decimal import Decimal
import json
from typing import Any
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.external.gazetteer import BEKASI_FLOOD_POLYGON, haversine_km, polyline_intersects_polygon
from app.external.weather import clear_weather_cache
from app.models import AgentRun, Fleet, Incident, Shipment
from app.seed import ensure_workspace_seeded, get_fleet_by_code
from app.tools import (
    TOOL_DEFINITIONS,
    ToolContext,
    ToolExecutionOutcome,
    execute_tool,
    is_zone_compatible,
)


@pytest.fixture(autouse=True)
def _reset_weather_cache() -> Any:
    clear_weather_cache()
    yield
    clear_weather_cache()


def _mock_client(
    *,
    temp: float = 30.0,
    rain: float = 0.0,
    precipitation: float = 0.0,
    wind: float = 10.0,
    weather_code: int = 1,
    osrm_speed_kmh: float = 48.0,
    osrm_fail: bool = False,
    weather_fail: bool = False,
) -> httpx.AsyncClient:
    """Mock Open-Meteo and OSRM deterministically with zero live network calls."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.open-meteo.com" in url:
            if weather_fail:
                raise httpx.ReadTimeout("open-meteo timeout", request=request)
            return httpx.Response(
                200,
                json={
                    "current": {
                        "time": "2026-12-26T10:00",
                        "temperature_2m": temp,
                        "precipitation": precipitation,
                        "rain": rain,
                        "wind_speed_10m": wind,
                        "weather_code": weather_code,
                    }
                },
            )

        if "router.project-osrm.org" in url:
            if osrm_fail:
                return httpx.Response(503, text="osrm unavailable")
            raw_coords = url.split("/driving/")[1].split("?")[0]
            pairs = []
            for part in raw_coords.split(";"):
                lng_s, lat_s = part.split(",")
                pairs.append([float(lng_s), float(lat_s)])

            # Compute deterministic distance & duration proportional to coordinate spans.
            from app.external.gazetteer import haversine_km

            dist_km = Decimal("0.000")
            for idx in range(len(pairs) - 1):
                dist_km += haversine_km(
                    pairs[idx][1], pairs[idx][0], pairs[idx + 1][1], pairs[idx + 1][0]
                )
            road_km = dist_km * Decimal("1.30")
            duration_s = float((road_km / Decimal(str(osrm_speed_kmh))) * Decimal("3600"))
            return httpx.Response(
                200,
                json={
                    "code": "Ok",
                    "routes": [
                        {
                            "distance": float(road_km * Decimal("1000")),
                            "duration": duration_s,
                            "geometry": {"type": "LineString", "coordinates": pairs},
                        }
                    ],
                },
            )

        return httpx.Response(404, text=f"unexpected url: {url}")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _create_run_context(
    session: AsyncSession,
    workspace_id: str,
    *,
    incident_type: str,
    raw_report_text: str,
    lat: float,
    lng: float,
    scenario_key: str | None = None,
    disrupted_fleet_code: str | None = None,
    surge_tracking_code: str | None = None,
    hazard_polygon_geojson: dict[str, Any] | None = None,
    hazard_speed_override: Decimal | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> ToolContext:
    await ensure_workspace_seeded(session, workspace_id)

    disrupted_fleet_id: uuid.UUID | None = None
    if disrupted_fleet_code:
        fleet = await get_fleet_by_code(session, workspace_id, disrupted_fleet_code)
        assert fleet is not None
        disrupted_fleet_id = fleet.id

    surge_shipment_id: uuid.UUID | None = None
    if surge_tracking_code:
        shp = (
            await session.execute(
                select(Shipment).where(
                    Shipment.workspace_id == workspace_id,
                    Shipment.tracking_code == surge_tracking_code,
                )
            )
        ).scalar_one()
        surge_shipment_id = shp.id

    incident = Incident(
        workspace_id=workspace_id,
        scenario_key=scenario_key,
        raw_report_text=raw_report_text,
        disrupted_fleet_id=disrupted_fleet_id,
        surge_shipment_id=surge_shipment_id,
        incident_type=incident_type,
        hazard_polygon_geojson=hazard_polygon_geojson,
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

    return ToolContext(
        session=session,
        workspace_id=workspace_id,
        run_id=run.id,
        incident=incident,
        http_client=http_client,
    )


def _assert_json_serializable(obj: Any) -> None:
    json.dumps(obj)


# ---------------------------------------------------------------------------
# Tool definitions & thermal compatibility matrix
# ---------------------------------------------------------------------------


def test_tool_definitions_expose_all_8_canonical_tools() -> None:
    assert len(TOOL_DEFINITIONS) == 8
    names = [t["name"] for t in TOOL_DEFINITIONS]
    assert names == [
        "resolve_incident_context",
        "fetch_live_weather_risk",
        "inspect_cargo_and_thermal_exposure",
        "find_rescue_candidates_and_safe_handoffs",
        "solve_split_load_rescue",
        "solve_cold_hub_emergency_staging",
        "solve_surge_order_absorption",
        "request_hitl_dispatch_gate",
    ]
    for tool_def in TOOL_DEFINITIONS:
        assert isinstance(tool_def["description"], str) and tool_def["description"].strip()
        assert tool_def["parameters"]["type"] == "object"
        assert "properties" in tool_def["parameters"]


@pytest.mark.parametrize(
    ("cargo_zone", "target_zone", "expected"),
    [
        ("FROZEN", "FROZEN", True),
        ("FROZEN", "DUAL_ZONE", True),
        ("FROZEN", "CHILLED", False),
        ("FROZEN", "AMBIENT", False),
        ("CHILLED", "CHILLED", True),
        ("CHILLED", "DUAL_ZONE", True),
        ("CHILLED", "FROZEN", False),
        ("CHILLED", "AMBIENT", False),
        ("AMBIENT", "FROZEN", True),
        ("AMBIENT", "CHILLED", True),
        ("AMBIENT", "DUAL_ZONE", True),
        ("AMBIENT", "AMBIENT", True),
        ("frozen", "dual_zone", True),
        ("UNKNOWN", "DUAL_ZONE", False),
        ("CHILLED", "UNKNOWN", False),
    ],
)
def test_thermal_compatibility_matrix(
    cargo_zone: str, target_zone: str, expected: bool
) -> None:
    assert is_zone_compatible(cargo_zone, target_zone) is expected


async def test_unknown_tool_name_raises_value_error(db_session: AsyncSession) -> None:
    ctx = await _create_run_context(
        db_session,
        "ws-unknown-tool",
        incident_type="BREAKDOWN_THERMAL",
        raw_report_text="Test",
        lat=-6.3650,
        lng=106.8950,
        disrupted_fleet_code="TRK-04",
    )
    with pytest.raises(ValueError, match="Unknown tool"):
        await execute_tool(ctx, "nonexistent_tool", {})


# ---------------------------------------------------------------------------
# Scenario 1: BREAKDOWN_THERMAL (TRK-04 @ KM 19 Jagorawi)
# ---------------------------------------------------------------------------


async def test_scenario_1_thermal_breakdown_exact_math_and_split_load(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=30.0, osrm_speed_kmh=48.0) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-scn-1",
            incident_type="BREAKDOWN_THERMAL",
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 kompresor mati di KM 19 Tol Jagorawi",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )

        # Tool 1: resolve_incident_context
        t1 = await execute_tool(
            ctx,
            "resolve_incident_context",
            {"incident_type": "BREAKDOWN_THERMAL", "fleet_code": "TRK-04"},
        )
        assert isinstance(t1, ToolExecutionOutcome)
        _assert_json_serializable(t1.data)
        assert t1.data["fleet"]["code"] == "TRK-04"
        assert t1.data["fleet"]["status"] == "DISRUPTED"
        assert t1.data["is_synthesized_cargo"] is False
        assert {s["tracking_code"] for s in t1.data["shipments"]} == {
            "SHP-JGR-401",
            "SHP-JGR-402",
        }
        assert all(s["status"] == "AT_RISK" for s in t1.data["shipments"])

        # Tool 2: fetch_live_weather_risk
        t2 = await execute_tool(
            ctx,
            "fetch_live_weather_risk",
            {"lat": -6.3650, "lng": 106.8950},
        )
        _assert_json_serializable(t2.data)
        assert t2.is_fallback is False
        assert t2.data["ambient_temp_c"] == "30.00"
        assert t2.data["effective_speed_multiplier"] == "1.00"
        assert t2.data["hazard_overlay_active"] is False
        assert ctx.weather_snapshot == t2.data

        # Tool 3: inspect_cargo_and_thermal_exposure
        t3 = await execute_tool(
            ctx,
            "inspect_cargo_and_thermal_exposure",
            {
                "fleet_code": "TRK-04",
                "ambient_temp_c": 30.0,
                "is_thermal_failure": True,
            },
        )
        _assert_json_serializable(t3.data)
        assert t3.data["total_cargo_value_idr"] == "10000000.00"
        assert t3.data["total_sla_penalty_idr"] == "4200000.00"
        assert t3.data["total_exposure_idr"] == "14200000.00"
        by_code = {s["tracking_code"]: s for s in t3.data["shipments"]}
        frozen_min = Decimal(by_code["SHP-JGR-401"]["minutes_to_spoilage"])
        chilled_min = Decimal(by_code["SHP-JGR-402"]["minutes_to_spoilage"])
        assert frozen_min == Decimal("35.00")
        assert chilled_min == Decimal("32.50")
        assert Decimal("30.00") <= frozen_min <= Decimal("40.00")
        assert Decimal("30.00") <= chilled_min <= Decimal("40.00")

        # Tool 4: find_rescue_candidates_and_safe_handoffs
        t4 = await execute_tool(
            ctx,
            "find_rescue_candidates_and_safe_handoffs",
            {
                "lat": -6.3650,
                "lng": 106.8950,
                "required_temp_zones": ["FROZEN", "CHILLED"],
                "total_weight_kg": 280.0,
                "search_radius_km": 18.0,
            },
        )
        _assert_json_serializable(t4.data)
        assert t4.data["split_load_feasible"] is True
        assert t4.data["recommended_solver_branch"] == "solve_split_load_rescue"
        assert t4.is_adaptive_branch is False
        hp_codes = {hp["code"] for hp in t4.data["handoff_points"]}
        assert "RA-KM21" in hp_codes
        assert "CH-CBR" in hp_codes
        fleet_codes = {f["code"] for f in t4.data["compatible_fleets"]}
        assert {"TRK-02", "TRK-05"}.issubset(fleet_codes)

        # Tool 5: solve_split_load_rescue (PLAN_A)
        t5 = await execute_tool(
            ctx,
            "solve_split_load_rescue",
            {
                "disrupted_fleet_code": "TRK-04",
                "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                "handoff_point_code": "RA-KM21",
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t5.data)
        plan_a = t5.data
        assert plan_a["option_id"] == "PLAN_A"
        assert plan_a["strategy_type"] == "SPLIT_LOAD_RESCUE"
        assert plan_a["handoff_point_code"] == "RA-KM21"
        assert plan_a["handoff_duration_min"] == 15
        assert plan_a["spoilage_loss_idr"] == "0.00"
        assert plan_a["late_shipments_count"] == 0
        assert plan_a["existing_shipments_delayed"] == 0
        assert Decimal(plan_a["net_rupiah_saved_idr"]) > Decimal("13500000.00")
        assert len(plan_a["routes"]) == 2
        for route in plan_a["routes"]:
            assert route["geometry"]["type"] == "LineString"
            assert len(route["geometry"]["coordinates"]) >= 2

        # Tool 6 secondary fuel-saving option alongside existing PLAN_A -> PLAN_B
        t6 = await execute_tool(
            ctx,
            "solve_cold_hub_emergency_staging",
            {
                "disrupted_fleet_code": "TRK-04",
                "cold_hub_code": "CH-CBR",
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t6.data)
        assert t6.is_adaptive_branch is False
        plan_b = t6.data
        assert plan_b["option_id"] == "PLAN_B"
        assert plan_b["strategy_type"] == "COLD_HUB_STAGING"
        assert plan_b["spoilage_loss_idr"] == "0.00"
        assert Decimal(plan_b["extra_fuel_cost_idr"]) < Decimal(plan_a["extra_fuel_cost_idr"])
        assert plan_b["late_shipments_count"] == 1
        assert len(ctx.collected_options) == 2

        # Verify Tool 5 rejects incompatible thermal zone cleanly
        with pytest.raises(ValueError, match="compatible|thermal"):
            await execute_tool(
                ctx,
                "solve_split_load_rescue",
                {
                    "disrupted_fleet_code": "TRK-04",
                    "candidate_fleet_codes": ["TRK-01"],
                    "handoff_point_code": "RA-KM21",
                    "effective_speed_multiplier": 1.0,
                },
            )


async def test_scenario_1_weather_fallback_sets_flag(db_session: AsyncSession) -> None:
    async with _mock_client(weather_fail=True) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-weather-fb",
            incident_type="BREAKDOWN_THERMAL",
            raw_report_text="TRK-04 mogok",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )
        t2 = await execute_tool(
            ctx,
            "fetch_live_weather_risk",
            {"lat": -6.3650, "lng": 106.8950},
        )
        assert t2.is_fallback is True
        assert t2.data["is_fallback"] is True


# ---------------------------------------------------------------------------
# Scenario 2: WEATHER_FLOOD (TRK-03 @ Bekasi flood polygon, adaptive branch)
# ---------------------------------------------------------------------------


async def test_scenario_2_flood_adaptive_cold_hub_staging_two_plans(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=28.5, rain=0.0, osrm_fail=True) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-scn-2",
            incident_type="WEATHER_FLOOD",
            scenario_key="weather_flood",
            raw_report_text="Banjir tinggi di ruas Tol Bekasi-Cikarang menghambat TRK-03",
            lat=-6.2650,
            lng=107.1250,
            disrupted_fleet_code="TRK-03",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.58"),
            http_client=client,
        )

        # Tool 2 merges incident hazard_speed_override with dry live weather
        t2 = await execute_tool(
            ctx,
            "fetch_live_weather_risk",
            {"lat": -6.2650, "lng": 107.1250},
        )
        assert t2.data["speed_multiplier"] == "0.58"
        assert t2.data["live_speed_multiplier"] == "1.00"
        assert t2.data["effective_speed_multiplier"] == "0.58"
        assert t2.data["hazard_overlay_active"] is True

        # Tool 3 refrigeration intact -> minutes_to_spoilage is None
        t3 = await execute_tool(
            ctx,
            "inspect_cargo_and_thermal_exposure",
            {"fleet_code": "TRK-03", "ambient_temp_c": 28.5, "is_thermal_failure": False},
        )
        assert all(s["minutes_to_spoilage"] is None for s in t3.data["shipments"])
        assert t3.data["total_exposure_idr"] == "11200000.00"

        # Seeded TRK-03 lies strictly outside the flood polygon while RA-KM19 is inside,
        # CH-BKS is <=18 km across the flood zone, and TRK-04/TRK-05 stay >18 km away.
        trk03 = await get_fleet_by_code(db_session, "ws-scn-2", "TRK-03")
        trk04 = await get_fleet_by_code(db_session, "ws-scn-2", "TRK-04")
        trk05 = await get_fleet_by_code(db_session, "ws-scn-2", "TRK-05")
        assert trk03 is not None and trk04 is not None and trk05 is not None
        assert polyline_intersects_polygon([[trk03.lng, trk03.lat]], BEKASI_FLOOD_POLYGON) is False
        assert polyline_intersects_polygon([[107.0420, -6.2690]], BEKASI_FLOOD_POLYGON) is True
        assert haversine_km(trk03.lat, trk03.lng, -6.2415, 106.9924) <= Decimal("18.000")
        assert haversine_km(trk03.lat, trk03.lng, trk04.lat, trk04.lng) > Decimal("18.000")
        assert haversine_km(trk03.lat, trk03.lng, trk05.lat, trk05.lng) > Decimal("18.000")

        # Tool 4 detects TRK-06 only has 40 kg free -> split_load_feasible == False
        t4 = await execute_tool(
            ctx,
            "find_rescue_candidates_and_safe_handoffs",
            {
                "lat": -6.2650,
                "lng": 107.1250,
                "required_temp_zones": ["CHILLED"],
                "total_weight_kg": 180.0,
                "search_radius_km": 18.0,
            },
        )
        assert t4.data["split_load_feasible"] is False
        assert t4.data["recommended_solver_branch"] == "solve_cold_hub_emergency_staging"
        assert any(hp["code"] == "CH-BKS" for hp in t4.data["cold_hubs"])

        # Tool 6 called with empty collected_options -> adaptive branch generating 2 plans
        t6 = await execute_tool(
            ctx,
            "solve_cold_hub_emergency_staging",
            {
                "disrupted_fleet_code": "TRK-03",
                "cold_hub_code": "CH-BKS",
                "effective_speed_multiplier": 0.58,
            },
        )
        _assert_json_serializable(t6.data)
        assert t6.is_adaptive_branch is True
        assert t6.is_fallback is True
        assert len(ctx.collected_options) == 2

        plan_a, plan_b = ctx.collected_options
        assert plan_a["option_id"] == "PLAN_A"
        assert plan_a["strategy_type"] == "COLD_HUB_EMERGENCY_STAGING"
        assert plan_a["spoilage_loss_idr"] == "0.00"
        assert plan_b["option_id"] == "PLAN_B"
        assert plan_b["strategy_type"] == "PARTIAL_PRIORITY_SALVAGE"
        assert plan_b["spoilage_loss_idr"] == "0.00"
        assert plan_a["routes"][0]["handoff_point_code"] == "CH-BKS"

        # Non-flood-interior leg from CH-BKS to Cikarang destination in Plan B avoids flood polygon
        # when routed with hazard_polygon.
        for route in plan_b["routes"]:
            coords = route["geometry"]["coordinates"]
            start_lng_lat = coords[0]
            if not polyline_intersects_polygon([start_lng_lat], BEKASI_FLOOD_POLYGON):
                assert polyline_intersects_polygon(coords, BEKASI_FLOOD_POLYGON) is False


async def test_scenario_2_live_osrm_bypass_succeeds_not_fallback(
    db_session: AsyncSession,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "open-meteo" in url:
            return httpx.Response(
                200,
                json={
                    "current": {
                        "time": "2026-12-26T10:00",
                        "temperature_2m": 28.5,
                        "precipitation": 0.0,
                        "rain": 0.0,
                        "wind_speed_10m": 10.0,
                        "weather_code": 1,
                    }
                },
            )
        coords_part = url.split("/driving/")[1].split("?")[0]
        waypoints = [
            [float(p.split(",")[0]), float(p.split(",")[1])]
            for p in coords_part.split(";")
        ]
        if len(waypoints) == 2 and polyline_intersects_polygon(waypoints, BEKASI_FLOOD_POLYGON):
            return httpx.Response(
                200,
                json={
                    "code": "Ok",
                    "routes": [
                        {
                            "distance": 15400.0,
                            "duration": 1300.0,
                            "geometry": {
                                "type": "LineString",
                                "coordinates": [waypoints[0], [107.07, -6.265], waypoints[-1]],
                            },
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "routes": [
                    {
                        "distance": 19500.0,
                        "duration": 1600.0,
                        "geometry": {"type": "LineString", "coordinates": waypoints},
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-scn-2-live-osrm",
            incident_type="WEATHER_FLOOD",
            scenario_key="weather_flood",
            raw_report_text="Banjir Bekasi-Cikarang TRK-03",
            lat=-6.2650,
            lng=107.1250,
            disrupted_fleet_code="TRK-03",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.58"),
            http_client=client,
        )
        t6 = await execute_tool(
            ctx,
            "solve_cold_hub_emergency_staging",
            {
                "disrupted_fleet_code": "TRK-03",
                "cold_hub_code": "CH-BKS",
                "effective_speed_multiplier": 0.58,
            },
        )
        plan_a = t6.data["primary_plan"]
        assert plan_a["is_fallback"] is False
        assert plan_a["avoided_hazard"] is True
        assert plan_a["routes"][0]["is_fallback"] is False
        assert plan_a["routes"][0]["avoided_hazard"] is True
        assert (
            polyline_intersects_polygon(
                plan_a["routes"][0]["geometry"]["coordinates"], BEKASI_FLOOD_POLYGON
            )
            is False
        )


async def test_cold_hub_staging_rejects_rest_area_node(db_session: AsyncSession) -> None:
    async with _mock_client() as client:
        ctx = await _create_run_context(
            db_session,
            "ws-reject-ra",
            incident_type="WEATHER_FLOOD",
            raw_report_text="Test",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )
        with pytest.raises(ValueError, match="COLD_HUB"):
            await execute_tool(
                ctx,
                "solve_cold_hub_emergency_staging",
                {
                    "disrupted_fleet_code": "TRK-04",
                    "cold_hub_code": "RA-KM21",
                    "effective_speed_multiplier": 1.0,
                },
            )


# ---------------------------------------------------------------------------
# Scenario 3: PRIORITY_SURGE (SHP-VAC-099 @ CH-DPK)
# ---------------------------------------------------------------------------


async def test_scenario_3_surge_order_absorption_zero_existing_ripple(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=29.0, osrm_speed_kmh=50.0) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-scn-3",
            incident_type="PRIORITY_SURGE",
            scenario_key="priority_surge",
            raw_report_text="Pesanan darurat vaksin RS UI Depok dari Depok Medical Cold-Hub",
            lat=-6.3920,
            lng=106.8240,
            surge_tracking_code="SHP-VAC-099",
            http_client=client,
        )

        t1 = await execute_tool(
            ctx,
            "resolve_incident_context",
            {"incident_type": "PRIORITY_SURGE"},
        )
        _assert_json_serializable(t1.data)
        assert t1.data["surge_shipment"]["tracking_code"] == "SHP-VAC-099"
        assert t1.data["pickup_handoff"]["code"] == "CH-DPK"

        t3 = await execute_tool(
            ctx,
            "inspect_cargo_and_thermal_exposure",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "ambient_temp_c": 29.0,
                "is_thermal_failure": False,
            },
        )
        assert t3.data["total_cargo_value_idr"] == "5500000.00"
        assert t3.data["total_sla_penalty_idr"] == "9500000.00"
        assert t3.data["total_exposure_idr"] == "15000000.00"
        assert t3.data["min_minutes_to_spoilage"] is None

        t4 = await execute_tool(
            ctx,
            "find_rescue_candidates_and_safe_handoffs",
            {
                "lat": -6.3920,
                "lng": 106.8240,
                "required_temp_zones": ["CHILLED"],
                "total_weight_kg": 45.0,
                "search_radius_km": 18.0,
            },
        )
        assert t4.data["recommended_solver_branch"] == "solve_surge_order_absorption"
        compatible_codes = {f["code"] for f in t4.data["compatible_fleets"]}
        assert "TRK-05" in compatible_codes
        assert "TRK-02" not in compatible_codes  # FROZEN incompatible with CHILLED

        t7 = await execute_tool(
            ctx,
            "solve_surge_order_absorption",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "candidate_fleet_codes": ["TRK-02", "TRK-05", "TRK-01", "TRK-06"],
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t7.data)
        assert len(ctx.collected_options) == 2
        plan_a, plan_b = ctx.collected_options
        assert plan_a["option_id"] == "PLAN_A"
        assert plan_a["strategy_type"] == "IN_ROUTE_SURGE_ABSORPTION"
        assert plan_a["assigned_fleets"] == ["TRK-05"]
        assert plan_a["existing_shipments_delayed"] == 0
        assert plan_a["late_shipments_count"] == 0
        assert plan_b["option_id"] == "PLAN_B"
        assert plan_b["strategy_type"] == "DEDICATED_HUB_RESERVE"
        assert plan_b["assigned_fleets"] == ["HUB-RESERVE-CH-DPK"]
        assert plan_b["existing_shipments_delayed"] == 0
        assert plan_b["late_shipments_count"] == 0
        assert t7.data["recommended_option_id"] == "PLAN_A"
        alts = t7.data["alternative_active_candidates"]
        assert len(alts) == 1
        assert alts[0]["strategy_type"] == "IN_ROUTE_SURGE_ABSORPTION"
        assert alts[0]["assigned_fleets"] == ["TRK-01"]
        assert "TRK-05" not in alts[0]["assigned_fleets"]
        assert Decimal(alts[0]["extra_fuel_cost_idr"]) > Decimal(plan_a["extra_fuel_cost_idr"])


async def test_scenario_3_osrm_fallback_keeps_reserve_on_time_and_recommends_plan_b(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=29.0, osrm_fail=True) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-scn-3-fallback",
            incident_type="PRIORITY_SURGE",
            scenario_key="priority_surge",
            raw_report_text="Pesanan darurat vaksin RS UI Depok",
            lat=-6.3920,
            lng=106.8240,
            surge_tracking_code="SHP-VAC-099",
            http_client=client,
        )
        t7 = await execute_tool(
            ctx,
            "solve_surge_order_absorption",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "candidate_fleet_codes": ["TRK-02", "TRK-05", "TRK-01", "TRK-06"],
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t7.data)
        plan_a = t7.data["primary_plan"]
        plan_b = t7.data["secondary_plan"]
        assert plan_a["option_id"] == "PLAN_A"
        assert plan_a["strategy_type"] == "IN_ROUTE_SURGE_ABSORPTION"
        assert plan_a["late_shipments_count"] >= 1
        assert plan_b["option_id"] == "PLAN_B"
        assert plan_b["strategy_type"] == "DEDICATED_HUB_RESERVE"
        assert plan_b["late_shipments_count"] == 0
        assert plan_b["existing_shipments_delayed"] == 0
        assert t7.data["recommended_option_id"] == "PLAN_B"


async def test_surge_zero_eligible_active_fleets_returns_hub_reserve_as_plan_a(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=29.0, osrm_speed_kmh=50.0) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-surge-no-active",
            incident_type="PRIORITY_SURGE",
            scenario_key="priority_surge",
            raw_report_text="Pesanan darurat vaksin RS UI Depok",
            lat=-6.3920,
            lng=106.8240,
            surge_tracking_code="SHP-VAC-099",
            http_client=client,
        )
        t7 = await execute_tool(
            ctx,
            "solve_surge_order_absorption",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "candidate_fleet_codes": ["TRK-02"],
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t7.data)
        assert len(ctx.collected_options) == 1
        assert t7.data["primary_plan"]["option_id"] == "PLAN_A"
        assert t7.data["primary_plan"]["strategy_type"] == "DEDICATED_HUB_RESERVE"
        assert t7.data["secondary_plan"] is None
        assert t7.data["recommended_option_id"] == "PLAN_A"
        assert t7.data["alternative_active_candidates"] == []


async def test_surge_fallback_reserve_and_dynamic_option_ids(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=29.0, osrm_speed_kmh=50.0) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-surge-reserve",
            incident_type="PRIORITY_SURGE",
            scenario_key="priority_surge",
            raw_report_text="Pesanan darurat vaksin RS UI Depok",
            lat=-6.3920,
            lng=106.8240,
            surge_tracking_code="SHP-VAC-099",
            http_client=client,
        )
        # Pre-populate PLAN_A to confirm dynamic option IDs never collide or hardcode PLAN_A/PLAN_B.
        ctx.collected_options.append({"option_id": "PLAN_A"})

        t7 = await execute_tool(
            ctx,
            "solve_surge_order_absorption",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "candidate_fleet_codes": ["TRK-02", "TRK-05", "TRK-06"],
                "effective_speed_multiplier": 1.0,
            },
        )
        _assert_json_serializable(t7.data)
        plan_b = t7.data["primary_plan"]
        plan_c = t7.data["secondary_plan"]
        assert plan_b["option_id"] == "PLAN_B"
        assert plan_b["strategy_type"] == "IN_ROUTE_SURGE_ABSORPTION"
        assert plan_b["assigned_fleets"] == ["TRK-05"]
        assert plan_c["option_id"] == "PLAN_C"
        assert plan_c["strategy_type"] == "DEDICATED_HUB_RESERVE"
        assert plan_c["assigned_fleets"] == ["HUB-RESERVE-CH-DPK"]
        assert plan_c["existing_shipments_delayed"] == 0
        assert Decimal(plan_c["extra_fuel_cost_idr"]) > Decimal(plan_b["extra_fuel_cost_idr"])


# ---------------------------------------------------------------------------
# Custom Mode: Ad-hoc cargo synthesis & >18 km adaptive radius widening
# ---------------------------------------------------------------------------


async def test_custom_mode_synthesizes_cargo_and_relocates_fleet(
    db_session: AsyncSession,
) -> None:
    async with _mock_client() as client:
        ctx = await _create_run_context(
            db_session,
            "ws-custom-cargo",
            incident_type="CUSTOM_DISRUPTION",
            scenario_key="custom",
            raw_report_text="TRK-01 bocor ban dekat BSD, bawa susu segar 120kg",
            lat=-6.2750,
            lng=106.7450,
            http_client=client,
        )

        t1 = await execute_tool(
            ctx,
            "resolve_incident_context",
            {
                "incident_type": "CUSTOM_DISRUPTION",
                "fleet_code": "TRK-01",
                "raw_location_hint": "BSD",
                "custom_cargo_spec": {
                    "cargo_name": "Susu Segar",
                    "weight_kg": 120,
                    "temp_zone": "CHILLED",
                },
            },
        )
        _assert_json_serializable(t1.data)
        assert t1.data["is_synthesized_cargo"] is True
        assert t1.data["location_resolution"] == "gazetteer_landmark"
        assert t1.data["resolved_lat"] == pytest.approx(-6.3016)
        assert t1.data["resolved_lng"] == pytest.approx(106.6525)

        fleet = await get_fleet_by_code(db_session, "ws-custom-cargo", "TRK-01")
        assert fleet is not None
        assert fleet.status == "DISRUPTED"
        assert fleet.used_load_kg == Decimal("360.00")
        assert fleet.lat == pytest.approx(-6.3016)
        assert fleet.lng == pytest.approx(106.6525)

        existing_shps = list(
            (
                await db_session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == "ws-custom-cargo",
                        Shipment.fleet_id == fleet.id,
                        Shipment.tracking_code.in_(["SHP-BNT-101", "SHP-BNT-102"]),
                    )
                )
            ).scalars()
        )
        assert len(existing_shps) == 2
        assert all(s.status == "AT_RISK" for s in existing_shps)

        synth = t1.data["synthesized_shipment"]
        assert synth["cargo_name"] == "Susu Segar"
        assert synth["temp_zone"] == "CHILLED"
        assert synth["weight_kg"] == "120.00"
        assert synth["max_safe_temp_c"] == "5.00"
        assert synth["sla_deadline_minutes_from_now"] == 60
        assert synth["cargo_value_idr"] == "6000000.00"
        assert synth["sla_penalty_idr"] == "3000000.00"
        assert synth["status"] == "AT_RISK"


async def test_custom_mode_unknown_landmark_falls_back_to_corridor_center(
    db_session: AsyncSession,
) -> None:
    ctx = await _create_run_context(
        db_session,
        "ws-custom-unknown-loc",
        incident_type="CUSTOM_DISRUPTION",
        scenario_key="custom",
        raw_report_text="TRK-01 terkendala di lokasi tidak dikenal",
        lat=-6.2600,
        lng=106.8500,
    )
    t1 = await execute_tool(
        ctx,
        "resolve_incident_context",
        {
            "incident_type": "CUSTOM_DISRUPTION",
            "fleet_code": "TRK-01",
            "raw_location_hint": "Pulau Antah Berantah",
        },
    )
    assert t1.data["location_resolution"] == "fallback_corridor_center"
    assert t1.data["resolved_lat"] == pytest.approx(-6.2600)
    assert t1.data["resolved_lng"] == pytest.approx(106.8500)


async def test_out_of_range_handoffs_suggests_widen_radius_to_35km(
    db_session: AsyncSession,
) -> None:
    ctx = await _create_run_context(
        db_session,
        "ws-widen-radius",
        incident_type="CUSTOM_DISRUPTION",
        scenario_key="custom",
        raw_report_text="TRK-04 mogok dekat Bogor",
        lat=-6.5971,
        lng=106.8060,
        disrupted_fleet_code="TRK-04",
    )

    t4_narrow = await execute_tool(
        ctx,
        "find_rescue_candidates_and_safe_handoffs",
        {
            "lat": -6.5971,
            "lng": 106.8060,
            "required_temp_zones": ["CHILLED"],
            "total_weight_kg": 100.0,
            "search_radius_km": 18.0,
        },
    )
    _assert_json_serializable(t4_narrow.data)
    assert t4_narrow.data["found_handoffs"] == 0
    assert t4_narrow.data["suggested_action"] == "WIDEN_RADIUS_TO_35KM"
    assert t4_narrow.is_adaptive_branch is False

    t4_wide = await execute_tool(
        ctx,
        "find_rescue_candidates_and_safe_handoffs",
        {
            "lat": -6.5971,
            "lng": 106.8060,
            "required_temp_zones": ["CHILLED"],
            "total_weight_kg": 100.0,
            "search_radius_km": 35.0,
        },
    )
    assert t4_wide.data["found_handoffs"] >= 1
    assert t4_wide.is_adaptive_branch is True


# ---------------------------------------------------------------------------
# Tool 8: request_hitl_dispatch_gate (persists pause, ZERO fleet/shipment mutation)
# ---------------------------------------------------------------------------


async def test_tool_8_persists_hitl_pause_without_mutating_routes_or_assignments(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=30.0, osrm_speed_kmh=48.0) as client:
        ctx = await _create_run_context(
            db_session,
            "ws-hitl-gate",
            incident_type="BREAKDOWN_THERMAL",
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 kompresor mati di KM 19 Tol Jagorawi",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )

        await execute_tool(
            ctx,
            "resolve_incident_context",
            {"incident_type": "BREAKDOWN_THERMAL", "fleet_code": "TRK-04"},
        )
        await execute_tool(
            ctx,
            "fetch_live_weather_risk",
            {"lat": -6.3650, "lng": 106.8950},
        )
        await execute_tool(
            ctx,
            "solve_split_load_rescue",
            {
                "disrupted_fleet_code": "TRK-04",
                "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                "handoff_point_code": "RA-KM21",
                "effective_speed_multiplier": 1.0,
            },
        )
        await execute_tool(
            ctx,
            "solve_cold_hub_emergency_staging",
            {
                "disrupted_fleet_code": "TRK-04",
                "cold_hub_code": "CH-CBR",
                "effective_speed_multiplier": 1.0,
            },
        )
        await db_session.commit()

        # Snapshot fleets & shipments BEFORE Tool 8
        fleets_before = {
            f.code: (f.status, f.used_load_kg, f.active_route_geojson)
            for f in (
                await db_session.execute(
                    select(Fleet).where(Fleet.workspace_id == "ws-hitl-gate")
                )
            ).scalars()
        }
        shipments_before = {
            s.tracking_code: (s.fleet_id, s.stop_sequence, s.status)
            for s in (
                await db_session.execute(
                    select(Shipment).where(Shipment.workspace_id == "ws-hitl-gate")
                )
            ).scalars()
        }

        outcome = await execute_tool(
            ctx,
            "request_hitl_dispatch_gate",
            {
                "recommended_option_id": "PLAN_A",
                "reasoning_summary": "Plan A menjaga 0 spoilage dan 0 SLA breach dengan handoff aman di RA-KM21.",
                "driver_instructions_by_plan": {
                    "PLAN_A": "TRK-02 dan TRK-05 menuju Rest Area KM 21 Jagorawi.",
                    "PLAN_B": "TRK-04 menuju Cibubur Cold-Hub untuk staging darurat.",
                },
                "client_notice_draft": "Pengiriman Anda sedang dialihkan dengan aman tanpa risiko kerusakan suhu.",
            },
        )
        assert outcome.halt_for_hitl is True
        assert ctx.halt_for_hitl is True
        _assert_json_serializable(outcome.data)

        run = await db_session.get(AgentRun, ctx.run_id)
        assert run is not None
        assert run.status == "PAUSED_AWAITING_HITL"
        assert run.recommended_option_id == "PLAN_A"
        assert "0 spoilage" in run.agent_reasoning_summary
        assert run.weather_snapshot_json is not None
        assert len(run.rescue_options_json or []) == 2
        opt_by_id = {o["option_id"]: o for o in run.rescue_options_json or []}
        assert "RA-KM21" not in opt_by_id["PLAN_B"]["driver_instructions"]
        assert "Rest Area KM 21" in opt_by_id["PLAN_A"]["driver_instructions"]
        assert "Cibubur Cold-Hub" in opt_by_id["PLAN_B"]["driver_instructions"]
        assert opt_by_id["PLAN_A"]["client_notice_draft"].startswith("Pengiriman Anda")

        # Verify ZERO fleet route / assignment mutations by Tool 8
        fleets_after = {
            f.code: (f.status, f.used_load_kg, f.active_route_geojson)
            for f in (
                await db_session.execute(
                    select(Fleet).where(Fleet.workspace_id == "ws-hitl-gate")
                )
            ).scalars()
        }
        shipments_after = {
            s.tracking_code: (s.fleet_id, s.stop_sequence, s.status)
            for s in (
                await db_session.execute(
                    select(Shipment).where(Shipment.workspace_id == "ws-hitl-gate")
                )
            ).scalars()
        }
        assert fleets_after == fleets_before
        assert shipments_after == shipments_before


async def test_split_load_feasibility_requires_shared_reachable_handoff(
    db_session: AsyncSession,
) -> None:
    # Vertical barrier wall separating west (TRK-02, CH-DPK) and east (TRK-05, CH-CBR/CH-BKS),
    # while enclosing RA-KM21 inside the wall.
    barrier_wall = {
        "type": "Polygon",
        "coordinates": [
            [
                [106.885, -6.50],
                [106.895, -6.50],
                [106.895, -6.10],
                [106.885, -6.10],
                [106.885, -6.50],
            ]
        ],
    }
    ctx = await _create_run_context(
        db_session,
        "ws-disjoint-handoffs",
        incident_type="BREAKDOWN_THERMAL",
        raw_report_text="TRK-04 terkendala di antara dua koridor terblokir",
        lat=-6.3650,
        lng=106.8950,
        disrupted_fleet_code="TRK-04",
        hazard_polygon_geojson=barrier_wall,
    )
    # Limit TRK-05 free capacity to 150 kg so neither TRK-02 (FROZEN) nor TRK-05 (150 kg free)
    # can carry all of TRK-04's 280 kg alone; both are needed together at one shared handoff.
    trk_05 = await get_fleet_by_code(db_session, "ws-disjoint-handoffs", "TRK-05")
    assert trk_05 is not None
    trk_05.used_load_kg = Decimal("400.00")
    await db_session.commit()

    t4 = await execute_tool(
        ctx,
        "find_rescue_candidates_and_safe_handoffs",
        {
            "lat": -6.3650,
            "lng": 106.8950,
            "required_temp_zones": ["FROZEN", "CHILLED"],
            "total_weight_kg": 280.0,
            "search_radius_km": 18.0,
        },
    )
    by_code = {f["code"]: set(f["reachable_handoff_codes"]) for f in t4.data["compatible_fleets"]}
    assert {"TRK-02", "TRK-05"}.issubset(by_code)
    assert by_code["TRK-02"].isdisjoint(by_code["TRK-05"])
    assert t4.data["split_load_feasible"] is False
    assert t4.data["recommended_solver_branch"] == "solve_cold_hub_emergency_staging"


async def test_split_load_intact_refrigeration_records_zero_spoilage(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=30.0, osrm_speed_kmh=48.0) as client:
        ctx_flood = await _create_run_context(
            db_session,
            "ws-split-intact-flood",
            incident_type="WEATHER_FLOOD",
            raw_report_text="TRK-04 terhambat banjir, pendingin masih aktif",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )
        # Default inferred is_thermal_failure=False for WEATHER_FLOOD even at 0.15x speed.
        res_default = await execute_tool(
            ctx_flood,
            "solve_split_load_rescue",
            {
                "disrupted_fleet_code": "TRK-04",
                "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                "handoff_point_code": "RA-KM21",
                "effective_speed_multiplier": 0.15,
            },
        )
        assert res_default.data["spoilage_loss_idr"] == "0.00"
        assert all(not rec["spoiled"] for rec in res_default.data["stop_schedule"])

        # Explicit is_thermal_failure=False overrides BREAKDOWN_THERMAL default.
        ctx_override = await _create_run_context(
            db_session,
            "ws-split-intact-override",
            incident_type="BREAKDOWN_THERMAL",
            raw_report_text="TRK-04 ban pecah, kompresor tetap dingin",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )
        res_override = await execute_tool(
            ctx_override,
            "solve_split_load_rescue",
            {
                "disrupted_fleet_code": "TRK-04",
                "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                "handoff_point_code": "RA-KM21",
                "effective_speed_multiplier": 0.15,
                "is_thermal_failure": False,
            },
        )
        assert res_override.data["spoilage_loss_idr"] == "0.00"
        assert all(not rec["spoiled"] for rec in res_override.data["stop_schedule"])


async def test_edge_cases_hazard_handoff_spoilage_override_and_custom_coords(
    db_session: AsyncSession,
) -> None:
    async with _mock_client(temp=30.0, osrm_speed_kmh=48.0) as client:
        # 1. WEATHER_FLOOD keeps TRK-03 seeded coords even when raw_report_text mentions Cikarang,
        #    cannot weaken incident hazard_speed_override, and rejects flooded handoff RA-KM19.
        ctx_flood = await _create_run_context(
            db_session,
            "ws-edge-flood",
            incident_type="WEATHER_FLOOD",
            scenario_key="weather_flood",
            raw_report_text="Banjir tinggi di Tol Bekasi-Cikarang menghambat TRK-03",
            lat=-6.2650,
            lng=107.1250,
            disrupted_fleet_code="TRK-03",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.58"),
            http_client=client,
        )
        t1_flood = await execute_tool(
            ctx_flood,
            "resolve_incident_context",
            {"incident_type": "WEATHER_FLOOD", "fleet_code": "TRK-03"},
        )
        assert t1_flood.data["location_resolution"] == "seeded_fleet_coordinates"
        assert t1_flood.data["resolved_lat"] == pytest.approx(-6.2650)
        assert t1_flood.data["resolved_lng"] == pytest.approx(107.1250)

        t2_flood = await execute_tool(
            ctx_flood,
            "fetch_live_weather_risk",
            {"lat": -6.2650, "lng": 107.1250, "hazard_speed_override": 0.90},
        )
        assert t2_flood.data["effective_speed_multiplier"] == "0.58"

        with pytest.raises(ValueError, match="hazard polygon"):
            await execute_tool(
                ctx_flood,
                "solve_split_load_rescue",
                {
                    "disrupted_fleet_code": "TRK-03",
                    "candidate_fleet_codes": ["TRK-05"],
                    "handoff_point_code": "RA-KM19",
                    "effective_speed_multiplier": 0.58,
                },
            )

        # Explicit partial_salvage_fleet_code produces fleet-backed partial salvage.
        t6_partial = await execute_tool(
            ctx_flood,
            "solve_cold_hub_emergency_staging",
            {
                "disrupted_fleet_code": "TRK-03",
                "cold_hub_code": "CH-BKS",
                "effective_speed_multiplier": 0.58,
                "partial_salvage_fleet_code": "TRK-05",
            },
        )
        assert t6_partial.is_adaptive_branch is True
        plan_b = t6_partial.data["secondary_plan"]
        assert "TRK-05" in plan_b["assigned_fleets"]
        assert any(
            a["tracking_code"] == "SHP-BKS-301" and a["target_code"] == "TRK-05"
            for a in plan_b["assignments"]
        )
        assert any(
            a["tracking_code"] == "SHP-BKS-302" and a["target_type"] == "COLD_HUB"
            for a in plan_b["assignments"]
        )
        assert sum(
            (Decimal(r["extra_distance_km"]) for r in plan_b["routes"]),
            Decimal("0.000"),
        ) == Decimal(plan_b["extra_distance_km"])

        # 2. Split-load records real spoilage loss when arrival + handoff exceeds thermal window.
        ctx_spoil = await _create_run_context(
            db_session,
            "ws-edge-spoil",
            incident_type="BREAKDOWN_THERMAL",
            raw_report_text="TRK-04 mogok parah",
            lat=-6.3650,
            lng=106.8950,
            disrupted_fleet_code="TRK-04",
            http_client=client,
        )
        t5_slow = await execute_tool(
            ctx_spoil,
            "solve_split_load_rescue",
            {
                "disrupted_fleet_code": "TRK-04",
                "candidate_fleet_codes": ["TRK-02", "TRK-05"],
                "handoff_point_code": "RA-KM21",
                "effective_speed_multiplier": 0.15,
            },
        )
        assert Decimal(t5_slow.data["spoilage_loss_idr"]) == Decimal("10000000.00")
        assert t5_slow.data["late_shipments_count"] >= 2

        # 3. Surge solver falls back to DEDICATED_HUB_RESERVE when only incompatible/full fleets are supplied.
        ctx_surge = await _create_run_context(
            db_session,
            "ws-edge-surge",
            incident_type="PRIORITY_SURGE",
            raw_report_text="Vaksin RS Depok",
            lat=-6.3920,
            lng=106.8240,
            surge_tracking_code="SHP-VAC-099",
            http_client=client,
        )
        t7_fallback = await execute_tool(
            ctx_surge,
            "solve_surge_order_absorption",
            {
                "surge_tracking_code": "SHP-VAC-099",
                "candidate_fleet_codes": ["TRK-02", "TRK-06"],
                "effective_speed_multiplier": 1.0,
            },
        )
        assert t7_fallback.data["primary_plan"]["strategy_type"] == "DEDICATED_HUB_RESERVE"
        assert t7_fallback.data["secondary_plan"] is None
        assert t7_fallback.data["recommended_option_id"] == "PLAN_A"
        assert any(
            r["fleet_code"] == "TRK-02" and r["reason"] == "incompatible_temp_zone"
            for r in t7_fallback.data["rejected_candidates"]
        )
        assert any(
            r["fleet_code"] == "TRK-06" and r["reason"] == "insufficient_capacity"
            for r in t7_fallback.data["rejected_candidates"]
        )

        # 4. Custom explicit coordinates take precedence over raw_location_hint landmark.
        ctx_coords = await _create_run_context(
            db_session,
            "ws-edge-coords",
            incident_type="CUSTOM_DISRUPTION",
            scenario_key="custom",
            raw_report_text="TRK-01 mogok",
            lat=-6.2000,
            lng=106.8200,
            http_client=client,
        )
        t1_coords = await execute_tool(
            ctx_coords,
            "resolve_incident_context",
            {
                "incident_type": "CUSTOM_DISRUPTION",
                "fleet_code": "TRK-01",
                "raw_location_hint": "BSD",
                "lat": -6.2000,
                "lng": 106.8200,
            },
        )
        assert t1_coords.data["location_resolution"] == "explicit_coordinates"
        assert t1_coords.data["resolved_lat"] == pytest.approx(-6.2000)
        assert t1_coords.data["resolved_lng"] == pytest.approx(106.8200)


async def test_resolve_incident_context_ignores_llm_sign_flip_for_preset_scenario(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gazetteer_calls: list[str] = []
    from app.tools import discovery as discovery_mod

    orig_resolve_landmark = discovery_mod.resolve_jabodetabek_landmark

    def _spy_resolve_landmark(text: str):
        gazetteer_calls.append(text)
        return orig_resolve_landmark(text)

    monkeypatch.setattr(discovery_mod, "resolve_jabodetabek_landmark", _spy_resolve_landmark)

    ctx = await _create_run_context(
        db_session,
        "ws-preset-coord-guard",
        incident_type="BREAKDOWN_THERMAL",
        scenario_key="breakdown_thermal",
        raw_report_text="TRK-04 kompresor mati KM 19 Jagorawi",
        lat=-6.3650,
        lng=106.8950,
        disrupted_fleet_code="TRK-04",
    )
    outcome = await execute_tool(
        ctx,
        "resolve_incident_context",
        {
            "incident_type": "BREAKDOWN_THERMAL",
            "fleet_code": "TRK-04",
            "raw_location_hint": "BSD",
            "lat": 6.3650,  # sign-flipped by LLM
            "lng": 106.8950,
        },
    )
    assert outcome.data["location_resolution"] == "seeded_fleet_coordinates"
    assert outcome.data["resolved_lat"] == pytest.approx(-6.3650)
    assert outcome.data["resolved_lng"] == pytest.approx(106.8950)
    assert gazetteer_calls == []

    # Preset run with hint-only (no lat/lng) must also skip gazetteer lookup entirely.
    outcome_hint_only = await execute_tool(
        ctx,
        "resolve_incident_context",
        {
            "incident_type": "BREAKDOWN_THERMAL",
            "fleet_code": "TRK-04",
            "raw_location_hint": "BSD",
        },
    )
    assert outcome_hint_only.data["location_resolution"] == "seeded_fleet_coordinates"
    assert outcome_hint_only.data["resolved_lat"] == pytest.approx(-6.3650)
    assert outcome_hint_only.data["resolved_lng"] == pytest.approx(106.8950)
    assert gazetteer_calls == []

    discovery_outcome = await execute_tool(
        ctx,
        "find_rescue_candidates_and_safe_handoffs",
        {
            "lat": 6.3650,  # sign-flipped by LLM
            "lng": 106.8950,
            "required_temp_zones": ["FROZEN", "CHILLED"],
            "total_weight_kg": 280.0,
            "search_radius_km": 18.0,
        },
    )
    assert discovery_outcome.data["found_handoffs"] > 0

    # Non-preset BREAKDOWN_THERMAL (scenario_key=None) must preserve explicit coords and landmark hints.
    ctx_non_preset = await _create_run_context(
        db_session,
        "ws-non-preset-breakdown",
        incident_type="BREAKDOWN_THERMAL",
        scenario_key=None,
        raw_report_text="TRK-04 gangguan pendingin",
        lat=-6.3650,
        lng=106.8950,
        disrupted_fleet_code="TRK-04",
    )
    explicit_outcome = await execute_tool(
        ctx_non_preset,
        "resolve_incident_context",
        {
            "incident_type": "BREAKDOWN_THERMAL",
            "fleet_code": "TRK-04",
            "lat": -6.2000,
            "lng": 106.8200,
        },
    )
    assert explicit_outcome.data["location_resolution"] == "explicit_coordinates"
    assert explicit_outcome.data["resolved_lat"] == pytest.approx(-6.2000)
    assert explicit_outcome.data["resolved_lng"] == pytest.approx(106.8200)

    hint_outcome = await execute_tool(
        ctx_non_preset,
        "resolve_incident_context",
        {
            "incident_type": "BREAKDOWN_THERMAL",
            "fleet_code": "TRK-04",
            "raw_location_hint": "BSD",
        },
    )
    assert hint_outcome.data["location_resolution"] == "gazetteer_landmark"
    assert "BSD" in hint_outcome.data["location_label"]
    assert hint_outcome.data["resolved_lat"] != pytest.approx(-6.3650)
    assert gazetteer_calls == ["BSD"]


async def test_tool_8_rejects_empty_options_or_invalid_recommendation(
    db_session: AsyncSession,
) -> None:
    ctx = await _create_run_context(
        db_session,
        "ws-hitl-invalid",
        incident_type="BREAKDOWN_THERMAL",
        raw_report_text="Test",
        lat=-6.3650,
        lng=106.8950,
        disrupted_fleet_code="TRK-04",
    )
    with pytest.raises(ValueError, match="options"):
        await execute_tool(
            ctx,
            "request_hitl_dispatch_gate",
            {
                "recommended_option_id": "PLAN_A",
                "reasoning_summary": "x",
                "driver_instructions_by_plan": {},
                "client_notice_draft": "y",
            },
        )
    ctx.collected_options.append({"option_id": "PLAN_A"})
    with pytest.raises(ValueError, match="PLAN_Z"):
        await execute_tool(
            ctx,
            "request_hitl_dispatch_gate",
            {
                "recommended_option_id": "PLAN_Z",
                "reasoning_summary": "x",
                "driver_instructions_by_plan": {},
                "client_notice_draft": "y",
            },
        )
