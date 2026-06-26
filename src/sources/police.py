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
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from src.config import RAW_DIR, STATES, get_fbi_key

CDE_BASE = "https://api.usa.gov/crime/fbi/cde"
PE_FROM, PE_TO = 2018, 2024  # required year-range query params; keep latest year
CACHE = RAW_DIR / "police.parquet"

# Suffixes stripped so "Los Angeles Police Department" -> "los angeles".
_AGENCY_SUFFIXES = (
    " police department", " police dept", " department of public safety",
    " dept of public safety", " public safety department", " public safety",
    " police services", " police", " marshal's office", " marshals office",
)


def _get(url: str, tries: int = 6, timeout: int = 40) -> object:
    """GET + JSON with retry/backoff; raises the last error if all tries fail.

    The CDE police-employment endpoint returns intermittent 503s, so retry
    generously. A 404 means a wrong path (permanent) — fail fast, don't hammer.
    """
    last: Exception | None = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            last = e
            time.sleep(min(2 * (i + 1), 12))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
            last = e
            time.sleep(min(2 * (i + 1), 12))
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


def _aliases(name: str) -> set[str]:
    """Normalized name plus any parenthetical alias, so an 'Official (Common)'
    city name like 'San Buenaventura (Ventura)' also matches a 'Ventura Police
    Department' agency. Returns {'san buenaventura', 'ventura'}."""
    out = {_norm(re.sub(r"\(.*?\)", "", name))}
    m = re.search(r"\((.*?)\)", name)
    if m:
        out.add(_norm(m.group(1)))
    out.discard("")
    return out


def _officers_by_year(actuals: dict) -> dict[int, int]:
    """Total sworn officers per year from the PE 'actuals' block.

    Shape is {"actuals": {<series>: {<year>: value}}} with gender-split series
    ("Male Officers", "Female Officers", "Male Civilians", ...). Prefer an
    explicit officer total if one exists, else sum the male/female officer
    series; civilian series are excluded.
    """
    if not isinstance(actuals, dict):
        return {}
    officer = {k: v for k, v in actuals.items()
               if "officer" in k.lower() and "civilian" not in k.lower()
               and isinstance(v, dict)}
    use = {k: v for k, v in officer.items() if "total" in k.lower()} or officer
    out: dict[int, int] = {}
    for series in use.values():
        for yr, val in series.items():
            try:
                y, n = int(yr), int(val)
            except (TypeError, ValueError):
                continue
            out[y] = out.get(y, 0) + n
    return out


def _latest_officers(ori: str, key: str) -> int | None:
    """Latest year's total sworn-officer count for an agency (None if absent)."""
    url = (f"{CDE_BASE}/pe/agency/{ori}"
           f"?from={PE_FROM}&to={PE_TO}&API_KEY={urllib.parse.quote(key)}")
    data = _get(url)
    if not isinstance(data, dict):
        return None
    by_year = {y: n for y, n in _officers_by_year(data.get("actuals", {})).items() if n > 0}
    return by_year[max(by_year)] if by_year else None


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

    # Map (state, normalized-name-or-alias) -> city_id so we query only matched
    # agencies. Aliases also catch "Official (Common)" city names.
    targets: dict[tuple[str, str], str] = {}
    for r in places.itertuples():
        for alias in _aliases(r.name):
            targets[(r.state, alias)] = r.city_id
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
