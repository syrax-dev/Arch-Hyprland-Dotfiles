"""Resolve an Indian postal PIN and report its current temperature."""

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def get_json(endpoint, **parameters):
    request = Request(f"{endpoint}?{urlencode(parameters)}",
                      headers={"User-Agent": "SyraxIsland/1.0"})
    with urlopen(request, timeout=6) as response:
        return json.load(response)


def temperature(pin, cache_path):
    if not re.fullmatch(r"[1-9][0-9]{5}", pin):
        return "Enter a 6-digit Indian PIN"
    try:
        cached = json.loads(cache_path.read_text())
    except (OSError, ValueError):
        cached = {}
    if cached.get("pin") != pin:
        places = get_json(
            "https://nominatim.openstreetmap.org/search",
            postalcode=pin, countrycodes="in", format="jsonv2", limit=1,
        )
        if not places:
            return "PIN not found"
        place = places[0]
        cached = {"pin": pin, "lat": place["lat"], "lon": place["lon"]}
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cached))
    forecast = get_json(
        "https://api.open-meteo.com/v1/forecast",
        latitude=cached["lat"], longitude=cached["lon"], current="temperature_2m",
    )
    return f"{forecast['current']['temperature_2m']:.0f} °C"


if __name__ == "__main__":
    try:
        print(temperature(sys.argv[1], Path(sys.argv[2])))
    except (OSError, ValueError, KeyError):
        print("Temperature unavailable")
