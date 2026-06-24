"""Probe the FBI CDE API to learn the police-employment response shape."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def secret(name: str) -> str:
    for line in (ROOT / ".streamlit" / "secrets.toml").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == name:
                return v.strip().strip('"').strip("'")
    return ""


def get(url: str) -> object:
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode())


key = secret("FBI_CDE_API_KEY")
base = "https://api.usa.gov/crime/fbi/cde"

print("=== [1] agency/byStateAbbr/CA ===")
agencies = get(f"{base}/agency/byStateAbbr/CA?API_KEY={urllib.parse.quote(key)}")
print("top-level type:", type(agencies).__name__)
if isinstance(agencies, dict):
    print("top-level keys:", list(agencies.keys())[:20])
    # find the list of agencies inside
    for k, v in agencies.items():
        if isinstance(v, list):
            print(f"  list field '{k}' has {len(v)} items")
            if v:
                print("  first item keys:", list(v[0].keys()))
                print("  first item:", json.dumps(v[0], indent=2)[:800])
            break
elif isinstance(agencies, list):
    print("num agencies:", len(agencies))
    if agencies:
        print("first item keys:", list(agencies[0].keys()))
        print("sample:", json.dumps(agencies[0], indent=2)[:800])

# Try to find a municipal police ORI to test the employment endpoint
sample_ori = None
seq = agencies if isinstance(agencies, list) else next(
    (v for v in agencies.values() if isinstance(v, list)), [])
for a in seq:
    name = (a.get("agency_name") or "").lower()
    if "police" in name and a.get("ori"):
        sample_ori = a["ori"]
        print("\npicked agency:", a.get("agency_name"), "| ori:", sample_ori,
              "| keys hinting employment:",
              [k for k in a.keys() if any(t in k.lower() for t in ("offic", "employ", "pe_", "sworn"))])
        break

print("\n=== [2] pe/agency/{ori}/byYearRange ===")
if sample_ori:
    pe = get(f"{base}/pe/agency/{sample_ori}/byYearRange?from=2018&to=2022&API_KEY={urllib.parse.quote(key)}")
    print("type:", type(pe).__name__)
    print(json.dumps(pe, indent=2)[:1200])
else:
    print("no municipal ORI found to test")
