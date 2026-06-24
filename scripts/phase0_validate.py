"""Phase 0 validation — Long Beach, CA.

Confirms (1) the Google Places key works and returns BJJ/grappling gyms, and
(2) Census ACS returns demographics. Reports data shape + per-city cost so we
can decide before scaling to ~400 cities.

Run from the repo root:  python3 scripts/phase0_validate.py
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ROOT / ".streamlit" / "secrets.toml"

LB_LAT, LB_LON = 33.7701, -118.1937
SEARCH_TERMS = ["Brazilian Jiu-Jitsu", "jiu jitsu", "BJJ gym", "submission grappling"]
EXCLUDE = ["taekwondo", "tae kwon", "karate", "kung fu", "tkd", "krav maga"]
GRAPPLING = ["jiu", "bjj", "grappl", "gracie"]

LEGACY_URL = "https://maps.googleapis.com/maps/api/place/textsearch/json"
NEW_URL = "https://places.googleapis.com/v1/places:searchText"


def load_secrets() -> dict:
    out = {}
    for line in SECRETS.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def get_json(url: str, params: dict) -> dict:
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=30) as r:
        return json.loads(r.read().decode())


def post_json(url: str, headers: dict, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def is_competitor(name: str) -> bool:
    low = name.lower()
    return not (any(e in low for e in EXCLUDE) and not any(g in low for g in GRAPPLING))


secrets = load_secrets()
key = secrets.get("GOOGLE_PLACES_API_KEY", "")
census_key = secrets.get("CENSUS_API_KEY", "")
req_count = 0

print("=" * 64)
print("PHASE 0 VALIDATION  —  Long Beach, CA")
print("=" * 64)

if not key or key == "PASTE_YOUR_NEW_KEY_HERE":
    raise SystemExit("No API key found in .streamlit/secrets.toml")

# --- [A] Legacy Places Text Search probe ---
print("\n[A] Google Places (legacy Text Search) probe")
legacy_ok = False
try:
    resp = get_json(LEGACY_URL, {"query": "Brazilian Jiu-Jitsu",
                                 "location": f"{LB_LAT},{LB_LON}", "radius": 8000, "key": key})
    req_count += 1
    print("    status:", resp.get("status"))
    if resp.get("status") in ("OK", "ZERO_RESULTS"):
        legacy_ok = True
    else:
        print("    error_message:", resp.get("error_message"))
except Exception as e:
    print("    ERROR:", e)

# --- [B] New Places API searchText probe ---
print("\n[B] Google Places API (New) searchText probe")
new_ok = False
try:
    resp = post_json(NEW_URL,
                     {"Content-Type": "application/json", "X-Goog-Api-Key": key,
                      "X-Goog-FieldMask": "places.displayName,places.rating,places.userRatingCount"},
                     {"textQuery": "Brazilian Jiu-Jitsu near Long Beach, CA"})
    new_ok = True
    print("    status: OK —", len(resp.get("places", [])), "places returned")
except urllib.error.HTTPError as e:
    print("    HTTP", e.code, "—", e.read().decode()[:200])
except Exception as e:
    print("    ERROR:", e)

# --- [C] Competitor list from whichever endpoint works ---
print("\n[C] BJJ/grappling competitors in Long Beach (~8 km)")
competitors: dict = {}
endpoint = None
if legacy_ok:
    endpoint = "legacy Text Search"
    for term in SEARCH_TERMS:
        resp = get_json(LEGACY_URL, {"query": term, "location": f"{LB_LAT},{LB_LON}",
                                     "radius": 8000, "key": key})
        req_count += 1
        for p in resp.get("results", []):
            nm = p.get("name", "")
            if is_competitor(nm):
                competitors[p["place_id"]] = (nm, p.get("rating"), p.get("user_ratings_total"))
elif new_ok:
    endpoint = "Places API (New) searchText"
    for term in SEARCH_TERMS:
        resp = post_json(NEW_URL,
                         {"Content-Type": "application/json", "X-Goog-Api-Key": key,
                          "X-Goog-FieldMask": "places.id,places.displayName,places.rating,places.userRatingCount"},
                         {"textQuery": f"{term} near Long Beach, CA"})
        req_count += 1
        for p in resp.get("places", []):
            nm = p.get("displayName", {}).get("text", "")
            if is_competitor(nm):
                competitors[p.get("id", nm)] = (nm, p.get("rating"), p.get("userRatingCount"))

if endpoint:
    print(f"    endpoint used:      {endpoint}")
    print(f"    unique competitors: {len(competitors)}")
    for nm, rating, revs in sorted(competitors.values(), key=lambda x: -(x[2] or 0))[:10]:
        print(f"      - {nm}  (rating {rating}, {revs} reviews)")
else:
    print("    Could not reach Places API — see [A]/[B] above for the reason.")

# --- [D] Census ACS ---
print("\n[D] Census ACS 5-year (2022) — Long Beach city, CA (place 43000)")
try:
    params = {"get": "NAME,B19013_001E,B01003_001E,B25077_001E",
              "for": "place:43000", "in": "state:06"}
    if census_key:
        params["key"] = census_key
    rows = get_json("https://api.census.gov/data/2022/acs/acs5", params)
    rec = dict(zip(rows[0], rows[1]))
    print("    name:              ", rec["NAME"])
    print("    median income:     $" + format(int(rec["B19013_001E"]), ","))
    print("    total population:   " + format(int(rec["B01003_001E"]), ","))
    print("    median home value: $" + format(int(rec["B25077_001E"]), ","))
except Exception as e:
    print("    ERROR:", e)

# --- Cost projection ---
print("\n" + "=" * 64)
per_city = req_count * 32.0 / 1000
print("COST  (Places Text Search @ ~$32 / 1000 requests)")
print(f"    requests this run:             {req_count}  ->  ${per_city:.3f} for Long Beach")
print(f"    projected ~400 cities (CA+FL):       ${per_city * 400:.2f}")
print("    Census API:                          free")
print("=" * 64)
