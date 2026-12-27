from decimal import Decimal, ROUND_HALF_UP
import math
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.config import get_settings
from app.external.gazetteer import haversine_km, polyline_intersects_polygon

_OSRM_BASE_URL = "https://router.project-osrm.org/route/v1/driving"
_ROAD_FACTOR = Decimal("1.35")
_FALLBACK_SPEED_KMH = Decimal("32.0")
_DIST_QUANTIZER = Decimal("0.001")
_DURATION_QUANTIZER = Decimal("0.01")
_BYPASS_LAT_MARGIN_DEG = 0.035
_BYPASS_SIDE_MARGIN_DEG = 0.015
_FALLBACK_INTERPOLATION_STEPS = 4


class RouteResult(BaseModel):
    distance_km: Decimal
    duration_min: Decimal
    geometry: dict[str, Any]
    is_fallback: bool
    avoided_hazard: bool
    provider: Literal["osrm", "haversine_fallback"]


def _total_haversine_km(waypoints: list[tuple[float, float]]) -> Decimal:
    total = Decimal("0.000")
    for idx in range(len(waypoints) - 1):
        lat1, lng1 = waypoints[idx]
        lat2, lng2 = waypoints[idx + 1]
        total += haversine_km(lat1, lng1, lat2, lng2)
    return total


def _waypoints_to_coords(waypoints: list[tuple[float, float]]) -> list[list[float]]:
    return [[lng, lat] for lat, lng in waypoints]


def _interpolate_waypoints(waypoints: list[tuple[float, float]]) -> list[list[float]]:
    coords: list[list[float]] = []
    for idx in range(len(waypoints) - 1):
        lat1, lng1 = waypoints[idx]
        lat2, lng2 = waypoints[idx + 1]
        for step in range(_FALLBACK_INTERPOLATION_STEPS):
            t = step / _FALLBACK_INTERPOLATION_STEPS
            coords.append(
                [
                    round(lng1 + (lng2 - lng1) * t, 6),
                    round(lat1 + (lat2 - lat1) * t, 6),
                ]
            )
    last_lat, last_lng = waypoints[-1]
    coords.append([last_lng, last_lat])
    return coords


def _polygon_bbox(polygon_geojson: dict[str, Any]) -> tuple[float, float, float, float] | None:
    if polygon_geojson.get("type") != "Polygon":
        return None
    raw_rings = polygon_geojson.get("coordinates")
    if not isinstance(raw_rings, list) or not raw_rings or len(raw_rings[0]) < 3:
        return None
    ring = raw_rings[0]
    lngs = [float(pt[0]) for pt in ring]
    lats = [float(pt[1]) for pt in ring]
    return min(lngs), min(lats), max(lngs), max(lats)


def _segment_bypass_options(
    start: tuple[float, float],
    end: tuple[float, float],
    polygon_geojson: dict[str, Any],
) -> list[list[tuple[float, float]]]:
    bbox = _polygon_bbox(polygon_geojson)
    if bbox is None:
        return []
    min_lng, min_lat, max_lng, max_lat = bbox
    start_lat, start_lng = start
    end_lat, end_lng = end

    north_lat = max_lat + _BYPASS_LAT_MARGIN_DEG
    south_lat = min_lat - _BYPASS_LAT_MARGIN_DEG
    west_lng = min_lng - _BYPASS_SIDE_MARGIN_DEG
    east_lng = max_lng + _BYPASS_SIDE_MARGIN_DEG
    mid_lng = (start_lng + end_lng) / 2.0
    mid_lat = (start_lat + end_lat) / 2.0

    # Order corner-hugging horizontal span to avoid backtracking on the crossing direction.
    lng_pair = (west_lng, east_lng) if start_lng <= end_lng else (east_lng, west_lng)
    lat_pair = (
        (north_lat, south_lat) if start_lat >= end_lat else (south_lat, north_lat)
    )

    lat_band_candidates: list[list[tuple[float, float]]] = [
        [(north_lat, mid_lng)],
        [(south_lat, mid_lng)],
        [(north_lat, lng_pair[0]), (north_lat, lng_pair[1])],
        [(south_lat, lng_pair[0]), (south_lat, lng_pair[1])],
    ]
    valid_ns = [
        detour
        for detour in lat_band_candidates
        if not polyline_intersects_polygon(
            _waypoints_to_coords([start, *detour, end]), polygon_geojson
        )
    ]
    if valid_ns:
        return sorted(valid_ns, key=lambda d: _total_haversine_km([start, *d, end]))

    # Fall back to east/west corridor detours for north-south crossings.
    ew_candidates: list[list[tuple[float, float]]] = [
        [(mid_lat, west_lng)],
        [(mid_lat, east_lng)],
        [(lat_pair[0], west_lng), (lat_pair[1], west_lng)],
        [(lat_pair[0], east_lng), (lat_pair[1], east_lng)],
    ]
    valid_ew = [
        detour
        for detour in ew_candidates
        if not polyline_intersects_polygon(
            _waypoints_to_coords([start, *detour, end]), polygon_geojson
        )
    ]
    return sorted(valid_ew, key=lambda d: _total_haversine_km([start, *d, end]))


def _build_bypass_waypoint_candidates(
    waypoints: list[tuple[float, float]],
    hazard_polygon: dict[str, Any],
    *,
    force_detour: bool = False,
) -> list[list[tuple[float, float]]]:
    primary: list[tuple[float, float]] = [waypoints[0]]
    alternate: list[tuple[float, float]] = [waypoints[0]]
    any_detour = False

    for idx in range(len(waypoints) - 1):
        start = waypoints[idx]
        end = waypoints[idx + 1]
        if polyline_intersects_polygon(_waypoints_to_coords([start, end]), hazard_polygon):
            options = _segment_bypass_options(start, end, hazard_polygon)
            if options:
                any_detour = True
                primary.extend(options[0])
                alternate.extend(options[1] if len(options) > 1 else options[0])
        primary.append(end)
        alternate.append(end)

    # When a curved road enters the hazard even though straight segments miss it,
    # detour the segment closest to the polygon centroid.
    if not any_detour and force_detour:
        bbox = _polygon_bbox(hazard_polygon)
        if bbox is not None:
            min_lng, min_lat, max_lng, max_lat = bbox
            center_lat = (min_lat + max_lat) / 2.0
            center_lng = (min_lng + max_lng) / 2.0
            closest_idx = min(
                range(len(waypoints) - 1),
                key=lambda idx: haversine_km(
                    (waypoints[idx][0] + waypoints[idx + 1][0]) / 2.0,
                    (waypoints[idx][1] + waypoints[idx + 1][1]) / 2.0,
                    center_lat,
                    center_lng,
                ),
            )
            options = _segment_bypass_options(
                waypoints[closest_idx], waypoints[closest_idx + 1], hazard_polygon
            )
            if options:
                any_detour = True
                primary = [
                    *waypoints[: closest_idx + 1],
                    *options[0],
                    *waypoints[closest_idx + 1 :],
                ]
                alt_detour = options[1] if len(options) > 1 else options[0]
                alternate = [
                    *waypoints[: closest_idx + 1],
                    *alt_detour,
                    *waypoints[closest_idx + 1 :],
                ]

    if not any_detour:
        return []
    candidates = [primary]
    if alternate != primary:
        candidates.append(alternate)
    return candidates


def _is_finite_non_bool_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _is_valid_coord_pair(coord: Any) -> bool:
    return (
        isinstance(coord, (list, tuple))
        and len(coord) == 2
        and _is_finite_non_bool_number(coord[0])
        and _is_finite_non_bool_number(coord[1])
    )


def _parse_osrm_routes(payload: Any) -> list[tuple[Decimal, Decimal, dict[str, Any]]] | None:
    if not isinstance(payload, dict) or payload.get("code") != "Ok":
        return None
    raw_routes = payload.get("routes")
    if not isinstance(raw_routes, list) or not raw_routes:
        return None

    parsed: list[tuple[Decimal, Decimal, dict[str, Any]]] = []
    for route in raw_routes:
        if not isinstance(route, dict):
            continue
        raw_distance = route.get("distance")
        raw_duration = route.get("duration")
        geometry = route.get("geometry")
        if (
            not _is_finite_non_bool_number(raw_distance)
            or not _is_finite_non_bool_number(raw_duration)
            or raw_distance < 0
            or raw_duration < 0
            or not isinstance(geometry, dict)
            or geometry.get("type") != "LineString"
            or not isinstance(geometry.get("coordinates"), list)
            or len(geometry["coordinates"]) < 2
            or not all(_is_valid_coord_pair(pt) for pt in geometry["coordinates"])
        ):
            continue
        distance_dec = Decimal(str(raw_distance))
        duration_dec = Decimal(str(raw_duration))
        if not distance_dec.is_finite() or not duration_dec.is_finite():
            continue
        distance_km = (distance_dec / Decimal("1000")).quantize(
            _DIST_QUANTIZER, rounding=ROUND_HALF_UP
        )
        duration_min = (duration_dec / Decimal("60")).quantize(
            _DURATION_QUANTIZER, rounding=ROUND_HALF_UP
        )
        parsed.append((distance_km, duration_min, geometry))
    return parsed or None


async def _query_osrm(
    waypoints: list[tuple[float, float]],
    timeout: float,
    client: httpx.AsyncClient | None,
) -> list[tuple[Decimal, Decimal, dict[str, Any]]] | None:
    if timeout <= 0:
        return None
    coords = ";".join(f"{lng},{lat}" for lat, lng in waypoints)
    url = f"{_OSRM_BASE_URL}/{coords}?overview=full&geometries=geojson&alternatives=true"

    try:
        if client is not None:
            response = await client.get(url, timeout=timeout)
        else:
            async with httpx.AsyncClient(timeout=timeout) as managed_client:
                response = await managed_client.get(url, timeout=timeout)
        response.raise_for_status()
        return _parse_osrm_routes(response.json())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
        return None


def _build_haversine_fallback(
    waypoints: list[tuple[float, float]],
    hazard_polygon: dict[str, Any] | None,
    *,
    avoided_flooded_osrm: bool = False,
) -> RouteResult:
    chosen_waypoints = waypoints
    if hazard_polygon is not None and polyline_intersects_polygon(
        _waypoints_to_coords(waypoints), hazard_polygon
    ):
        bypass_candidates = _build_bypass_waypoint_candidates(waypoints, hazard_polygon)
        if bypass_candidates:
            chosen_waypoints = bypass_candidates[0]

    coords = _interpolate_waypoints(chosen_waypoints)
    distance_km = (_total_haversine_km(chosen_waypoints) * _ROAD_FACTOR).quantize(
        _DIST_QUANTIZER, rounding=ROUND_HALF_UP
    )
    duration_min = ((distance_km / _FALLBACK_SPEED_KMH) * Decimal("60")).quantize(
        _DURATION_QUANTIZER, rounding=ROUND_HALF_UP
    )
    avoided_hazard = bool(
        hazard_polygon is not None
        and (chosen_waypoints != waypoints or avoided_flooded_osrm)
        and not polyline_intersects_polygon(coords, hazard_polygon)
    )
    return RouteResult(
        distance_km=distance_km,
        duration_min=duration_min,
        geometry={"type": "LineString", "coordinates": coords},
        is_fallback=True,
        avoided_hazard=avoided_hazard,
        provider="haversine_fallback",
    )


async def compute_road_route(
    waypoints: list[tuple[float, float]],
    hazard_polygon: dict[str, Any] | None = None,
    client: httpx.AsyncClient | None = None,
) -> RouteResult:
    """Compute an OSRM road route with optional flood-polygon avoidance and Haversine fallback."""
    if len(waypoints) < 2:
        raise ValueError("At least two waypoints are required to compute a route.")

    timeout_budget = get_settings().external_api_timeout_seconds
    deadline = time.monotonic() + timeout_budget
    routes = await _query_osrm(waypoints, timeout=timeout_budget, client=client)
    if routes is None:
        return _build_haversine_fallback(waypoints, hazard_polygon)

    if hazard_polygon is None:
        distance_km, duration_min, geometry = routes[0]
        return RouteResult(
            distance_km=distance_km,
            duration_min=duration_min,
            geometry=geometry,
            is_fallback=False,
            avoided_hazard=False,
            provider="osrm",
        )

    # When either trip endpoint lies inside the hazard polygon, every valid road path
    # necessarily intersects the polygon; keep the healthy live OSRM route instead of
    # discarding it for a straight-line Haversine fallback.
    endpoint_in_hazard = polyline_intersects_polygon(
        _waypoints_to_coords([waypoints[0]]), hazard_polygon
    ) or polyline_intersects_polygon(
        _waypoints_to_coords([waypoints[-1]]), hazard_polygon
    )
    if endpoint_in_hazard:
        distance_km, duration_min, geometry = routes[0]
        return RouteResult(
            distance_km=distance_km,
            duration_min=duration_min,
            geometry=geometry,
            is_fallback=False,
            avoided_hazard=False,
            provider="osrm",
        )

    for idx, (distance_km, duration_min, geometry) in enumerate(routes):
        if not polyline_intersects_polygon(geometry["coordinates"], hazard_polygon):
            return RouteResult(
                distance_km=distance_km,
                duration_min=duration_min,
                geometry=geometry,
                is_fallback=False,
                avoided_hazard=idx > 0,
                provider="osrm",
            )

    # All initial OSRM alternatives intersect the hazard polygon; try deterministic bypass waypoints
    # within the remaining shared timeout budget.
    for bypass_waypoints in _build_bypass_waypoint_candidates(
        waypoints, hazard_polygon, force_detour=True
    ):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        bypass_routes = await _query_osrm(bypass_waypoints, timeout=remaining, client=client)
        if bypass_routes is None:
            break
        for distance_km, duration_min, geometry in bypass_routes:
            if not polyline_intersects_polygon(geometry["coordinates"], hazard_polygon):
                return RouteResult(
                    distance_km=distance_km,
                    duration_min=duration_min,
                    geometry=geometry,
                    is_fallback=False,
                    avoided_hazard=True,
                    provider="osrm",
                )

    return _build_haversine_fallback(
        waypoints, hazard_polygon, avoided_flooded_osrm=True
    )
