"""Normalize metrics and compute the weighted composite score."""
from __future__ import annotations

import pandas as pd

from src.config import METRICS


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Min-max scale each present metric to 0..100, inverting where lower is better.

    Adds a `<key>__norm` column for every metric found in `df`.
    """
    out = df.copy()
    for m in METRICS:
        if m.key not in out.columns:
            continue
        col = out[m.key].astype(float)
        lo, hi = col.min(), col.max()
        scaled = (col - lo) / (hi - lo) if hi > lo else col * 0.0
        out[f"{m.key}__norm"] = (scaled if m.higher_better else 1 - scaled) * 100
    return out


def composite(df: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted average of normalized metrics, computed per city over its
    *available* metrics only.

    A missing value (e.g. no municipal police count for a sheriff-policed city)
    neither breaks nor penalizes the score — it simply doesn't contribute, and
    the remaining metrics are re-weighted to fill the gap. `weights` maps metric
    key -> 0..1.
    """
    active = [m for m in METRICS if f"{m.key}__norm" in df.columns]
    if not active:
        return pd.Series(0.0, index=df.index)
    norm = pd.DataFrame({m.key: df[f"{m.key}__norm"] for m in active}, index=df.index)
    w = pd.Series({m.key: weights.get(m.key, 0.0) for m in active})
    score = (norm.fillna(0.0) * w).sum(axis=1)
    denom = (norm.notna() * w).sum(axis=1).replace(0.0, 1.0)
    return score / denom
