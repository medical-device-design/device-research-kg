"""Server-rendered, accessible yearly bar charts (inline SVG, no JavaScript).

One series per chart (small multiples, never a dual axis). Bars: series blue, 4px rounded tops on a
baseline, 2px gaps. Years the source does not cover are drawn as a dotted grey tick and say "not
covered" in the tooltip - distinct from a real 0 (no bar). Every bar has a native <title> tooltip; the
<svg> has role="img" + an aria-label summary; the page puts the numbers in a table next to it.
"""

from __future__ import annotations

from html import escape


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1
    for m in (1, 2, 2.5, 5, 10):
        step = 10 ** (len(str(int(v))) - 1) * m
        if step >= v:
            return step
    return v


def _fmt(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"


def bar_chart(
    series: list[dict],
    label: str,
    unit: str = "",
    first_year: int | None = None,
    width: int = 640,
    height: int = 170,
) -> str:
    pts = [p for p in series if first_year is None or p["year"] >= first_year]
    if not pts:
        return ""
    vals = [p["value"] for p in pts if p["value"] is not None]
    if not vals:
        return f'<p class="muted">{escape(label)}: not covered for this category.</p>'
    top = _nice_max(max(vals))
    ml, mr, mt, mb = 52, 8, 10, 24
    pw, ph = width - ml - mr, height - mt - mb
    n = len(pts)
    slot = pw / n
    bw = max(2.0, slot - 2)
    peak = max(pts, key=lambda p: p["value"] or 0)
    covered = [p for p in pts if p["value"] is not None]
    summary = (
        f"{label}, {pts[0]['year']} to {pts[-1]['year']}: total {_fmt(sum(vals))}{unit}, "
        f"peak {_fmt(peak['value'] or 0)} in {peak['year']}, "
        f"{len(covered)} of {n} years covered."
    )
    out = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(summary)}" '
        f'preserveAspectRatio="xMinYMin meet">'
    ]
    for frac in (0, 0.5, 1):
        y = mt + ph - frac * ph
        out.append(f'<line class="grid" x1="{ml}" x2="{width - mr}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(
            f'<text class="axis" x="{ml - 6}" y="{y + 4:.1f}" text-anchor="end">{_fmt(top * frac)}</text>'
        )
    for i, p in enumerate(pts):
        x = ml + i * slot + (slot - bw) / 2
        base = mt + ph
        if p["value"] is None:
            out.append(
                f"<g><title>{p['year']}: not covered by this source</title>"
                f'<line class="nocov" x1="{x:.1f}" x2="{x + bw:.1f}" y1="{base - 1:.1f}" y2="{base - 1:.1f}"/>'
                f'<rect class="hit" x="{x:.1f}" y="{mt}" width="{slot:.1f}" height="{ph}"/></g>'
            )
            continue
        h = 0 if top == 0 else (p["value"] / top) * ph
        r = min(4.0, bw / 2, h)
        y = base - h
        if h > 0:
            path = (
                f"M{x:.1f},{base:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
                f"H{x + bw - r:.1f} Q{x + bw:.1f},{y:.1f} {x + bw:.1f},{y + r:.1f} V{base:.1f} Z"
            )
            bar = f'<path class="bar" d="{path}"/>'
        else:
            bar = ""
        out.append(
            f"<g><title>{p['year']}: {_fmt(p['value'])}{unit}</title>{bar}"
            f'<rect class="hit" x="{ml + i * slot:.1f}" y="{mt}" width="{slot:.1f}" height="{ph}"/></g>'
        )
    step = 5 if n > 20 else 2 if n > 10 else 1
    for i, p in enumerate(pts):
        if p["year"] % step == 0:
            x = ml + i * slot + slot / 2
            out.append(
                f'<text class="axis" x="{x:.1f}" y="{height - 6}" text-anchor="middle">{p["year"]}</text>'
            )
    out.append(f'<line class="baseline" x1="{ml}" x2="{width - mr}" y1="{mt + ph}" y2="{mt + ph}"/>')
    out.append("</svg>")
    return "".join(out)
