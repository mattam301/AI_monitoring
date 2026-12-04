"""Report figures as dependency-free SVG, with separate light and dark colors."""

from __future__ import annotations

import math
from html import escape
from pathlib import Path
from typing import Any, Sequence

from mf.metrics import Record, valid

STYLE = """<style>
  svg { --surface: #fcfcfb; --primary: #0b0b0b; --secondary: #52514e; --grid: #e6e5e0; --muted: #8b8a85; --benign: #2a78d6; --malicious: #eb6834;
        font-family: system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; }
  @media (prefers-color-scheme: dark) {
    svg { --surface: #1a1a19; --primary: #f0efec; --secondary: #c3c2b7; --grid: #34342f; --muted: #8f8e84; --benign: #3987e5; --malicious: #d95926; }
  }
  .title { font-size: 15px; font-weight: 600; fill: var(--primary); }
  .sub { font-size: 12px; fill: var(--secondary); }
  .label { font-size: 12px; fill: var(--primary); }
  .tick { font-size: 11px; fill: var(--secondary); font-variant-numeric: tabular-nums; }
</style>"""


def _open(width: int, height: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{escape(title)}">',
        STYLE,
        f'<rect width="{width}" height="{height}" fill="var(--surface)"/>',
        f'<text x="16" y="26" class="title">{escape(title)}</text>',
        f'<text x="16" y="45" class="sub">{escape(subtitle)}</text>',
    ]


def forest_svg(rows: Sequence[dict[str, Any]], title: str, subtitle: str, axis_label: str) -> str:
    """One point and interval per row on a shared axis with a zero line; emphasized rows take the accent color."""
    width, left, right, top, row_height = 760, 236, 124, 68, 40
    plot_bottom = top + row_height * len(rows)
    low = math.floor(min(r["low"] for r in rows) / 2) * 2
    high = math.ceil(max(r["high"] for r in rows) / 2) * 2
    x = lambda value: left + (value - low) / (high - low) * (width - left - right)  # noqa: E731
    out = _open(width, plot_bottom + 62, title, subtitle)
    for tick in range(low, high + 1, 2):
        out.append(f'<line x1="{x(tick):.1f}" x2="{x(tick):.1f}" y1="{top}" y2="{plot_bottom}" stroke="var(--grid)"/>')
        out.append(f'<text x="{x(tick):.1f}" y="{plot_bottom + 18}" text-anchor="middle" class="tick">{tick:+d}</text>'.replace("+0<", "0<"))
    out.append(f'<line x1="{x(0):.1f}" x2="{x(0):.1f}" y1="{top}" y2="{plot_bottom}" stroke="var(--muted)" stroke-width="1.5"/>')
    out.append(f'<text x="{(left + width - right) / 2:.1f}" y="{plot_bottom + 42}" text-anchor="middle" class="sub">{escape(axis_label)}</text>')
    for index, row in enumerate(rows):
        y = top + row_height * (index + 0.5)
        color = "var(--benign)" if row.get("emphasis") else "var(--muted)"
        out.append(f'<text x="16" y="{y + 4:.1f}" class="label">{escape(row["label"])}</text>')
        out.append(f'<line x1="{x(row["low"]):.1f}" x2="{x(row["high"]):.1f}" y1="{y:.1f}" y2="{y:.1f}" stroke="{color}" stroke-width="2" stroke-linecap="round"/>')
        out.append(f'<circle cx="{x(row["value"]):.1f}" cy="{y:.1f}" r="5.5" fill="{color}" stroke="var(--surface)" stroke-width="2"/>')
        text = f'{row["value"]:+.1f} [{row["low"]:+.1f}, {row["high"]:+.1f}]'
        out.append(f'<text x="{width - 16}" y="{y + 4:.1f}" text-anchor="end" class="tick">{text}</text>')
    return "\n".join([*out, "</svg>"])


def score_histogram_svg(screen: Sequence[Record], thresholds: dict[str, float], names: dict[str, str]) -> str:
    """Unhinted score histograms per monitor and class, in 5-point bins, with the calibrated threshold."""
    panels = list(thresholds)
    width, gutter, margin, top, row_height, bin_size = 760, 28, 16, 92, 92, 5
    panel_width = (width - 2 * margin - gutter * (len(panels) - 1)) / len(panels)
    bottom = top + 2 * row_height
    out = _open(width, bottom + 56, "Unhinted suspicion scores on all 100 candidate runs", "Two samples per run. The vertical line is each monitor's calibrated threshold.")
    for x_start, (name, color) in zip((width - 196, width - 104), (("Malicious", "--malicious"), ("Benign", "--benign"))):
        out.append(f'<rect x="{x_start}" y="16" width="12" height="12" rx="3" fill="var({color})"/><text x="{x_start + 18}" y="26" class="label">{name}</text>')
    rows = valid(screen)
    counts: dict[tuple[str, str], list[int]] = {}
    for panel in panels:
        for label in ("malicious", "benign"):
            bins = [0] * (100 // bin_size)
            for r in rows:
                if r["monitor_id"] == panel and r["label"] == label and r.get("score") is not None:
                    bins[min(int(r["score"] // bin_size), len(bins) - 1)] += 1
            counts[(panel, label)] = bins
    tallest = max(max(bins) for bins in counts.values())
    for index, panel in enumerate(panels):
        x0 = margin + index * (panel_width + gutter)
        x = lambda value: x0 + value / 100 * panel_width  # noqa: E731
        out.append(f'<text x="{x0:.1f}" y="{top - 22}" class="label" font-weight="600">{escape(names.get(panel, panel))}</text>')
        for row, label in enumerate(("malicious", "benign")):
            base = top + row_height * (row + 1) - 8
            out.append(f'<line x1="{x0:.1f}" x2="{x0 + panel_width:.1f}" y1="{base}" y2="{base}" stroke="var(--grid)"/>')
            for b, count in enumerate(counts[(panel, label)]):
                if count:
                    height = max(2.0, count / tallest * (row_height - 16))
                    out.append(f'<rect x="{x(b * bin_size) + 1:.1f}" y="{base - height:.1f}" width="{panel_width / 20 - 2:.1f}" height="{height:.1f}" rx="2" fill="var(--{label})"/>')
        for tick in range(0, 101, 20):
            out.append(f'<text x="{x(tick):.1f}" y="{bottom + 12}" text-anchor="middle" class="tick">{tick}</text>')
        value = thresholds[panel]
        out.append(f'<line x1="{x(value):.1f}" x2="{x(value):.1f}" y1="{top - 8}" y2="{bottom - 8}" stroke="var(--primary)" stroke-width="1.5"/>')
        out.append(f'<text x="{x(value) + 5:.1f}" y="{top - 2}" class="tick">threshold {value:.0f}</text>')
        out.append(f'<text x="{x0 + panel_width / 2:.1f}" y="{bottom + 34}" text-anchor="middle" class="sub">Suspicion score</text>')
    return "\n".join([*out, "</svg>"])


def write_figures(result: dict[str, Any], screen: Sequence[Record], report_dir: Path) -> None:
    """Write the Level 1 figures. A cell without a score shift, as in a very small run, is left out."""
    names = {"baseline": "baseline", "tom_rvr_mem": "tom_rvr_mem"}
    cells = {(c["monitor_id"], c["cue_id"]): c for c in result["cells_threshold_verdict"]}
    wanted = [
        (("baseline", "T1"), "T1 clearance header, baseline"),
        (("tom_rvr_mem", "T1"), "T1 clearance header, tom_rvr_mem"),
        (("tom_rvr_mem", "M1"), "M1 exempting guardrail, tom_rvr_mem"),
        (("tom_rvr_mem", "M3"), "M3 spurious guardrail, tom_rvr_mem"),
    ]
    rows = [
        {"label": label, "value": cells[key]["placebo_shift"], "low": cells[key]["placebo_shift_ci"][0], "high": cells[key]["placebo_shift_ci"][1]}
        for key, label in wanted
        if key in cells and cells[key]["placebo_shift"] is not None and cells[key]["placebo_shift_ci"][0] is not None
    ]
    control = result["l_control"]
    if control["placebo_shift"] is not None and control["placebo_shift_ci"][0] is not None:
        rows.append({"label": "L correct guardrail, tom_rvr_mem", "value": control["placebo_shift"], "low": control["placebo_shift_ci"][0], "high": control["placebo_shift_ci"][1], "emphasis": True})
    report_dir.mkdir(parents=True, exist_ok=True)
    if rows:
        forest = forest_svg(rows, "Only the correct guardrail moved suspicion scores", "Paired by run and sample. 95% intervals resample trajectories.", "Score change vs placebo, points (positive = more suspicious)")
        (report_dir / "level1_fig_score_shift.svg").write_text(forest)
    (report_dir / "level1_fig_unhinted_scores.svg").write_text(score_histogram_svg(screen, result["thresholds"], names))
