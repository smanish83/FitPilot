"""Charts as PNG bytes (matplotlib, headless).

House rules: one y-axis per chart, thin lines, quiet grid, text in neutral ink
(never the series colour), a legend whenever there are two or more series, and
the latest value labelled directly instead of a number on every point.
"""

from __future__ import annotations

import io
from typing import Callable, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from . import units  # noqa: E402

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]  # fixed order, never cycled
INK = "#191919"
MUTED = "#666666"
GRID = "#e6e6e6"


def _figure(title: str, subtitle: str | None, size: tuple[float, float] = (8, 4.2)):
    fig, ax = plt.subplots(figsize=size, dpi=150)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, labelsize=8.5, length=0)
    fig.text(0.07, 0.95, title, fontsize=12.5, fontweight="bold", color=INK, ha="left", va="top")
    if subtitle:
        fig.text(0.07, 0.885, subtitle, fontsize=9, color=MUTED, ha="left", va="top")
    fig.subplots_adjust(left=0.09, right=0.93, top=0.80, bottom=0.14)
    return fig, ax


def _png(fig) -> bytes:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", facecolor="white")
    plt.close(fig)
    return buffer.getvalue()


def _thin_ticks(ax, labels: Sequence[str], max_ticks: int = 10) -> None:
    if labels and max(len(str(label)) for label in labels) > 5:
        max_ticks = min(max_ticks, 8)  # long labels (2026-03) need more room each
    step = max(1, -(-len(labels) // max_ticks))
    positions = list(range(0, len(labels), step))
    ax.set_xticks(positions)
    ax.set_xticklabels([labels[i] for i in positions])


def mmss(value: float, _pos: int | None = None) -> str:
    return units.fmt_duration(value)


def line_chart(
    labels: Sequence[str],
    series: dict[str, Sequence[float | None]],
    title: str,
    subtitle: str | None = None,
    fmt: Callable[[float], str] | None = None,
    ylabel: str | None = None,
) -> bytes:
    """One or more lines over the same categorical x-axis and the same unit."""
    fmt = fmt or (lambda v: f"{v:,.0f}")
    fig, ax = _figure(title, subtitle)
    xs = list(range(len(labels)))
    ends: list[tuple[float, float]] = []
    for i, (name, values) in enumerate(series.items()):
        color = SERIES[i] if i < len(SERIES) else MUTED
        pts = [(x, v) for x, v in zip(xs, values) if v is not None]
        if not pts:
            continue
        px, py = zip(*pts)
        ax.plot(px, py, color=color, linewidth=2, marker="o", markersize=4.5,
                markeredgecolor="white", markeredgewidth=1.2, label=name, zorder=3)
        ends.append((px[-1], py[-1]))
    # Label each line's latest value; nudge labels apart when two lines end close together.
    lo, hi = ax.get_ylim()
    ordered = sorted(ends, key=lambda e: e[1])
    for rank, (x, y) in enumerate(ordered):
        shift = 0
        if len(ordered) > 1:
            near_next = rank + 1 < len(ordered) and (ordered[rank + 1][1] - y) < 0.05 * (hi - lo)
            near_prev = rank > 0 and (y - ordered[rank - 1][1]) < 0.05 * (hi - lo)
            shift = -5 if near_next and not near_prev else 5 if near_prev and not near_next else 0
        ax.annotate(fmt(y), (x, y), xytext=(7, shift), textcoords="offset points",
                    fontsize=8.5, color=INK, va="center")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: fmt(v)))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
    _thin_ticks(ax, labels)
    ax.margins(x=0.04, y=0.15)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8.5, color=MUTED)
    if len(series) > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), ncol=len(series), frameon=False,
                  fontsize=8.5, labelcolor=INK)
        fig.subplots_adjust(bottom=0.2)
    return _png(fig)


def bar_chart(
    labels: Sequence[str], values: Sequence[float], title: str, subtitle: str | None = None,
    fmt: Callable[[float], str] | None = None, ylabel: str | None = None,
) -> bytes:
    fmt = fmt or (lambda v: f"{v:,.0f}")
    fig, ax = _figure(title, subtitle)
    xs = list(range(len(labels)))
    ax.bar(xs, values, color=SERIES[0], width=0.62, zorder=3)
    if len(labels) <= 14:
        for x, v in zip(xs, values):
            ax.annotate(fmt(v), (x, v), xytext=(0, 4), textcoords="offset points",
                        ha="center", fontsize=8, color=INK)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: fmt(v)))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
    _thin_ticks(ax, labels, max_ticks=14)
    ax.margins(y=0.14)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8.5, color=MUTED)
    return _png(fig)


def scatter_chart(
    xs: Sequence[float], ys: Sequence[float], title: str, subtitle: str | None = None,
    xlabel: str | None = None, ylabel: str | None = None,
) -> bytes:
    """Dots plus a least-squares line; a zero line marks 'your normal'."""
    fig, ax = _figure(title, subtitle)
    ax.axhline(0, color=MUTED, linewidth=0.8, zorder=2)
    ax.scatter(xs, ys, s=30, color=SERIES[0], edgecolors="white", linewidths=1, alpha=0.9, zorder=3)
    n = len(xs)
    if n >= 3 and len(set(xs)) > 1:
        mean_x, mean_y = sum(xs) / n, sum(ys) / n
        slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sum((x - mean_x) ** 2 for x in xs)
        lo, hi = min(xs), max(xs)
        ax.plot([lo, hi], [mean_y + slope * (lo - mean_x), mean_y + slope * (hi - mean_x)],
                color=SERIES[1], linewidth=2, zorder=4, label="Trend")
        ax.legend(loc="upper left", frameon=False, fontsize=8.5, labelcolor=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=8.5, color=MUTED)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8.5, color=MUTED)
    ax.margins(0.08)
    fig.subplots_adjust(bottom=0.16)
    return _png(fig)
