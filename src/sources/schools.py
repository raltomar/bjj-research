"""School counts via the Urban Institute Education Data API (NCES CCD directory).

Counts public K-12 schools within SCHOOL_RADIUS_MILES of each city centroid as a
youth-market proxy. Free API, no key required. Produces column: schools_nearby.

Run standalone:  python3 -m src.sources.schools
"""
from __future__ import annotations

import json
import urllib.request

import numpy as np
import pandas as pd

from src.config import STATES
from src.sources.geo import haversine_miles

DIRECTORY_URL = "https://educationdata.urban.org/api/v1/schools/ccd/directory/{year}/?fips={fips}"
SCHOOL_YEAR = 2021
SCHOOL_RADIUS_MILES = 5.0


def _state_school_coords(fips_int: int) -> tuple[list, list]:
    lats, lons = [], []
    url = DIRECTORY_URL.format(year=SCHOOL_YEAR, fips=fips_int)
    while url:
        with urllib.request.urlopen(url, timeout=120) as r:
            data = json.loads(r.read().decode())
        for rec in data.get("results", []):
            la, lo = rec.get("latitude"), rec.get("longitude")
            if la and lo and -90 <= la <= 90 and -180 <= lo <= 180:
                lats.append(la)
                lons.append(lo)
        url = data.get("next")
    return lats, lons


def fetch(places: pd.DataFrame) -> pd.DataFrame:
    lats, lons = [], []
    for fips in STATES.values():
        la, lo = _state_school_coords(int(fips))
        lats += la
        lons += lo
    s_lat, s_lon = np.array(lats), np.array(lons)

    rows = []
    for r in places.itertuples():
        d = haversine_miles(r.lat, r.lon, s_lat, s_lon)
        rows.append((r.city_id, int((d <= SCHOOL_RADIUS_MILES).sum())))
    return pd.DataFrame(rows, columns=["city_id", "schools_nearby"])


if __name__ == "__main__":
    from src.config import RAW_DIR

    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    out = base[["city_id", "name", "state"]].merge(fetch(base), on="city_id")
    print(f"School counts for {len(out)} cities\n")
    print(out.sort_values("schools_nearby", ascending=False).head(12).to_string(index=False))
