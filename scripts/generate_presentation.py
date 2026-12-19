"""
Quant Hydra — scripts/generate_presentation.py
===============================================
Generates Quant_Hydra_System_Deck.pptx (8-slide institutional deck)
using python-pptx with the Quant Hydra minimalist institutional palette.

Palette:
    Background : #FFFFFF  (pure white)
    Surface    : #F9FAFB  (subtle card surface)
    Border     : #E5E7EB
    Typography : #0A0A0A  (carbon black)
    Accent 1   : #059669  (emerald — profit / LONG / KEEP)
    Accent 2   : #DC2626  (crimson — loss / SHORT / DROP)
    Accent 3   : #D97706  (amber — WATCH)
    Accent 4   : #2563EB  (blue — interactive / replay)
    Muted      : #6B7280  (slate)
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

WHITE   = RGBColor(0xFF, 0xFF, 0xFF)
BLACK   = RGBColor(0x0A, 0x0A, 0x0A)
EMERALD = RGBColor(0x05, 0x96, 0x69)
CRIMSON = RGBColor(0xDC, 0x26, 0x26)
AMBER   = RGBColor(0xD9, 0x77, 0x06)
BLUE    = RGBColor(0x25, 0x63, 0xEB)
MUTED   = RGBColor(0x6B, 0x72, 0x80)
BORDER  = RGBColor(0xE5, 0xE7, 0xEB)
LIGHT   = RGBColor(0xF9, 0xFA, 0xFB)

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.500)

OUT_PATH = Path(__file__).resolve().parent.parent / "Quant_Hydra_System_Deck.pptx"


# ---------------------------------------------------------------------------
# Layout Primitives
# ---------------------------------------------------------------------------

def _blank_slide(prs: Presentation):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = WHITE
    return slide


def _rect(slide, left, top, width, height, fill_color=BORDER, line_color=None, line_pt: float = 0.75):
    shape = slide.shapes.add_shape(1, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    if line_color is not None:
        shape.line.color.rgb = line_color
        shape.line.width = Pt(line_pt)
    else:
        shape.line.fill.background()
    return shape


def _box(
    slide,
    left,
    top,
    width,
    height,
    text="",
    font_size=12,
    bold=False,
    color=BLACK,
    bg=None,
    align=PP_ALIGN.LEFT,
    valign=MSO_ANCHOR.TOP,
    italic=False,
    font_name="Segoe UI",
):
    tb = slide.shapes.add_textbox(left, top, width, height)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.06)
    tf.margin_right = Inches(0.06)
    tf.margin_top = Inches(0.04)
    tf.margin_bottom = Inches(0.04)
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.size = Pt(font_size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color
    run.font.name = font_name
    if bg is not None:
        tb.fill.solid()
        tb.fill.fore_color.rgb = bg
    return tb


def _header_bar(slide, title: str, subtitle: str):
    _rect(slide, Inches(0), Inches(0), SLIDE_W, Inches(0.06), fill_color=BLACK)
    _rect(slide, Inches(0), Inches(0), Inches(2.6), Inches(0.06), fill_color=EMERALD)
    _box(slide, Inches(0.5), Inches(0.18), Inches(12.3), Inches(0.5),
         text=title, font_size=24, bold=True, color=BLACK)
    _box(slide, Inches(0.5), Inches(0.68), Inches(12.3), Inches(0.32),
         text=subtitle, font_size=11, color=MUTED)
    _rect(slide, Inches(0.5), Inches(1.06), Inches(12.33), Inches(0.015), fill_color=BORDER)


def _footer(slide, num: int, total: int = 8):
    _rect(slide, Inches(0.5), Inches(7.02), Inches(12.33), Inches(0.01), fill_color=BORDER)
    _box(slide, Inches(0.5), Inches(7.08), Inches(9.5), Inches(0.3),
         text="Quant Hydra  ·  Modular Quantitative Crypto Futures Suite  ·  Delta Exchange India (100% Paper Mode)",
         font_size=8.5, color=MUTED)
    _box(slide, Inches(11.33), Inches(7.08), Inches(1.5), Inches(0.3),
         text=f"Slide {num} / {total}", font_size=8.5, color=MUTED, align=PP_ALIGN.RIGHT)


def _pill(slide, left, top, width, height, text, bg=EMERALD, fg=WHITE, font_size=9.5):
    _rect(slide, left, top, width, height, fill_color=bg)
    _box(slide, left, top, width, height, text=text, font_size=font_size,
         bold=True, color=fg, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def _card(slide, left, top, width, height, title, accent, bullets: list[str], font_size=10):
    _rect(slide, left, top, width, height, fill_color=LIGHT, line_color=BORDER, line_pt=0.75)
    _rect(slide, left, top, width, Inches(0.07), fill_color=accent)
    _box(slide, left + Inches(0.14), top + Inches(0.12), width - Inches(0.28), Inches(0.34),
         text=title, font_size=12, bold=True, color=accent)
    y = top + Inches(0.48)
    row_h = min(Inches(0.42), (height - Inches(0.58)) / max(1, len(bullets)))
    for b in bullets:
        _box(slide, left + Inches(0.14), y, width - Inches(0.28), row_h,
             text=f"• {b}", font_size=font_size, color=BLACK)
        y += row_h


# ---------------------------------------------------------------------------
# Slide 1 — Title & Mission of Quant Hydra
# ---------------------------------------------------------------------------

def slide_01(prs: Presentation):
    slide = _blank_slide(prs)
    _rect(slide, Inches(0), Inches(0), Inches(0.45), SLIDE_H, fill_color=BLACK)
    _rect(slide, Inches(0.45), Inches(0), Inches(0.08), SLIDE_H, fill_color=EMERALD)

    _pill(slide, Inches(1.0), Inches(0.95), Inches(3.2), Inches(0.34),
          "DELTA EXCHANGE INDIA · 100% PAPER MODE", bg=BLACK, fg=WHITE, font_size=9)

    _box(slide, Inches(1.0), Inches(1.45), Inches(11.3), Inches(1.0),
         text="Quant Hydra", font_size=50, bold=True, color=BLACK)
    _box(slide, Inches(1.0), Inches(2.45), Inches(11.3), Inches(0.45),
         text="Institutional Virtual Crypto Futures Research, Backtesting & Paper Execution Platform",
         font_size=17, color=MUTED)

    # Mission Card
    _rect(slide, Inches(1.0), Inches(3.2), Inches(11.3), Inches(1.45),
          fill_color=LIGHT, line_color=BORDER, line_pt=1.0)
    _rect(slide, Inches(1.0), Inches(3.2), Inches(0.08), Inches(1.45), fill_color=EMERALD)
    _box(slide, Inches(1.22), Inches(3.32), Inches(10.8), Inches(0.32),
         text="PLATFORM MISSION", font_size=10, bold=True, color=EMERALD)
    _box(
        slide, Inches(1.22), Inches(3.66), Inches(10.8), Inches(0.88),
        text=(
            "Eliminate discretionary bias and curve-fitting across crypto perpetuals (ETHUSD, BTCUSD, XAUTUSD, "
            "SOLUSD, XRPUSD) by unifying zero-look-ahead feature engineering, 72-variant pruning, Walk-Forward & "
            "Monte Carlo validation, hard-coded risk limits, and authentic Delta India margin/liquidation simulation."
        ),
        font_size=12.5,
        color=BLACK,
    )

    stages = [
        ("Phase 1 · Data Vault", "REST/WS + Parquet/SQLite", EMERALD),
        ("Phase 2 · Signal Engine", "25 Features + 4 Strategies", BLUE),
        ("Phase 3 · Quant Lab", "72-Variant Pruner + WF/MC", AMBER),
        ("Phase 4 · Paper Desk", "200x Sim + Risk Gatekeeper", BLACK),
    ]
    for i, (head, sub, col) in enumerate(stages):
        x = Inches(1.0 + i * 2.88)
        _rect(slide, x, Inches(5.05), Inches(2.68), Inches(1.15),
              fill_color=WHITE, line_color=BORDER, line_pt=1.0)
        _rect(slide, x, Inches(5.05), Inches(2.68), Inches(0.07), fill_color=col)
        _box(slide, x + Inches(0.12), Inches(5.18), Inches(2.44), Inches(0.36),
             text=head, font_size=11.5, bold=True, color=col)
        _box(slide, x + Inches(0.12), Inches(5.58), Inches(2.44), Inches(0.46),
             text=sub, font_size=10, color=MUTED)

    _footer(slide, 1)


# ---------------------------------------------------------------------------
# Slide 2 — End-to-End 4-Stage Quant Architecture
# ---------------------------------------------------------------------------

def slide_02(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "End-to-End 4-Stage Quant Architecture",
        "Clean Python monorepo (FastAPI + core/backtest/risk/execution) paired with Next.js TradingView terminal",
    )

    phases = [
        ("STAGE 1 · DATA VAULT", EMERALD, [
            "Delta India Public REST + Async WS",
            "5 Perpetuals: ETH/BTC/XAUT/SOL/XRP",
            "8 Timeframes: 1m up to 1d (IST)",
            "90-day Parquet Vault + SQLite Logs",
            "Causal Volatility & Trend Regime",
        ]),
        ("STAGE 2 · SIGNAL ENGINE", BLUE, [
            "Vectorized features (zero look-ahead)",
            "EMA21/50, ADX14, RSI14, ATR14",
            "20-Bar Sweeps, FVG & 1H MTF Align",
            "4 Strategies (RP, Tori, Brad, Wyckoff)",
            "Alpha Score (0-100) + Plain English",
        ]),
        ("STAGE 3 · BACKTEST LAB", AMBER, [
            "Bar-by-bar event simulator",
            "Intrabar vs Candle-Close + 2x Cap",
            "Delta Fees + Slippage + 18% GST",
            "70/30 Walk-Forward + 1000-Run MC",
            "72-Variant KEEP / WATCH / DROP",
        ]),
        ("STAGE 4 · PAPER & RISK", BLACK, [
            "Delta Specs: 200x ETH/BTC, 100x others",
            "Isolated/Cross Margin & Liq Engine",
            "RiskGatekeeper (-3% Daily Kill-Switch)",
            "Telegram Bot + Execution Funnel",
            "Pop-Out /manual-backtest Studio",
        ]),
    ]

    for i, (title, col, bullets) in enumerate(phases):
        x = Inches(0.5 + i * 3.16)
        _card(slide, x, Inches(1.35), Inches(2.86), Inches(4.55), title, col, bullets, font_size=10.5)
        if i < 3:
            _box(slide, x + Inches(2.86), Inches(3.4), Inches(0.30), Inches(0.45),
                 text="→", font_size=16, bold=True, color=MUTED, align=PP_ALIGN.CENTER)

    # Bottom infrastructure strip
    _rect(slide, Inches(0.5), Inches(6.08), Inches(12.33), Inches(0.75),
          fill_color=LIGHT, line_color=BORDER, line_pt=0.75)
    _box(
        slide, Inches(0.68), Inches(6.16), Inches(12.0), Inches(0.6),
        text=(
            "Runtime Architecture: FastAPI + Uvicorn (Port 8000, non-blocking asyncio.to_thread sweeps & strict NaN/Inf JSON sanitizer)  "
            "⇄  Next.js 14 App Router (Port 3000, lightweight-charts v4 + 300ms WebSocket stream + movable SVG drawing engine)"
        ),
        font_size=10,
        color=BLACK,
        valign=MSO_ANCHOR.MIDDLE,
    )
    _footer(slide, 2)


# ---------------------------------------------------------------------------
# Slide 3 — Original Verified 30-Day ETHUSD Backtest & Pruning Data
# ---------------------------------------------------------------------------

def slide_03(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Verified 30-Day ETHUSD Backtest & Strategy Pruning Data",
        "Original 30-day benchmark (2,893 bars · ETHUSD 15m · $10,000 capital · 1% risk/trade · candle_close · 1.5x ATR · 1:2.5 R:R)",
    )

    headers = ["Strategy", "Verdict", "Trades", "Win Rate", "PF", "Net PnL ($)", "Return %", "Max DD", "Sharpe", "MFE / MAE"]
    widths = [Inches(2.85), Inches(0.95), Inches(0.75), Inches(0.90), Inches(0.75),
              Inches(1.25), Inches(0.95), Inches(0.95), Inches(0.88), Inches(1.40)]
    widths = [w * (12.33 / sum(w for w in widths)) for w in widths]  # exact 12.33" full width

    rows = [
        ("rp-strategy",                    "WATCH", "12", "50.0%", "1.21", "+$202.95",   "+2.03%",  "-4.52%",  "1.18",  "3.24R / 1.48R"),
        ("brad-goh-market-structure",      "WATCH", "27", "37.0%", "1.04", "+$75.50",    "+0.75%",  "-7.40%",  "0.46",  "1.76R / 0.99R"),
        ("tori-trades-trendline-strategy", "DROP",  "55", "32.7%", "0.70", "-$1,464.81", "-14.65%", "-20.99%", "-4.08", "1.94R / 1.33R"),
        ("wyckoff-market-analysis",        "DROP",  "35", "28.6%", "0.57", "-$1,422.65", "-14.23%", "-16.94%", "-5.16", "1.32R / 1.59R"),
    ]

    x0, y0 = Inches(0.5), Inches(1.25)
    xc = x0
    for h, w in zip(headers, widths):
        _rect(slide, xc, y0, w - Inches(0.03), Inches(0.40), fill_color=BLACK)
        _box(slide, xc, y0, w - Inches(0.03), Inches(0.40),
             text=h, font_size=9.5, bold=True, color=WHITE, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        xc += w

    for ri, r in enumerate(rows):
        yr = y0 + Inches(0.44 + ri * 0.56)
        bg = LIGHT if ri % 2 == 0 else WHITE
        _rect(slide, x0, yr, Inches(12.33), Inches(0.52), fill_color=bg, line_color=BORDER, line_pt=0.5)
        xc = x0
        for vi, (val, w) in enumerate(zip(r, widths)):
            col = BLACK
            if vi == 1:
                col = AMBER if val == "WATCH" else CRIMSON
            elif vi in (5, 6):
                col = EMERALD if val.startswith("+") else CRIMSON
            elif vi == 7:
                col = CRIMSON
            _box(
                slide, xc, yr, w - Inches(0.03), Inches(0.52),
                text=val,
                font_size=9.5 if vi == 0 else 10,
                bold=(vi in (0, 1, 4, 5)),
                color=col,
                align=PP_ALIGN.LEFT if vi == 0 else PP_ALIGN.CENTER,
                valign=MSO_ANCHOR.MIDDLE,
            )
            xc += w

    # Bottom Pruning Breakdown (72 variants)
    _card(
        slide, Inches(0.5), Inches(4.08), Inches(4.5), Inches(2.70),
        "72-VARIANT MATRIX BREAKDOWN",
        AMBER,
        [
            "KEEP (PF ≥ 1.30 & PnL > 0): 12 variants",
            "WATCH (PF ≥ 1.00): 18 variants",
            "DROP (PF < 1.00): 42 variants",
            "Tori & Wyckoff pruned under 15m default params",
        ],
        font_size=10,
    )
    _card(
        slide, Inches(5.2), Inches(4.08), Inches(7.63), Inches(2.70),
        "TOP VERIFIED KEEP VARIANTS (30-DAY ETHUSD 15M)",
        EMERALD,
        [
            "V48 · brad-goh-market-structure · intrabar · 1.2x ATR · 1:3.0 → PF 1.91, +$1,218.64, DD -5.76%",
            "V39 · brad-goh-market-structure · candle_close · 1.2x ATR · 1:3.0 → PF 1.87, +$1,015.66, DD -5.09%",
            "V14 · rp-strategy · intrabar · 1.5x ATR · 1:2.5 → PF 1.56, +$433.91, DD -3.36%",
            "V02 · rp-strategy · candle_close · 1.2x ATR · 1:2.5 → PF 1.54, +$630.45, DD -3.47% (56.2% WR)",
        ],
        font_size=10,
    )

    _footer(slide, 3)


# ---------------------------------------------------------------------------
# Slide 4 — Tab 1: Chart Workbench & Movable Drawing Suite
# ---------------------------------------------------------------------------

def slide_04(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Tab 1: Chart Workbench & Movable Drawing Suite",
        "TradingView-parity execution with lucide-react + custom SVG precision tools & live WebSocket candles",
    )

    groups = [
        ("Lines & Channels (14)", EMERALD, [
            "Trendline (Alt+T) & Ray",
            "Info Line (Δ$, %, angle, bars)",
            "Extended Line & Trend Angle",
            "Horizontal Line (Alt+H) & Ray (Alt+J)",
            "Vertical Line (Alt+V) & Crossline (Alt+C)",
            "Parallel, Flat & Disjoint Channels",
            "Regression Trend & Pitchfork",
        ]),
        ("Brushes & Shapes (15)", BLUE, [
            "Freehand Brush & Highlighter",
            "Arrow Marker, Arrow, Arrow Up/Down",
            "Rectangle (Alt+Shift+R) & Rotated Rect",
            "Multi-segment Path & Polyline",
            "Circle, Ellipse, Triangle, Arc, Curve",
            "Magnet OHLC snap mode",
            "Per-symbol localStorage persistence",
        ]),
        ("Text & Position R:R (13)", AMBER, [
            "Text, Note, Price Note, Pin, Callout",
            "Comment, Price Label, Signpost, Flag",
            "Long Position & Short Position R:R",
            "Fibonacci Retracement (0 to 1.0)",
            "Measure / Ruler tool (Δ$, %, bars)",
            "Live Target / Entry / Stop badges",
            "Position Customizer (Risk % or $)",
        ]),
        ("UX & Movable Controls", BLACK, [
            "Movable Floating Toolbar (top: 56px, left: 50%)",
            "GripVertical drag handle + localStorage offset",
            "Stroke swatches, Fill picker, Opacity, 1-4px, Style",
            "Lock, Clone (Ctrl+D), Delete (Del), Price Alert",
            "Collapsible Top-Left Indicator Legend Stack",
            "Per-indicator Eye / Gear / Remove + Hide All",
            "Snapshot Dropdown: Download PNG / Copy Clipboard",
        ]),
    ]

    for i, (title, col, bullets) in enumerate(groups):
        x = Inches(0.5 + i * 3.13)
        _card(slide, x, Inches(1.25), Inches(2.94), Inches(5.55), title, col, bullets, font_size=9.5)

    _footer(slide, 4)


# ---------------------------------------------------------------------------
# Slide 5 — Tab 2: Feature & Signal Lab
# ---------------------------------------------------------------------------

def slide_05(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Tab 2: Feature & Signal Lab",
        "Zero-look-ahead vectorized pipeline, Composite Alpha Scoring (0–100), Z-scores, 1H MTF & IST sessions",
    )

    _card(
        slide, Inches(0.5), Inches(1.25), Inches(5.9), Inches(3.25),
        "CAUSAL QUANTITATIVE FEATURE PIPELINE",
        BLACK,
        [
            "Trend & Momentum: ema_21, ema_50, ema_slope (3-bar norm), adx_14, rsi_14",
            "Volatility: atr_14 (Wilder), atr_pct, volatility_regime (Low / Normal / Expansion)",
            "Statistical Z-Scores: return_zscore_20 & volume_zscore_20 (20-bar rolling σ)",
            "Market Structure: swing_high_20 / swing_low_20 shifted 1 bar + bull/bear sweeps",
            "Fair Value Gaps: 3-bar bull_fvg / bear_fvg bounds + causal 1H mtf_trend_aligned",
        ],
        font_size=10,
    )

    _card(
        slide, Inches(0.5), Inches(4.70), Inches(5.9), Inches(2.10),
        "IST SESSION TAGGING (UTC → ASIA/KOLKATA)",
        BLUE,
        [
            "ASIA: 05:30–12:30 IST  |  LONDON: 12:30–18:30 IST",
            "NY_OVERLAP: 18:30–22:30 IST  |  OFF_PEAK: 22:30–05:30 IST",
            "Tracks performance edge & signal distribution across session windows",
        ],
        font_size=10,
    )

    # Right column: Alpha Scoring + 4 Strategies
    rx = Inches(6.65)
    _rect(slide, rx, Inches(1.25), Inches(6.18), Inches(2.55), fill_color=LIGHT, line_color=BORDER, line_pt=0.75)
    _rect(slide, rx, Inches(1.25), Inches(6.18), Inches(0.07), fill_color=EMERALD)
    _box(slide, rx + Inches(0.16), Inches(1.36), Inches(5.8), Inches(0.34),
         text="COMPOSITE ALPHA CONFIDENCE SCORE (0 – 100)", font_size=12, bold=True, color=EMERALD)
    _box(
        slide, rx + Inches(0.16), Inches(1.74), Inches(5.85), Inches(0.62),
        text="Score = Base(35) + ADX Strength (≤25) + 1H MTF Align (15) + Volume Z Surge (≤15) + Sweep/FVG Confluence (10) + Session Quality (5)",
        font_size=9.5,
        color=BLACK,
    )
    tiers = [
        ("75 – 100", "STRONG", EMERALD),
        ("55 – 74",  "MODERATE", AMBER),
        ("0 – 54",   "LOW CONVICTION", CRIMSON),
    ]
    for j, (rng, lbl, col) in enumerate(tiers):
        px = rx + Inches(0.16 + j * 1.98)
        _pill(slide, px, Inches(2.52), Inches(1.86), Inches(0.36), f"{rng}: {lbl}", bg=col, font_size=9)
    _box(slide, rx + Inches(0.16), Inches(3.04), Inches(5.85), Inches(0.62),
         text="Every signal outputs a plain-English human_summary: e.g. 'Score 84/100 — Strong downtrend (ADX 31), 2.4x volume surge, 1H MTF aligned'",
         font_size=9.5, italic=True, color=MUTED)

    _card(
        slide, rx, Inches(4.02), Inches(6.18), Inches(2.78),
        "4 INTEGRATED ALPHA STRATEGIES",
        BLACK,
        [
            "rp-strategy: Opening Range Breakout (ORB) + post-14:00 IST Sweep + Vol Surge",
            "tori-trades-trendline-strategy: Causal 3+ touch Outer/Inner Fan Trendline bounces & breaks",
            "brad-goh-market-structure: BOS/CHoCH, 4 Phases of Orderflow & unmitigated S/D zones",
            "wyckoff-market-analysis: Accumulation/Markup/Distribution/Markdown + Spring / UTAD",
        ],
        font_size=9.5,
    )

    _footer(slide, 5)


# ---------------------------------------------------------------------------
# Slide 6 — Tab 3: Backtest & Quant Lab
# ---------------------------------------------------------------------------

def slide_06(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Tab 3: Backtest & Quant Lab",
        "Event-driven bar simulator, Walk-Forward 70/30 split, 1000-run Monte Carlo & fast (<2s) 72-variant sweep",
    )

    _card(
        slide, Inches(0.5), Inches(1.25), Inches(5.9), Inches(2.80),
        "EVENT-DRIVEN BACKTEST ENGINE",
        BLACK,
        [
            "Strictly causal bar-by-bar execution (no look-ahead peeking)",
            "Dual Stop-Loss: Intrabar wick vs Candle-Close + 2x catastrophic stop",
            "Delta Fees (0.02% maker / 0.05% taker) + 0.01% slippage + 18% Indian GST",
            "Per-trade MFE/MAE in R-multiples + Session & Regime breakdowns",
        ],
        font_size=10,
    )

    _card(
        slide, Inches(0.5), Inches(4.25), Inches(5.9), Inches(2.55),
        "INSTITUTIONAL METRICS & INTERPRETATIONS",
        AMBER,
        [
            "Sortino Ratio (downside-deviation-only annualized return)",
            "Calmar Ratio (annualized return ÷ max drawdown %)",
            "Profit Factor, Expectancy ($ and R per trade), Sharpe Ratio",
            "1-line plain-English health summary on every metric card",
        ],
        font_size=10,
    )

    _card(
        slide, Inches(6.65), Inches(1.25), Inches(6.18), Inches(2.65),
        "WALK-FORWARD (70/30) & MONTE CARLO (1,000 RUNS)",
        EMERALD,
        [
            "Walk-Forward: 70% In-Sample Train vs 30% unseen Out-of-Sample PASS/FAIL",
            "Monte Carlo: 1,000 resampled equity sequences (single run) / 300 in sweeps",
            "Outputs Median Equity, P05–P95 envelope, P95 Max DD & Risk of Ruin %",
        ],
        font_size=10,
    )

    _card(
        slide, Inches(6.65), Inches(4.10), Inches(6.18), Inches(2.70),
        "RELIABILITY, PRUNING & 90-DAY VAULT",
        BLUE,
        [
            "72-variant sweep cached + asyncio.to_thread (~1.6s on 8,641 bars)",
            "Direct backend routing & NaN/Inf JSON sanitizer (zero HTTP 500 / ECONNRESET)",
            "Sync 90-Day Multi-Asset Vault (15m & 1h across all 5 Delta contracts)",
        ],
        font_size=10,
    )

    _footer(slide, 6)


# ---------------------------------------------------------------------------
# Slide 7 — Tab 4 & Pop-Out Window: Paper Desk & Manual Backtest Studio
# ---------------------------------------------------------------------------

def slide_07(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Tab 4 & Pop-Out Window: Paper Trading Desk & Manual Backtest Studio",
        "100% Virtual Delta Exchange India simulator (Isolated/Cross up to 200x) & distraction-free Bar Replay",
    )

    # Left: Delta Contract Specs Table + Formulas + Risk
    hdrs = ["Contract", "Lot Size", "Max Lev", "MMR", "Maker / Taker"]
    cws = [Inches(1.25), Inches(0.95), Inches(0.95), Inches(1.05), Inches(1.75)]
    specs = [
        ("ETHUSD",  "0.01 ETH",   "200x", "0.25%", "0.02% / 0.05% + 18% GST"),
        ("BTCUSD",  "0.001 BTC",  "200x", "0.25%", "0.02% / 0.05% + 18% GST"),
        ("XAUTUSD", "0.001 XAUT", "100x", "0.50%", "0.02% / 0.05% + 18% GST"),
        ("SOLUSD",  "1.0 SOL",    "100x", "0.50%", "0.02% / 0.05% + 18% GST"),
        ("XRPUSD",  "1.0 XRP",    "100x", "0.50%", "0.02% / 0.05% + 18% GST"),
    ]
    x0, y0 = Inches(0.5), Inches(1.25)
    xc = x0
    for h, w in zip(hdrs, cws):
        _rect(slide, xc, y0, w - Inches(0.02), Inches(0.36), fill_color=BLACK)
        _box(slide, xc, y0, w - Inches(0.02), Inches(0.36),
             text=h, font_size=9, bold=True, color=WHITE, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        xc += w

    for ri, row in enumerate(specs):
        yr = y0 + Inches(0.39 + ri * 0.40)
        bg = LIGHT if ri % 2 == 0 else WHITE
        _rect(slide, x0, yr, Inches(5.95), Inches(0.38), fill_color=bg, line_color=BORDER, line_pt=0.5)
        xc = x0
        for vi, (val, w) in enumerate(zip(row, cws)):
            _box(slide, xc, yr, w - Inches(0.02), Inches(0.38),
                 text=val, font_size=9, bold=(vi == 0), color=EMERALD if vi == 0 else BLACK,
                 align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
            xc += w

    _card(
        slide, Inches(0.5), Inches(3.85), Inches(5.95), Inches(1.50),
        "ISOLATED MARGIN & LIQUIDATION MATH",
        CRIMSON,
        [
            "Long Liq  = Entry × (1 − 1/Leverage + MMR)",
            "Short Liq = Entry × (1 + 1/Leverage − MMR)",
            "Real-time WebSocket tick monitor auto-triggers virtual liquidations",
        ],
        font_size=9.5,
    )

    _card(
        slide, Inches(0.5), Inches(5.48), Inches(5.95), Inches(1.32),
        "RISK GATEKEEPER & CURRENCY MODES",
        BLACK,
        [
            "1% max risk/trade, -3% daily loss kill-switch, Execution Funnel & Telegram",
            "USD ($) ↔ INR (₹ at ₹85/USD) toggle + Reset Virtual Balance",
        ],
        font_size=9.5,
    )

    # Right: Paper Ticket + Pop-Out Manual Backtest Studio
    _card(
        slide, Inches(6.68), Inches(1.25), Inches(6.15), Inches(2.45),
        "TAB 4: DELTA PAPER TRADING DESK",
        EMERALD,
        [
            "Long / Short tabs, Isolated / Cross margin, 1x–200x leverage slider",
            "Market / Limit / Maker-Only orders + 10%–100% margin quick-buttons",
            "Live Funds Required, Available Margin, Fee+GST & Liq Price preview",
            "Simulated 8-hour funding rate credits/debits + live chart Entry/SL/TP lines",
        ],
        font_size=9.5,
    )

    _card(
        slide, Inches(6.68), Inches(3.90), Inches(6.15), Inches(2.90),
        "POP-OUT WINDOW: /manual-backtest REPLAY STUDIO",
        BLUE,
        [
            "Dedicated distraction-free window ('Open Manual Backtest Window ↗')",
            "Zero-spoiler historical bar slicing up to replayIndex with strategy overlays",
            "Playback controls: -1 Bar, Play/Pause, +1 Bar, +4 Bars (1H), 1x/2x/5x/10x",
            "Bar stepping evaluates Limit fills, SL, TP & Liquidation with Delta Fee + GST",
            "Live Equity, Win Rate, Profit Factor, Max DD & CSV/JSON journal export",
        ],
        font_size=9.5,
    )

    _footer(slide, 7)


# ---------------------------------------------------------------------------
# Slide 8 — Complete Quant Abbreviations & Formula Glossary
# ---------------------------------------------------------------------------

def slide_08(prs: Presentation):
    slide = _blank_slide(prs)
    _header_bar(
        slide,
        "Complete Quant Abbreviations & Formula Glossary",
        "14 core technical, structural, risk & exchange terms powering Quant Hydra",
    )

    glossary = [
        ("OHLCV", "Open, High, Low, Close, Volume — standard discrete time-bucket candlestick schema."),
        ("EMA",   "Exponential Moving Average: EMA_t = k·Close_t + (1−k)·EMA_{t−1}, k = 2/(N+1)."),
        ("ADX",   "Average Directional Index (14-bar Wilder) — trend strength 0–100 regardless of direction."),
        ("ATR",   "Average True Range (14-bar Wilder max of H−L, |H−C_{t−1}|, |L−C_{t−1}|) for stops."),
        ("FVG",   "Fair Value Gap — 3-bar imbalance (Bull: Low_t > High_{t−2}; Bear: High_t < Low_{t−2})."),
        ("BOS",   "Break of Structure — candle close beyond prior confirmed swing point continuing trend."),
        ("CHoCH", "Change of Character — counter-trend break of structure signaling potential reversal."),
        ("RP",    "Reversal Points Strategy — sweep of liquidity extreme reclaimed with FVG & volume surge."),
        ("ORB",   "Opening Range Breakout — high/low range captured across the first opening bars of day/session."),
        ("MFE",   "Maximum Favorable Excursion — peak unrealized gain during trade, measured in R multiples."),
        ("MAE",   "Maximum Adverse Excursion — worst unrealized drawdown during trade, measured in R multiples."),
        ("PF",    "Profit Factor = Gross Winning PnL ÷ |Gross Losing PnL| (KEEP threshold ≥ 1.30 & net > 0)."),
        ("MMR",   "Maintenance Margin Rate — minimum margin ratio (0.25% ETH/BTC, 0.50% SOL/XRP/XAUT)."),
        ("GST",   "Goods & Services Tax — mandatory 18% Indian levy applied on brokerage trading fees."),
    ]

    mid = 7
    for col_idx, subset in enumerate([glossary[:mid], glossary[mid:]]):
        x = Inches(0.5 + col_idx * 6.28)
        y = Inches(1.28)
        for term, desc in subset:
            _rect(slide, x, y, Inches(6.05), Inches(0.72), fill_color=LIGHT, line_color=BORDER, line_pt=0.5)
            _pill(slide, x + Inches(0.10), y + Inches(0.16), Inches(1.02), Inches(0.38), term, bg=BLACK, font_size=9.5)
            _box(slide, x + Inches(1.20), y + Inches(0.06), Inches(4.78), Inches(0.60),
                 text=desc, font_size=9.5, color=BLACK, valign=MSO_ANCHOR.MIDDLE)
            y += Inches(0.80)

    _footer(slide, 8)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main():
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H

    slide_01(prs)
    slide_02(prs)
    slide_03(prs)
    slide_04(prs)
    slide_05(prs)
    slide_06(prs)
    slide_07(prs)
    slide_08(prs)

    prs.save(str(OUT_PATH))
    print(f"Saved: {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes, {len(prs.slides)} slides)")


if __name__ == "__main__":
    main()
