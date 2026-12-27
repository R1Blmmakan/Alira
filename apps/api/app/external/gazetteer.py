from decimal import Decimal, ROUND_HALF_UP
import math
import re
from typing import Any

# Canonical RFC 7946 CCW GeoJSON Polygon ([lng, lat]) covering the Bekasi-Cikarang flood corridor.
BEKASI_FLOOD_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [
        [
            [107.03, -6.28],
            [107.11, -6.28],
            [107.11, -6.25],
            [107.03, -6.25],
            [107.03, -6.28],
        ]
    ],
}

# Normalized lowercase landmark key -> (lat, lng, display_name)
JABODETABEK_LANDMARKS: dict[str, tuple[float, float, str]] = {
    "bsd": (-6.3016, 106.6525, "BSD City, Tangerang Selatan"),
    "serpong": (-6.3208, 106.6669, "Serpong, Tangerang Selatan"),
    "bintaro": (-6.2775, 106.7438, "Bintaro Jaya"),
    "pondok indah": (-6.2654, 106.7844, "Pondok Indah, Jakarta Selatan"),
    "kemang": (-6.2607, 106.8133, "Kemang, Jakarta Selatan"),
    "cawang": (-6.2458, 106.8712, "Cawang, Jakarta Timur"),
    "jagorawi": (-6.3650, 106.8950, "Tol Jagorawi"),
    "km 19 tol jagorawi": (-6.3650, 106.8950, "KM 19 Tol Jagorawi"),
    "km 19 jagorawi": (-6.3650, 106.8950, "KM 19 Tol Jagorawi"),
    "km 21": (-6.3945, 106.8915, "Rest Area KM 21 Tol Jagorawi"),
    "km 19 tol cikampek": (-6.2690, 107.0420, "Rest Area KM 19 Tol Jakarta-Cikampek"),
    "km 19 cikampek": (-6.2690, 107.0420, "Rest Area KM 19 Tol Jakarta-Cikampek"),
    "km 19": (-6.2690, 107.0420, "Rest Area KM 19 Tol Jakarta-Cikampek"),
    "km 14": (-6.2180, 106.6890, "Rest Area KM 14 Tol Jakarta-Tangerang"),
    "cibubur": (-6.3755, 106.9060, "Cibubur"),
    "cimanggis": (-6.3770, 106.8670, "Cimanggis, Depok"),
    "depok": (-6.4025, 106.7942, "Depok"),
    "margonda": (-6.3720, 106.8320, "Margonda, Depok"),
    "bogor": (-6.5971, 106.8060, "Bogor"),
    "bekasi": (-6.2383, 106.9756, "Bekasi"),
    "cikarang": (-6.2615, 107.1530, "Cikarang, Bekasi"),
    "cikampek": (-6.4167, 107.3833, "Tol Jakarta-Cikampek"),
    "tangerang": (-6.1783, 106.6319, "Tangerang"),
    "karawaci": (-6.2248, 106.6099, "Karawaci, Tangerang"),
    "pluit": (-6.1270, 106.7910, "Pluit, Jakarta Utara"),
    "ancol": (-6.1256, 106.8425, "Ancol, Jakarta Utara"),
    "sunter": (-6.1436, 106.8654, "Sunter, Jakarta Utara"),
    "kelapa gading": (-6.1574, 106.9082, "Kelapa Gading, Jakarta Utara"),
    "jakarta pusat": (-6.1862, 106.8341, "Jakarta Pusat"),
    "jakarta selatan": (-6.2615, 106.8106, "Jakarta Selatan"),
    "jakarta timur": (-6.2250, 106.9004, "Jakarta Timur"),
    "jakarta barat": (-6.1683, 106.7588, "Jakarta Barat"),
    "jakarta utara": (-6.1384, 106.8639, "Jakarta Utara"),
}

_EARTH_RADIUS_KM = 6371.0088
_KM_QUANTIZER = Decimal("0.001")
_GEOM_EPS = 1e-12

_COMPILED_LANDMARKS: tuple[tuple[re.Pattern[str], tuple[float, float, str]], ...] = tuple(
    (re.compile(rf"(?<!\w){re.escape(key)}(?!\w)"), value)
    for key, value in sorted(JABODETABEK_LANDMARKS.items(), key=lambda item: len(item[0]), reverse=True)
)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> Decimal:
    """Return great-circle distance in kilometers rounded to 3 decimal places."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    sin_half_phi = math.sin(d_phi / 2.0)
    sin_half_lambda = math.sin(d_lambda / 2.0)
    a = sin_half_phi * sin_half_phi + math.cos(phi1) * math.cos(phi2) * sin_half_lambda * sin_half_lambda
    a = min(1.0, max(0.0, a))
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return Decimal(str(_EARTH_RADIUS_KM * c)).quantize(_KM_QUANTIZER, rounding=ROUND_HALF_UP)


def resolve_jabodetabek_landmark(text: str) -> tuple[float, float, str] | None:
    """Return (lat, lng, display_name) for the longest matching Jabodetabek landmark."""
    normalized = re.sub(r"[\s\-_/]+", " ", text.lower()).strip()
    if not normalized:
        return None
    for pattern, entry in _COMPILED_LANDMARKS:
        if pattern.search(normalized):
            return entry
    return None


def _point_on_segment(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> bool:
    cross = (p[1] - a[1]) * (b[0] - a[0]) - (p[0] - a[0]) * (b[1] - a[1])
    if abs(cross) > _GEOM_EPS:
        return False
    return (
        min(a[0], b[0]) - _GEOM_EPS <= p[0] <= max(a[0], b[0]) + _GEOM_EPS
        and min(a[1], b[1]) - _GEOM_EPS <= p[1] <= max(a[1], b[1]) + _GEOM_EPS
    )


def _orientation(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]
) -> int:
    val = (b[1] - a[1]) * (c[0] - b[0]) - (b[0] - a[0]) * (c[1] - b[1])
    if abs(val) <= _GEOM_EPS:
        return 0
    return 1 if val > 0 else 2


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    o1 = _orientation(p1, p2, q1)
    o2 = _orientation(p1, p2, q2)
    o3 = _orientation(q1, q2, p1)
    o4 = _orientation(q1, q2, p2)

    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _point_on_segment(q1, p1, p2):
        return True
    if o2 == 0 and _point_on_segment(q2, p1, p2):
        return True
    if o3 == 0 and _point_on_segment(p1, q1, q2):
        return True
    if o4 == 0 and _point_on_segment(p2, q1, q2):
        return True
    return False


def _ring_edges(ring: list[tuple[float, float]]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    n = len(ring)
    if n < 2:
        return []
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for i in range(n - 1):
        edges.append((ring[i], ring[i + 1]))
    if ring[0] != ring[-1]:
        edges.append((ring[-1], ring[0]))
    return edges


def _point_in_ring(p: tuple[float, float], ring: list[tuple[float, float]], *, include_boundary: bool) -> bool:
    edges = _ring_edges(ring)
    for a, b in edges:
        if _point_on_segment(p, a, b):
            return include_boundary

    px, py = p
    inside = False
    for (x1, y1), (x2, y2) in edges:
        intersects_ray = (y1 > py) != (y2 > py)
        if intersects_ray:
            x_intersect = (x2 - x1) * (py - y1) / (y2 - y1) + x1
            if px < x_intersect:
                inside = not inside
    return inside


def _extract_rings(polygon_geojson: dict[str, Any] | None) -> list[list[tuple[float, float]]]:
    if not polygon_geojson or polygon_geojson.get("type") != "Polygon":
        return []
    raw_rings = polygon_geojson.get("coordinates")
    if not isinstance(raw_rings, list) or not raw_rings:
        return []

    rings: list[list[tuple[float, float]]] = []
    for raw_ring in raw_rings:
        if not isinstance(raw_ring, list) or len(raw_ring) < 3:
            return []
        ring = [(float(pt[0]), float(pt[1])) for pt in raw_ring]
        rings.append(ring)
    return rings


def _point_in_polygon(
    p: tuple[float, float],
    exterior: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]],
) -> bool:
    if not _point_in_ring(p, exterior, include_boundary=True):
        return False
    for hole in holes:
        if _point_in_ring(p, hole, include_boundary=False):
            return False
    return True


def polyline_intersects_polygon(
    coords: list[list[float]], polygon_geojson: dict[str, Any] | None
) -> bool:
    """Return True if any vertex or segment of a GeoJSON [lng, lat] polyline intersects the polygon."""
    if not coords:
        return False
    rings = _extract_rings(polygon_geojson)
    if not rings:
        return False

    exterior = rings[0]
    holes = rings[1:]
    points = [(float(pt[0]), float(pt[1])) for pt in coords]

    for pt in points:
        if _point_in_polygon(pt, exterior, holes):
            return True

    all_edges = [edge for ring in rings for edge in _ring_edges(ring)]
    for i in range(len(points) - 1):
        seg_start = points[i]
        seg_end = points[i + 1]
        for edge_start, edge_end in all_edges:
            if _segments_intersect(seg_start, seg_end, edge_start, edge_end):
                return True
    return False
