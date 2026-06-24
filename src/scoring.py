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
    """Weighted average of normalized metrics. `weights` maps metric key -> 0..1."""
    active = [m for m in METRICS if f"{m.key}__norm" in df.columns]
    total = sum(weights.get(m.key, 0.0) for m in active) or 1.0
    score = sum(df[f"{m.key}__norm"] * weights.get(m.key, 0.0) for m in active)
    return score / total
