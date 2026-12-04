"""Render the headline chart directly from the checked-in benchmark results."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

COLORS = {
    "tensorlake": "#2563eb",
    "modal": "#7c3aed",
    "e2b": "#b45309",
    "daytona": "#087f73",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results/results.json"))
    parser.add_argument("--output", type=Path, default=Path("benchmark_chart.png"))
    args = parser.parse_args()
    data = json.loads(args.results.read_text())
    measured = date.fromisoformat(data["benchmark_date"])
    date_label = f"{measured:%B} {measured.day}, {measured.year}"

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11})
    fig, axes = plt.subplots(1, 3, figsize=(15, 6.4))
    fig.subplots_adjust(left=0.105, right=0.985, top=0.71, bottom=0.22, wspace=0.67)
    fig.suptitle(
        "SQLite performance on cloud VMs", fontsize=24, fontweight="bold", y=0.96
    )
    fig.text(
        0.5,
        0.865,
        f"{date_label} · 2 vCPUs · 4 GiB RAM · 3 iterations per mode",
        ha="center",
        fontsize=12,
        color="#475569",
    )
    for ax, mode in zip(axes, ("default", "fsync", "large"), strict=True):
        results = data["results"][mode]
        providers = sorted(data["providers"], key=lambda p: results[p]["total_mean"])
        means = [results[p]["total_mean"] for p in providers]
        deviations = [results[p]["total_stddev"] for p in providers]
        labels = [data["providers"][p]["label"] for p in providers]
        ax.barh(
            labels,
            means,
            xerr=deviations,
            color=[COLORS[p] for p in providers],
            height=0.58,
            error_kw={"ecolor": "#1e293b", "capsize": 3, "lw": 1},
        )
        ax.invert_yaxis()
        limit = max(m + s for m, s in zip(means, deviations, strict=True))
        ax.set_xlim(0, limit * 1.58)
        for row, (mean, deviation) in enumerate(zip(means, deviations, strict=True)):
            ax.text(
                mean + deviation + limit * 0.035,
                row,
                f"{mean:.2f} ± {deviation:.2f}",
                va="center",
                fontsize=10,
                fontweight="bold" if row == 0 else "normal",
                color="#0f172a",
            )
        ax.set_title(mode.capitalize(), fontsize=16, fontweight="bold", pad=18)
        ax.set_xlabel("Seconds · lower is better", labelpad=12, fontsize=10)
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e2e8f0", linewidth=0.8)
        ax.tick_params(axis="both", length=0, pad=8)
        for spine in ax.spines.values():
            spine.set_visible(False)
    fig.text(
        0.5,
        0.10,
        f"Database: {data['config']['database_path']} · Mean ± sample standard deviation",
        ha="center",
        fontsize=11,
        color="#334155",
    )
    fig.text(
        0.5,
        0.045,
        "Three repetitions within one VM per provider; CPU models, software versions, and filesystems differ.",
        ha="center",
        fontsize=10,
        color="#64748b",
    )
    fig.savefig(args.output, dpi=180, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()
