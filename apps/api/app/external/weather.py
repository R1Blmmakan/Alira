from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.config import get_settings

_OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
_TWO_DP = Decimal("0.01")

_SEVERE_RAIN_MM = Decimal("7.5")
_SEVERE_WIND_KMH = Decimal("40")
_SEVERE_WMO_CODES = frozenset({65, 82, 95, 96, 99})

_MODERATE_PRECIP_MM = Decimal("1.5")
_MODERATE_WIND_KMH = Decimal("25")
_MODERATE_WMO_CODES = frozenset({53, 55, 61, 63, 80, 81})

_WMO_CONDITION_LABELS: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}

class WeatherReading(BaseModel):
    lat: float
    lng: float
    ambient_temp_c: Decimal
    precipitation_mm: Decimal
    rain_mm: Decimal
    wind_speed_kmh: Decimal
    weather_code: int
    condition_label: str
    risk_level: Literal["LOW", "MODERATE", "SEVERE"]
    speed_multiplier: Decimal
    is_fallback: bool
    observed_at: str


_last_weather_reading: WeatherReading | None = None


def clear_weather_cache() -> None:
    """Clear the module-level last-known-good Open-Meteo cache."""
    global _last_weather_reading
    _last_weather_reading = None


def _to_decimal(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ValueError(f"Expected numeric weather field, got {value!r}")
    return Decimal(str(value)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _classify_weather_risk(
    *,
    rain_mm: Decimal,
    precipitation_mm: Decimal,
    wind_speed_kmh: Decimal,
    weather_code: int,
) -> tuple[Literal["LOW", "MODERATE", "SEVERE"], Decimal]:
    if (
        rain_mm >= _SEVERE_RAIN_MM
        or wind_speed_kmh >= _SEVERE_WIND_KMH
        or weather_code in _SEVERE_WMO_CODES
    ):
        return "SEVERE", Decimal("0.58")
    if (
        rain_mm >= _MODERATE_PRECIP_MM
        or precipitation_mm >= _MODERATE_PRECIP_MM
        or wind_speed_kmh >= _MODERATE_WIND_KMH
        or weather_code in _MODERATE_WMO_CODES
    ):
        return "MODERATE", Decimal("0.78")
    return "LOW", Decimal("1.00")


def _build_fallback_reading(lat: float, lng: float) -> WeatherReading:
    if _last_weather_reading is not None:
        return _last_weather_reading.model_copy(update={"is_fallback": True})
    return WeatherReading(
        lat=lat,
        lng=lng,
        ambient_temp_c=Decimal("30.50"),
        precipitation_mm=Decimal("0.00"),
        rain_mm=Decimal("0.00"),
        wind_speed_kmh=Decimal("8.00"),
        weather_code=2,
        condition_label=_WMO_CONDITION_LABELS[2],
        risk_level="LOW",
        speed_multiplier=Decimal("1.00"),
        is_fallback=True,
        observed_at=datetime.now(timezone.utc).isoformat(),
    )


def _parse_open_meteo_response(lat: float, lng: float, payload: Any) -> WeatherReading:
    if not isinstance(payload, dict):
        raise ValueError("Open-Meteo payload must be a JSON object")
    current = payload.get("current")
    if not isinstance(current, dict):
        raise ValueError("Open-Meteo payload missing 'current' object")

    ambient_temp_c = _to_decimal(current.get("temperature_2m"))
    precipitation_mm = _to_decimal(current.get("precipitation"))
    rain_mm = _to_decimal(current.get("rain"))
    wind_speed_kmh = _to_decimal(current.get("wind_speed_10m"))

    raw_code = current.get("weather_code")
    if raw_code is None or isinstance(raw_code, bool):
        raise ValueError("Open-Meteo payload missing 'weather_code'")
    weather_code = int(raw_code)

    raw_time = current.get("time")
    observed_at = (
        raw_time
        if isinstance(raw_time, str) and raw_time.strip()
        else datetime.now(timezone.utc).isoformat()
    )
    risk_level, speed_multiplier = _classify_weather_risk(
        rain_mm=rain_mm,
        precipitation_mm=precipitation_mm,
        wind_speed_kmh=wind_speed_kmh,
        weather_code=weather_code,
    )
    return WeatherReading(
        lat=lat,
        lng=lng,
        ambient_temp_c=ambient_temp_c,
        precipitation_mm=precipitation_mm,
        rain_mm=rain_mm,
        wind_speed_kmh=wind_speed_kmh,
        weather_code=weather_code,
        condition_label=_WMO_CONDITION_LABELS.get(weather_code, "Cloudy / Variable"),
        risk_level=risk_level,
        speed_multiplier=speed_multiplier,
        is_fallback=False,
        observed_at=observed_at,
    )


async def fetch_open_meteo_weather(
    lat: float,
    lng: float,
    client: httpx.AsyncClient | None = None,
) -> WeatherReading:
    """Fetch current weather from Open-Meteo with strict timeout and cached/default fallback."""
    global _last_weather_reading
    timeout = get_settings().external_api_timeout_seconds
    url = (
        f"{_OPEN_METEO_URL}?latitude={lat}&longitude={lng}"
        "&current=temperature_2m,precipitation,rain,wind_speed_10m,weather_code"
    )

    try:
        if client is not None:
            response = await client.get(url, timeout=timeout)
        else:
            async with httpx.AsyncClient(timeout=timeout) as managed_client:
                response = await managed_client.get(url, timeout=timeout)
        response.raise_for_status()
        reading = _parse_open_meteo_response(lat, lng, response.json())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
        return _build_fallback_reading(lat, lng)

    _last_weather_reading = reading
    return reading
