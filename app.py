"""Streamlit dashboard — BJJ gym site selection (California & Florida).

Filter on real metric values; the map (fit-colored pins + optional heatmap) and
the ranked table update together. Click a row to fly to that city and see its
metric breakdown and the actual competitor gyms nearby.

Run from the repo root:  streamlit run app.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st
from pydeck.data_utils import compute_view

from src import scoring
from src.config import CITIES_PARQUET, METRICS, METRICS_BY_KEY, RAW_DIR

_STYLE = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600;9..144,900&family=Archivo:wght@400;500;600;700&display=swap');
.stApp { font-family:'Archivo', system-ui, sans-serif; }
h1,h2,h3,h4,[data-testid="stHeading"] {
  font-family:'Fraunces', Georgia, serif !important; letter-spacing:-.015em; color:#F0EADB;
}
[data-testid="stHeading"] h2,[data-testid="stHeading"] h3 {
  border-bottom:1px solid rgba(199,154,62,.30); padding-bottom:.28rem;
}
section[data-testid="stSidebar"] { border-right:1px solid rgba(236,230,216,.08); }
section[data-testid="stSidebar"] [data-testid="stHeading"] h2 {
  font-size:.82rem !important; text-transform:uppercase; letter-spacing:.16em;
  color:#C79A3E !important; border:none;
}
.hero { margin:.2rem 0 1.5rem; }
.hero .eyebrow { font-family:'Archivo',sans-serif; font-weight:700; font-size:.72rem;
  letter-spacing:.26em; color:#C79A3E; }
.hero h1 { font-weight:900; font-size:2.9rem; line-height:1.02; margin:.28rem 0 .2rem; border:none; }
.hero .sub { color:#A89E89; font-size:1.02rem; margin:0; }
.block-container { padding-top:2.2rem; padding-bottom:3rem; max-width:1560px; }
[data-testid="stCaptionContainer"] { color:#8F8675 !important; }
</style>
"""

st.set_page_config(page_title="BJJ Gym Site Finder", layout="wide")
st.markdown(_STYLE, unsafe_allow_html=True)
st.markdown(
    "<div class='hero'>"
    "<span class='eyebrow'>SITE SELECTION · CALIFORNIA / FLORIDA</span>"
    "<h1>BJJ Gym Site Finder</h1>"
    "<p class='sub'>Filter on real market metrics, then rank every city by overall fit.</p>"
    "</div>",
    unsafe_allow_html=True,
)


@st.cache_data
def load_cities() -> pd.DataFrame | None:
    return pd.read_parquet(CITIES_PARQUET) if CITIES_PARQUET.exists() else None


@st.cache_data
def load_competitors() -> pd.DataFrame | None:
    f = RAW_DIR / "competitors.parquet"
    return pd.read_parquet(f) if f.exists() else None


def score_to_rgb(t: float) -> list[int]:
    """Map a 0..1 score to a red(low) -> yellow -> green(high) color."""
    t = 0.0 if np.isnan(t) else max(0.0, min(1.0, t))
    if t < 0.5:
        r, g = 230, int(80 + 2 * t * 175)
    else:
        r, g = int(230 - 2 * (t - 0.5) * 200), 230
    return [r, g, 70]


# Filter sliders operate in each metric's real units; format them by unit type.
_MONEY_KEYS = {"median_income", "home_value", "commercial_rent"}
_COUNT_KEYS = {"competition", "schools_nearby", "market_size", "police_officers"}


def _slider_spec(key: str, lo: float, hi: float) -> tuple[float, str]:
    """Step size and printf format for a metric's filter slider, by unit type."""
    rng = hi - lo
    if key in _MONEY_KEYS:
        return float(min(max(100.0, round(rng / 100)), rng)), "$%d"
    if key in _COUNT_KEYS:
        return float(min(max(1.0, round(rng / 100)), rng)), "%d"
    return float(round(rng / 100, 2) or 0.1), "%.1f"


# Short headers for the wide all-metrics table; full label shown on hover.
_COL_LABELS = {
    "competition": "Compset", "schools_nearby": "Schools", "market_size": "Market",
    "median_income": "Income", "home_value": "Home value", "commercial_rent": "Rent",
    "pop_under_60": "Under-60%", "core_age_share": "Age 5–45%", "youth_signal": "Youth",
    "pop_growth": "Growth%", "beach_distance": "Beach mi", "military_distance": "Base mi",
    "police_officers": "Police",
}


def _col_format(key: str) -> str:
    if key == "market_size":
        return "compact"          # 4,778,587 -> "4.8M"
    if key in _MONEY_KEYS:
        return "dollar"           # 187217 -> "$187,217"
    if key in _COUNT_KEYS:
        return "%d"
    return "%.1f"


cities = load_cities()
if cities is None:
    st.info("No dataset yet. Generate it with `python3 -m src.build_dataset`, then reload.")
    st.stop()
competitors = load_competitors()

present = [m for m in METRICS if m.key in cities.columns]
missing = [m for m in METRICS if m.key not in cities.columns]

# ---- Sidebar: filters + live metric weights ----
st.sidebar.header("Filters")
all_states = sorted(cities["state"].unique())
pick_states = st.sidebar.multiselect("States", all_states, default=all_states)
pop_lo, pop_hi = int(cities["population"].min()), int(cities["population"].max())
pop_range = st.sidebar.slider(
    "Population", pop_lo, pop_hi, (pop_lo, pop_hi), step=1000, format="%d",
    help="Filter cities by population (scope floor is 20,000).")
st.sidebar.caption(f"{pop_range[0]:,} – {pop_range[1]:,} residents")
show_heat = st.sidebar.toggle("Heatmap overlay", value=False,
                              help="Geographic intensity of opportunity (weighted by score)")
top_n = st.sidebar.slider("Show top N cities", 10, len(cities), min(50, len(cities)), 5)

st.sidebar.header("Metric criteria")
st.sidebar.caption("Set the actual values you require (≥ for higher-is-better, "
                   "≤ for lower). Cities are filtered, then ranked by overall fit.")
filters: dict[str, tuple[str, float]] = {}
for m in present:
    col = cities[m.key].dropna()
    if col.empty or col.min() >= col.max():
        continue
    lo, hi = float(col.min()), float(col.max())
    step, fmt = _slider_spec(m.key, lo, hi)
    if m.higher_better:
        filters[m.key] = ("min", st.sidebar.slider(
            f"{m.label}  ≥", lo, hi, lo, step, format=fmt, help=m.note or None))
    else:
        filters[m.key] = ("max", st.sidebar.slider(
            f"{m.label}  ≤", lo, hi, hi, step, format=fmt, help=m.note or None))

# ---- Equal-weight fit score, then filter on actual metric values ----
df = cities[cities["state"].isin(pick_states)].copy() if pick_states else cities.copy()
df = df[df["population"].between(*pop_range)]
scored = scoring.normalize(df)
scored["score"] = scoring.composite(scored, {m.key: 1.0 for m in present})

mask = pd.Series(True, index=scored.index)
for key, (kind, thr) in filters.items():
    col = scored[key]
    keep = col >= thr if kind == "min" else col <= thr
    mask &= keep | col.isna()  # missing data never excludes a city
scored = scored[mask]
if scored.empty:
    st.warning("No cities match these criteria — loosen a filter in the sidebar.")
    st.stop()

scored = scored.sort_values("score", ascending=False).reset_index(drop=True)
scored["rank"] = np.arange(1, len(scored) + 1)

s_lo, s_hi = scored["score"].min(), scored["score"].max()
norm_t = (scored["score"] - s_lo) / (s_hi - s_lo) if s_hi > s_lo else scored["score"] * 0
scored[["r", "g", "b"]] = pd.DataFrame(
    [score_to_rgb(t) for t in norm_t], index=scored.index
)
scored["score_disp"] = scored["score"].round(1)
scored["pop_disp"] = scored["population"].map(lambda x: f"{int(x):,}")
scored["radius"] = 2200 + 70 * scored["score"]

view = scored.head(top_n).copy()

# ---- Map on top (full width), comprehensive ranked table below ----
st.subheader("Opportunity map")
map_slot = st.container()

st.subheader("Ranked candidates")
st.caption("Every metric in real units — click a row to fly the map there and open its breakdown below.")
metric_keys = [m.key for m in present]
tbl = view[["rank", "name", "state", "score_disp"] + metric_keys]
col_cfg = {
    "rank": st.column_config.NumberColumn("#", format="%d", width="small"),
    "name": st.column_config.TextColumn("City", width="medium"),
    "state": st.column_config.TextColumn("ST", width="small"),
    "score_disp": st.column_config.ProgressColumn(
        "Fit", format="%.1f", min_value=0.0, max_value=100.0),
}
for k in metric_keys:
    col_cfg[k] = st.column_config.NumberColumn(
        _COL_LABELS.get(k, METRICS_BY_KEY[k].label),
        format=_col_format(k), help=METRICS_BY_KEY[k].label)
event = st.dataframe(
    tbl, hide_index=True, width="stretch", height=460,
    column_config=col_cfg, on_select="rerun", selection_mode="single-row",
)

sel_rows = event.selection.rows if event and event.selection else []
selected = view.iloc[sel_rows[0]] if sel_rows else None

with map_slot:
    if selected is not None:
        view_state = pdk.ViewState(latitude=float(selected["lat"]),
                                   longitude=float(selected["lon"]), zoom=10.0)
    elif len(view) >= 2:
        view_state = compute_view(view[["lon", "lat"]].values, view_proportion=0.9)
    else:
        view_state = pdk.ViewState(latitude=float(view["lat"].iloc[0]),
                                   longitude=float(view["lon"].iloc[0]), zoom=9.0)

    layers = [
        pdk.Layer(
            "ScatterplotLayer", data=view,
            get_position="[lon, lat]", get_fill_color="[r, g, b, 180]",
            get_radius="radius", radius_min_pixels=3, radius_max_pixels=40,
            pickable=True, stroked=True, get_line_color=[30, 30, 30], line_width_min_pixels=0.5,
        )
    ]
    if show_heat:
        layers.insert(0, pdk.Layer(
            "HeatmapLayer", data=view,
            get_position="[lon, lat]", get_weight="score", aggregation="MEAN",
            opacity=0.55,
        ))
    if selected is not None and competitors is not None:
        cdet = competitors[competitors["city_id"] == selected["city_id"]]
        if not cdet.empty:
            layers.append(pdk.Layer(
                "ScatterplotLayer", data=cdet,
                get_position="[lon, lat]", get_fill_color=[40, 90, 230, 220],
                get_radius=350, radius_min_pixels=3, pickable=True,
            ))

    tooltip = {"html": "<b>{name}</b>, {state}<br/>Fit: {score_disp} &nbsp; Pop: {pop_disp}"
               + ("<br/>Competitors: {competition}" if "competition" in view.columns else ""),
               "style": {"backgroundColor": "#111", "color": "white"}}
    st.pydeck_chart(pdk.Deck(
        layers=layers,
        initial_view_state=view_state,
        map_provider="carto", map_style="dark", tooltip=tooltip,
    ), use_container_width=True)
    st.caption("Pins: green = stronger fit, red = weaker. Blue dots = competitor gyms "
               "for the selected city. Toggle the heatmap in the sidebar.")

# ---- Detail panel for the selected city ----
st.divider()
if selected is None:
    st.info("Select a row in the ranked table to see a city's metric breakdown and competitors.")
else:
    st.subheader(f"#{int(selected['rank'])} · {selected['name']}, {selected['state']}  —  fit {selected['score_disp']}")
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown("**Metric breakdown** — actual value and 0–100 normalized")
        rows = []
        for m in present:
            nk = f"{m.key}__norm"
            if nk in scored.columns:
                raw = selected.get(m.key)
                rows.append({
                    "metric": m.label,
                    "value": round(float(raw), 1) if pd.notna(raw) else None,
                    "normalized": round(float(selected[nk]), 1) if pd.notna(selected[nk]) else None,
                })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if missing:
            st.caption("Not yet in dataset: " + ", ".join(m.label for m in missing))
    with c2:
        st.markdown("**Nearby competitor gyms**")
        if competitors is None:
            st.caption("Run the competition sweep to populate competitor detail.")
        else:
            cdet = competitors[competitors["city_id"] == selected["city_id"]]
            if cdet.empty:
                st.success("No BJJ/grappling competitors found within the search radius.")
            else:
                show = (cdet.sort_values("dist_mi")[["name", "dist_mi", "rating", "reviews"]]
                        .rename(columns={"dist_mi": "miles"}))
                st.dataframe(show, hide_index=True, width="stretch", height=300)
                st.caption(f"{len(cdet)} competitor(s) within range.")
