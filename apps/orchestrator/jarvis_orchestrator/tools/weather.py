"""Weather tool using Open-Meteo (no API key required)."""

from __future__ import annotations

import httpx


CITY_COORDS: dict[str, tuple[float, float]] = {
    "london": (51.5074, -0.1278),
    "new york": (40.7128, -74.0060),
    "san francisco": (37.7749, -122.4194),
    "tokyo": (35.6762, 139.6503),
    "paris": (48.8566, 2.3522),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "bangalore": (12.9716, 77.5946),
    "tokyo": (35.6762, 139.6503),
    "berlin": (52.5200, 13.4050),
    "sydney": (-33.8688, 151.2093),
}


async def geocode_city(city: str) -> tuple[float, float, str] | None:
    normalized = city.strip().lower()
    if normalized in CITY_COORDS:
        lat, lon = CITY_COORDS[normalized]
        return lat, lon, city.title()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1},
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if not results:
            return None
        r = results[0]
        return r["latitude"], r["longitude"], r.get("name", city)


async def get_weather(city: str | None = None, lat: float | None = None, lon: float | None = None) -> dict:
    location_name = city or "Current Location"

    try:
        if city and lat is None:
            geo = await geocode_city(city)
            if geo is None:
                return {"error": f"Could not find location: {city}"}
            lat, lon, location_name = geo

        if lat is None or lon is None:
            lat, lon = 37.7749, -122.4194
            location_name = location_name if city else "San Francisco (default)"

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
                    "daily": "temperature_2m_max,temperature_2m_min,weather_code",
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        return {"error": f"Weather service unavailable: {exc}"}

    current = data.get("current", {})
    weather_codes = {
        0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
        45: "foggy", 48: "depositing rime fog", 51: "light drizzle",
        61: "slight rain", 63: "moderate rain", 80: "rain showers",
        95: "thunderstorm",
    }
    code = current.get("weather_code", 0)
    condition = weather_codes.get(code, "unknown conditions")

    return {
        "location": location_name,
        "temperature_c": current.get("temperature_2m"),
        "humidity": current.get("relative_humidity_2m"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "condition": condition,
        "summary": (
            f"In {location_name}, it is {current.get('temperature_2m')}°C with {condition}. "
            f"Humidity is {current.get('relative_humidity_2m')}%."
        ),
    }
