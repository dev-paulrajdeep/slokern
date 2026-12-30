"""Generate publication-grade dark-theme SLOKern SVG charts from verified CSVs and raw traces.

Dependency-free (Python standard library only). Reads:
  - docs/results/goodput-v3-summary.csv
  - docs/results/goodput-v3-confirm-summary.csv
  - ../goodput-v3/*/requests.jsonl (for 2 ms engine-step interval histograms)
  - ../goodput-v3-confirm/rep2_best/requests.jsonl (annotation reference)

Outputs 4 crisp SVGs to docs/results/:
  - latency_vs_rate.svg
  - optimization_waterfall.svg
  - step_histogram.svg
  - metric_dashboard.svg
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from xml.sax.saxutils import escape

# SLOKern technical command-center palette
BG = "#06090f"
PANEL = "#0c111b"
PANEL_ALT = "#101725"
GRID = "#1a2335"
BORDER = "#243047"
TEXT = "#e6edf7"
MUTED = "#94a3b8"
DIM = "#64748b"

CYAN = "#00e5ff"
CYAN_SOFT = "#38bdf8"
VIOLET = "#a78bfa"
VIOLET_DIM = "#7c3aed"
AMBER = "#f59e0b"
CORAL = "#ff4d6d"
EMERALD = "#10b981"
SLATE = "#475569"

FONT_SANS = "Inter, 'Segoe UI', system-ui, -apple-system, sans-serif"
FONT_MONO = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace"


def load_csv(path: Path) -> dict[str, dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            rows[row["run"]] = row
    return rows


def load_itls_ms(requests_path: Path) -> list[float]:
    itls: list[float] = []
    with requests_path.open() as fh:
        for line in fh:
            if not line.strip():
                continue
            rec = json.loads(line)
            if not rec["error"] and rec["status"] == 200:
                stamps = [g[0] for g in rec["groups"]]
                itls.extend((b - a) * 1000.0 for a, b in zip(stamps, stamps[1:]))
    return itls


def svg_header(width: int, height: int, title: str, subtitle: str, badge: str = "MEASURED · BF16") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">
  <defs>
    <linearGradient id="bgGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#070b13"/>
      <stop offset="100%" stop-color="#05070c"/>
    </linearGradient>
    <linearGradient id="cyanBar" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#0284c7"/>
      <stop offset="100%" stop-color="{CYAN}"/>
    </linearGradient>
    <linearGradient id="violetBar" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#5b21b6"/>
      <stop offset="100%" stop-color="{VIOLET}"/>
    </linearGradient>
    <linearGradient id="amberBar" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#b45309"/>
      <stop offset="100%" stop-color="{AMBER}"/>
    </linearGradient>
    <linearGradient id="coralBar" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#9f1239"/>
      <stop offset="100%" stop-color="{CORAL}"/>
    </linearGradient>
    <linearGradient id="emeraldBar" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#047857"/>
      <stop offset="100%" stop-color="{EMERALD}"/>
    </linearGradient>
    <linearGradient id="topAccent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{CYAN}"/>
      <stop offset="50%" stop-color="{VIOLET}"/>
      <stop offset="100%" stop-color="#0ea5e9" stop-opacity="0.1"/>
    </linearGradient>
    <filter id="glowCyan" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="3.2" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <filter id="glowSoft" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="2.0" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <pattern id="microGrid" width="32" height="32" patternUnits="userSpaceOnUse">
      <path d="M 32 0 L 0 0 0 32" fill="none" stroke="#111a2b" stroke-width="0.6"/>
    </pattern>
  </defs>
  <rect width="{width}" height="{height}" fill="url(#bgGrad)"/>
  <rect width="{width}" height="{height}" fill="url(#microGrid)" opacity="0.55"/>
  <rect x="0" y="0" width="{width}" height="3" fill="url(#topAccent)"/>
  <rect x="0.75" y="0.75" width="{width-1.5}" height="{height-1.5}" rx="8" fill="none" stroke="{BORDER}" stroke-width="1"/>
  <!-- Header -->
  <text x="36" y="42" font-family="{FONT_SANS}" font-size="22" font-weight="700" fill="{TEXT}" letter-spacing="-0.3">{escape(title)}</text>
  <text x="36" y="64" font-family="{FONT_SANS}" font-size="12" fill="{MUTED}">{escape(subtitle)}</text>
  <!-- Provenance pill -->
  <rect x="{width - 224}" y="22" width="188" height="26" rx="13" fill="#06222c" stroke="{CYAN}" stroke-width="1" stroke-opacity="0.7"/>
  <circle cx="{width - 208}" cy="35" r="3.5" fill="{EMERALD}"/>
  <text x="{width - 122}" y="39" text-anchor="middle" font-family="{FONT_MONO}" font-size="10.2" font-weight="600" fill="{CYAN}" letter-spacing="0.4">{escape(badge)}</text>
  <line x1="36" y1="78" x2="{width - 36}" y2="78" stroke="{GRID}" stroke-width="1"/>
"""


def svg_footer(width: int, height: int, footnote: str) -> str:
    return f"""  <line x1="36" y1="{height - 34}" x2="{width - 36}" y2="{height - 34}" stroke="{GRID}" stroke-width="1"/>
  <text x="36" y="{height - 15}" font-family="{FONT_MONO}" font-size="9.5" fill="{DIM}">{escape(footnote)}</text>
  <text x="{width - 36}" y="{height - 15}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.5" fill="{CYAN}" opacity="0.85">SLOKern · qwen3-capacity-v2</text>
</svg>
"""


def diamond(cx: float, cy: float, r: float, fill: str, stroke: str = BG, sw: float = 1.2, filt: str = "") -> str:
    pts = f"{cx:.1f},{cy-r:.1f} {cx+r:.1f},{cy:.1f} {cx:.1f},{cy+r:.1f} {cx-r:.1f},{cy:.1f}"
    fa = f' filter="{filt}"' if filt else ""
    return f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{fa}/>'


def cross(cx: float, cy: float, r: float, color: str, sw: float = 2.0) -> str:
    return (
        f'<g stroke="{color}" stroke-width="{sw}" stroke-linecap="round">'
        f'<line x1="{cx-r:.1f}" y1="{cy-r:.1f}" x2="{cx+r:.1f}" y2="{cy+r:.1f}"/>'
        f'<line x1="{cx-r:.1f}" y1="{cy+r:.1f}" x2="{cx+r:.1f}" y2="{cy-r:.1f}"/>'
        f"</g>"
    )


def build_latency_vs_rate(v3: dict[str, dict[str, str]], cf: dict[str, dict[str, str]], out: Path) -> None:
    W, H = 1280, 580
    out_parts = [
        svg_header(
            W,
            H,
            "Latency vs. Offered Load: Baseline vs. Optimized (TRITON_ATTN + lptt=172)",
            "Qwen3-1.7B BF16 · RTX 5060 Laptop 8 GB · 512 in / 64 out · constant open loop · unique prompts (seed 42)",
        )
    ]

    # Collect series
    base_screen_keys = ["base03/s60", "base03/s70", "base03/s80", "base03/s85", "base03/s87", "base03/s88", "base03/s90"]
    base_screen = [v3[k] for k in base_screen_keys]
    base_confirm_keys = ["rep1_base/trial0", "rep2_base/trial0", "rep3_base/trial0"]
    base_confirm = [cf[k] for k in base_confirm_keys]
    base_c87 = v3["base03/confirm87"]

    best_screen_rows = [
        cf["best_curve/trial0"],
        cf["best_curve/trial1"],
        cf["best_curve/trial2"],
        cf["best_curve/trial3"],
        cf["best_curve/trial4"],
        v3["opt_best_lptt172/trial0"],
        v3["opt_best_lptt172/trial1"],
        v3["opt_best_lptt172/trial2"],
        v3["opt_best_lptt172_hi/trial0"],
        v3["opt_best_lptt172_hi/trial1"],
        v3["best_boundary/trial0"],
        v3["best_boundary/trial1"],
        v3["best_boundary/trial2"],
        v3["best_boundary/trial3"],
    ]
    best_confirm = [cf["rep1_best_r2/trial0"], cf["rep2_best/trial0"], cf["rep3_best/trial0"]]

    def draw_panel(
        px: float,
        py: float,
        pw: float,
        ph: float,
        panel_title: str,
        y_key: str,
        y_min: float,
        y_max: float,
        y_ticks: list[float],
        slo: float,
        slo_label: str,
        unit: str,
        off_scale_notes: list[tuple[float, str]],
        is_right: bool,
    ) -> None:
        ml, mr, mt, mb = 58, 22, 42, 48
        gx, gy = px + ml, py + mt
        gw, gh = pw - ml - mr, ph - mt - mb
        x_min, x_max = 2.5, 13.0

        def sx(x: float) -> float:
            return gx + (x - x_min) / (x_max - x_min) * gw

        def sy(y: float) -> float:
            return gy + gh - (y - y_min) / (y_max - y_min) * gh

        # Panel frame
        out_parts.append(f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="8" fill="{PANEL}" stroke="{BORDER}" stroke-width="1"/>')
        out_parts.append(f'<text x="{px + 18:.1f}" y="{py + 25:.1f}" font-family="{FONT_SANS}" font-size="14" font-weight="700" fill="{TEXT}">{escape(panel_title)}</text>')
        out_parts.append(f'<text x="{px + pw - 18:.1f}" y="{py + 25:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="10" fill="{DIM}">lower is better ({unit})</text>')

        # Subtle danger zone above SLO
        slo_y = sy(slo)
        out_parts.append(f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{max(0, slo_y - gy):.1f}" fill="{CORAL}" opacity="0.06"/>')

        # Gridlines
        for yt in y_ticks:
            yy = sy(yt)
            out_parts.append(f'<line x1="{gx:.1f}" y1="{yy:.1f}" x2="{gx+gw:.1f}" y2="{yy:.1f}" stroke="{GRID}" stroke-width="1"/>')
            out_parts.append(f'<text x="{gx-9:.1f}" y="{yy+3.5:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="10" fill="{MUTED}">{yt:.0f}</text>')

        for xt in range(3, 14):
            xx = sx(xt)
            out_parts.append(f'<line x1="{xx:.1f}" y1="{gy:.1f}" x2="{xx:.1f}" y2="{gy+gh:.1f}" stroke="{GRID}" stroke-width="0.8" opacity="0.7"/>')
            out_parts.append(f'<text x="{xx:.1f}" y="{gy+gh+17:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="10" fill="{MUTED}">{xt}</text>')

        # Axis label
        out_parts.append(f'<text x="{gx + gw/2:.1f}" y="{gy+gh+37:.1f}" text-anchor="middle" font-family="{FONT_SANS}" font-size="11" fill="{MUTED}">Offered Load (req/s)</text>')
        out_parts.append(
            f'<text x="{px+17:.1f}" y="{gy + gh/2:.1f}" transform="rotate(-90 {px+17:.1f} {gy + gh/2:.1f})" '
            f'text-anchor="middle" font-family="{FONT_SANS}" font-size="11" fill="{MUTED}">{escape(panel_title)} ({unit})</text>'
        )

        # Axes border
        out_parts.append(f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" fill="none" stroke="{BORDER}" stroke-width="1"/>')

        # Vertical cliff guides
        for vx, col, lbl in [(4.30, AMBER, "4.30"), (12.00, CYAN, "12.00")]:
            xx = sx(vx)
            out_parts.append(f'<line x1="{xx:.1f}" y1="{gy:.1f}" x2="{xx:.1f}" y2="{gy+gh:.1f}" stroke="{col}" stroke-width="1" stroke-dasharray="3,4" opacity="0.45"/>')

        # SLO line
        out_parts.append(f'<line x1="{gx:.1f}" y1="{slo_y:.1f}" x2="{gx+gw:.1f}" y2="{slo_y:.1f}" stroke="{CORAL}" stroke-width="1.6" stroke-dasharray="6,4"/>')
        slo_bx = gx + 10 if is_right else gx + gw - 106
        out_parts.append(f'<rect x="{slo_bx:.1f}" y="{slo_y - 21:.1f}" width="98" height="17" rx="4" fill="#230b14" stroke="{CORAL}" stroke-width="0.8" stroke-opacity="0.75"/>')
        out_parts.append(f'<text x="{slo_bx + 49:.1f}" y="{slo_y - 9:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.5" font-weight="600" fill="{CORAL}">{escape(slo_label)}</text>')

        # Baseline screen line (in-range points only)
        b_pts = []
        for r in base_screen:
            xv = float(r["offered_rps"])
            yv = float(r[y_key])
            if yv <= y_max:
                b_pts.append(f"{sx(xv):.1f},{sy(yv):.1f}")
        if b_pts:
            out_parts.append(f'<polyline points="{" ".join(b_pts)}" fill="none" stroke="{AMBER}" stroke-width="2" stroke-linejoin="round" opacity="0.9"/>')
        for r in base_screen:
            xv, yv = float(r["offered_rps"]), float(r[y_key])
            feasible = r["verdict"] == "FEASIBLE"
            if yv <= y_max:
                cx, cy = sx(xv), sy(yv)
                if feasible:
                    out_parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="{PANEL}" stroke="{AMBER}" stroke-width="1.8"/>')
                else:
                    out_parts.append(cross(cx, cy, 4.5, CORAL, 2.0))

        # base03/confirm87 @ 4.35
        c87_x, c87_y = float(base_c87["offered_rps"]), float(base_c87[y_key])
        if y_min <= c87_y <= y_max:
            out_parts.append(cross(sx(c87_x), sy(c87_y), 5.0, CORAL, 2.2))

        # Best screen line
        o_pts = [f"{sx(float(r['offered_rps'])):.1f},{sy(float(r[y_key])):.1f}" for r in best_screen_rows]
        out_parts.append(f'<polyline points="{" ".join(o_pts)}" fill="none" stroke="{CYAN}" stroke-width="2.2" stroke-linejoin="round"/>')
        for r in best_screen_rows:
            xv, yv = float(r["offered_rps"]), float(r[y_key])
            feasible = r["verdict"] == "FEASIBLE"
            cx, cy = sx(xv), sy(yv)
            if feasible:
                out_parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="{PANEL}" stroke="{CYAN}" stroke-width="1.8"/>')
            else:
                out_parts.append(cross(cx, cy, 5.0, CORAL, 2.2))

        # Confirmation diamonds (200 s)
        for idx, r in enumerate(base_confirm):
            cx, cy = sx(float(r["offered_rps"])), sy(float(r[y_key]))
            out_parts.append(diamond(cx, cy, 6.2, AMBER, BG, 1.2, "url(#glowSoft)"))
        for idx, r in enumerate(best_confirm):
            cx, cy = sx(float(r["offered_rps"])), sy(float(r[y_key]))
            out_parts.append(diamond(cx, cy, 6.2, CYAN, BG, 1.2, "url(#glowCyan)"))

        # Off-scale cliff callouts
        for ox, text in off_scale_notes:
            cx = sx(ox)
            out_parts.append(f'<line x1="{cx:.1f}" y1="{gy + 22:.1f}" x2="{cx:.1f}" y2="{gy + 5:.1f}" stroke="{CORAL}" stroke-width="1.6"/>')
            out_parts.append(f'<polygon points="{cx:.1f},{gy+2:.1f} {cx-4:.1f},{gy+9:.1f} {cx+4:.1f},{gy+9:.1f}" fill="{CORAL}"/>')
            out_parts.append(f'<rect x="{cx+8:.1f}" y="{gy+4:.1f}" width="176" height="19" rx="4" fill="#1f0a12" stroke="{CORAL}" stroke-width="0.7" stroke-opacity="0.75"/>')
            out_parts.append(f'<text x="{cx+14:.1f}" y="{gy+16.5:.1f}" font-family="{FONT_MONO}" font-size="9.2" fill="#fda4af">{escape(text)}</text>')

        # Key direct annotations (computed dynamically from CSVs; zero curve overlap)
        if not is_right:
            b_ttft_mean = mean(float(r["ttft_p95_ms"]) for r in base_confirm)
            o_ttft_vals = [float(r["ttft_p95_ms"]) for r in best_confirm]
            m_ttft = float(cf["best_curve/trial1"]["ttft_p95_ms"])
            c87_ttft = float(base_c87["ttft_p95_ms"])
            # TTFT panel labels
            out_parts.append(f'<text x="{sx(4.30)-6:.1f}" y="{sy(b_ttft_mean)+24:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.5" fill="{AMBER}">{b_ttft_mean:.1f} ms</text>')
            out_parts.append(f'<text x="{sx(4.30)-6:.1f}" y="{sy(b_ttft_mean)+36:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="8.6" fill="{DIM}">Base cliff</text>')

            out_parts.append(f'<text x="{sx(4.35)+10:.1f}" y="{sy(c87_ttft)+3.5:.1f}" font-family="{FONT_MONO}" font-size="9.0" fill="#fda4af">4.35: {c87_ttft:.1f} ms (200 s)</text>')

            # Matched load annotation
            out_parts.append(f'<text x="{sx(5.3):.1f}" y="{sy(95.5):.1f}" font-family="{FONT_MONO}" font-size="8.9" fill="{MUTED}">4.30 best: {m_ttft:.1f} ms</text>')

            # Verified best @ 12.0 — positioned cleanly below the cyan curve (y=70..83)
            box_x, box_y = sx(11.78) - 166, sy(82.5)
            out_parts.append(f'<rect x="{box_x:.1f}" y="{box_y:.1f}" width="160" height="33" rx="4" fill="{BG}" fill-opacity="0.90" stroke="{CYAN}" stroke-opacity="0.38" stroke-width="0.9"/>')
            out_parts.append(f'<text x="{box_x + 150:.1f}" y="{box_y + 13:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.3" font-weight="600" fill="{CYAN}">12.0: {min(o_ttft_vals):.1f}–{max(o_ttft_vals):.1f} ms</text>')
            out_parts.append(f'<text x="{box_x + 150:.1f}" y="{box_y + 26:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="8.5" fill="{EMERALD}">3×200 s · margin ≥ {120.0 - max(o_ttft_vals):.1f} ms</text>')
            # Boundary fail
            out_parts.append(f'<text x="{sx(12.35):.1f}" y="{sy(128.0):.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="8.6" fill="#fda4af">12.4 fail (E2E)</text>')
        else:
            b_e2e_mean = mean(float(r["e2e_p95_ms"]) for r in base_confirm)
            o_e2e_vals = [float(r["e2e_p95_ms"]) for r in best_confirm]
            m_e2e = float(cf["best_curve/trial1"]["e2e_p95_ms"])
            f_e2e = float(v3["best_boundary/trial3"]["e2e_p95_ms"])
            goodput_x = mean(float(r["achieved_rps"]) for r in best_confirm) / mean(float(r["achieved_rps"]) for r in base_confirm)
            # E2E panel labels
            out_parts.append(f'<text x="{sx(3.92):.1f}" y="{sy(998):.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.3" fill="{AMBER}">{b_e2e_mean:,.0f} ms</text>')
            out_parts.append(f'<text x="{sx(3.92):.1f}" y="{sy(998)+12:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="8.4" fill="{DIM}">200 s base</text>')

            # Matched load callout
            out_parts.append(f'<line x1="{sx(4.30):.1f}" y1="{sy(m_e2e)+6:.1f}" x2="{sx(5.35):.1f}" y2="{sy(796):.1f}" stroke="{EMERALD}" stroke-width="1" stroke-dasharray="2,2"/>')
            out_parts.append(f'<text x="{sx(5.42):.1f}" y="{sy(796)+3:.1f}" font-family="{FONT_MONO}" font-size="9.0" fill="{EMERALD}">4.30 best: {m_e2e:,.0f} ms ({m_e2e - b_e2e_mean:+.1f} ms)</text>')

            # 12.0 confirmation
            box_x, box_y = sx(11.82) - 166, sy(1438) - 13
            out_parts.append(f'<rect x="{box_x:.1f}" y="{box_y:.1f}" width="160" height="33" rx="4" fill="{BG}" fill-opacity="0.90" stroke="{CYAN}" stroke-opacity="0.38" stroke-width="0.9"/>')
            out_parts.append(f'<text x="{box_x + 150:.1f}" y="{box_y + 13:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.3" font-weight="600" fill="{CYAN}">12.0: {min(o_e2e_vals):,.0f}–{max(o_e2e_vals):,.0f} ms</text>')
            out_parts.append(f'<text x="{box_x + 150:.1f}" y="{box_y + 26:.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="8.5" fill="{EMERALD}">3×200 s · margin ≥ {1500.0 - max(o_e2e_vals):.1f} ms</text>')

            # 12.4 fail callout
            out_parts.append(f'<text x="{sx(12.55):.1f}" y="{sy(1560):.1f}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.0" fill="#fda4af">12.4: {f_e2e:,.0f} ms (E2E)</text>')

            # Gain arrow between 4.30 and 12.00 — pill shifted left into open dark space
            ay = sy(1180)
            pill_x = sx(5.25)
            out_parts.append(f'<line x1="{sx(4.35):.1f}" y1="{ay:.1f}" x2="{sx(11.92):.1f}" y2="{ay:.1f}" stroke="{VIOLET}" stroke-width="1.5" stroke-dasharray="4,3"/>')
            out_parts.append(f'<polygon points="{sx(11.95):.1f},{ay:.1f} {sx(11.7):.1f},{ay-4:.1f} {sx(11.7):.1f},{ay+4:.1f}" fill="{VIOLET}"/>')
            out_parts.append(f'<rect x="{pill_x:.1f}" y="{ay-12:.1f}" width="142" height="22" rx="11" fill="#18122b" stroke="{VIOLET}" stroke-width="1"/>')
            out_parts.append(f'<text x="{pill_x+71:.1f}" y="{ay+3:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{VIOLET}">{goodput_x:.2f}× GOODPUT</text>')

    draw_panel(
        36, 96, 594, 404,
        "p95 Time to First Token (TTFT)", "ttft_p95_ms",
        60, 175, [60, 80, 100, 120, 140, 160],
        120, "SLO ≤ 120 ms", "ms",
        [(4.45, f"4.4: {float(v3['base03/s88']['ttft_p95_ms']):.0f} ms · 4.5: {float(v3['base03/s90']['ttft_p95_ms']):,.0f} ms")],
        False,
    )
    draw_panel(
        650, 96, 594, 404,
        "p95 End-to-End Latency (E2E)", "e2e_p95_ms",
        700, 1620, [800, 1000, 1200, 1400, 1600],
        1500, "SLO ≤ 1500 ms", "ms",
        [(4.50, f"4.5: {float(v3['base03/s90']['e2e_p95_ms']):,.0f} ms (TTFT + E2E)")],
        True,
    )

    # Legend bar
    ly = 524
    out_parts.append(f'<rect x="36" y="{ly-12}" width="{W-72}" height="32" rx="6" fill="{PANEL_ALT}" stroke="{GRID}" stroke-width="1"/>')
    items = [
        ("circ_amber", "Base 40 s screen (base03)"),
        ("diam_amber", "Base 200 s confirm (rep1–3)"),
        ("circ_cyan", "Best 40 s screen (curve+bound)"),
        ("diam_cyan", "Best 200 s confirm (rep1–3)"),
        ("cross_red", "INFEASIBLE (SLO breach)"),
        ("dash_red", "Hard SLO limit"),
    ]
    col_w = (W - 72 - 24) / len(items)
    for idx, (kind, label) in enumerate(items):
        lx = 56 + idx * col_w
        if kind == "circ_amber":
            out_parts.append(f'<circle cx="{lx:.1f}" cy="{ly+4}" r="4.2" fill="{PANEL}" stroke="{AMBER}" stroke-width="1.8"/>')
        elif kind == "diam_amber":
            out_parts.append(diamond(lx, ly + 4, 5.5, AMBER, BG, 1.0))
        elif kind == "circ_cyan":
            out_parts.append(f'<circle cx="{lx:.1f}" cy="{ly+4}" r="4.2" fill="{PANEL}" stroke="{CYAN}" stroke-width="1.8"/>')
        elif kind == "diam_cyan":
            out_parts.append(diamond(lx, ly + 4, 5.5, CYAN, BG, 1.0))
        elif kind == "cross_red":
            out_parts.append(cross(lx, ly + 4, 4.2, CORAL, 2.0))
        elif kind == "dash_red":
            out_parts.append(f'<line x1="{lx-7:.1f}" y1="{ly+4}" x2="{lx+7:.1f}" y2="{ly+4}" stroke="{CORAL}" stroke-width="1.8" stroke-dasharray="4,2"/>')
        out_parts.append(f'<text x="{lx+12:.1f}" y="{ly+7.5}" font-family="{FONT_SANS}" font-size="10.5" fill="{MUTED}">{escape(label)}</text>')

    out_parts.append(
        svg_footer(
            W,
            H,
            "Source: goodput-v3-summary.csv & goodput-v3-confirm-summary.csv · 0 errors, 0 preemptions · rep1_best_r2..rep3_best: 101.3–112.0 ms TTFT (42→54 °C start).",
        )
    )
    out.write_text("".join(out_parts))


def build_optimization_waterfall(v3: dict[str, dict[str, str]], cf: dict[str, dict[str, str]], out: Path) -> None:
    W, H = 1280, 640
    parts = [
        svg_header(
            W,
            H,
            "Single-Factor Optimization Progression & Negative Ablations",
            "Max SLO-passing offered rate (req/s) · p95 TTFT ≤ 120 ms, p95 E2E ≤ 1500 ms, errors ≤ 1% · Qwen3-1.7B BF16",
        )
    ]

    # Top panel: Winning progression
    px, py, pw, ph = 36, 94, W - 72, 266
    parts.append(f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="8" fill="{PANEL}" stroke="{BORDER}" stroke-width="1"/>')
    parts.append(f'<text x="{px+18}" y="{py+24}" font-family="{FONT_SANS}" font-size="13.5" font-weight="700" fill="{TEXT}">Cumulative Winning Path (Single-Factor Steps)</text>')
    parts.append(f'<text x="{px+pw-18}" y="{py+24}" text-anchor="end" font-family="{FONT_MONO}" font-size="10" fill="{EMERALD}">2.79× verified goodput (4.30 → 12.00 req/s)</text>')

    lx = px + 292
    rx = px + pw - 196
    bw = rx - lx
    max_x = 13.5

    def sx(v: float) -> float:
        return lx + (v / max_x) * bw

    # Vertical gridlines
    for tick in [0, 2, 4, 6, 8, 10, 12]:
        xx = sx(tick)
        parts.append(f'<line x1="{xx:.1f}" y1="{py+38}" x2="{xx:.1f}" y2="{py+ph-18}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{xx:.1f}" y="{py+ph-5}" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.5" fill="{DIM}">{tick}</text>')

    # Verify exact max passing rates from CSV
    base_rps = float(cf["rep1_base/trial0"]["offered_rps"])
    best_rps = float(cf["rep1_best_r2/trial0"]["offered_rps"])
    best_screen = float(v3["best_boundary/trial2"]["offered_rps"])
    s_seqs8 = float(v3["opt_seqs8_hi/trial0"]["offered_rps"])
    s_seqs16 = float(v3["opt_seqs16/trial1"]["offered_rps"])
    s_noeager = float(v3["opt_seqs16_noeager/trial1"]["offered_rps"])
    s_nochunk = float(v3["opt_triton_nochunk/trial0"]["offered_rps"])
    s_l192 = float(v3["opt_triton_lptt192/trial1"]["offered_rps"])
    steps = [
        ("Baseline (eager, seqs=4, FA2)", base_rps, "url(#amberBar)", AMBER, "200 s verified · rep1–3"),
        ("+ max_num_seqs=8 (opt_seqs8_hi)", s_seqs8, "url(#violetBar)", VIOLET, f"+{(s_seqs8/base_rps-1)*100:.0f}% vs base · 40 s"),
        ("+ max_num_seqs=16 (opt_seqs16)", s_seqs16, "url(#violetBar)", VIOLET, f"+{(s_seqs16/base_rps-1)*100:.0f}% vs base · 40 s"),
        ("+ --no-enforce-eager (opt_seqs16_noeager)", s_noeager, "url(#violetBar)", VIOLET, f"CUDA graphs · +{(s_noeager/base_rps-1)*100:.0f}%"),
        ("+ seqs=32, TRITON_ATTN (nochunk)", s_nochunk, "url(#violetBar)", VIOLET, f"+{(s_nochunk/base_rps-1)*100:.0f}% · ITL p99 {float(v3['opt_triton_nochunk/trial0']['itl_p99_ms']):.1f} ms"),
        ("→ chunked lptt=192 (replaces nochunk)", s_l192, "url(#cyanBar)", CYAN_SOFT, f"+{(s_l192/base_rps-1)*100:.0f}% · near M≈192 cliff"),
        ("→ chunked lptt=172 (BEST · 200 s)", best_rps, "url(#cyanBar)", CYAN, f"{best_rps/base_rps:.2f}× · 40 s screen {best_screen:.2f}"),
    ]

    for i, (label, val, grad, col, note) in enumerate(steps):
        y = py + 44 + i * 29
        is_best = i == len(steps) - 1
        parts.append(f'<text x="{lx - 12}" y="{y+14}" text-anchor="end" font-family="{FONT_SANS}" font-size="11.2" font-weight="{"700" if is_best else "500"}" fill="{TEXT if is_best else MUTED}">{escape(label)}</text>')
        bar_w = max(2, sx(val) - lx)
        filt = ' filter="url(#glowSoft)"' if is_best else ""
        parts.append(f'<rect x="{lx}" y="{y+2}" width="{bar_w:.1f}" height="18" rx="4" fill="{grad}"{filt}/>')
        # Subtle dashed extension for 12.30 screen peak
        if is_best:
            ext_x = sx(12.30)
            parts.append(f'<rect x="{sx(12.00):.1f}" y="{y+2}" width="{ext_x - sx(12.00):.1f}" height="18" rx="2" fill="none" stroke="{CYAN}" stroke-width="1.2" stroke-dasharray="3,2"/>')
            parts.append(f'<text x="{ext_x + 8:.1f}" y="{y+14.5}" font-family="{FONT_MONO}" font-size="10.8" font-weight="700" fill="{CYAN}">{val:.2f} req/s</text>')
            parts.append(f'<text x="{px+pw-16}" y="{y+14.5}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.5" fill="{EMERALD}">{escape(note)}</text>')
        else:
            parts.append(f'<text x="{lx + bar_w + 8:.1f}" y="{y+14.5}" font-family="{FONT_MONO}" font-size="10.5" font-weight="600" fill="{col}">{val:.2f}</text>')
            parts.append(f'<text x="{px+pw-16}" y="{y+14.5}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.2" fill="{DIM}">{escape(note)}</text>')

    # Bottom panel: Ablations
    ay, ah = 374, 220
    parts.append(f'<rect x="{px}" y="{ay}" width="{pw}" height="{ah}" rx="8" fill="{PANEL}" stroke="{BORDER}" stroke-width="1"/>')
    parts.append(f'<text x="{px+18}" y="{ay+24}" font-family="{FONT_SANS}" font-size="13.5" font-weight="700" fill="{TEXT}">Neutral &amp; Negative Single-Factor Ablations (Tested &amp; Rejected)</text>')
    parts.append(f'<text x="{px+pw-18}" y="{ay+24}" text-anchor="end" font-family="{FONT_MONO}" font-size="10" fill="{CORAL}">solid = max pass · hatched outline = failed rate</text>')

    for tick in [0, 2, 4, 6, 8, 10, 12]:
        xx = sx(tick)
        parts.append(f'<line x1="{xx:.1f}" y1="{ay+36}" x2="{xx:.1f}" y2="{ay+ah-18}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{xx:.1f}" y="{ay+ah-5}" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.5" fill="{DIM}">{tick}</text>')

    ablations = [
        ("batch=2048 (opt_batch2048)", float(v3["opt_batch2048/trial0"]["offered_rps"]), float(v3["opt_batch2048/trial1"]["offered_rps"]), "neutral", f"10.0: E2E {float(v3['opt_batch2048/trial1']['e2e_p95_ms']):,.0f} ms FAIL"),
        ("qk_norm_rope fusion (opt_qknorm)", float(v3["opt_qknorm/trial0"]["offered_rps"]), float(v3["opt_qknorm/trial1"]["offered_rps"]), "neutral", f"10.0: E2E {float(v3['opt_qknorm/trial1']['e2e_p95_ms']):,.0f} ms FAIL"),
        ("B12X backend (opt_b12x · 2 chunks)", 0.0, float(v3["opt_b12x/trial0"]["offered_rps"]), "fail", f"9.5: E2E {float(v3['opt_b12x/trial0']['e2e_p95_ms']):,.0f} ms FAIL"),
        ("FLEX_ATTENTION (opt_flex)", 0.0, float(v3["opt_flex/trial0"]["offered_rps"]), "fail", f"9.5: E2E {float(v3['opt_flex/trial0']['e2e_p95_ms']):,.0f} ms / TTFT {float(v3['opt_flex/trial0']['ttft_p95_ms']):.0f}"),
        ("lptt=128 (opt_triton_lptt128 · 4 ch)", float(v3["opt_triton_lptt128/trial0"]["offered_rps"]), float(v3["opt_triton_lptt128/trial1"]["offered_rps"]), "amber", f"10.0: TTFT {float(v3['opt_triton_lptt128/trial1']['ttft_p95_ms']):.1f} ms FAIL"),
        ("cg512 (opt_best_cg512 · cold comp.)", float(v3["opt_best_cg512/trial0"]["offered_rps"]), float(v3["opt_best_cg512/trial1"]["offered_rps"]), "neutral", f"12.5: E2E {float(v3['opt_best_cg512/trial1']['e2e_p95_ms']):,.0f} ms FAIL"),
        ("--no-async-scheduling (vs Best 12.0)", 0.0, float(v3["opt_best_noasync/trial0"]["offered_rps"]), "fail", f"12.0: E2E {float(v3['opt_best_noasync/trial0']['e2e_p95_ms']):,.0f} ms FAIL"),
    ]

    for i, (label, pass_r, fail_r, kind, reason) in enumerate(ablations):
        y = ay + 40 + i * 23.5
        parts.append(f'<text x="{lx - 12}" y="{y+12.5}" text-anchor="end" font-family="{FONT_SANS}" font-size="10.8" fill="{MUTED}">{escape(label)}</text>')
        if pass_r > 0:
            pw_pass = sx(pass_r) - lx
            col_fill = SLATE if kind == "neutral" else AMBER
            parts.append(f'<rect x="{lx}" y="{y+2}" width="{pw_pass:.1f}" height="14" rx="3" fill="{col_fill}" opacity="0.72"/>')
        if fail_r > pass_r:
            fx0 = sx(pass_r) if pass_r > 0 else lx
            fw = sx(fail_r) - fx0
            parts.append(f'<rect x="{fx0:.1f}" y="{y+2}" width="{fw:.1f}" height="14" rx="3" fill="{CORAL}" fill-opacity="0.16" stroke="{CORAL}" stroke-width="1" stroke-dasharray="3,2"/>')
            parts.append(cross(sx(fail_r) - 7, y + 9, 3.2, CORAL, 1.5))
        parts.append(f'<text x="{px+pw-16}" y="{y+12.5}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.2" fill="{"#fda4af" if kind=="fail" else MUTED}">{escape(reason)}</text>')

    parts.append(
        svg_footer(
            W,
            H,
            "Source: goodput-v3 & confirm CSVs · cg512 hit cold torch.compile (6.64 s vs 0.22 s cached); B12X emitted ~1.99 steps ≥28 ms/arrival (2 chunks).",
        )
    )
    out.write_text("".join(parts))


def build_step_histogram(v3: dict[str, dict[str, str]], cf: dict[str, dict[str, str]], artifacts_root: Path, out: Path) -> None:
    W, H = 1280, 560
    parts = [
        svg_header(
            W,
            H,
            "The M≈192 Step-Time Cliff: 2 ms Inter-Token Interval Distributions",
            "Recomputed directly from raw requests.jsonl · chunking at lptt=172 eliminates 100% of ≥28 ms prefill stalls",
            "RAW JSONL · 2 ms BINS",
        )
    ]

    e2e_l192 = float(v3["opt_triton_lptt192/trial1"]["e2e_p95_ms"])
    e2e_l172 = float(v3["opt_best_lptt172/trial0"]["e2e_p95_ms"])
    configs = [
        ("lptt=0 · nochunk @ 9.5 rps", artifacts_root / "goodput-v3/opt_triton_nochunk/trial0/requests.jsonl", CORAL, f"54–62 ms prefill spike · e2e p95 {float(v3['opt_triton_nochunk/trial0']['e2e_p95_ms']):,.0f} ms"),
        ("lptt=256 @ 9.5 rps", artifacts_root / "goodput-v3/opt_triton_lptt256/trial0/requests.jsonl", AMBER, f"30–36 ms chunk spike · e2e p95 {float(v3['opt_triton_lptt256/trial0']['e2e_p95_ms']):,.0f} ms"),
        ("lptt=192 @ 10.2 rps (cliff edge)", artifacts_root / "goodput-v3/opt_triton_lptt192/trial1/requests.jsonl", VIOLET, f"26–30 ms cluster · e2e p95 {e2e_l192:,.0f} ms"),
        ("lptt=172 @ 10.2 rps (WINNER)", artifacts_root / "goodput-v3/opt_best_lptt172/trial0/requests.jsonl", CYAN, f"cliff GONE · e2e p95 {e2e_l172:,.0f} ms ({e2e_l172 - e2e_l192:+.0f} ms)"),
        ("lptt=128 @ 10.0 rps (4 chunks)", artifacts_root / "goodput-v3/opt_triton_lptt128/trial1/requests.jsonl", EMERALD, f"TTFT p95 {float(v3['opt_triton_lptt128/trial1']['ttft_p95_ms']):.1f} ms FAIL (>120 ms SLO)"),
    ]

    bin_min, bin_max, bin_w = 8, 64, 2
    n_bins = (bin_max - bin_min) // bin_w  # 28 bins
    px, pw = 36, W - 72
    gx, gw = px + 228, pw - 228 - 290
    row_h = 74
    top_y = 96

    # Shared panel backdrop
    parts.append(f'<rect x="{px}" y="{top_y-4}" width="{pw}" height="{len(configs)*row_h + 38}" rx="8" fill="{PANEL}" stroke="{BORDER}" stroke-width="1"/>')

    def sx(ms: float) -> float:
        return gx + (ms - bin_min) / (bin_max - bin_min) * gw

    # Danger zone >= 28 ms across all rows
    x28 = sx(28)
    parts.append(f'<rect x="{x28:.1f}" y="{top_y+2}" width="{gx+gw-x28:.1f}" height="{len(configs)*row_h}" fill="{CORAL}" opacity="0.055"/>')

    # Vertical grid ticks
    for tick in range(8, 65, 4):
        xx = sx(tick)
        parts.append(f'<line x1="{xx:.1f}" y1="{top_y+2}" x2="{xx:.1f}" y2="{top_y+len(configs)*row_h+2}" stroke="{GRID}" stroke-width="0.9"/>')
        parts.append(f'<text x="{xx:.1f}" y="{top_y+len(configs)*row_h+19}" text-anchor="middle" font-family="{FONT_MONO}" font-size="10" fill="{MUTED}">{tick}</text>')
    parts.append(f'<text x="{gx + gw/2:.1f}" y="{top_y+len(configs)*row_h+31}" text-anchor="middle" font-family="{FONT_SANS}" font-size="10.8" fill="{DIM}">Inter-token interval (ms, 2 ms histogram bins; share of all request ITLs)</text>')

    max_share_global = 0.0
    parsed = []
    for label, path, col, note in configs:
        itls = load_itls_ms(path)
        cnt = Counter(int(v // bin_w) * bin_w for v in itls)
        total = len(itls)
        shares = {b: cnt[b] / total * 100.0 for b in range(bin_min, bin_max, bin_w)}
        max_share_global = max(max_share_global, max(shares.values()))
        ge28 = sum(1 for v in itls if v >= 28.0) / total * 100.0
        parsed.append((label, col, note, shares, total, ge28))

    # Shared y-scale across all rows (0–70%; max observed bin is ~62.2%)
    y_cap = 70.0
    if max_share_global > y_cap:
        y_cap = max_share_global * 1.05
    for i, (label, col, note, shares, total, ge28) in enumerate(parsed):
        ry = top_y + 4 + i * row_h
        is_winner = "WINNER" in label
        if is_winner:
            parts.append(f'<rect x="{px+4}" y="{ry+1}" width="{pw-8}" height="{row_h-6}" rx="5" fill="#05212b" stroke="{CYAN}" stroke-width="1" stroke-opacity="0.65"/>')
        parts.append(f'<line x1="{px+10}" y1="{ry+row_h-4}" x2="{px+pw-10}" y2="{ry+row_h-4}" stroke="{GRID}" stroke-width="0.9"/>')

        # Left label
        parts.append(f'<text x="{gx-14}" y="{ry+28}" text-anchor="end" font-family="{FONT_SANS}" font-size="11.5" font-weight="{"700" if is_winner else "600"}" fill="{CYAN if is_winner else TEXT}">{escape(label)}</text>')
        parts.append(f'<text x="{gx-14}" y="{ry+45}" text-anchor="end" font-family="{FONT_MONO}" font-size="9.2" fill="{DIM}">n = {total:,} intervals</text>')

        # Bars
        bar_plot_h = row_h - 18
        base_y = ry + row_h - 10
        bar_px_w = gw / n_bins - 1.5
        for b in range(bin_min, bin_max, bin_w):
            pct = shares[b]
            if pct <= 0.02:
                continue
            bh = min(bar_plot_h, (pct / y_cap) * bar_plot_h)
            bx = sx(b) + 0.75
            bcol = CORAL if (b >= 28 and not is_winner and "lptt=128" not in label) else col
            parts.append(f'<rect x="{bx:.1f}" y="{base_y - bh:.1f}" width="{bar_px_w:.1f}" height="{max(bh, 1.2):.1f}" rx="1.2" fill="{bcol}" opacity="{"0.95" if is_winner else "0.85"}"/>')

        # Right callout
        parts.append(f'<text x="{gx+gw+14}" y="{ry+28}" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{col}">{ge28:.2f}% ≥28 ms</text>')
        parts.append(f'<text x="{gx+gw+14}" y="{ry+45}" font-family="{FONT_SANS}" font-size="10.2" fill="{TEXT if is_winner else MUTED}">{escape(note)}</text>')

    # Cliff threshold line on top
    parts.append(f'<line x1="{x28:.1f}" y1="{top_y+2}" x2="{x28:.1f}" y2="{top_y+len(configs)*row_h+2}" stroke="{CORAL}" stroke-width="1.6" stroke-dasharray="5,3"/>')
    parts.append(f'<rect x="{x28-44:.1f}" y="{top_y-16}" width="88" height="17" rx="4" fill="#230b14" stroke="{CORAL}" stroke-width="0.9"/>')
    parts.append(f'<text x="{x28:.1f}" y="{top_y-4.5}" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.2" font-weight="700" fill="{CORAL}">28 ms cliff</text>')

    # Confirmed 200s note pill (computed directly from rep2_best/requests.jsonl)
    r2_itls = load_itls_ms(artifacts_root / "goodput-v3-confirm/rep2_best/trial0/requests.jsonl")
    r2_cnt = Counter(int(v // bin_w) * bin_w for v in r2_itls)
    r2_n = len(r2_itls)
    r2_ge28 = sum(1 for v in r2_itls if v >= 28.0) / r2_n * 100.0
    r2_imx = float(cf["rep2_best/trial0"]["itl_max_ms"])
    base_imx = mean(float(cf[k]["itl_max_ms"]) for k in ("rep1_base/trial0", "rep2_base/trial0", "rep3_base/trial0"))
    parts.append(f'<rect x="36" y="{H-72}" width="{W-72}" height="28" rx="6" fill="{PANEL_ALT}" stroke="{CYAN}" stroke-opacity="0.35" stroke-width="1"/>')
    parts.append(
        f'<text x="52" y="{H-54}" font-family="{FONT_MONO}" font-size="10" fill="{CYAN}">'
        f'200 s confirmation check (rep2_best · lptt=172 @ 12.0 req/s · n={r2_n:,} ITLs): '
        f'<tspan dx="3" fill="{EMERALD}" font-weight="700">{r2_ge28:.2f}% ≥28 ms</tspan>'
        f'<tspan dx="6" fill="{MUTED}">· peak bins 22–24 ms ({r2_cnt[22]/r2_n*100:.1f}%) + 12–14 ms ({r2_cnt[12]/r2_n*100:.1f}%) · ITL max {r2_imx:.2f} ms ({(r2_imx/base_imx-1)*100:+.1f}% vs base {base_imx:.2f} ms)</tspan>'
        f'</text>'
    )

    parts.append(
        svg_footer(
            W,
            H,
            f"Source: raw requests.jsonl (goodput-v3 & confirm) · y-scale 0–{y_cap:.0f}% · 3 chunks: ≤172 + 17 decode = 189 tok @ 12.0 rps.",
        )
    )
    out.write_text("".join(parts))


def build_metric_dashboard(cf: dict[str, dict[str, str]], out: Path) -> None:
    W, H = 1280, 650
    base_keys = ["rep1_base/trial0", "rep2_base/trial0", "rep3_base/trial0"]
    best_keys = ["rep1_best_r2/trial0", "rep2_best/trial0", "rep3_best/trial0"]

    def avg(keys: list[str], col: str) -> float:
        return mean(float(cf[k][col]) for k in keys)

    b_rps, o_rps = avg(base_keys, "achieved_rps"), avg(best_keys, "achieved_rps")
    b_out, o_out = avg(base_keys, "output_tok_s"), avg(best_keys, "output_tok_s")
    o_in = avg(best_keys, "input_tok_s")
    b_tot, o_tot = avg(base_keys, "total_tok_s"), avg(best_keys, "total_tok_s")
    b_gib, o_gib = avg(base_keys, "output_tok_s_per_gib"), avg(best_keys, "output_tok_s_per_gib")
    b_tj, o_tj = avg(base_keys, "output_tok_per_j"), avg(best_keys, "output_tok_per_j")
    b_jr, o_jr = avg(base_keys, "j_per_req"), avg(best_keys, "j_per_req")
    b_i99, o_i99 = avg(base_keys, "itl_p99_ms"), avg(best_keys, "itl_p99_ms")
    b_imx, o_imx = avg(base_keys, "itl_max_ms"), avg(best_keys, "itl_max_ms")
    b_conc, o_conc = avg(base_keys, "num_requests_running"), avg(best_keys, "num_requests_running")
    o_kv = avg(best_keys, "kv_cache_usage_perc") * 100.0
    b_vram, o_vram = avg(base_keys, "peak_mib"), avg(best_keys, "peak_mib")
    b_ttft, o_ttft = avg(base_keys, "ttft_p95_ms"), avg(best_keys, "ttft_p95_ms")
    b_e2e, o_e2e = avg(base_keys, "e2e_p95_ms"), avg(best_keys, "e2e_p95_ms")
    b_imn, o_imn = avg(base_keys, "itl_mean_ms"), avg(best_keys, "itl_mean_ms")
    o_lags = [float(cf[k]["lag_p95_ms"]) for k in best_keys]

    # Matched load (40s)
    m_row = cf["best_curve/trial1"]
    m_e2e = float(m_row["e2e_p95_ms"])
    m_i99 = float(m_row["itl_p99_ms"])
    m_imx = float(m_row["itl_max_ms"])

    parts = [
        svg_header(
            W,
            H,
            "Verified Performance Scorecard — Every Improved Metric",
            "3× alternating 200 s confirmation means (9,780 requests total) · Qwen3-1.7B BF16 · RTX 5060 Laptop 8 GB",
            "3×200 s VERIFIED",
        )
    ]

    cards = [
        ("SLO-PASSING GOODPUT", f"{o_rps/b_rps:.2f}×", f"+{(o_rps/b_rps-1)*100:.1f}%", f"{b_rps:.2f} → {o_rps:.2f} req/s", CYAN, "url(#cyanBar)", b_rps / o_rps, 1.0, "Higher is better · 0 errors"),
        ("OUTPUT THROUGHPUT", f"{o_out:.1f}", "tok/s", f"{b_out:.1f} → {o_out:.1f} tok/s ({o_out/b_out:.2f}×)", CYAN, "url(#cyanBar)", b_out / o_out, 1.0, "Sustained decode @ 12.0 req/s"),
        ("TOTAL THROUGHPUT (IN+OUT)", f"{o_tot:,.0f}", "tok/s", f"{b_tot:,.0f} → {o_tot:,.0f} tok/s ({o_tot/b_tot:.2f}×)", VIOLET, "url(#violetBar)", b_tot / o_tot, 1.0, f"{o_in:,.0f} in + {o_out:,.0f} out tok/s"),
        ("MEMORY EFFICIENCY", f"{o_gib:.1f}", "tok/s/GiB", f"{b_gib:.1f} → {o_gib:.1f} ({o_gib/b_gib:.2f}×)", VIOLET, "url(#violetBar)", b_gib / o_gib, 1.0, f"Peak VRAM {o_vram:.1f} MiB (+{o_vram-b_vram:.1f} MiB)"),
        ("ENERGY EFFICIENCY*", f"{o_tj/b_tj:.2f}×", f"+{(o_tj/b_tj-1)*100:.1f}%", f"{b_tj:.2f} → {o_tj:.2f} out tok/J", EMERALD, "url(#emeraldBar)", b_tj / o_tj, 1.0, "*~100 W SW_POWER_CAP active"),
        ("ENERGY PER REQUEST*", f"{(o_jr/b_jr-1)*100:.1f}%", "J/req", f"{b_jr:.2f} → {o_jr:.2f} J/req ({o_jr/b_jr:.2f}×)", EMERALD, "url(#emeraldBar)", o_jr / b_jr, 1.0, "Lower is better · NVML mean W"),
        ("ITL p99 (TAIL SMOOTHNESS)", f"{(o_i99/b_i99-1)*100:.1f}%", "ms", f"{b_i99:.2f} → {o_i99:.2f} ms ({o_i99/b_i99:.2f}×)", CYAN_SOFT, "url(#cyanBar)", o_i99 / b_i99, 1.0, "Lower is better · chunked lptt=172"),
        ("ITL MAX (WORST STALL)", f"{(o_imx/b_imx-1)*100:.1f}%", "ms", f"{b_imx:.2f} → {o_imx:.2f} ms ({o_imx/b_imx:.2f}×)", CYAN_SOFT, "url(#cyanBar)", o_imx / b_imx, 1.0, "Lower is better · 0 steps ≥28 ms"),
        ("CONCURRENCY & VRAM", f"{o_conc/b_conc:.2f}×", f"+{(o_vram/b_vram-1)*100:.2f}% VRAM", f"{b_conc:.0f} → {o_conc:.0f} reqs · KV p95 {o_kv:.1f}%", VIOLET, "url(#violetBar)", b_conc / o_conc, 1.0, "0 preemptions · 0 waiting"),
    ]

    cols, rows_n = 3, 3
    cw, ch, gapx, gapy = 392, 134, 16, 14
    start_x, start_y = 36, 94

    for idx, (kicker, big, unit, sub, col, grad, ratio_small, ratio_big, foot) in enumerate(cards):
        c, r = idx % cols, idx // cols
        x = start_x + c * (cw + gapx)
        y = start_y + r * (ch + gapy)
        parts.append(f'<rect x="{x}" y="{y}" width="{cw}" height="{ch}" rx="8" fill="{PANEL}" stroke="{BORDER}" stroke-width="1"/>')
        parts.append(f'<rect x="{x}" y="{y}" width="4" height="{ch}" rx="2" fill="{col}" opacity="0.85"/>')
        parts.append(f'<text x="{x+18}" y="{y+24}" font-family="{FONT_MONO}" font-size="9.8" font-weight="600" fill="{MUTED}" letter-spacing="0.7">{escape(kicker)}</text>')
        parts.append(f'<text x="{x+18}" y="{y+64}" font-family="{FONT_SANS}" font-size="35" font-weight="800" fill="{col}" letter-spacing="-0.8">{escape(big)}</text>')
        parts.append(f'<rect x="{x+cw-114}" y="{y+42}" width="96" height="22" rx="11" fill="{PANEL_ALT}" stroke="{col}" stroke-opacity="0.35" stroke-width="0.8"/>')
        parts.append(f'<text x="{x+cw-66}" y="{y+57}" text-anchor="middle" font-family="{FONT_MONO}" font-size="10.2" font-weight="600" fill="{EMERALD if col==EMERALD else TEXT}">{escape(unit)}</text>')
        parts.append(f'<text x="{x+18}" y="{y+86}" font-family="{FONT_MONO}" font-size="10.8" fill="{TEXT}">{escape(sub)}</text>')

        # Micro comparison bar (Baseline vs Best)
        bx, by, bmax = x + 18, y + 98, cw - 36
        parts.append(f'<rect x="{bx}" y="{by}" width="{bmax}" height="5" rx="2.5" fill="{GRID}"/>')
        if "LOWER" in foot.upper():
            # Base is full width (amber), best is shorter (grad)
            parts.append(f'<rect x="{bx}" y="{by}" width="{bmax}" height="5" rx="2.5" fill="{AMBER}" opacity="0.45"/>')
            parts.append(f'<rect x="{bx}" y="{by}" width="{bmax * ratio_small:.1f}" height="5" rx="2.5" fill="{grad}"/>')
        else:
            parts.append(f'<rect x="{bx}" y="{by}" width="{bmax * ratio_small:.1f}" height="5" rx="2.5" fill="{AMBER}" opacity="0.65"/>')
            parts.append(f'<rect x="{bx}" y="{by+7}" width="{bmax * ratio_big:.1f}" height="5" rx="2.5" fill="{grad}"/>')
        parts.append(f'<text x="{x+18}" y="{y+124}" font-family="{FONT_SANS}" font-size="9.6" fill="{DIM}">{escape(foot)}</text>')

    # Bottom honest tradeoff + matched-load + integrity strip
    sy = 542
    parts.append(f'<rect x="36" y="{sy}" width="{W-72}" height="62" rx="8" fill="{PANEL_ALT}" stroke="{BORDER}" stroke-width="1"/>')
    parts.append(f'<text x="52" y="{sy+22}" font-family="{FONT_MONO}" font-size="10" font-weight="700" fill="{AMBER}">TRADEOFFS @ 2.79× LOAD:</text>')
    parts.append(
        f'<text x="228" y="{sy+22}" font-family="{FONT_MONO}" font-size="10" fill="{TEXT}">'
        f'TTFT p95 {b_ttft:.1f} → {o_ttft:.1f} ms (≤120 SLO)  ·  '
        f'E2E p95 {b_e2e:.0f} → {o_e2e:.0f} ms (≤1,500 SLO)  ·  '
        f'ITL mean {b_imn:.1f} → {o_imn:.1f} ms  ·  '
        f'<tspan fill="{MUTED}">lag p95 {min(o_lags):.2f}–{max(o_lags):.2f} ms</tspan>'
        f'</text>'
    )
    parts.append(f'<text x="52" y="{sy+44}" font-family="{FONT_MONO}" font-size="10" font-weight="700" fill="{EMERALD}">MATCHED 4.30 rps (40 s):</text>')
    parts.append(
        f'<text x="228" y="{sy+44}" font-family="{FONT_MONO}" font-size="10" fill="{TEXT}">'
        f'E2E p95 {m_e2e:.1f} ms (<tspan fill="{EMERALD}">{m_e2e - b_e2e:+.1f} ms</tspan>)  ·  '
        f'ITL p99 {m_i99:.2f} ms (<tspan fill="{EMERALD}">{(m_i99/b_i99-1)*100:+.1f}%</tspan>)  ·  '
        f'ITL max {m_imx:.2f} ms (<tspan fill="{EMERALD}">{(m_imx/b_imx-1)*100:+.1f}%</tspan>)  ·  '
        f'<tspan fill="{MUTED}">0 errors · 0 preemptions · 0 grouped</tspan>'
        f'</text>'
    )

    parts.append(
        svg_footer(
            W,
            H,
            "*Energy values derived from NVML sampled power while GPU was in SW_POWER_CAP ~99% of best runs (~99–100 W cap) vs 21% baseline; power-cap-constrained comparison.",
        )
    )
    out.write_text("".join(parts))


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate SLOKern capacity study SVG charts.")
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--artifacts-root", type=Path, default=Path(__file__).resolve().parent.parent.parent)
    args = ap.parse_args()

    res_dir = args.repo_root / "docs" / "results"
    v3 = load_csv(res_dir / "goodput-v3-summary.csv")
    cf = load_csv(res_dir / "goodput-v3-confirm-summary.csv")

    build_latency_vs_rate(v3, cf, res_dir / "latency_vs_rate.svg")
    build_optimization_waterfall(v3, cf, res_dir / "optimization_waterfall.svg")
    build_step_histogram(v3, cf, args.artifacts_root, res_dir / "step_histogram.svg")
    build_metric_dashboard(cf, res_dir / "metric_dashboard.svg")
    print("Generated 4 SVGs in", res_dir)


if __name__ == "__main__":
    main()
