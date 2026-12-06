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
    "daytona": "#6366f1",
    "modal": "#10b981",
    "e2b": "#f59e0b",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results/results.json"))
    parser.add_argument("--output", type=Path, default=Path("benchmark_chart.png"))
    args = parser.parse_args()
    data = json.loads(args.results.read_text())
    measured = date.fromisoformat(data["benchmark_date"])
    date_label = f"{measured:%B} {measured.day}, {measured.year}"

    providers = list(COLORS)
    labels = [data["providers"][p]["label"] for p in providers]
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 12})
    fig, axes = plt.subplots(2, 2, figsize=(16, 10.5), facecolor="#0f172a")
    fig.subplots_adjust(
        left=0.075, right=0.975, top=0.82, bottom=0.075, hspace=0.40, wspace=0.22
    )
    fig.suptitle(
        "SQLite Benchmark: Sandbox Providers",
        fontsize=26,
        fontweight="bold",
        color="white",
        y=0.97,
    )
    fig.text(
        0.5,
        0.915,
        f"{date_label} · 2 vCPUs · 4 GiB RAM · 3 iterations per mode",
        ha="center",
        fontsize=14,
        color="#cbd5e1",
    )
    fig.text(
        0.5,
        0.88,
        "Lower time is better · Higher queries/sec is better · Error bars show standard deviation",
        ha="center",
        fontsize=12,
        color="#94a3b8",
    )
    panels = (
        ("default", "Default (WAL, 60k rows)"),
        ("fsync", "Fsync (synchronous=FULL, 25k rows)"),
        ("large", "Large (250k rows, 8 MB cache)"),
        ("default", "Concurrent Reads (default mode, 4 threads)"),
    )
    for index, (ax, (mode, title)) in enumerate(zip(axes.flat, panels, strict=True)):
        results = data["results"][mode]
        throughput = index == 3
        metric = "concurrent_reads_qps" if throughput else "total_mean"
        means = [results[p][metric] for p in providers]
        deviations = [
            0.0 if throughput else results[p]["total_stddev"] for p in providers
        ]
        ax.set_facecolor("#1e293b")
        ax.bar(
            labels,
            means,
            yerr=None if throughput else deviations,
            color=[COLORS[p] for p in providers],
            width=0.6,
            error_kw={"ecolor": "#e2e8f0", "capsize": 4, "lw": 1.2},
        )
        limit = max(m + s for m, s in zip(means, deviations, strict=True))
        ax.set_ylim(0, limit * 1.20)
        for column, (mean, deviation) in enumerate(zip(means, deviations, strict=True)):
            ax.text(
                column,
                mean + deviation + limit * 0.035,
                f"{mean:,.0f}" if throughput else f"{mean:.2f}s",
                ha="center",
                va="bottom",
                fontsize=14,
                fontweight="bold",
                color="white",
            )
        ax.set_title(title, fontsize=16, fontweight="bold", pad=16, color="white")
        ax.set_ylabel(
            "Queries/sec" if throughput else "Total time (s)",
            color="#cbd5e1",
            labelpad=10,
        )
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#475569", linewidth=0.7, alpha=0.5)
        ax.tick_params(axis="both", length=0, pad=9, colors="#cbd5e1")
        for spine in ax.spines.values():
            spine.set_visible(False)
    fig.savefig(args.output, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    main()
