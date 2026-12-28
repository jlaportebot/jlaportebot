#!/usr/bin/env python3
"""Render token consumption: Hermes (NVIDIA NIM), Claude Code CLI, Google Gemini, and Combined Total.

Clean layout with dynamic height so nothing is cut off:
  1. Three provider summary cards across the top
  2. Claude Code CLI per-model breakdown panel
  3. Google Gemini (Antigravity) per-model breakdown panel
  4. Combined lifetime total panel with proportional stacked bar & legend
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from theme import (
    W, canvas, close_svg, stat_card, panel, esc, human, pct,
    FONT, MONO, NVIDIA, ANTHROPIC, GOOGLE, TOTAL, TEXT, TEXT_MUTED, TEXT_DIM, STROKE,
)

TOKEN_FILE = Path(__file__).parent.parent / "token_lifetime.json"

# Layout constants
MARGIN_X = 32
CONTENT_W = W - MARGIN_X * 2
CARD_GAP = 20
CARDS_Y = 96
CARDS_H = 166
SECTION_GAP = 18
MAX_MODEL_ROWS = 8
ROW_H = 19
MAX_MODEL_NAME_LEN = 38
TOTAL_PANEL_H = 122
BOTTOM_PAD = 28
BAR_X = 240
BAR_W = 664
BAR_H = 12
MIN_BAR_SEGMENT_PX = 4
BAR_TRACK = "#1b2544"
TABLE_COLS = (
    ("Model", 56, "start"),
    ("Total", 430, "end"),
    ("Input", 550, "end"),
    ("Output", 670, "end"),
    ("Cache R", 790, "end"),
    ("Cache W", 904, "end"),
)


def load_token_stats(out_dir=None):
    """Read lifetime token totals from out_dir/token_lifetime.json or repo root."""
    candidate = Path(out_dir) / "token_lifetime.json" if out_dir else TOKEN_FILE
    path = candidate if candidate.exists() else TOKEN_FILE
    if not path.exists():
        return {"lifetime_total": 0, "sessions_count": 0, "last_update": ""}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {"lifetime_total": 0, "sessions_count": 0, "last_update": ""}


def _sorted_model_rows(per_model):
    """Build rows sorted descending by total tokens."""
    rows = []
    for model, usage in (per_model or {}).items():
        inp = int(usage.get("in") or 0)
        outp = int(usage.get("out") or 0)
        cache_r = int(usage.get("cache_r") or 0)
        cache_w = int(usage.get("cache_w") or 0)
        total = inp + outp + cache_r + cache_w
        rows.append((model, total, inp, outp, cache_r, cache_w))
    rows.sort(key=lambda r: (-r[1], r[0]))
    return rows


def _truncate_model(name):
    if len(name) > MAX_MODEL_NAME_LEN:
        return name[: MAX_MODEL_NAME_LEN - 3] + "..."
    return name


def _render_model_row(ry, row):
    model, total, inp, outp, cache_r, cache_w = row
    disp = esc(_truncate_model(model))
    vals = (disp, human(total), human(inp), human(outp), human(cache_r), human(cache_w))
    parts = []
    for idx, (_, x_pos, anchor) in enumerate(TABLE_COLS):
        color = TEXT if idx < 2 else TEXT_DIM
        size = "10.5" if idx < 2 else "10"
        weight = ' font-weight="700"' if idx == 1 else ""
        parts.append(
            f'  <text x="{x_pos}" y="{ry}" fill="{color}" font-size="{size}"{weight} '
            f'font-family="{MONO}" text-anchor="{anchor}">{vals[idx]}</text>'
        )
    return "\n".join(parts)


def _render_model_table_panel(y, title, subtitle, accent, per_model, footnote):
    """Render one provider's per-model breakdown panel and return (svg, height)."""
    rows = _sorted_model_rows(per_model)
    shown = rows[:MAX_MODEL_ROWS]
    has_more = len(rows) > MAX_MODEL_ROWS
    visible_lines = max(1, len(shown) + (1 if has_more else 0))

    header_y = y + 72
    row_start_y = header_y + 20
    last_row_y = row_start_y + ROW_H * (visible_lines - 1)
    footnote_y = last_row_y + 24
    panel_h = (footnote_y + 18) - y

    parts = [panel(MARGIN_X, y, CONTENT_W, panel_h, accent)]
    parts.append(
        f'  <text x="56" y="{y + 26}" fill="{TEXT}" font-size="14" font-weight="800" '
        f'font-family="{FONT}">{esc(title)}</text>'
    )
    parts.append(f'  <rect x="56" y="{y + 34}" width="20" height="3" rx="1.5" fill="{accent}"/>')
    parts.append(
        f'  <text x="56" y="{y + 51}" fill="{TEXT_MUTED}" font-size="11" '
        f'font-family="{FONT}">{esc(subtitle)}</text>'
    )

    for label, x_pos, anchor in TABLE_COLS:
        parts.append(
            f'  <text x="{x_pos}" y="{header_y}" fill="{TEXT_MUTED}" font-size="10" '
            f'font-weight="700" font-family="{MONO}" text-anchor="{anchor}">{esc(label)}</text>'
        )
    parts.append(
        f'  <line x1="56" y1="{header_y + 6}" x2="904" y2="{header_y + 6}" '
        f'stroke="{STROKE}" stroke-width="1"/>'
    )

    if not shown:
        parts.append(
            f'  <text x="56" y="{row_start_y}" fill="{TEXT_DIM}" font-size="10.5" '
            f'font-family="{MONO}">No sessions recorded yet</text>'
        )
    else:
        for i, row in enumerate(shown):
            parts.append(_render_model_row(row_start_y + ROW_H * i, row))
        if has_more:
            rest_count = len(rows) - MAX_MODEL_ROWS
            rest_total = sum(r[1] for r in rows[MAX_MODEL_ROWS:])
            noun = "model" if rest_count == 1 else "models"
            ry = row_start_y + ROW_H * len(shown)
            parts.append(
                f'  <text x="56" y="{ry}" fill="{TEXT_MUTED}" font-size="10" '
                f'font-family="{MONO}">+{rest_count} more {noun}</text>'
            )
            parts.append(
                f'  <text x="430" y="{ry}" fill="{TEXT_MUTED}" font-size="10" font-weight="700" '
                f'font-family="{MONO}" text-anchor="end">{human(rest_total)}</text>'
            )

    parts.append(
        f'  <text x="56" y="{footnote_y}" fill="{TEXT_MUTED}" font-size="10" '
        f'font-family="{MONO}">{esc(footnote)}</text>'
    )
    return "\n".join(parts), panel_h


def _bar_widths(values, total_width):
    """Allocate stacked-bar pixel widths summing to total_width with a min width."""
    grand = sum(values)
    if grand <= 0:
        return [0.0 for _ in values]
    widths = [(v / grand) * total_width for v in values]
    bumped = 0.0
    for i, v in enumerate(values):
        if v > 0 and widths[i] < MIN_BAR_SEGMENT_PX:
            bumped += MIN_BAR_SEGMENT_PX - widths[i]
            widths[i] = float(MIN_BAR_SEGMENT_PX)
    if bumped > 0:
        largest_idx = max(range(len(widths)), key=lambda i: widths[i])
        widths[largest_idx] = max(float(MIN_BAR_SEGMENT_PX), widths[largest_idx] - bumped)
    return widths


def _render_total_panel(y, nim_total, nim_sessions, claude_total, claude_sessions,
                        google_total, google_sessions):
    """Render the Combined Lifetime Total panel with stacked bar and legend."""
    grand = nim_total + claude_total + google_total
    total_sessions = nim_sessions + claude_sessions + google_sessions
    bar_y = y + 58
    legend_y = y + 102

    parts = [panel(MARGIN_X, y, CONTENT_W, TOTAL_PANEL_H, TOTAL)]
    parts.append(
        f'  <text x="56" y="{y + 28}" fill="{TEXT_MUTED}" font-size="11.5" font-weight="700" '
        f'font-family="{FONT}" letter-spacing="1.2">COMBINED LIFETIME TOTAL</text>'
    )
    parts.append(
        f'  <text x="904" y="{y + 28}" fill="{TEXT_DIM}" font-size="10.5" '
        f'font-family="{MONO}" text-anchor="end">{total_sessions:,} sessions across 3 providers</text>'
    )
    parts.append(f'  <rect x="56" y="{y + 38}" width="24" height="4" rx="2" fill="{TOTAL}"/>')
    parts.append(
        f'  <text x="56" y="{y + 78}" fill="{TEXT}" font-size="34" font-weight="800" '
        f'font-family="{FONT}">{human(grand)}</text>'
    )

    parts.append(
        f'  <clipPath id="tbar-clip"><rect x="{BAR_X}" y="{bar_y}" '
        f'width="{BAR_W}" height="{BAR_H}" rx="6"/></clipPath>'
    )
    parts.append(
        f'  <rect x="{BAR_X}" y="{bar_y}" width="{BAR_W}" height="{BAR_H}" rx="6" fill="{BAR_TRACK}"/>'
    )
    widths = _bar_widths((nim_total, claude_total, google_total), BAR_W)
    colors = (NVIDIA, ANTHROPIC, GOOGLE)
    bx = float(BAR_X)
    segs = ['  <g clip-path="url(#tbar-clip)">']
    for seg_w, color in zip(widths, colors):
        if seg_w > 0:
            segs.append(
                f'    <rect x="{bx:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="{BAR_H}" fill="{color}"/>'
            )
            bx += seg_w
    segs.append("  </g>")
    parts.append("\n".join(segs))

    legend = (
        (56, NVIDIA, f"Hermes (NIM) {human(nim_total)} ({pct(nim_total, grand)})"),
        (346, ANTHROPIC, f"Claude {human(claude_total)} ({pct(claude_total, grand)})"),
        (636, GOOGLE, f"Google {human(google_total)} ({pct(google_total, grand)})"),
    )
    for lx, color, label in legend:
        parts.append(f'  <circle cx="{lx + 4}" cy="{legend_y - 3.5}" r="4" fill="{color}"/>')
        parts.append(
            f'  <text x="{lx + 15}" y="{legend_y}" fill="{TEXT_MUTED}" font-size="10.5" '
            f'font-family="{MONO}">{esc(label)}</text>'
        )
    return "\n".join(parts), TOTAL_PANEL_H


def render(nim_total, nim_sessions, nim_updated, claude_total, claude_sessions,
           cost, per_model, google_total=0, google_sessions=0, google_models=None):
    """Render the full lifetime token consumption SVG."""
    google_models = google_models or {}
    grand = nim_total + claude_total + google_total
    cw = (CONTENT_W - CARD_GAP * 2) / 3

    body = [
        stat_card(
            MARGIN_X, CARDS_Y, cw, CARDS_H,
            "NVIDIA NIM (Hermes Agent)", human(nim_total), NVIDIA,
            value_size=32,
            sublabel=f"{nim_sessions:,} sessions  •  {pct(nim_total, grand)}",
            max_label_chars=24,
        ),
        stat_card(
            MARGIN_X + cw + CARD_GAP, CARDS_Y, cw, CARDS_H,
            "Claude Code CLI (controlled by hermes)", human(claude_total), ANTHROPIC,
            value_size=32,
            sublabel=f"{claude_sessions:,} sessions  •  {pct(claude_total, grand)}",
            max_label_chars=24,
        ),
        stat_card(
            MARGIN_X + (cw + CARD_GAP) * 2, CARDS_Y, cw, CARDS_H,
            "Google Gemini (Antigravity)", human(google_total), GOOGLE,
            value_size=32,
            sublabel=f"{google_sessions:,} sessions  •  {pct(google_total, grand)}",
            max_label_chars=24,
        ),
    ]

    cursor_y = CARDS_Y + CARDS_H + SECTION_GAP
    claude_panel, claude_h = _render_model_table_panel(
        cursor_y,
        "Claude Code CLI (controlled by hermes) — token use by model",
        "sorted by total tokens · input / output / cache read / cache write",
        ANTHROPIC,
        per_model,
        f"Claude = {pct(claude_total, grand)} of grand total · "
        f"{claude_sessions:,} sessions · ${cost:,.2f} cost · lifetime ledger",
    )
    body.append(claude_panel)
    cursor_y += claude_h + SECTION_GAP

    google_panel, google_h = _render_model_table_panel(
        cursor_y,
        "Google Gemini (Antigravity) — token use by model",
        "sorted by total tokens · input / output / cache read / cache write",
        GOOGLE,
        google_models,
        f"Google = {pct(google_total, grand)} of grand total · "
        f"{google_sessions:,} sessions · lifetime ledger",
    )
    body.append(google_panel)
    cursor_y += google_h + SECTION_GAP

    total_panel, total_h = _render_total_panel(
        cursor_y,
        nim_total, nim_sessions,
        claude_total, claude_sessions,
        google_total, google_sessions,
    )
    body.append(total_panel)
    cursor_y += total_h

    canvas_h = cursor_y + BOTTOM_PAD
    header = canvas(
        W, canvas_h, "t", "Lifetime Token Consumption",
        "Hermes Agent (NVIDIA NIM) · Claude Code CLI · Google Gemini (Antigravity) · Combined",
        f"Updated {nim_updated[:10] if nim_updated else ''}",
    )
    return close_svg([header] + body)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    out.mkdir(parents=True, exist_ok=True)
    tokens = load_token_stats(out)
    nim_total = tokens.get("lifetime_total", 0)
    nim_sessions = tokens.get("sessions_count", 0)
    nim_updated = tokens.get("last_update", "")
    claude_total = tokens.get("claude_total", 0)
    claude_sessions = tokens.get("claude_sessions", 0)
    cost = tokens.get("claude_cost", 0.0)
    claude_models = tokens.get("claude_models", {})
    google_total = tokens.get("google_total", 0)
    google_sessions = tokens.get("google_sessions", 0)
    google_models = tokens.get("google_models", {})

    svg = render(
        nim_total, nim_sessions, nim_updated,
        claude_total, claude_sessions, cost, claude_models,
        google_total, google_sessions, google_models,
    )
    svg_path = out / "token-stats.svg"
    svg_path.write_text(svg)
    grand = nim_total + claude_total + google_total
    print(
        f"Token chart → {svg_path} ({len(svg)} bytes) "
        f"NIM={human(nim_total)} Claude={human(claude_total)} "
        f"Google={human(google_total)} Total={human(grand)} "
        f"claude_models={len(claude_models)} google_models={len(google_models)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
