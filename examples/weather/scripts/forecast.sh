#!/bin/sh
# weather bundle: Open-Meteo current + 3-day forecast. Args: lat lon
# No dependencies beyond curl — thin adapter, prints a compact summary.
LAT="$1"
LON="$2"
if [ -z "$LAT" ] || [ -z "$LON" ]; then
  echo "usage: forecast.sh <latitude> <longitude>" >&2
  exit 2
fi

curl -sf --max-time 15 "https://api.open-meteo.com/v1/forecast?latitude=${LAT}&longitude=${LON}&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code&timezone=auto&forecast_days=3" \
  | jq -r '
      "Current: \(.current.temperature_2m)C, code \(.current.weather_code), wind \(.current.wind_speed_10m) km/h, humidity \(.current.relative_humidity_2m)%",
      (.daily as $d | range(0; ($d.time|length)) |
        "\($d.time[.]): high \($d.temperature_2m_max[.])C low \($d.temperature_2m_min[.])C rain \($d.precipitation_probability_max[.])% code \($d.weather_code[.])")
    '
