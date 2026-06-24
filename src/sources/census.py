"""US Census ACS metrics: income, age shares, growth, home value, youth signal.

Source: Census ACS 5-year Detailed Tables API (place-level, CA + FL). Produces
columns keyed by city_id (place GEOID):
    median_income, home_value, pop_under_60, core_age_share, youth_signal, pop_growth

Age shares come from table B01001 (sex by age); we express them as a percentage
of population so small-but-young cities aren't penalized. Growth compares the
2022 and 2017 ACS 5-year totals.

Run standalone:  python3 -m src.sources.census
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

import pandas as pd

from src.config import STATES, get_census_key

ACS_TEMPLATE = "https://api.census.gov/data/{year}/acs/acs5"
CUR_YEAR, PREV_YEAR = 2022, 2017

# B01001 brackets (male 003-017, female 027-041) sum to population under 60.
_M_UNDER60 = [f"B01001_{i:03d}E" for i in range(3, 18)]
_F_UNDER60 = [f"B01001_{i:03d}E" for i in range(27, 42)]
# Kids 5-14 (youth signal): 5-9 and 10-14 brackets, both sexes.
_KIDS = ["B01001_004E", "B01001_005E", "B01001_028E", "B01001_029E"]
# Core training age ~5-44: 5-9 (004) through 40-44 (014), both sexes.
_CORE = [f"B01001_{i:03d}E" for i in range(4, 15)] + [f"B01001_{i:03d}E" for i in range(28, 39)]

_TOTAL = "B01001_001E"
_INCOME = "B19013_001E"
_HOME = "B25077_001E"
_CUR_VARS = [_TOTAL, *_M_UNDER60, *_F_UNDER60, _INCOME, _HOME]


def _pull(state_fips: str, year: int, variables: list[str], key: str) -> pd.DataFrame:
    params = {"get": ",".join(variables), "for": "place:*", "in": f"state:{state_fips}", "key": key}
    url = ACS_TEMPLATE.format(year=year) + "?" + urllib.parse.urlencode(params, safe=",")
    with urllib.request.urlopen(url, timeout=60) as r:
        data = json.loads(r.read().decode())
    df = pd.DataFrame(data[1:], columns=data[0])
    df["city_id"] = df["state"].astype(str) + df["place"].astype(str)
    for v in variables:
        df[v] = pd.to_numeric(df[v], errors="coerce")
    return df[["city_id", *variables]]


def fetch(places: pd.DataFrame) -> pd.DataFrame:
    key = get_census_key()
    cur_frames, prev_frames = [], []
    for fips in STATES.values():
        cur_frames.append(_pull(fips, CUR_YEAR, _CUR_VARS, key))
        prev_frames.append(_pull(fips, PREV_YEAR, [_TOTAL], key))
    cur = pd.concat(cur_frames, ignore_index=True)
    prev = pd.concat(prev_frames, ignore_index=True).rename(columns={_TOTAL: "pop_prev"})

    df = cur.merge(prev, on="city_id", how="left")
    total = df[_TOTAL].replace(0, pd.NA)

    out = pd.DataFrame({"city_id": df["city_id"]})
    # Medians use a negative sentinel when unavailable -> treat as missing.
    out["median_income"] = df[_INCOME].where(df[_INCOME] > 0)
    out["home_value"] = df[_HOME].where(df[_HOME] > 0)
    out["pop_under_60"] = (df[_M_UNDER60 + _F_UNDER60].sum(axis=1) / total) * 100
    out["core_age_share"] = (df[_CORE].sum(axis=1) / total) * 100
    out["youth_signal"] = (df[_KIDS].sum(axis=1) / total) * 100
    out["pop_growth"] = ((df[_TOTAL] - df["pop_prev"]) / df["pop_prev"]) * 100

    return out[out["city_id"].isin(places["city_id"])].reset_index(drop=True)


if __name__ == "__main__":
    from src.config import RAW_DIR

    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    metrics = fetch(base)
    sample = base[["city_id", "name", "state"]].merge(metrics, on="city_id").head(12)
    print(f"Census metrics for {len(metrics)} cities\n")
    with pd.option_context("display.width", 200, "display.max_columns", 20):
        print(sample.round(1).to_string(index=False))
