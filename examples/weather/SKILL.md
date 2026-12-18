---
name: weather
description: Use when asked about current weather or a forecast. Answers from Open-Meteo directly instead of probing several sources; no API key needed.
---

# Weather

Get the weather in one call, not five source probes.

## Procedure

1. Resolve the place to latitude/longitude with the geocoding tool (`weather_geocode`).
   Open-Meteo's geocoding needs only the city name; prefer the first result.
2. Fetch current conditions and the next days with the forecast tool (`weather_forecast`),
   passing the latitude and longitude from step 1.
3. Answer in one short spoken sentence: temperature, conditions, and whether rain or
   wind is worth mentioning. Celsius unless the speaker asks otherwise.

## Notes

- Open-Meteo is free and keyless; if it fails, say so plainly rather than probing
  other sites — a second source burns turns a voice caller notices.
- Warnings (storms, advisories) come from the National Weather Service API; mention
  them only when the forecast tool reports severe conditions.
