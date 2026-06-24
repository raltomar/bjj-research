"""BJJ / grappling competition counts via the Google Places API.

Per project scope, only Brazilian Jiu-Jitsu / submission-grappling gyms count as
competitors. For each city we run Places Text Search across several terms, dedupe
by place_id, drop obvious non-grappling martial-arts schools by name, and keep
only gyms within COMPETITION_RADIUS_MILES of the city center (Google's `radius`
is a soft bias, not a hard cutoff, so we filter on true haversine distance).

sweep() runs every city, caches incrementally (resumable — a mid-run failure
never re-charges completed cities), and writes:
    data/raw/competition.parquet  -> city_id, competition   (merged into dataset)
    data/raw/competitors.parquet  -> one row per competitor  (dashboard detail)

Run standalone:  python3 -m src.sources.competition
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import requests

from src.config import COMPETITION_RADIUS_MILES, RAW_DIR, get_google_places_key
from src.sources.geo import haversine_miles

PLACES_TEXT_URL = "https://maps.googleapis.com/maps/api/place/textsearch/json"
COMP_CACHE = RAW_DIR / "competition.parquet"
DETAIL_CACHE = RAW_DIR / "competitors.parquet"
# Google Places Text Search list price ~$32 / 1000 requests; used for the live estimate.
COST_PER_REQUEST = 0.032

SEARCH_TERMS = [
    "Brazilian Jiu-Jitsu",
    "jiu jitsu",
    "BJJ gym",
    "submission grappling",
    "no gi grappling",
]
# Schools matching these but with no grappling signal are likely not competitors.
EXCLUDE_HINTS = ["taekwondo", "tae kwon", "karate", "kung fu", "tkd", "krav maga"]
GRAPPLING_HINTS = ["jiu", "bjj", "grappl", "gracie"]

_REQ = [0]  # process-wide Places request counter (for cost reporting)
MAX_PAGES = 1  # pages per term; 1 keeps the sweep at ~5 requests/city (~$66 / 410 cities)


def _looks_non_grappling(name: str) -> bool:
    low = name.lower()
    return any(h in low for h in EXCLUDE_HINTS) and not any(
        g in low for g in GRAPPLING_HINTS
    )


def _text_search(query: str, lat: float, lon: float, radius_m: int, key: str) -> list[dict]:
    results: list[dict] = []
    params = {"query": query, "location": f"{lat},{lon}", "radius": radius_m, "key": key}
    for page in range(MAX_PAGES):
        resp = requests.get(PLACES_TEXT_URL, params=params, timeout=30)
        resp.raise_for_status()
        _REQ[0] += 1
        data = resp.json()
        results.extend(data.get("results", []))
        token = data.get("next_page_token")
        if not token or page + 1 >= MAX_PAGES:
            break
        time.sleep(2)  # Google needs a moment before the page token activates
        params = {"pagetoken": token, "key": key}
    return results


def count_for_city(lat: float, lon: float, radius_mi: float = COMPETITION_RADIUS_MILES) -> dict:
    """Return {'competition': int, 'competitors': [..]} within radius_mi of a center."""
    key = get_google_places_key()
    radius_m = int(radius_mi * 1609.34)
    seen: dict[str, dict] = {}
    for term in SEARCH_TERMS:
        for place in _text_search(term, lat, lon, radius_m, key):
            seen[place["place_id"]] = place

    cands = [
        {
            "name": p.get("name"),
            "place_id": pid,
            "rating": p.get("rating"),
            "reviews": p.get("user_ratings_total"),
            "lat": p["geometry"]["location"]["lat"],
            "lon": p["geometry"]["location"]["lng"],
        }
        for pid, p in seen.items()
        if not _looks_non_grappling(p.get("name", ""))
    ]
    if not cands:
        return {"competition": 0, "competitors": []}

    lats = np.array([c["lat"] for c in cands])
    lons = np.array([c["lon"] for c in cands])
    dist = haversine_miles(lat, lon, lats, lons)
    kept = [
        {**c, "dist_mi": round(float(d), 2)}
        for c, d in zip(cands, dist)
        if d <= radius_mi
    ]
    return {"competition": len(kept), "competitors": kept}


def _save(count_rows: list[tuple], detail_rows: list[dict]) -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(count_rows, columns=["city_id", "competition"]).to_parquet(COMP_CACHE, index=False)
    cols = ["city_id", "name", "place_id", "rating", "reviews", "lat", "lon", "dist_mi"]
    pd.DataFrame(detail_rows, columns=cols).to_parquet(DETAIL_CACHE, index=False)


def sweep(places: pd.DataFrame, refresh: bool = False, checkpoint_every: int = 10) -> pd.DataFrame:
    """Count competitors for every city, resumable and incrementally cached."""
    done: dict[str, int] = {}
    detail_rows: list[dict] = []
    if not refresh and COMP_CACHE.exists():
        done = dict(pd.read_parquet(COMP_CACHE).itertuples(index=False, name=None))
        if DETAIL_CACHE.exists():
            detail_rows = pd.read_parquet(DETAIL_CACHE).to_dict("records")

    todo = [r for r in places.itertuples() if r.city_id not in done]
    print(f"  [competition] {len(done)} cached, {len(todo)} to fetch "
          f"(radius {COMPETITION_RADIUS_MILES} mi)")
    for i, r in enumerate(todo, 1):
        res = count_for_city(r.lat, r.lon)
        done[r.city_id] = res["competition"]
        for c in res["competitors"]:
            detail_rows.append({"city_id": r.city_id, **c})
        if i % checkpoint_every == 0 or i == len(todo):
            _save(list(done.items()), detail_rows)
            print(f"    {i}/{len(todo)} cities | {_REQ[0]} requests "
                  f"| ~${_REQ[0] * COST_PER_REQUEST:.2f} | last: {r.name} = {res['competition']}")
    out = pd.DataFrame(list(done.items()), columns=["city_id", "competition"])
    print(f"  [competition] done: {len(out)} cities, "
          f"{_REQ[0]} requests this run (~${_REQ[0] * COST_PER_REQUEST:.2f})")
    return out


if __name__ == "__main__":
    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    out = sweep(base)
    merged = base[["city_id", "name", "state"]].merge(out, on="city_id")
    print(f"\nCompetition counts for {len(merged)} cities (top 15 most saturated):\n")
    print(merged.sort_values("competition", ascending=False).head(15).to_string(index=False))
