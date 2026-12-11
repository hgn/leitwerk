"""Usage charts for the HTML dashboard: matplotlib figures rendered to inline SVG.

Everything here is deterministic: a fixed hash salt, no metadata date, and ids and clip paths
stripped, so identical input gives byte-identical HTML.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import matplotlib
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator

from leitwerk.dashbase import esc

# Same palette as the page CSS (ink, muted, line) and the Okabe-Ito based status colours.
INK = "#1F2933"
MUTED = "#52606D"
LINE = "#D5DAE1"
C_INPUT = "#1F3A5F"
C_CACHED = "#9DB2CE"
C_OUTPUT = "#D08A3C"
C_COST = "#7A5C8E"
C_TIME = "#6B7280"

FIG_WIDTH = 14.0  # inches; at 72 dpi one SVG unit is one CSS pixel at the page's full width
MAX_TASK_ROWS = 40

_RC: dict[Any, Any] = {
    "svg.fonttype": "none",
    "svg.hashsalt": "leitwerk-dashboard",
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans"],
    "font.size": 10,
    "text.color": INK,
    "axes.edgecolor": MUTED,
    "axes.labelcolor": INK,
    "axes.labelsize": 10,
    "axes.facecolor": "none",
    "figure.facecolor": "none",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.axisbelow": True,
    "grid.color": LINE,
    "grid.linestyle": ":",
    "grid.linewidth": 0.6,
    "xtick.color": MUTED,
    "ytick.color": INK,
    "xtick.labelsize": 9.5,
    "ytick.labelsize": 10,
    "xtick.major.size": 0,
    "ytick.major.size": 0,
    "legend.frameon": False,
    "legend.fontsize": 10,
    "patch.linewidth": 0,
}


@dataclass(frozen=True)
class ModelBars:
    label: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class TaskBars:
    label: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float
    seconds: float


def _si(value: float, _pos: object = None) -> str:
    for limit, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(value) >= limit:
            text = f"{value / limit:.1f}".rstrip("0").rstrip(".")
            return f"{text}{suffix}"
    return f"{value:g}"


def _usd(value: float, _pos: object = None) -> str:
    return f"${value:,.2f}" if value >= 0.01 or value == 0 else f"${value:.3f}"


def _svg(fig: Figure, label: str) -> str:
    buffer = io.StringIO()
    fig.savefig(buffer, format="svg", metadata={"Date": None})
    text = buffer.getvalue()
    text = text[text.index("<svg") :]
    view = re.search(r'viewBox="([^"]+)"', text)
    assert view is not None  # matplotlib always writes it
    text = re.sub(
        r"<svg[^>]*>",
        f'<svg class="chart" viewBox="{view.group(1)}" width="100%" role="img" '
        f'aria-label="{esc(label)}">',
        text,
        count=1,
    )
    text = re.sub(r"<metadata>.*?</metadata>|<defs>.*?</defs>", "", text, flags=re.S)
    text = re.sub(r' (?:id|clip-path)="[^"]*"', "", text)
    text = re.sub(r' transform="rotate\(-?0 [^"]*\)"', "", text)
    text = re.sub(r"font-family: [^;\"]*;?", "font-family: inherit;", text)
    return re.sub(r"\n\s*", "\n", text).strip()


def _new_figure(height: float, panels: int, ratios: Sequence[float]) -> tuple[Figure, list[Axes]]:
    height = max(2.2, height)
    fig = Figure(figsize=(FIG_WIDTH, height), layout="constrained")
    axes = fig.subplots(1, panels, sharey=True, gridspec_kw={"width_ratios": list(ratios)})
    return fig, list(axes) if panels > 1 else [axes]


def _token_legend(ax: Axes) -> None:
    handles = [
        Patch(color=color, label=name)
        for color, name in ((C_INPUT, "Input"), (C_CACHED, "Cached input"), (C_OUTPUT, "Output"))
    ]
    ax.legend(handles=handles, loc="lower right")


def _label_end(ax: Axes, x: float, y: float, text: str) -> None:
    ax.text(x, y, f" {text}", va="center", ha="left", fontsize=9, color=MUTED)


def role_model_chart(groups: Sequence[tuple[str, Sequence[ModelBars]]]) -> str:
    """Horizontal bars per model, grouped under a bold role heading; tokens and cost panels."""
    rows: list[tuple[str, ModelBars | None]] = []
    for role, models in groups:
        rows.append((role, None))
        rows.extend((f"  {m.label}", m) for m in models)
    if not any(m for _, m in rows):
        return ""
    with matplotlib.rc_context(_RC):
        fig, (ax_tok, ax_cost) = _new_figure(0.3 * len(rows) + 1.1, 2, (3, 1))
        for y, (_, bars) in enumerate(rows):
            if bars is None:
                continue
            left = 0.0
            for value, color in (
                (bars.input_tokens, C_INPUT),
                (bars.cached_input_tokens, C_CACHED),
                (bars.output_tokens, C_OUTPUT),
            ):
                ax_tok.barh(y, value, left=left, height=0.62, color=color)
                left += value
            _label_end(ax_tok, left, y, _si(left))
            ax_cost.barh(y, bars.cost_usd, height=0.62, color=C_COST)
            _label_end(ax_cost, bars.cost_usd, y, _usd(bars.cost_usd) if bars.cost_usd else "n/a")
        ax_tok.set_yticks(range(len(rows)), [label for label, _ in rows])
        for tick, (_, bars) in zip(ax_tok.get_yticklabels(), rows, strict=True):
            if bars is None:
                tick.set_fontweight("bold")
        ax_tok.set_ylim(len(rows) - 0.5, -0.5)
        ax_tok.margins(x=0.12)
        ax_cost.margins(x=0.3)
        ax_tok.xaxis.set_major_formatter(FuncFormatter(_si))
        ax_cost.xaxis.set_major_formatter(FuncFormatter(_usd))
        ax_cost.xaxis.set_major_locator(MaxNLocator(4))
        ax_tok.set_xlabel("Tokens")
        ax_cost.set_xlabel("Tracked Cost [USD]")
        ax_tok.grid(axis="y", visible=False)
        ax_cost.grid(axis="y", visible=False)
        _token_legend(ax_tok)
        return _svg(fig, "Tokens and tracked cost per role and model")


def task_chart(tasks: Sequence[TaskBars]) -> str:
    """Grouped horizontal bars per task: input, cached input and output; cost; duration."""
    if not tasks:
        return ""
    with matplotlib.rc_context(_RC):
        fig, (ax_tok, ax_cost, ax_time) = _new_figure(0.66 * len(tasks) + 1.1, 3, (3.2, 1, 1))
        step = 0.27
        for y, task in enumerate(tasks):
            for offset, value, color in (
                (-step, task.input_tokens, C_INPUT),
                (0, task.cached_input_tokens, C_CACHED),
                (step, task.output_tokens, C_OUTPUT),
            ):
                ax_tok.barh(y + offset, value, height=0.25, color=color)
            ax_cost.barh(y, task.cost_usd, height=0.5, color=C_COST)
            _label_end(ax_cost, task.cost_usd, y, _usd(task.cost_usd) if task.cost_usd else "n/a")
            minutes = task.seconds / 60
            ax_time.barh(y, minutes, height=0.5, color=C_TIME)
            _label_end(ax_time, minutes, y, f"{minutes:.1f}")
        ax_tok.set_yticks(range(len(tasks)), [t.label for t in tasks])
        ax_tok.set_ylim(len(tasks) - 0.5, -0.5)
        ax_tok.margins(x=0.04)
        ax_cost.margins(x=0.35)
        ax_time.margins(x=0.25)
        ax_tok.xaxis.set_major_formatter(FuncFormatter(_si))
        ax_cost.xaxis.set_major_formatter(FuncFormatter(_usd))
        ax_cost.xaxis.set_major_locator(MaxNLocator(4))
        ax_tok.set_xlabel("Tokens")
        ax_cost.set_xlabel("Tracked Cost [USD]")
        ax_time.set_xlabel("Duration [min]")
        for ax in (ax_tok, ax_cost, ax_time):
            ax.grid(axis="y", visible=False)
        _token_legend(ax_tok)
        return _svg(fig, "Tokens, tracked cost and duration per task")
