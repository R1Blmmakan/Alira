from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.config import get_settings
from app.external.gazetteer import (
    BEKASI_FLOOD_POLYGON,
    JABODETABEK_LANDMARKS,
    haversine_km,
    polyline_intersects_polygon,
    resolve_jabodetabek_landmark,
)
from app.external.routing import RouteResult, compute_road_route
from app.external.weather import (
    WeatherReading,
    clear_weather_cache,
    fetch_open_meteo_weather,
)

# Seeded corridor anchors outside BEKASI_FLOOD_POLYGON ([-6.25..-6.28, 107.03..107.11])
CH_BKS = (-6.2415, 106.9924)
CIKARANG_DEST = (-6.2980, 107.1450)
WEST_BEKASI = (-6.2650, 107.0000)
EAST_CIKARANG = (-6.2650, 107.1400)


@pytest.fixture(autouse=True)
def _reset_weather_cache() -> Any:
    clear_weather_cache()
    yield
    clear_weather_cache()


def _open_meteo_payload(
    *,
    temp: float = 31.2,
    precipitation: float = 0.0,
    rain: float = 0.0,
    wind: float = 12.5,
    weather_code: int = 2,
    observed_at: str = "2026-12-26T10:00",
) -> dict[str, Any]:
    return {
        "current": {
            "time": observed_at,
            "temperature_2m": temp,
            "precipitation": precipitation,
            "rain": rain,
            "wind_speed_10m": wind,
            "weather_code": weather_code,
        }
    }


def _osrm_route(
    coords_lng_lat: list[list[float]],
    *,
    distance_m: float = 18500.0,
    duration_s: float = 1620.0,
) -> dict[str, Any]:
    return {
        "distance": distance_m,
        "duration": duration_s,
        "geometry": {
            "type": "LineString",
            "coordinates": coords_lng_lat,
        },
    }


# ---------------------------------------------------------------------------
# Gazetteer tests
# ---------------------------------------------------------------------------


def test_bekasi_flood_polygon_is_closed_geojson_in_lng_lat_order() -> None:
    assert BEKASI_FLOOD_POLYGON["type"] == "Polygon"
    ring = BEKASI_FLOOD_POLYGON["coordinates"][0]
    assert len(ring) == 5
    assert ring[0] == ring[-1]
    lngs = [pt[0] for pt in ring]
    lats = [pt[1] for pt in ring]
    assert min(lngs) == pytest.approx(107.03)
    assert max(lngs) == pytest.approx(107.11)
    assert min(lats) == pytest.approx(-6.28)
    assert max(lats) == pytest.approx(-6.25)


def test_landmarks_has_at_least_25_valid_jabodetabek_entries() -> None:
    assert len(JABODETABEK_LANDMARKS) >= 25
    required_keys = {
        "bsd",
        "jagorawi",
        "km 19",
        "bekasi",
        "cikarang",
        "depok",
        "cibubur",
        "bogor",
        "pluit",
        "sunter",
        "karawaci",
        "bintaro",
        "cikampek",
        "tangerang",
        "jakarta pusat",
        "jakarta selatan",
        "jakarta timur",
        "jakarta barat",
        "jakarta utara",
        "kelapa gading",
        "kemang",
        "serpong",
        "pondok indah",
        "cawang",
        "ancol",
        "margonda",
    }
    assert required_keys.issubset(JABODETABEK_LANDMARKS.keys())
    for key, (lat, lng, label) in JABODETABEK_LANDMARKS.items():
        assert key == key.lower().strip()
        assert -6.7 <= lat <= -6.0, f"{key} lat out of Jabodetabek bounds: {lat}"
        assert 106.4 <= lng <= 107.4, f"{key} lng out of Jabodetabek bounds: {lng}"
        assert label.strip()


@pytest.mark.parametrize(
    ("query", "expected_fragment"),
    [
        ("TRK-01 bocor ban dekat BSD, bawa susu segar", "BSD"),
        ("Kompresor mati di KM 19 Jagorawi arah selatan", "Jagorawi"),
        ("Banjir dekat KM 19 tol cikampek", "KM 19"),
        ("Macet parah di Jakarta-Selatan siang ini", "Jakarta Selatan"),
    ],
)
def test_resolve_jabodetabek_landmark_matches_longest_key(
    query: str, expected_fragment: str
) -> None:
    resolved = resolve_jabodetabek_landmark(query)
    assert resolved is not None
    lat, lng, display_name = resolved
    assert -6.7 <= lat <= -6.0
    assert 106.4 <= lng <= 107.4
    assert expected_fragment.lower() in display_name.lower()


def test_resolve_jabodetabek_landmark_returns_none_for_unknown_or_empty() -> None:
    assert resolve_jabodetabek_landmark("Surabaya Pelabuhan Tanjung Perak") is None
    assert resolve_jabodetabek_landmark("   ") is None
    assert resolve_jabodetabek_landmark("") is None


def test_haversine_km_returns_decimal_rounded_to_3_dp() -> None:
    zero = haversine_km(CH_BKS[0], CH_BKS[1], CH_BKS[0], CH_BKS[1])
    assert isinstance(zero, Decimal)
    assert zero == Decimal("0.000")

    dist = haversine_km(CH_BKS[0], CH_BKS[1], CIKARANG_DEST[0], CIKARANG_DEST[1])
    assert isinstance(dist, Decimal)
    assert dist.as_tuple().exponent == -3
    assert Decimal("17.000") <= dist <= Decimal("19.000")


def test_polyline_intersects_polygon_catches_crossing_with_outside_endpoints() -> None:
    # Both endpoints outside [107.03..107.11, -6.28..-6.25], middle passes straight through
    crossing = [[107.00, -6.265], [107.14, -6.265]]
    assert polyline_intersects_polygon(crossing, BEKASI_FLOOD_POLYGON) is True

    # Diagonal crossing from CH-BKS to Cikarang Industri
    diagonal = [[CH_BKS[1], CH_BKS[0]], [CIKARANG_DEST[1], CIKARANG_DEST[0]]]
    assert polyline_intersects_polygon(diagonal, BEKASI_FLOOD_POLYGON) is True

    # Endpoint strictly inside
    inside = [[107.065, -6.255], [107.14, -6.255]]
    assert polyline_intersects_polygon(inside, BEKASI_FLOOD_POLYGON) is True

    # Point on boundary edge
    on_edge = [[107.03, -6.26], [107.01, -6.26]]
    assert polyline_intersects_polygon(on_edge, BEKASI_FLOOD_POLYGON) is True

    # Safely north of polygon
    north_bypass = [[107.00, -6.215], [107.14, -6.215]]
    assert polyline_intersects_polygon(north_bypass, BEKASI_FLOOD_POLYGON) is False

    # None / empty guards
    assert polyline_intersects_polygon(crossing, None) is False
    assert polyline_intersects_polygon([], BEKASI_FLOOD_POLYGON) is False


def test_polyline_intersects_polygon_respects_interior_hole() -> None:
    donut = {
        "type": "Polygon",
        "coordinates": [
            [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]],
            [[3.0, 3.0], [3.0, 7.0], [7.0, 7.0], [7.0, 3.0], [3.0, 3.0]],
        ],
    }
    assert polyline_intersects_polygon([[5.0, 5.0]], donut) is False
    assert polyline_intersects_polygon([[1.0, 1.0]], donut) is True


# ---------------------------------------------------------------------------
# Open-Meteo Weather Adapter tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected_risk", "expected_multiplier"),
    [
        ({"rain": 0.0, "precipitation": 0.2, "wind": 11.0, "weather_code": 1}, "LOW", Decimal("1.00")),
        ({"rain": 1.5, "precipitation": 1.5, "wind": 10.0, "weather_code": 2}, "MODERATE", Decimal("0.78")),
        ({"rain": 0.0, "precipitation": 1.6, "wind": 10.0, "weather_code": 2}, "MODERATE", Decimal("0.78")),
        ({"rain": 0.0, "precipitation": 0.0, "wind": 25.0, "weather_code": 2}, "MODERATE", Decimal("0.78")),
        ({"rain": 0.0, "precipitation": 0.0, "wind": 5.0, "weather_code": 61}, "MODERATE", Decimal("0.78")),
        ({"rain": 7.5, "precipitation": 7.5, "wind": 10.0, "weather_code": 2}, "SEVERE", Decimal("0.58")),
        ({"rain": 0.0, "precipitation": 0.0, "wind": 40.0, "weather_code": 2}, "SEVERE", Decimal("0.58")),
        ({"rain": 0.0, "precipitation": 0.0, "wind": 5.0, "weather_code": 95}, "SEVERE", Decimal("0.58")),
    ],
)
async def test_fetch_open_meteo_weather_risk_mapping_and_timeout(
    kwargs: dict[str, Any],
    expected_risk: str,
    expected_multiplier: Decimal,
) -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["timeout"] = request.extensions.get("timeout", {})
        return httpx.Response(200, json=_open_meteo_payload(temp=29.4, **kwargs))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        reading = await fetch_open_meteo_weather(-6.365, 106.895, client=client)

    assert isinstance(reading, WeatherReading)
    assert reading.risk_level == expected_risk
    assert reading.speed_multiplier == expected_multiplier
    assert reading.ambient_temp_c == Decimal("29.40")
    assert reading.is_fallback is False
    assert reading.observed_at == "2026-12-26T10:00"
    assert "api.open-meteo.com/v1/forecast" in captured["url"]
    assert "latitude=-6.365" in captured["url"]
    assert "longitude=106.895" in captured["url"]
    assert "temperature_2m,precipitation,rain,wind_speed_10m,weather_code" in captured["url"]
    expected_timeout = get_settings().external_api_timeout_seconds
    assert captured["timeout"].get("read") == expected_timeout


async def test_fetch_open_meteo_weather_cold_timeout_returns_default_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        reading = await fetch_open_meteo_weather(-6.365, 106.895, client=client)

    assert reading.is_fallback is True
    assert reading.ambient_temp_c == Decimal("30.50")
    assert reading.risk_level == "LOW"
    assert reading.speed_multiplier == Decimal("1.00")
    assert reading.lat == -6.365
    assert reading.lng == 106.895


async def test_fetch_open_meteo_weather_503_and_bad_json_reuse_cached_reading() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json=_open_meteo_payload(
                    temp=26.8,
                    precipitation=12.4,
                    rain=10.2,
                    wind=42.0,
                    weather_code=95,
                    observed_at="2026-12-26T10:05",
                ),
            )
        if calls == 2:
            return httpx.Response(503, text="service unavailable")
        return httpx.Response(200, json={"unexpected": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        live = await fetch_open_meteo_weather(-6.255, 107.065, client=client)
        fallback_503 = await fetch_open_meteo_weather(-6.298, 107.145, client=client)
        fallback_bad = await fetch_open_meteo_weather(-6.298, 107.145, client=client)

    assert live.is_fallback is False
    assert live.risk_level == "SEVERE"
    for fb in (fallback_503, fallback_bad):
        assert fb.is_fallback is True
        assert fb.ambient_temp_c == Decimal("26.80")
        assert fb.risk_level == "SEVERE"
        assert fb.speed_multiplier == Decimal("0.58")
        assert fb.observed_at == "2026-12-26T10:05"


# ---------------------------------------------------------------------------
# OSRM Routing Adapter tests
# ---------------------------------------------------------------------------


async def test_compute_road_route_requires_two_waypoints() -> None:
    with pytest.raises(ValueError):
        await compute_road_route([CH_BKS])


async def test_compute_road_route_osrm_success_uses_lng_lat_and_timeout() -> None:
    captured: dict[str, Any] = {}
    coords = [[106.9924, -6.2415], [107.02, -6.22], [107.145, -6.298]]

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["timeout"] = request.extensions.get("timeout", {})
        return httpx.Response(
            200,
            json={"code": "Ok", "routes": [_osrm_route(coords, distance_m=21340.0, duration_s=1890.0)]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route([CH_BKS, CIKARANG_DEST], client=client)

    assert isinstance(result, RouteResult)
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is False
    assert result.distance_km == Decimal("21.340")
    assert result.duration_min == Decimal("31.50")
    assert result.geometry == {"type": "LineString", "coordinates": coords}
    assert "router.project-osrm.org/route/v1/driving/106.9924,-6.2415;107.145,-6.298" in captured["url"]
    assert "overview=full" in captured["url"]
    assert "geometries=geojson" in captured["url"]
    assert "alternatives=true" in captured["url"]
    expected_timeout = get_settings().external_api_timeout_seconds
    assert captured["timeout"].get("read") == expected_timeout


@pytest.mark.parametrize("mode", ["timeout", "http_503", "bad_code"])
async def test_compute_road_route_fallback_haversine_135(mode: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if mode == "http_503":
            return httpx.Response(503, text="down")
        return httpx.Response(200, json={"code": "NoRoute", "routes": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route([CH_BKS, CIKARANG_DEST], client=client)

    expected_dist = (
        haversine_km(CH_BKS[0], CH_BKS[1], CIKARANG_DEST[0], CIKARANG_DEST[1])
        * Decimal("1.35")
    ).quantize(Decimal("0.001"))
    expected_duration = ((expected_dist / Decimal("32.0")) * Decimal("60")).quantize(
        Decimal("0.01")
    )
    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is False
    assert result.distance_km == expected_dist
    assert result.duration_min == expected_duration
    assert result.geometry["type"] == "LineString"
    assert len(result.geometry["coordinates"]) >= 2
    assert result.geometry["coordinates"][0] == [CH_BKS[1], CH_BKS[0]]
    assert result.geometry["coordinates"][-1] == [CIKARANG_DEST[1], CIKARANG_DEST[0]]


async def test_compute_road_route_picks_clear_osrm_alternative_for_flood_polygon() -> None:
    flooded_route = _osrm_route(
        [[107.00, -6.265], [107.07, -6.265], [107.14, -6.265]],
        distance_m=15500.0,
        duration_s=1500.0,
    )
    clear_alt = _osrm_route(
        [[107.00, -6.265], [107.01, -6.215], [107.13, -6.215], [107.14, -6.265]],
        distance_m=22400.0,
        duration_s=2100.0,
    )
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(200, json={"code": "Ok", "routes": [flooded_route, clear_alt]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [WEST_BEKASI, EAST_CIKARANG],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert request_count == 1
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is True
    assert result.distance_km == Decimal("22.400")
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_requeries_osrm_with_bypass_when_all_routes_flooded() -> None:
    urls: list[str] = []
    flooded_route = _osrm_route([[107.00, -6.265], [107.07, -6.265], [107.14, -6.265]])
    bypass_route = _osrm_route(
        [[107.00, -6.265], [107.015, -6.215], [107.125, -6.215], [107.14, -6.265]],
        distance_m=24100.0,
        duration_s=2280.0,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(200, json={"code": "Ok", "routes": [flooded_route]})
        return httpx.Response(200, json={"code": "Ok", "routes": [bypass_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [WEST_BEKASI, EAST_CIKARANG],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert len(urls) == 2
    # Second OSRM URL must include at least one bypass waypoint (3+ semicolon-separated coords)
    coords_part = urls[1].split("/driving/")[1].split("?")[0]
    assert len(coords_part.split(";")) >= 3
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (CH_BKS, CIKARANG_DEST),          # diagonal crossing across Bekasi flood corridor
        (WEST_BEKASI, EAST_CIKARANG),     # horizontal crossing
        ((-6.22, 107.07), (-6.31, 107.07)),  # vertical crossing
    ],
)
async def test_compute_road_route_fallback_avoids_bekasi_flood_polygon(
    start: tuple[float, float], end: tuple[float, float]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="osrm down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [start, end],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert result.geometry["type"] == "LineString"
    assert result.geometry["coordinates"][0] == [start[1], start[0]]
    assert result.geometry["coordinates"][-1] == [end[1], end[0]]
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False
    assert result.distance_km > haversine_km(start[0], start[1], end[0], end[1]) * Decimal("1.35")


async def test_compute_road_route_falls_back_when_osrm_bypass_requery_still_flooded() -> None:
    flooded_route = _osrm_route([[107.00, -6.265], [107.07, -6.265], [107.14, -6.265]])
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"code": "Ok", "routes": [flooded_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [WEST_BEKASI, EAST_CIKARANG],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert calls >= 2
    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_endpoint_inside_polygon_reports_not_avoided() -> None:
    trk_03_inside_flood = (-6.2550, 107.0650)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="osrm down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [trk_03_inside_flood, CH_BKS],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is False


async def test_compute_road_route_endpoint_inside_polygon_keeps_live_osrm() -> None:
    inside_flood = (-6.2650, 107.0700)
    live_route = _osrm_route(
        [[107.0700, -6.2650], [107.0200, -6.2550], [106.9924, -6.2415]],
        distance_m=10500.0,
        duration_s=900.0,
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"code": "Ok", "routes": [live_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [inside_flood, CH_BKS],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert calls == 1
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is False


async def test_compute_road_route_trk03_seeded_outside_flood_bypasses_live_osrm() -> None:
    trk_03_seeded = (-6.2650, 107.1250)
    assert (
        polyline_intersects_polygon([[trk_03_seeded[1], trk_03_seeded[0]]], BEKASI_FLOOD_POLYGON)
        is False
    )
    assert (
        polyline_intersects_polygon(
            [[trk_03_seeded[1], trk_03_seeded[0]], [CH_BKS[1], CH_BKS[0]]],
            BEKASI_FLOOD_POLYGON,
        )
        is True
    )

    flooded_direct = _osrm_route(
        [[107.1250, -6.2650], [107.0700, -6.2600], [106.9924, -6.2415]],
        distance_m=15400.0,
        duration_s=1300.0,
    )
    clear_bypass = _osrm_route(
        [[107.1250, -6.2650], [107.1200, -6.2150], [107.0150, -6.2150], [106.9924, -6.2415]],
        distance_m=19800.0,
        duration_s=1750.0,
    )
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(200, json={"code": "Ok", "routes": [flooded_direct]})
        return httpx.Response(200, json={"code": "Ok", "routes": [clear_bypass]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [trk_03_seeded, CH_BKS],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert len(urls) == 2
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_bypasses_curved_osrm_road_when_straight_line_is_clear() -> None:
    # Straight line at lat -6.240 stays north of BEKASI_FLOOD_POLYGON (max_lat -6.25),
    # while OSRM's curved road dips south into the flood zone at lat -6.265.
    start = (-6.240, 106.990)
    end = (-6.240, 107.150)
    urls: list[str] = []
    curved_flooded = _osrm_route(
        [[106.990, -6.240], [107.070, -6.265], [107.150, -6.240]],
        distance_m=19200.0,
        duration_s=1700.0,
    )
    clear_bypass = _osrm_route(
        [[106.990, -6.240], [107.070, -6.215], [107.150, -6.240]],
        distance_m=21500.0,
        duration_s=1950.0,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(200, json={"code": "Ok", "routes": [curved_flooded]})
        return httpx.Response(200, json={"code": "Ok", "routes": [clear_bypass]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [start, end],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert len(urls) == 2
    coords_part = urls[1].split("/driving/")[1].split("?")[0]
    assert len(coords_part.split(";")) >= 3
    assert result.provider == "osrm"
    assert result.is_fallback is False
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_curved_road_fallback_reports_avoided_hazard() -> None:
    start = (-6.240, 106.990)
    end = (-6.240, 107.150)
    curved_flooded = _osrm_route([[106.990, -6.240], [107.070, -6.265], [107.150, -6.240]])
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"code": "Ok", "routes": [curved_flooded]})
        return httpx.Response(503, text="bypass osrm down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [start, end],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert calls == 2
    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


@pytest.mark.parametrize(
    "bad_route",
    [
        _osrm_route([[107.0], [107.1, -6.2]]),
        _osrm_route([["bad", -6.2], [107.1, -6.2]]),
        _osrm_route([[True, -6.2], [107.1, -6.2]]),
        _osrm_route([[107.0, -6.2, 10.0], [107.1, -6.2]]),
        _osrm_route([[float("nan"), -6.2], [107.1, -6.2]]),
        _osrm_route([[107.0, -6.2], [107.1, -6.2]], distance_m=-10.0),
        _osrm_route([[107.0, -6.2], [107.1, -6.2]], duration_s=-5.0),
    ],
)
async def test_compute_road_route_malformed_osrm_payload_falls_back_safely(
    bad_route: dict[str, Any],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "Ok", "routes": [bad_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [CH_BKS, CIKARANG_DEST],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_shares_timeout_deadline_across_bypass_requeries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr("app.external.routing.time.monotonic", lambda: clock[0])
    flooded_route = _osrm_route([[107.00, -6.265], [107.07, -6.265], [107.14, -6.265]])
    timeouts_seen: list[float | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts_seen.append(request.extensions.get("timeout", {}).get("read"))
        if len(timeouts_seen) == 1:
            clock[0] = 102.6  # consume 2.6s of the 3.0s shared budget
        else:
            clock[0] = 103.1  # exhaust remaining budget
        return httpx.Response(200, json={"code": "Ok", "routes": [flooded_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [WEST_BEKASI, EAST_CIKARANG],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert len(timeouts_seen) == 2
    assert timeouts_seen[0] == pytest.approx(3.0, abs=1e-6)
    assert timeouts_seen[1] == pytest.approx(0.4, abs=1e-6)
    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False


async def test_compute_road_route_skips_bypass_requery_when_deadline_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [200.0]
    monkeypatch.setattr("app.external.routing.time.monotonic", lambda: clock[0])
    flooded_route = _osrm_route([[107.00, -6.265], [107.07, -6.265], [107.14, -6.265]])
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        clock[0] = 203.2  # initial call overran the 3.0s budget
        return httpx.Response(200, json={"code": "Ok", "routes": [flooded_route]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await compute_road_route(
            [WEST_BEKASI, EAST_CIKARANG],
            hazard_polygon=BEKASI_FLOOD_POLYGON,
            client=client,
        )

    assert calls == 1
    assert result.provider == "haversine_fallback"
    assert result.is_fallback is True
    assert result.avoided_hazard is True
    assert polyline_intersects_polygon(result.geometry["coordinates"], BEKASI_FLOOD_POLYGON) is False
