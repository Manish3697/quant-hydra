"""
Quant Hydra — S-Curved Minimalist Dragon Icon & ICO Generator
=============================================================
Renders the Quant Hydra S-curved minimalist dragon silhouette at 1024x1024
using supersampled cubic Bezier rasterization, exports a clean rounded-square
pure-white badge icon to:
  - frontend/public/quant_hydra.ico  (multi-size: 16, 32, 48, 64, 128, 256)
  - frontend/public/favicon.svg      (matching minimalist vector emblem)
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Sequence, Tuple

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ICO_PATH = ROOT / "frontend" / "public" / "quant_hydra.ico"
SVG_PATH = ROOT / "frontend" / "public" / "favicon.svg"

Point = Tuple[float, float]


def _cubic_bezier(p0: Point, p1: Point, p2: Point, p3: Point, steps: int = 48) -> List[Point]:
    pts: List[Point] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = (
            mt * mt * mt * p0[0]
            + 3 * mt * mt * t * p1[0]
            + 3 * mt * t * t * p2[0]
            + t * t * t * p3[0]
        )
        y = (
            mt * mt * mt * p0[1]
            + 3 * mt * mt * t * p1[1]
            + 3 * mt * t * t * p2[1]
            + t * t * t * p3[1]
        )
        pts.append((x, y))
    return pts


def _sample_segments(start: Point, segs: Sequence[Tuple[str, Tuple[Point, ...]]]) -> List[Point]:
    pts: List[Point] = [start]
    cur = start
    for kind, args in segs:
        if kind == "L":
            nxt = args[0]
            pts.append(nxt)
            cur = nxt
        elif kind == "C":
            c1, c2, nxt = args
            pts.extend(_cubic_bezier(cur, c1, c2, nxt))
            cur = nxt
    return pts


def _svg_d(start: Point, segs: Sequence[Tuple[str, Tuple[Point, ...]]]) -> str:
    parts = [f"M{start[0]:.2f} {start[1]:.2f}"]
    for kind, args in segs:
        if kind == "L":
            p = args[0]
            parts.append(f"L{p[0]:.2f} {p[1]:.2f}")
        elif kind == "C":
            c1, c2, p = args
            parts.append(f"C{c1[0]:.2f} {c1[1]:.2f} {c2[0]:.2f} {c2[1]:.2f} {p[0]:.2f} {p[1]:.2f}")
    parts.append("Z")
    return " ".join(parts)


# S-curved dragon main body + swept wing + coiled tail in 64x64 space
DRAGON_START: Point = (21.5, 6.2)
DRAGON_SEGS: List[Tuple[str, Tuple[Point, ...]]] = [
    # Sharp swept-back upper horn -> sleek crest -> chiseled dragon snout
    ("C", ((28.0, 8.2), (34.5, 9.6), (41.2, 10.6))),
    ("C", ((44.8, 11.2), (47.8, 12.2), (49.8, 13.8))),
    ("C", ((47.2, 14.8), (44.5, 15.0), (41.5, 14.9))),
    # Crisp open dragon mouth -> lower jaw
    ("L", ((46.2, 16.9),)),
    ("C", ((43.2, 18.4), (39.4, 18.2), (36.8, 17.6))),
    # Flowing S-curve chest/belly (sweeps left then curves smoothly right & down)
    ("C", ((30.6, 19.6), (28.2, 24.4), (33.8, 29.0))),
    ("C", ((39.6, 33.8), (46.8, 38.4), (44.6, 46.8))),
    # Graceful coiled tail sweep -> razor-tapered dragon tail point
    ("C", ((42.4, 54.4), (32.4, 58.2), (22.2, 56.2))),
    ("C", ((15.6, 54.8), (11.2, 50.4), (10.4, 43.4))),
    ("C", ((10.2, 41.2), (11.0, 39.2), (12.4, 38.2))),
    ("C", ((13.4, 42.6), (17.2, 49.4), (24.6, 50.8))),
    # Inner S-curve spine climbing back up to lower wing base
    ("C", ((32.4, 52.0), (38.8, 47.4), (37.6, 41.6))),
    ("C", ((36.2, 35.8), (27.4, 33.2), (21.6, 32.8))),
    # Swept-back fierce multi-vane dragon wing arcing left & upward
    ("C", ((16.8, 34.4), (12.4, 34.0), (10.4, 31.6))),
    ("C", ((13.4, 29.8), (15.4, 28.0), (16.0, 26.2))),
    ("C", ((11.6, 26.8), (7.8, 25.0), (6.4, 21.6))),
    ("C", ((10.2, 20.6), (13.4, 19.2), (15.2, 17.6))),
    ("C", ((11.0, 17.4), (7.8, 15.2), (7.4, 11.4))),
    ("C", ((12.8, 13.0), (19.6, 13.8), (26.2, 13.6))),
    # Crisp angular jaw/crown horn returning to main horn point
    ("C", ((24.0, 11.2), (22.4, 8.8), (21.5, 6.2))),
]

EYE_POLY: List[Point] = [(37.8, 12.6), (41.4, 12.2), (39.4, 13.8)]

STAR_POLY: List[Point] = [
    (53.4, 13.6),
    (54.4, 16.5),
    (57.3, 17.5),
    (54.4, 18.5),
    (53.4, 21.4),
    (52.4, 18.5),
    (49.5, 17.5),
    (52.4, 16.5),
]

DRAGON_SVG_PATH = _svg_d(DRAGON_START, DRAGON_SEGS)
EYE_SVG_PATH = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in EYE_POLY) + " Z"
STAR_SVG_PATH = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in STAR_POLY) + " Z"


def render_dragon_png(size: int = 1024, light_badge: bool = True) -> Image.Image:
    """Render high-res RGBA emblem (supersampled 2x and downsampled cleanly)."""
    hi = size * 2
    img = Image.new("RGBA", (hi, hi), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)

    if light_badge:
        margin = int(hi * 0.03)
        radius = int(hi * 0.20)
        border_w = max(2, int(hi * 0.015))
        draw.rounded_rectangle(
            [(margin, margin), (hi - margin, hi - margin)],
            radius=radius,
            fill=(255, 255, 255, 255),
            outline=(229, 231, 235, 255),
            width=border_w,
        )

    scale = (hi * 0.84) / 64.0
    offset = hi * 0.08

    def tx(pts: Sequence[Point]) -> List[Point]:
        return [(offset + x * scale, offset + y * scale) for x, y in pts]

    body_pts = _sample_segments(DRAGON_START, DRAGON_SEGS)
    draw.polygon(tx(body_pts), fill=(10, 10, 10, 255))
    draw.polygon(tx(EYE_POLY), fill=(255, 255, 255, 255))
    draw.polygon(tx(STAR_POLY), fill=(10, 10, 10, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_assets() -> None:
    ICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    master = render_dragon_png(512, light_badge=True)
    master.save(
        ICO_PATH,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    svg = (
        '<svg width="64" height="64" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">\n'
        '  <rect width="64" height="64" rx="14" fill="#FFFFFF"/>\n'
        '  <rect x="0.75" y="0.75" width="62.5" height="62.5" rx="13.25" stroke="#E5E7EB" stroke-width="1.5"/>\n'
        f'  <path d="{DRAGON_SVG_PATH}" fill="#0A0A0A"/>\n'
        f'  <path d="{EYE_SVG_PATH}" fill="#FFFFFF"/>\n'
        f'  <path d="{STAR_SVG_PATH}" fill="#0A0A0A"/>\n'
        '</svg>\n'
    )
    SVG_PATH.write_text(svg, encoding="utf-8")

    # Emit exact SVG path string for syncing HydraLogo.tsx
    print(f"ICO generated: {ICO_PATH} ({ICO_PATH.stat().st_size} bytes)")
    print(f"SVG generated: {SVG_PATH} ({SVG_PATH.stat().st_size} bytes)")
    print(f"DRAGON_PATH={DRAGON_SVG_PATH}")
    print(f"EYE_PATH={EYE_SVG_PATH}")
    print(f"STAR_PATH={STAR_SVG_PATH}")


if __name__ == "__main__":
    generate_assets()
    # Save temporary visual inspection preview into artifact scratch
    scratch_png = Path(
        r"C:\Users\itzma\.gemini\antigravity\brain\ccb106c1-67e6-4411-bf76-bec9d6da361b\scratch\dragon_preview.png"
    )
    scratch_png.parent.mkdir(parents=True, exist_ok=True)
    render_dragon_png(256, light_badge=True).save(scratch_png, format="PNG")
