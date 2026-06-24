"""Geospatial metrics: beach distance, military-base distance, drive-time market size.

- beach_distance:    miles from city centroid to the nearest coastline waypoint.
- military_distance: miles to the nearest major CA/FL military installation.
- market_size:       population of all places within DRIVE_TIME_RADIUS_MILES (proxy).

Coastlines are approximated by densifying a set of anchor waypoints, so distances
are accurate to a few miles — plenty for a "near the beach" preference signal.
Produces columns: beach_distance, military_distance, market_size.

Run standalone:  python3 -m src.sources.geo
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.city_universe import load_all_places
from src.config import DRIVE_TIME_RADIUS_MILES

EARTH_MI = 3958.7613

# Coastline anchor waypoints (lat, lon), north -> south. Densified below.
_CA_COAST = [
    (41.75, -124.20), (40.80, -124.16), (39.45, -123.80), (38.91, -123.71),
    (38.33, -123.05), (38.00, -122.98), (37.77, -122.51), (37.46, -122.44),
    (36.96, -122.02), (36.60, -121.89), (36.27, -121.81), (35.64, -121.19),
    (35.37, -120.86), (35.14, -120.64), (34.45, -120.47), (34.41, -119.69),
    (34.27, -119.29), (34.03, -118.68), (34.01, -118.50), (33.75, -118.19),
    (33.66, -118.00), (33.59, -117.88), (33.46, -117.70), (33.19, -117.39),
    (32.85, -117.27), (32.71, -117.17), (32.53, -117.12),
]
_FL_ATLANTIC = [
    (30.71, -81.44), (30.29, -81.39), (29.90, -81.31), (29.21, -81.02),
    (28.39, -80.60), (27.64, -80.36), (26.71, -80.03), (26.12, -80.10),
    (25.79, -80.13), (25.40, -80.32), (25.09, -80.45), (24.71, -81.09),
    (24.55, -81.80),
]
_FL_GULF = [
    (25.14, -81.10), (25.94, -81.73), (26.14, -81.80), (26.45, -81.95),
    (27.34, -82.58), (27.77, -82.68), (27.98, -82.83), (28.61, -82.66),
    (29.13, -83.04), (29.73, -84.98), (30.18, -85.81), (30.39, -86.50),
    (30.33, -87.14),
]

# Major CA + FL military installations (name, lat, lon).
MILITARY_BASES = [
    ("Camp Pendleton", 33.38, -117.40), ("MCAS Miramar", 32.87, -117.14),
    ("Naval Base San Diego", 32.68, -117.12), ("Naval Base Coronado", 32.68, -117.18),
    ("NAS Lemoore", 36.33, -119.95), ("Travis AFB", 38.27, -121.93),
    ("Beale AFB", 39.12, -121.44), ("Fort Irwin", 35.26, -116.68),
    ("Edwards AFB", 34.92, -117.89), ("Vandenberg SFB", 34.74, -120.57),
    ("Twentynine Palms", 34.30, -116.16), ("NB Ventura County", 34.12, -119.12),
    ("Los Angeles AFB", 33.92, -118.38), ("Presidio of Monterey", 36.60, -121.92),
    ("China Lake", 35.69, -117.69),
    ("NAS Jacksonville", 30.23, -81.68), ("NS Mayport", 30.39, -81.42),
    ("NAS Pensacola", 30.35, -87.32), ("Eglin AFB", 30.46, -86.55),
    ("Hurlburt Field", 30.43, -86.69), ("Tyndall AFB", 30.07, -85.58),
    ("MacDill AFB", 27.85, -82.52), ("Patrick SFB", 28.23, -80.60),
    ("NAS Whiting Field", 30.72, -87.02), ("Homestead ARB", 25.49, -80.38),
    ("NAS Key West", 24.58, -81.69), ("Camp Blanding", 29.95, -81.98),
]


def haversine_miles(lat1, lon1, lat2, lon2):
    """Great-circle distance in miles; broadcasts over numpy arrays."""
    lat1, lon1, lat2, lon2 = map(np.radians, [lat1, lon1, lat2, lon2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    return EARTH_MI * 2 * np.arcsin(np.sqrt(a))


def _densify(anchors: list[tuple[float, float]], step_deg: float = 0.12) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for (a_lat, a_lon), (b_lat, b_lon) in zip(anchors[:-1], anchors[1:]):
        n = max(1, int(max(abs(b_lat - a_lat), abs(b_lon - a_lon)) / step_deg))
        for i in range(n):
            t = i / n
            pts.append((a_lat + (b_lat - a_lat) * t, a_lon + (b_lon - a_lon) * t))
    pts.append(anchors[-1])
    return pts


_COAST = np.array(_densify(_CA_COAST) + _densify(_FL_ATLANTIC) + _densify(_FL_GULF))
_BASES = np.array([(lat, lon) for _, lat, lon in MILITARY_BASES])


def fetch(places: pd.DataFrame) -> pd.DataFrame:
    catchment = load_all_places().dropna(subset=["population"])
    c_lat = catchment["lat"].to_numpy()
    c_lon = catchment["lon"].to_numpy()
    c_pop = catchment["population"].to_numpy()

    rows = []
    for r in places.itertuples():
        beach = haversine_miles(r.lat, r.lon, _COAST[:, 0], _COAST[:, 1]).min()
        military = haversine_miles(r.lat, r.lon, _BASES[:, 0], _BASES[:, 1]).min()
        d = haversine_miles(r.lat, r.lon, c_lat, c_lon)
        market = c_pop[d <= DRIVE_TIME_RADIUS_MILES].sum()
        rows.append((r.city_id, round(beach, 2), round(military, 2), int(market)))

    return pd.DataFrame(rows, columns=["city_id", "beach_distance", "military_distance", "market_size"])


if __name__ == "__main__":
    from src.config import RAW_DIR

    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    out = base[["city_id", "name", "state"]].merge(fetch(base), on="city_id")
    print(f"Geo metrics for {len(out)} cities\n")
    print(out.head(12).to_string(index=False))
