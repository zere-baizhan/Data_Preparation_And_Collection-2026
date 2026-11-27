"""
Stage 6 - Exploratory data analysis and visualisation.

Reads the FINAL SQLite table (so the analysis proves what was stored),
prints descriptive / categorical / grouped statistics, and saves figures
to figures/ plus a JSON summary to data/analysis_summary.json.

Research questions
  Q1  How are magnitudes distributed, and does the catalogue follow the
      Gutenberg-Richter law (many small, few large earthquakes)?
  Q2  How does magnitude relate to focal depth?
  Q3  When did activity peak during October 2026 and what caused the peaks?
  Q4  Which regions were the most seismically active?

Run on its own:  python -m src.analysis
"""
import json
import sqlite3

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker
import numpy as np
import pandas as pd

from src import config
from src.stats import update_stats

# validated categorical slots (blue, orange, aqua) + neutral inks
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK_2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
DEPTH_COLORS = {"shallow": BLUE, "intermediate": ORANGE, "deep": AQUA}

plt.rcParams.update({
    "figure.dpi": 110, "savefig.dpi": 160, "font.size": 10,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titleweight": "bold",
    "axes.titlecolor": INK, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "xtick.color": INK_2, "ytick.color": INK_2, "axes.spines.top": False,
    "axes.spines.right": False, "legend.frameon": False,
})


def load_from_db() -> pd.DataFrame:
    if not config.DB_PATH.exists():
        raise FileNotFoundError("output.db missing - run the loader first")
    with sqlite3.connect(config.DB_PATH) as conn:
        df = pd.read_sql_query("SELECT * FROM earthquakes", conn)
    df["event_time"] = pd.to_datetime(df["event_time"], utc=True, format="ISO8601")
    df["event_date"] = pd.to_datetime(df["event_date"])
    return df


def b_value(magnitudes: np.ndarray, completeness: float, bin_width: float = 0.1) -> float:
    """Aki (1965) maximum-likelihood b-value."""
    m = magnitudes[magnitudes >= completeness]
    return np.log10(np.e) / (m.mean() - (completeness - bin_width / 2))


def describe(df: pd.DataFrame) -> dict:
    print(f"[eda] shape: {df.shape[0]} rows x {df.shape[1]} columns")
    print("[eda] dtypes:\n", df.dtypes.value_counts().to_string())
    numeric = ["magnitude", "depth_km", "significance", "station_count", "azimuthal_gap",
               "rms", "distance_from_almaty_km"]
    desc = df[numeric].describe().T.round(2)
    print("[eda] descriptive statistics:\n", desc.to_string())
    desc.to_csv(config.DATA_DIR / "eda_descriptive_stats.csv")

    extra = pd.DataFrame({
        "skewness": df[numeric].skew().round(3),
        "kurtosis": df[numeric].kurt().round(3),
        "iqr": (df[numeric].quantile(.75) - df[numeric].quantile(.25)).round(2),
    })
    print("[eda] shape statistics:\n", extra.to_string())

    categorical = {}
    for col in ["mag_type", "depth_class", "mag_class", "network", "alert", "status", "hemisphere"]:
        counts = df[col].value_counts()
        categorical[col] = {"distinct": int(counts.size), "mode": counts.index[0],
                            "mode_share_pct": round(100 * counts.iloc[0] / len(df), 1),
                            "counts": counts.to_dict()}
        print(f"[eda] {col}: {counts.to_dict()}")

    corr = df[["magnitude", "depth_km", "significance", "station_count", "felt_reports"]].corr().round(3)
    print("[eda] correlation matrix:\n", corr.to_string())
    return {"rows": len(df), "columns": df.shape[1],
            "magnitude_mean": round(df["magnitude"].mean(), 3),
            "magnitude_median": float(df["magnitude"].median()),
            "magnitude_std": round(df["magnitude"].std(), 3),
            "depth_median_km": float(df["depth_km"].median()),
            "depth_mean_km": round(df["depth_km"].mean(), 1),
            "corr_mag_sig": float(corr.loc["magnitude", "significance"]),
            "corr_mag_depth": float(corr.loc["magnitude", "depth_km"]),
            "skew_depth": float(extra.loc["depth_km", "skewness"]),
            "categorical": categorical}


def grouped(df: pd.DataFrame) -> dict:
    df = df.assign(source=np.where(df["network"] == "us", "Global network (us)", "Regional US networks"))
    by_source = df.groupby("source").agg(events=("event_id", "count"),
                                         mean_mag=("magnitude", "mean"),
                                         median_mag=("magnitude", "median"),
                                         mean_depth=("depth_km", "mean")).round(2)
    by_magtype = df.groupby("mag_type").agg(events=("event_id", "count"),
                                            mean_mag=("magnitude", "mean")).round(2) \
                   .sort_values("events", ascending=False)
    by_hemi_depth = pd.crosstab(df["hemisphere"], df["depth_class"])
    weekly = df.set_index("event_time").resample("W-SUN")["magnitude"].agg(["count", "mean", "max"]).round(2)
    print("[eda] by source:\n", by_source.to_string())
    print("[eda] by mag_type:\n", by_magtype.to_string())
    print("[eda] hemisphere x depth_class:\n", by_hemi_depth.to_string())
    print("[eda] weekly:\n", weekly.to_string())
    by_source.to_csv(config.DATA_DIR / "eda_by_source.csv")
    return {"by_source": by_source.to_dict(orient="index"),
            "by_magtype": by_magtype["events"].to_dict()}


# ----------------------------------------------------------------- figures
def fig_magnitude(df: pd.DataFrame) -> dict:
    us = df.loc[df["network"] == "us", "magnitude"].to_numpy()
    regional = df.loc[df["network"] != "us", "magnitude"].to_numpy()
    mc = 4.5
    b = b_value(us, mc)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.6))
    bins = np.arange(2.5, 8.0, 0.1)
    ax1.hist([us, regional], bins=bins, stacked=True, color=[BLUE, ORANGE],
             label=[f"Global network 'us' (n={len(us)})", f"Regional US networks (n={len(regional)})"],
             edgecolor="white", linewidth=.6)
    ax1.set(title="Magnitude distribution by reporting network", xlabel="Magnitude",
            ylabel="Number of earthquakes")
    ax1.legend()

    mags = np.sort(df["magnitude"].to_numpy())
    grid = np.arange(2.5, 7.8, 0.1)
    cumulative = np.array([(mags >= m).sum() for m in grid])
    ax2.semilogy(grid, cumulative, "o", color=BLUE, markersize=4, label="Observed N(≥M), all events")
    a = np.log10((us >= mc).sum()) + b * mc
    fit = grid[grid >= mc]
    ax2.semilogy(fit, 10 ** (a - b * fit), color=ORANGE, linewidth=2,
                 label=f"Gutenberg–Richter fit, M≥{mc}: b = {b:.2f}")
    ax2.axvline(mc, color=INK_2, linestyle="--", linewidth=1)
    ax2.text(mc + .05, cumulative.max() * .6, "completeness\nM 4.5", color=INK_2, fontsize=8)
    ax2.set(title="Cumulative frequency–magnitude (log scale)", xlabel="Magnitude M",
            ylabel="Number of events with magnitude ≥ M")
    ax2.legend()
    fig.tight_layout()
    fig.savefig(config.FIGURES_DIR / "fig1_magnitude_distribution.png")
    plt.close(fig)
    return {"b_value": round(float(b), 3), "completeness_mag": mc,
            "n_ge_mc": int((us >= mc).sum()), "regional_median": float(np.median(regional)),
            "us_median": float(np.median(us))}


def fig_depth(df: pd.DataFrame) -> dict:
    fig, ax = plt.subplots(figsize=(11, 5.2))
    for cls in ["shallow", "intermediate", "deep"]:
        part = df[df["depth_class"] == cls]
        ax.scatter(part["magnitude"], part["depth_km"].clip(lower=0.5), s=14, alpha=.6,
                   color=DEPTH_COLORS[cls], edgecolors="white", linewidths=.3,
                   label=f"{cls} (n={len(part)}, mean M {part['magnitude'].mean():.2f})")
    ax.set_yscale("log")
    ax.invert_yaxis()
    ax.axhline(70, color=INK_2, linestyle=":", linewidth=1)
    ax.axhline(300, color=INK_2, linestyle=":", linewidth=1)
    ax.text(7.75, 60, "70 km", color=INK_2, fontsize=8, ha="right")
    ax.text(7.75, 260, "300 km", color=INK_2, fontsize=8, ha="right")
    ax.set(title="Focal depth vs magnitude (depth axis inverted, log scale)",
           xlabel="Magnitude", ylabel="Depth below surface (km)")
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.legend(title="Depth class", loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.tight_layout()
    fig.savefig(config.FIGURES_DIR / "fig2_depth_vs_magnitude.png")
    plt.close(fig)
    share = df["depth_class"].value_counts(normalize=True).mul(100).round(1).to_dict()
    return {"depth_class_share_pct": share}


def fig_daily(df: pd.DataFrame) -> dict:
    daily = df.groupby(df["event_date"].dt.date).size()
    daily.index = pd.to_datetime(daily.index)
    fig, ax = plt.subplots(figsize=(12, 4.6))
    ax.bar(daily.index, daily.values, width=.8, color=BLUE)
    ax.axhline(daily.mean(), color=INK_2, linestyle="--", linewidth=1)
    ax.text(daily.index[0], daily.mean() + 2, f"daily mean = {daily.mean():.1f}", color=INK_2, fontsize=8)
    big = df[df["magnitude"] >= 6.8].sort_values("event_time")
    for _, ev in big.iterrows():
        day = pd.Timestamp(ev["event_date"])
        ax.annotate(f"M{ev['magnitude']:.1f} {ev['region']}", xy=(day, daily.get(day, 0)),
                    xytext=(0, 14), textcoords="offset points", ha="center", fontsize=8, color=INK,
                    arrowprops=dict(arrowstyle="-", color=INK_2, lw=.6))
    ax.set(title="Daily number of M≥2.5 earthquakes, October 2026 (labels: events M≥6.8)",
           xlabel="Date (UTC)", ylabel="Earthquakes per day")
    ax.set_ylim(0, daily.max() * 1.25)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(config.FIGURES_DIR / "fig3_daily_event_counts.png")
    plt.close(fig)
    peak_day = daily.idxmax()
    panama = df[(df["region"] == "Panama")]
    panama_after = panama[panama["event_time"] >= big.iloc[0]["event_time"]] if len(big) else panama
    return {"daily_mean": round(float(daily.mean()), 1), "daily_max": int(daily.max()),
            "peak_day": peak_day.strftime("%Y-%m-%d"),
            "daily_min": int(daily.min()),
            "panama_events": int(len(panama)), "panama_events_after_mainshock": int(len(panama_after))}


def fig_regions(df: pd.DataFrame) -> dict:
    top = (df.groupby("region").agg(events=("event_id", "count"), mean_mag=("magnitude", "mean"))
             .sort_values("events", ascending=False).head(12))
    fig, ax = plt.subplots(figsize=(9, 5.6))
    ax.barh(top.index[::-1], top["events"][::-1], color=BLUE, height=.7)
    for i, (events, mean_mag) in enumerate(zip(top["events"][::-1], top["mean_mag"][::-1])):
        ax.text(events + 5, i, f"{events}  (mean M {mean_mag:.2f})", va="center", fontsize=8, color=INK_2)
    ax.set(title="Top 12 regions by number of earthquakes", xlabel="Number of earthquakes", ylabel="")
    ax.set_xlim(0, top["events"].max() * 1.3)
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    fig.savefig(config.FIGURES_DIR / "fig4_top_regions.png")
    plt.close(fig)
    share = top["events"].sum() / len(df) * 100
    return {"top12_share_pct": round(float(share), 1),
            "top_regions": top["events"].head(5).to_dict()}


def fig_map(df: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(12, 5.8))
    for cls in ["shallow", "intermediate", "deep"]:
        part = df[df["depth_class"] == cls]
        ax.scatter(part["longitude"], part["latitude"], s=6 + (part["magnitude"] - 2.5) ** 2 * 14,
                   color=DEPTH_COLORS[cls], alpha=.55, edgecolors="white", linewidths=.3, label=cls)
    ax.set(xlim=(-180, 180), ylim=(-75, 80), title="Epicentres of October 2026 earthquakes "
           "(marker size ∝ magnitude, colour = depth class)", xlabel="Longitude (°)", ylabel="Latitude (°)")
    ax.axhline(0, color=GRID, linewidth=1)
    ax.legend(title="Depth class", loc="lower left", markerscale=.8)
    fig.tight_layout()
    fig.savefig(config.FIGURES_DIR / "fig5_epicentre_map.png")
    plt.close(fig)


def run() -> dict:
    config.ensure_dirs()
    df = load_from_db()
    summary = {"descriptive": describe(df), "grouped": grouped(df)}
    summary["fig1_magnitude"] = fig_magnitude(df)
    summary["fig2_depth"] = fig_depth(df)
    summary["fig3_daily"] = fig_daily(df)
    summary["fig4_regions"] = fig_regions(df)
    fig_map(df)
    (config.DATA_DIR / "analysis_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    figures = sorted(p.name for p in config.FIGURES_DIR.glob("*.png"))
    print(f"[eda] saved {len(figures)} figures: {figures}")
    print(f"[eda] b-value = {summary['fig1_magnitude']['b_value']}, "
          f"peak day = {summary['fig3_daily']['peak_day']} ({summary['fig3_daily']['daily_max']} events)")
    update_stats("analyze", rows_analysed=len(df), figures=figures)
    return summary


if __name__ == "__main__":
    run()
