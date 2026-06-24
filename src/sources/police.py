"""Police officer counts via the FBI Crime Data Explorer (CDE).

Source: FBI CDE police-employment (LEOKA) data, agency-level, mapped to city by
matching municipal agency names to our city names within each state. Requires a
free api.data.gov key (config FBI_CDE_API_KEY). Without a key — or while the CDE
upstream is unreachable — this returns no column and the metric is simply
omitted until the data can be pulled. Produces column: police_officers (sworn
officers, latest available year per agency).

To bound the number of (slow) CDE calls, we pull each state's agency list once,
keep only agencies whose normalized name matches one of our cities, and query
police-employment for those agencies only (<= number of cities, not every
agency in the state).

Run standalone:  python3 -m src.sources.police
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from src.config import RAW_DIR, STATES, get_fbi_key

CDE_BASE = "https://api.usa.gov/crime/fbi/cde"
PE_FROM, PE_TO = 2018, 2023  # ask for a range; we keep the latest non-null year
CACHE = RAW_DIR / "police.parquet"

# A police-employment record can spell the sworn-officer count a few ways across
# CDE revisions; try direct count fields first, then male+female components.
_OFFICER_KEYS = (
    "officer_count", "pe_officer_ct", "total_officers", "sworn_officers",
    "officers", "officer", "total_pe_officer",
)
_MF_OFFICER = (
    ("male_officer", "female_officer"),
    ("male_officers", "female_officers"),
    ("male_officer_ct", "female_officer_ct"),
)
# Suffixes stripped so "Los Angeles Police Department" -> "los angeles".
_AGENCY_SUFFIXES = (
    " police department", " police dept", " department of public safety",
    " dept of public safety", " public safety department", " public safety",
    " police services", " police", " marshal's office", " marshals office",
)


def _get(url: str, tries: int = 4, timeout: int = 30) -> object:
    """GET + JSON with retry/backoff; raises the last error if all tries fail."""
    last: Exception | None = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
            last = e
            time.sleep(2 * (i + 1))
    assert last is not None
    raise last


def _agency_list(state_abbr: str, key: str) -> list:
    """Return ALL agency objects for a state.

    The CDE response is a dict keyed by county name, each value a list of agency
    objects (it can also come keyed by ORI -> object); flatten every shape into
    one list so we don't silently keep just the first county.
    """
    url = f"{CDE_BASE}/agency/byStateAbbr/{state_abbr}?API_KEY={urllib.parse.quote(key)}"
    data = _get(url)
    if isinstance(data, list):
        return [a for a in data if isinstance(a, dict)]
    agencies: list = []
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                agencies.extend(a for a in v if isinstance(a, dict))
            elif isinstance(v, dict):
                agencies.append(v)
    return agencies


def _norm(name: str | None) -> str:
    s = (name or "").strip().lower()
    for suf in _AGENCY_SUFFIXES:
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s.strip()


def _officer_count(rec: dict) -> int | None:
    for k in _OFFICER_KEYS:
        v = rec.get(k)
        if isinstance(v, (int, float)) and v >= 0:
            return int(v)
    for mk, fk in _MF_OFFICER:
        if rec.get(mk) is not None and rec.get(fk) is not None:
            try:
                return int(rec[mk]) + int(rec[fk])
            except (TypeError, ValueError):
                pass
    return None


def _latest_officers(ori: str, key: str) -> int | None:
    """Latest non-null sworn-officer count for an agency over the year range."""
    url = (f"{CDE_BASE}/pe/agency/{ori}/byYearRange"
           f"?from={PE_FROM}&to={PE_TO}&API_KEY={urllib.parse.quote(key)}")
    data = _get(url)
    recs = data.get("data", data) if isinstance(data, dict) else data
    if not isinstance(recs, list):
        return None
    best_year, best = -1, None
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        try:
            yr = int(rec.get("data_year") or rec.get("year") or 0)
        except (TypeError, ValueError):
            yr = 0
        cnt = _officer_count(rec)
        if cnt is not None and yr >= best_year:
            best_year, best = yr, cnt
    return best


def _empty() -> pd.DataFrame:
    return pd.DataFrame({"city_id": pd.Series(dtype="object"),
                         "police_officers": pd.Series(dtype="float")})


def fetch(places: pd.DataFrame, refresh: bool = False) -> pd.DataFrame:
    key = get_fbi_key()
    if not key:
        print("  [police] FBI_CDE_API_KEY not set — skipping. "
              "Add a free key from https://api.data.gov/signup/ to enable.")
        return _empty()
    if CACHE.exists() and not refresh:
        return pd.read_parquet(CACHE)

    # Map (state, normalized city name) -> city_id so we only query matched agencies.
    targets: dict[tuple[str, str], str] = {
        (r.state, _norm(r.name)): r.city_id for r in places.itertuples()
    }
    counts: dict[str, int] = {}
    for usps in STATES:
        try:
            agencies = _agency_list(usps, key)
        except Exception as e:  # CDE upstream down/unreachable — degrade gracefully
            print(f"  [police] {usps}: CDE agency list unavailable ({type(e).__name__}); "
                  "skipping police metric. Re-run when the FBI CDE API is reachable.")
            return _empty()
        matched = 0
        for a in agencies:
            if not isinstance(a, dict):
                continue
            ori = a.get("ori")
            if not ori:
                continue
            for nm in (_norm(a.get("agency_name")), _norm(a.get("pub_agency_name"))):
                cid = targets.get((usps, nm))
                if cid:
                    try:
                        cnt = _latest_officers(ori, key)
                    except Exception:
                        cnt = None
                    if cnt is not None:
                        counts[cid] = counts.get(cid, 0) + cnt
                        matched += 1
                    break
        print(f"  [police] {usps}: {len(agencies)} agencies, "
              f"matched {matched} city departments")

    out = pd.DataFrame(
        [(cid, n) for cid, n in counts.items()],
        columns=["city_id", "police_officers"],
    )
    if out.empty:
        return _empty()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    out.to_parquet(CACHE, index=False)
    return out


if __name__ == "__main__":
    base = pd.read_parquet(RAW_DIR / "cities_base.parquet")
    out = fetch(base, refresh=True)
    if out.empty:
        print("\nNo police data (no key or CDE unreachable).")
    else:
        merged = base[["city_id", "name", "state"]].merge(out, on="city_id")
        print(f"\nPolice officer counts for {len(merged)} cities\n")
        print(merged.sort_values("police_officers", ascending=False)
              .head(15).to_string(index=False))
