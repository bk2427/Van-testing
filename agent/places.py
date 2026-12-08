"""Human-readable place names for census tracts.

Federal health data is published by census tract, which nobody outside a GIS team
recognizes. This module turns a tract into something an outreach lead can say out
loud: a Chicago community area or a suburb name, plus its ZIP code.

Sources, all public domain or factual:
- ZIP code and USPS city: Census ZCTA boundaries in BigQuery
  (`bigquery-public-data.geo_us_boundaries.zip_codes`), via data_client.fetch_tract_places.
- Chicago community areas: the City of Chicago numbers its census tracts by community
  area (tract 2519 is in area 25, Austin). Newer split tracts in the 8300-8499 range
  break that pattern, so they borrow the area of the nearest conventionally numbered
  tract. Labels are approximate at community-area edges.
"""

from __future__ import annotations

import math
from typing import Any

CHICAGO_COMMUNITY_AREAS = {
    1: "Rogers Park", 2: "West Ridge", 3: "Uptown", 4: "Lincoln Square", 5: "North Center",
    6: "Lake View", 7: "Lincoln Park", 8: "Near North Side", 9: "Edison Park", 10: "Norwood Park",
    11: "Jefferson Park", 12: "Forest Glen", 13: "North Park", 14: "Albany Park", 15: "Portage Park",
    16: "Irving Park", 17: "Dunning", 18: "Montclare", 19: "Belmont Cragin", 20: "Hermosa",
    21: "Avondale", 22: "Logan Square", 23: "Humboldt Park", 24: "West Town", 25: "Austin",
    26: "West Garfield Park", 27: "East Garfield Park", 28: "Near West Side", 29: "North Lawndale",
    30: "South Lawndale (Little Village)", 31: "Lower West Side (Pilsen)", 32: "Loop",
    33: "Near South Side", 34: "Armour Square", 35: "Douglas", 36: "Oakland", 37: "Fuller Park",
    38: "Grand Boulevard", 39: "Kenwood", 40: "Washington Park", 41: "Hyde Park", 42: "Woodlawn",
    43: "South Shore", 44: "Chatham", 45: "Avalon Park", 46: "South Chicago", 47: "Burnside",
    48: "Calumet Heights", 49: "Roseland", 50: "Pullman", 51: "South Deering", 52: "East Side",
    53: "West Pullman", 54: "Riverdale", 55: "Hegewisch", 56: "Garfield Ridge", 57: "Archer Heights",
    58: "Brighton Park", 59: "McKinley Park", 60: "Bridgeport", 61: "New City", 62: "West Elsdon",
    63: "Gage Park", 64: "Clearing", 65: "West Lawn", 66: "Chicago Lawn", 67: "West Englewood",
    68: "Englewood", 69: "Greater Grand Crossing", 70: "Ashburn", 71: "Auburn Gresham",
    72: "Beverly", 73: "Washington Heights", 74: "Mount Greenwood", 75: "Morgan Park",
    76: "O'Hare", 77: "Edgewater",
}


def tract_number(geo_id: str) -> str:
    """'17031838800' -> '8388'; '17031251901' -> '2519.01'."""
    gid = str(geo_id).zfill(11)
    whole, suffix = int(gid[5:9]), gid[9:]
    return f"{whole}" if suffix == "00" else f"{whole}.{suffix}"


def _distance(a: dict[str, Any], b: dict[str, Any]) -> float:
    return math.hypot(
        (a["centroid_lat"] - b["centroid_lat"]),
        (a["centroid_lon"] - b["centroid_lon"]) * math.cos(math.radians(a["centroid_lat"])),
    )


_PLACE_SUFFIXES = (" city", " village", " town", " cdp", " borough", " township")


def _title_city(city: str | None) -> str | None:
    """'CHICAGO', 'Chicago city' and 'Oak Park village' -> 'Chicago', 'Oak Park'.

    Census place names carry a legal-type suffix ("city", "village", "CDP"); people don't say it.
    """
    if not city:
        return None
    c = " ".join(str(city).split())
    low = c.lower()
    for suffix in _PLACE_SUFFIXES:
        if low.endswith(suffix) and len(c) > len(suffix):
            c = c[: -len(suffix)]
            break
    return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in c.split()) or None


def build_labels(tracts: list[dict[str, Any]], places: tuple[dict[str, Any], ...] | list[dict[str, Any]], county_fips: str) -> dict[str, dict[str, Any]]:
    """Return {geo_id: {"name", "area", "city", "zip_code", "tract"}} for every tract."""
    place_by_id = {p["geo_id"]: p for p in places or ()}
    is_cook = str(county_fips).zfill(5) == "17031"

    def chicago_area(gid: str) -> int | None:
        n = int(str(gid).zfill(11)[5:9])
        return n // 100 if 100 <= n < 7800 and (n // 100) in CHICAGO_COMMUNITY_AREAS else None

    numbered = [t for t in tracts if chicago_area(t["geo_id"]) and t.get("centroid_lat") is not None]

    labels: dict[str, dict[str, Any]] = {}
    for t in tracts:
        gid = t["geo_id"]
        place = place_by_id.get(gid, {})
        city = _title_city(place.get("city"))
        zip_code = place.get("zip_code")
        area = None

        if is_cook:
            ca = chicago_area(gid)
            in_chicago = city == "Chicago" or (ca is not None and city is None)
            if in_chicago and ca is None and numbered and t.get("centroid_lat") is not None:
                nearest = min(numbered, key=lambda o: _distance(t, o))
                ca = chicago_area(nearest["geo_id"])
            if in_chicago and ca is not None:
                area = CHICAGO_COMMUNITY_AREAS[ca]
                city = "Chicago"

        if t.get("neighborhood"):  # fixtures and future data that already carry a name
            name = t["neighborhood"]
        elif area:
            name = f"{area}, Chicago"
        elif city:
            name = city
        else:
            name = f"Census tract {tract_number(gid)}"
        if zip_code and not t.get("neighborhood"):
            name = f"{name} {zip_code}"

        labels[gid] = {
            "name": name,
            "area": area,
            "city": city,
            "zip_code": zip_code,
            "tract": tract_number(gid),
        }
    return labels
