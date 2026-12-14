"""Small bar charts as inline SVG: bars scaled to the series maximum, the largest in the accent."""

from __future__ import annotations

from collections.abc import Sequence

from leitwerk.dashbase import esc

WIDTH = 420
TOP = 14


def bar_chart(items: Sequence[tuple[str, float, str]], height: int = 134) -> str:
    """Items are (label, value, text shown for the value)."""
    if not items:
        return '<div class="nodata">no data</div>'
    base = height - 34
    peak = max(v for _, v, _ in items)
    top_index = max(range(len(items)), key=lambda i: items[i][1]) if peak > 0 else -1
    slot = (WIDTH - 12) / len(items)
    bar_w = min(56.0, slot * 0.72)
    step = max(1, -(-len(items) // 8))
    parts = [
        f'<line x1="0" x2="{WIDTH}" y1="{TOP + i * (base - TOP) / 3:.1f}" '
        f'y2="{TOP + i * (base - TOP) / 3:.1f}" class="grid"/>'
        for i in range(4)
    ]
    for i, (label, value, text) in enumerate(items):
        h = (value / peak) * (base - TOP) if peak > 0 else 0.0
        x = 6 + i * slot + (slot - bar_w) / 2
        y = base - h
        cls = "bar top" if i == top_index else "bar"
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{max(h, 0.5):.1f}" '
            f'rx="3" class="{cls}"><title>{esc(label)}: {esc(text)}</title></rect>'
        )
        if len(items) <= 8 or i == top_index:
            parts.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{max(y - 4, 10):.1f}" class="bv" '
                f'text-anchor="middle">{esc(text)}</text>'
            )
        if i % step == 0:
            parts.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{base + 16}" class="bl" '
                f'text-anchor="middle">{esc(label)}</text>'
            )
    return f'<svg viewBox="0 0 {WIDTH} {height}" class="bars" role="img">{"".join(parts)}</svg>'
