"""Commercial rent proxy index.

No clean free per-city commercial-real-estate dataset exists, so we approximate
local space cost from the residential price level: ACS median gross rent
(B25064_001E, monthly $). Commercial and residential rents track closely across
cities, so this orders markets by cost-of-space well enough for scoring. It is a
proxy, not a CRE quote — the UI labels it as such. Produces column:
commercial_rent (lower is better).

Run standalone:  python3 -m src.sources.rent
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

import pandas as pd

from src.config import STATES, get_census_key

ACS_URL = "https://api.census.gov/data/2022/acs/acs5"
RENT_VAR = "B25064_001E"  # median gross rent, monthly dollars


def _pull(state_fips: str, key: str) -> pd.DataFrame:
    params = {"get": RENT_VAR, "for": "place:*", "in": f"state:{state_fips}", "key": key}
    url = ACS_URL + "?" + urllib.parse.urlencode(params, safe=",")
    with urllib.request.urlopen(url, timeout=60) as r:
        data = json.loads(r.read().decode())
    df = pd.DataFrame(data[1:], columns=data[0])
    df["city_id"] = df["state"].astype(str) + df["place"].astype(str)
    df["commercial_rent"] = pd.to_numeric(df[RENT_VAR], errors="coerce")
    return df[["city_id", "commercial_rent"]]


def fetch(places: pd.DataFrame) -> pd.DataFrame:
    key = get_census_key()
    frames = [_pull(fips, key) for fips in STATES.values()]
    out = pd.concat(frames, ignore_index=True)
    out["commercial_rent"] = out["commercial_rent"].where(out["commercial_rent"] > 0)
    return out[out["city_id"].isin(places["city_id"])].reset_index(drop=True)


if __name__ == "__main__":
    from src.config import RAW_DIR

    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    out = base[["city_id", "name", "state"]].merge(fetch(base), on="city_id")
    print(f"Commercial-rent proxy (median gross rent) for {len(out)} cities\n")
    print(out.dropna(subset=["commercial_rent"])
          .sort_values("commercial_rent", ascending=False).head(12).to_string(index=False))
