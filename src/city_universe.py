"""Phase 1 — build the CA + FL city universe (incorporated places >= MIN_POPULATION).

Joins ACS population (Census API) with place centroids (Census Gazetteer) into a
base table: city_id, name, state, population, lat, lon.

Run from the repo root:  python3 -m src.city_universe
"""
from __future__ import annotations

import io
import json
import urllib.parse
import urllib.request

import pandas as pd

from src.config import MIN_POPULATION, RAW_DIR, STATES, get_census_key

ACS_URL = "https://api.census.gov/data/2022/acs/acs5"
GAZ_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "{year}_Gazetteer/{year}_gaz_place_{fips}.txt"
)
GAZ_YEARS = (2023, 2022, 2021)
INCORPORATED = {"city", "town", "village", "borough"}

# Places whose official internal-point centroid sits offshore / off-center.
CENTROID_OVERRIDES = {
    "0667000": (37.7749, -122.4194),  # San Francisco — gazetteer point is by the Farallones
}


def _fetch_population(state_fips: str, key: str) -> pd.DataFrame:
    params = {"get": "NAME,B01003_001E", "for": "place:*", "in": f"state:{state_fips}", "key": key}
    url = ACS_URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as r:
        data = json.loads(r.read().decode())
    df = pd.DataFrame(data[1:], columns=data[0])
    df["city_id"] = df["state"].astype(str) + df["place"].astype(str)
    df["population"] = pd.to_numeric(df["B01003_001E"], errors="coerce")
    return df[["city_id", "NAME", "population"]]


def _fetch_centroids(state_fips: str) -> pd.DataFrame:
    last_err: Exception | None = None
    for year in GAZ_YEARS:
        try:
            url = GAZ_URL.format(year=year, fips=state_fips)
            with urllib.request.urlopen(url, timeout=60) as r:
                raw = r.read().decode("latin-1")
            gaz = pd.read_csv(io.StringIO(raw), sep="\t", dtype={"GEOID": str})
            gaz.columns = [c.strip() for c in gaz.columns]
            gaz = gaz.rename(columns={"INTPTLAT": "lat", "INTPTLONG": "lon"})
            gaz["lat"] = pd.to_numeric(gaz["lat"], errors="coerce")
            gaz["lon"] = pd.to_numeric(gaz["lon"].astype(str).str.strip(), errors="coerce")
            return gaz[["GEOID", "lat", "lon"]].rename(columns={"GEOID": "city_id"})
        except Exception as e:  # try an older gazetteer year
            last_err = e
    raise RuntimeError(f"Could not fetch gazetteer for state {state_fips}: {last_err}")


def all_places() -> pd.DataFrame:
    """Every CA+FL place (incorporated + CDP, all sizes) with population + centroid.

    Used as the catchment population for drive-time market size and school counts.
    """
    key = get_census_key()
    frames = []
    for usps, fips in STATES.items():
        merged = _fetch_population(fips, key).merge(_fetch_centroids(fips), on="city_id", how="left")
        merged["state"] = usps
        frames.append(merged)
    places = pd.concat(frames, ignore_index=True)
    places["place_type"] = places["NAME"].str.extract(r"\s([A-Za-z]+),", expand=False)
    places["name"] = places["NAME"].str.replace(r"\s+[A-Za-z]+,.*$", "", regex=True)
    places = places.dropna(subset=["lat", "lon"])
    for cid, (lat, lon) in CENTROID_OVERRIDES.items():
        mask = places["city_id"] == cid
        places.loc[mask, "lat"] = lat
        places.loc[mask, "lon"] = lon
    return places[["city_id", "name", "state", "population", "lat", "lon", "place_type"]]


def load_all_places(refresh: bool = False) -> pd.DataFrame:
    """Cached accessor for all_places() -> data/raw/all_places.parquet."""
    cache = RAW_DIR / "all_places.parquet"
    if cache.exists() and not refresh:
        return pd.read_parquet(cache)
    df = all_places()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache, index=False)
    return df


def build() -> pd.DataFrame:
    """Candidate cities: incorporated places with population >= MIN_POPULATION."""
    places = all_places()
    cities = places[places["place_type"].isin(INCORPORATED)]
    cities = cities[cities["population"] >= MIN_POPULATION]
    cities = cities.sort_values("population", ascending=False).reset_index(drop=True)
    return cities[["city_id", "name", "state", "population", "lat", "lon"]]


if __name__ == "__main__":
    df = build()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(RAW_DIR / "cities_base.parquet", index=False)
    print(f"Built {len(df)} cities (CA+FL, pop >= {MIN_POPULATION:,})\n")
    print(df.head(15).to_string(index=False))
    print("\nBy state:")
    print(df.groupby("state").size().to_string())
