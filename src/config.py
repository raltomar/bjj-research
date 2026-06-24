"""Central configuration: paths, scope, secrets access, and the metric registry."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# --- Paths ---
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
CITIES_PARQUET = PROCESSED_DIR / "cities.parquet"

# --- Scope (locked during scoping) ---
STATES = {"CA": "06", "FL": "12"}        # state -> Census FIPS
MIN_POPULATION = 20_000                   # city universe floor
DRIVE_TIME_RADIUS_MILES = 10              # proxy radius for market size
COMPETITION_RADIUS_MILES = 5             # true radius for counting competitor gyms


# --- Secrets / API keys ---
def _read_secrets_file() -> dict[str, str]:
    """Parse the flat key = \"value\" pairs in .streamlit/secrets.toml."""
    path = ROOT / ".streamlit" / "secrets.toml"
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _secret(name: str) -> str | None:
    """Resolve a secret from env, then the secrets file, then Streamlit secrets.

    Works both in the dashboard (`streamlit run`) and in plain CLI scripts.
    """
    if os.environ.get(name):
        return os.environ[name]
    from_file = _read_secrets_file().get(name)
    if from_file:
        return from_file
    try:
        import streamlit as st  # only importable when running the dashboard

        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        pass
    return None


def get_google_places_key() -> str:
    key = _secret("GOOGLE_PLACES_API_KEY")
    if not key or key == "PASTE_YOUR_NEW_KEY_HERE":
        raise RuntimeError(
            "Google Places API key not set. Put it in .streamlit/secrets.toml "
            "as GOOGLE_PLACES_API_KEY (or export the env var)."
        )
    return key


def get_census_key() -> str:
    key = _secret("CENSUS_API_KEY")
    if not key:
        raise RuntimeError(
            "Census API key required (the public no-key tier was retired). Add "
            "CENSUS_API_KEY to .streamlit/secrets.toml — free at "
            "https://api.census.gov/data/key_signup.html"
        )
    return key


def get_fbi_key() -> str | None:
    """FBI Crime Data Explorer key (api.data.gov). Optional — raises limits."""
    return _secret("FBI_CDE_API_KEY")


# --- Metric registry ---
@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    higher_better: bool      # False => value is inverted before scoring
    default_weight: float    # 0..1 importance used as the slider default
    source: str              # which sources/* module produces this column
    note: str = ""


METRICS: list[Metric] = [
    Metric("schools_nearby",    "Schools nearby",          True,  0.6, "schools"),
    Metric("police_officers",   "Police officers",         True,  0.7, "police"),
    Metric("median_income",     "Avg household income",    True,  0.8, "census"),
    Metric("pop_under_60",      "Under-60 share (%)",       True,  0.5, "census"),
    Metric("core_age_share",    "Core age 5-45 (%)",        True,  0.6, "census",
           "Prime BJJ training ages"),
    Metric("competition",       "BJJ competition",         False, 1.0, "competition",
           "Most decision-critical; fewer competitors is better"),
    Metric("beach_distance",    "Beach proximity",         False, 0.4, "geo",
           "Distance to coastline; closer is better"),
    Metric("pop_growth",        "Population growth",        True,  0.5, "census"),
    Metric("commercial_rent",   "Commercial rent",         False, 0.7, "rent",
           "Proxy index; lower is better"),
    Metric("market_size",       "Drive-time market size",   True,  0.6, "geo",
           "Population within radius (proxy)"),
    Metric("home_value",        "Median home value",        True,  0.5, "census"),
    Metric("youth_signal",      "Youth & family",           True,  0.7, "census",
           "Kids 5-15 share + school quality"),
    Metric("military_distance", "Military bases",           False, 0.5, "geo",
           "Distance to nearest base; closer is better"),
]

METRICS_BY_KEY = {m.key: m for m in METRICS}
