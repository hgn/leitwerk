"""Shared look and small helpers of the HTML dashboard modules."""

from __future__ import annotations

import html
import re

from leitwerk.modelspec import MAKER_OF_HARNESS

# Okabe-Ito based, so the five states stay apart for the common colour-vision deficiencies.
# Text labels always accompany the colour; blocked is additionally dashed in the graph.
STATUS_STYLE: dict[str, tuple[str, str, str, str]] = {
    # status: (label, border, text, tint)
    "open": ("Open", "#6B7280", "#374151", "#F0F1F3"),
    "in-progress": ("In progress", "#2B8CC4", "#14587F", "#E3F1FA"),
    "in-review": ("In review", "#B0568B", "#78325C", "#F6E8F0"),
    "done": ("Done", "#009E73", "#00573F", "#E1F3EC"),
    "halted": ("Blocked", "#D55E00", "#8A3A00", "#FBE8DB"),
}


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def status_label(status: str) -> str:
    return STATUS_STYLE.get(status, STATUS_STYLE["open"])[0]


def truncate(text: str, width_px: float, font_px: float, bold: bool) -> str:
    """Cut text to roughly fit width_px; SVG has no text measurement, so this is an estimate."""
    limit = max(4, int(width_px / (font_px * (0.57 if bold else 0.52))))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


# Okabe-Ito based like the status colours. The provider tells who wrote and who verified.
PROVIDER_STYLE: dict[str, tuple[str, str, str, str]] = {
    # provider: (label, border, text, tint)
    "anthropic": ("anthropic", "#C77F00", "#6B4300", "#FCEFD2"),
    "openai": ("openai", "#0072B2", "#00436A", "#DDEBF6"),
    "google": ("google", "#9C4F7F", "#5E2A4A", "#F4E4EE"),
    "other": ("other", "#6B7A3A", "#3A4220", "#EEF1DF"),
    "none": ("Not assigned", "#6B7280", "#374151", "#F0F1F3"),
}


def slug(text: str) -> str:
    """Fragment-safe name of a milestone for `#milestones/<slug>` links."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "none"


def provider_of(adapter: str) -> str:
    """Maker key of a harness name; empty means the role has no model assigned."""
    if not adapter:
        return "none"
    return MAKER_OF_HARNESS.get(adapter, "other")


def hatch_path(x: float, y: float, w: float, h: float, color: str, step: float = 5.0) -> str:
    """Diagonal stripes clipped to a rectangle, drawn as plain lines (no pattern or clip refs)."""
    parts = []
    t = -h + step / 2
    while t < w:
        lo, hi = max(0.0, -t), min(h, w - t)
        if lo < hi:
            parts.append(f"M{x + t + lo:.1f} {y + h - lo:.1f}L{x + t + hi:.1f} {y + h - hi:.1f}")
        t += step
    return (
        f'<path d="{"".join(parts)}" stroke="{color}" stroke-width="1.6" fill="none"/>'
        if parts
        else ""
    )
