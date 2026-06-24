"""Orchestrate all sources into data/processed/cities.parquet.

Merges every available metric source onto the city universe. Sources that are
unavailable right now (e.g. an unbuilt proxy, or an upstream API outage) are
skipped with a warning rather than failing the whole build, so the dashboard
always has the metrics we *can* compute. Competition (billed Google Places) is
pulled separately and merged by merge_competition() once its cache exists.

Run from the repo root:  python3 -m src.build_dataset
"""
from __future__ import annotations

import pandas as pd

from src import city_universe
from src.config import CITIES_PARQUET, METRICS_BY_KEY, PROCESSED_DIR, RAW_DIR
from src.sources import census, geo, police, rent, schools

SOURCES = (
    ("census", census),
    ("schools", schools),
    ("police", police),
    ("geo", geo),
    ("rent", rent),
)
COMPETITION_CACHE = RAW_DIR / "competition.parquet"


def build_city_universe() -> pd.DataFrame:
    """CA + FL incorporated places >= MIN_POPULATION with centroids and population.

    Reuses the Phase 1 cache (data/raw/cities_base.parquet) when present so we
    don't re-hit the Census Gazetteer on every build.
    """
    cache = RAW_DIR / "cities_base.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    df = city_universe.build()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache, index=False)
    return df


def merge_competition(frame: pd.DataFrame) -> pd.DataFrame:
    """Merge the cached Google Places competition counts if the sweep has run."""
    if COMPETITION_CACHE.exists():
        comp = pd.read_parquet(COMPETITION_CACHE)
        return frame.merge(comp, on="city_id", how="left")
    print("  [competition] no cache yet — run the Phase 4 Google Places sweep to add it.")
    return frame


def build() -> pd.DataFrame:
    places = build_city_universe()
    frame = places
    for name, source in SOURCES:
        try:
            cols = source.fetch(places)
        except NotImplementedError:
            print(f"  [{name}] not implemented yet — skipping its metric(s).")
            continue
        except Exception as e:  # upstream outage / transient error — keep going
            print(f"  [{name}] failed ({type(e).__name__}: {e}) — skipping.")
            continue
        added = [c for c in cols.columns if c != "city_id"]
        if not added or cols.empty:
            print(f"  [{name}] returned no data — skipping its metric(s).")
            continue
        frame = frame.merge(cols, on="city_id", how="left")
        print(f"  [{name}] added: {', '.join(added)}")
    frame = merge_competition(frame)
    return frame


def _coverage(frame: pd.DataFrame) -> str:
    lines = []
    for key, m in METRICS_BY_KEY.items():
        if key in frame.columns:
            n = int(frame[key].notna().sum())
            lines.append(f"  {m.label:<24} {n}/{len(frame)} cities")
        else:
            lines.append(f"  {m.label:<24} (missing — source '{m.source}' pending)")
    return "\n".join(lines)


if __name__ == "__main__":
    df = build()
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CITIES_PARQUET, index=False)
    print(f"\nWrote {len(df)} cities to {CITIES_PARQUET}\n")
    print("Metric coverage:")
    print(_coverage(df))
