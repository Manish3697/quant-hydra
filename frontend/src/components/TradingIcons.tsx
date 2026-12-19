'use client';

import React from 'react';

interface IconProps {
  size?: number;
}

const p = (size: number) => ({
  width: size,
  height: size,
  viewBox: '0 0 28 28',
  fill: 'none' as const,
  stroke: 'currentColor',
  strokeWidth: 1.5,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
});

// ── Cursors ───────────────────────────────────────────────────────────────────
export function CrosshairIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="14" y1="3" x2="14" y2="11" />
      <line x1="14" y1="17" x2="14" y2="25" />
      <line x1="3" y1="14" x2="11" y2="14" />
      <line x1="17" y1="14" x2="25" y2="14" />
      <circle cx="14" cy="14" r="1.4" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function DotCursorIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <circle cx="14" cy="14" r="3.2" fill="currentColor" stroke="none" />
      <circle cx="14" cy="14" r="7.5" strokeDasharray="2 2.5" opacity={0.45} />
    </svg>
  );
}

export function ArrowCursorIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M8 5l12 9-5.5 1.4-2.5 5.6L8 5z" />
    </svg>
  );
}

export function EraserIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M6.5 19.5l9.2-9.2a2 2 0 0 1 2.8 0l3.7 3.7a2 2 0 0 1 0 2.8l-5.7 5.7H9.5l-3-3z" />
      <line x1="11.5" y1="14.5" x2="18" y2="21" />
      <line x1="5" y1="22.5" x2="22" y2="22.5" />
    </svg>
  );
}

// ── Trend Lines & Channels ────────────────────────────────────────────────────
export function TrendlineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="6" y1="22" x2="22" y2="6" />
      <circle cx="6" cy="22" r="2.1" fill="#131722" />
      <circle cx="22" cy="6" r="2.1" fill="#131722" />
    </svg>
  );
}

export function RayIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="6" y1="22" x2="23" y2="5" />
      <circle cx="6" cy="22" r="2.1" fill="#131722" />
      <polyline points="17 5 23 5 23 11" />
    </svg>
  );
}

export function InfoLineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="21" x2="22" y2="8" />
      <circle cx="5" cy="21" r="2" fill="#131722" />
      <circle cx="22" cy="8" r="2" fill="#131722" />
      <rect x="13" y="16" width="10" height="6" rx="1.2" />
    </svg>
  );
}

export function ExtendedLineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="4" y1="24" x2="24" y2="4" />
      <circle cx="9.5" cy="18.5" r="2" fill="#131722" />
      <circle cx="18.5" cy="9.5" r="2" fill="#131722" />
    </svg>
  );
}

export function TrendAngleIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="21" x2="23" y2="21" />
      <line x1="5" y1="21" x2="21" y2="7" />
      <path d="M12.5 21a7.5 7.5 0 0 0-2.4-5.4" />
    </svg>
  );
}

export function HorizontalLineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="3" y1="14" x2="11.5" y2="14" />
      <line x1="16.5" y1="14" x2="25" y2="14" />
      <circle cx="14" cy="14" r="2.2" fill="#131722" />
    </svg>
  );
}

export function HorizontalRayIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="7.5" y1="14" x2="24" y2="14" />
      <circle cx="5.5" cy="14" r="2.1" fill="#131722" />
    </svg>
  );
}

export function VerticalLineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="14" y1="3" x2="14" y2="11.5" />
      <line x1="14" y1="16.5" x2="14" y2="25" />
      <circle cx="14" cy="14" r="2.2" fill="#131722" />
    </svg>
  );
}

export function CrossLineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="4" y1="14" x2="24" y2="14" />
      <line x1="14" y1="4" x2="14" y2="24" />
      <circle cx="14" cy="14" r="2.1" fill="#131722" />
    </svg>
  );
}

export function ParallelChannelIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="4" y1="17" x2="19" y2="5" />
      <line x1="9" y1="23" x2="24" y2="11" />
      <circle cx="11.5" cy="11" r="1.8" fill="#131722" />
      <circle cx="16.5" cy="17" r="1.8" fill="#131722" />
    </svg>
  );
}

export function RegressionTrendIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="18" x2="23" y2="7" strokeDasharray="2.2 2" />
      <line x1="5" y1="21" x2="23" y2="10" />
      <line x1="5" y1="24" x2="23" y2="13" strokeDasharray="2.2 2" />
    </svg>
  );
}

export function FlatChannelIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="15" x2="23" y2="7" />
      <line x1="5" y1="22" x2="23" y2="22" />
      <line x1="5" y1="15" x2="5" y2="22" opacity={0.45} />
      <line x1="23" y1="7" x2="23" y2="22" opacity={0.45} />
    </svg>
  );
}

export function DisjointChannelIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="12" x2="23" y2="6" />
      <line x1="5" y1="19" x2="23" y2="23" />
    </svg>
  );
}

// ── Gann & Fibonacci ──────────────────────────────────────────────────────────
export function FibIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="4" y1="7" x2="24" y2="7" />
      <line x1="4" y1="12" x2="24" y2="12" />
      <line x1="4" y1="17" x2="24" y2="17" />
      <line x1="4" y1="22" x2="24" y2="22" />
      <circle cx="8" cy="7" r="1.7" fill="#131722" />
      <circle cx="20" cy="22" r="1.7" fill="#131722" />
    </svg>
  );
}

export function FibExtensionIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="4" y1="8" x2="24" y2="8" />
      <line x1="4" y1="14" x2="24" y2="14" strokeDasharray="2 2" />
      <line x1="4" y1="20" x2="24" y2="20" />
      <polyline points="5 22 11 11 17 17" />
      <circle cx="11" cy="11" r="1.6" fill="#131722" />
    </svg>
  );
}

export function PitchforkIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="23" x2="23" y2="5" />
      <line x1="6" y1="15" x2="18" y2="3" />
      <line x1="13" y1="22" x2="25" y2="10" />
      <line x1="6" y1="15" x2="13" y2="22" />
    </svg>
  );
}

export function SchiffPitchforkIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="7" y1="21" x2="24" y2="7" />
      <line x1="6" y1="13" x2="19" y2="4" />
      <line x1="12" y1="23" x2="24" y2="13" />
      <circle cx="7" cy="21" r="1.6" fill="#131722" />
    </svg>
  );
}

// ── Shapes & Brushes ──────────────────────────────────────────────────────────
export function BrushIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M19.5 4.5l4 4-9.8 9.8c-1.1 1.1-2.8 1.5-4.3 1l-2.9 1.7.8-3.4c-.3-1.4.2-2.9 1.2-3.9l11-9.2z" />
    </svg>
  );
}

export function HighlighterIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M9 17l9-9 4 4-9 9H9v-4z" />
      <line x1="5" y1="22" x2="22" y2="22" />
    </svg>
  );
}

export function ArrowIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="6" y1="22" x2="21" y2="7" />
      <polyline points="14 7 21 7 21 14" />
    </svg>
  );
}

export function ArrowMarkerIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="19" x2="20" y2="9" />
      <polygon points="23 7 17 7.5 19.5 12" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function ArrowUpIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="14" y1="22" x2="14" y2="6" />
      <polyline points="9 11 14 6 19 11" />
    </svg>
  );
}

export function ArrowDownIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="14" y1="6" x2="14" y2="22" />
      <polyline points="9 17 14 22 19 17" />
    </svg>
  );
}

export function RectIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <rect x="5.5" y="7.5" width="17" height="13" rx="1" />
      <circle cx="5.5" cy="7.5" r="1.5" fill="#131722" />
      <circle cx="22.5" cy="20.5" r="1.5" fill="#131722" />
    </svg>
  );
}

export function RotatedRectIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polygon points="14 4.5 23.5 14 14 23.5 4.5 14" />
    </svg>
  );
}

export function CircleIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <circle cx="14" cy="14" r="8" />
    </svg>
  );
}

export function EllipseIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <ellipse cx="14" cy="14" rx="9" ry="5.5" transform="rotate(-25 14 14)" />
    </svg>
  );
}

export function TriangleIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polygon points="14 5.5 23 21.5 5 21.5" />
    </svg>
  );
}

export function PathIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="4.5 20 10.5 9 16.5 17 22.5 7.5" />
      <polyline points="18.5 7.5 22.5 7.5 22.5 11.5" />
    </svg>
  );
}

export function PolylineIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="5 19 11 9 17 18 23 8" />
      <circle cx="5" cy="19" r="1.5" fill="#131722" />
      <circle cx="11" cy="9" r="1.5" fill="#131722" />
      <circle cx="17" cy="18" r="1.5" fill="#131722" />
      <circle cx="23" cy="8" r="1.5" fill="#131722" />
    </svg>
  );
}

export function ArcIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M5.5 20a9.5 9.5 0 0 1 17 0" />
      <circle cx="5.5" cy="20" r="1.5" fill="#131722" />
      <circle cx="22.5" cy="20" r="1.5" fill="#131722" />
    </svg>
  );
}

export function CurveIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M5 20C9 7 19 21 23 8" />
    </svg>
  );
}

// ── Annotation & Text ─────────────────────────────────────────────────────────
export function TextAnnotationIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="6 8.5 6 6 22 6 22 8.5" />
      <line x1="14" y1="6" x2="14" y2="22" />
      <line x1="10.5" y1="22" x2="17.5" y2="22" />
    </svg>
  );
}

export function AnchoredTextIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M8 20L14 6l6 14" />
      <line x1="10" y1="15.5" x2="18" y2="15.5" />
      <circle cx="21.5" cy="7" r="1.6" />
    </svg>
  );
}

export function CalloutIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M6 6h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-4 3.5V19H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z" />
    </svg>
  );
}

export function PriceLabelIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M12.5 6H23v10.5l-9.5 9.5L4 16.5 12.5 6z" />
      <circle cx="18.5" cy="10.5" r="1.4" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function NoteIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <rect x="6" y="5" width="16" height="18" rx="1.5" />
      <line x1="9.5" y1="10" x2="18.5" y2="10" />
      <line x1="9.5" y1="14" x2="18.5" y2="14" />
      <line x1="9.5" y1="18" x2="15" y2="18" />
    </svg>
  );
}

export function FlagIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="7.5" y1="5" x2="7.5" y2="23" />
      <path d="M7.5 6h12l-2.5 4 2.5 4h-12" />
    </svg>
  );
}

// ── Patterns & Elliott Waves ──────────────────────────────────────────────────
export function XABCDIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="4.5 21 9.5 7.5 14 16.5 18.5 9 23.5 19" />
      <line x1="4.5" y1="21" x2="14" y2="16.5" strokeDasharray="2 2" opacity={0.6} />
      <line x1="9.5" y1="7.5" x2="18.5" y2="9" strokeDasharray="2 2" opacity={0.6} />
    </svg>
  );
}

export function HeadAndShouldersIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="4 20 7.5 12 10.5 17 14 7 17.5 17 20.5 12 24 20" />
      <line x1="4" y1="17.5" x2="24" y2="17.5" strokeDasharray="2 2" opacity={0.65} />
    </svg>
  );
}

export function ElliottImpulseIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="4.5 21 8.5 13 11.5 17 16 7 19.5 13.5 23.5 6" />
      <circle cx="8.5" cy="13" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="16" cy="7" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="23.5" cy="6" r="1.4" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function ElliottCorrectionIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <polyline points="5 8 11 18.5 16.5 11.5 22.5 21.5" />
      <circle cx="11" cy="18.5" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="16.5" cy="11.5" r="1.4" fill="currentColor" stroke="none" />
    </svg>
  );
}

// ── Prediction & Measurement ──────────────────────────────────────────────────
export function LongPosIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <rect x="5" y="5.5" width="18" height="8" fill="#26A69A" fillOpacity={0.28} stroke="#26A69A" />
      <rect x="5" y="13.5" width="18" height="9" fill="#EF5350" fillOpacity={0.28} stroke="#EF5350" />
      <line x1="4" y1="13.5" x2="24" y2="13.5" />
    </svg>
  );
}

export function ShortPosIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <rect x="5" y="5.5" width="18" height="8.5" fill="#EF5350" fillOpacity={0.28} stroke="#EF5350" />
      <rect x="5" y="14" width="18" height="8.5" fill="#26A69A" fillOpacity={0.28} stroke="#26A69A" />
      <line x1="4" y1="14" x2="24" y2="14" />
    </svg>
  );
}

export function ForecastIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="20" x2="21" y2="8" />
      <path d="M13 14L23 6v9.5L13 14z" fill="currentColor" fillOpacity={0.18} />
      <circle cx="5" cy="20" r="1.8" fill="#131722" />
    </svg>
  );
}

export function DateRangeIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="6" y1="5" x2="6" y2="23" />
      <line x1="22" y1="5" x2="22" y2="23" />
      <line x1="7" y1="14" x2="21" y2="14" />
      <polyline points="10 11 7 14 10 17" />
      <polyline points="18 11 21 14 18 17" />
    </svg>
  );
}

export function PriceRangeIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="5" y1="6" x2="23" y2="6" />
      <line x1="5" y1="22" x2="23" y2="22" />
      <line x1="14" y1="7" x2="14" y2="21" />
      <polyline points="11 10 14 7 17 10" />
      <polyline points="11 18 14 21 17 18" />
    </svg>
  );
}

export function DatePriceRangeIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <rect x="5" y="6" width="18" height="16" strokeDasharray="2.5 2" />
      <line x1="14" y1="6.5" x2="14" y2="21.5" />
      <line x1="5.5" y1="14" x2="22.5" y2="14" />
    </svg>
  );
}

// ── Bottom Rail & Header Icons ────────────────────────────────────────────────
export function MeasureIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M5.5 18.5l13-13 4 4-13 13-4-4z" />
      <line x1="9.5" y1="14.5" x2="11.5" y2="16.5" />
      <line x1="12.5" y1="11.5" x2="14.5" y2="13.5" />
      <line x1="15.5" y1="8.5" x2="17.5" y2="10.5" />
    </svg>
  );
}

export function ZoomInIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <circle cx="12.5" cy="12.5" r="6.5" />
      <line x1="17.2" y1="17.2" x2="22.5" y2="22.5" />
      <line x1="12.5" y1="9.5" x2="12.5" y2="15.5" />
      <line x1="9.5" y1="12.5" x2="15.5" y2="12.5" />
    </svg>
  );
}

export function ZoomOutIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <circle cx="12.5" cy="12.5" r="6.5" />
      <line x1="17.2" y1="17.2" x2="22.5" y2="22.5" />
      <line x1="9.5" y1="12.5" x2="15.5" y2="12.5" />
    </svg>
  );
}

export function MagnetIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M7 6v9a7 7 0 0 0 14 0V6" />
      <line x1="7" y1="10.5" x2="10.5" y2="10.5" />
      <line x1="17.5" y1="10.5" x2="21" y2="10.5" />
      <line x1="10.5" y1="6" x2="10.5" y2="15" />
      <line x1="17.5" y1="6" x2="17.5" y2="15" />
      <line x1="7" y1="6" x2="10.5" y2="6" />
      <line x1="17.5" y1="6" x2="21" y2="6" />
    </svg>
  );
}

export function StayInDrawingIcon({ size = 18 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M6 21l2.2-5.8L18.5 5l3.5 3.5L11.8 18.8 6 21z" />
      <circle cx="20.5" cy="20.5" r="3" />
    </svg>
  );
}

export function IndicatorsFxIcon({ size = 16 }: IconProps) {
  return (
    <svg {...p(size)}>
      <path d="M10.5 7.5c-.8-2-2.8-2-3.5 0L5.5 20.5" />
      <line x1="4" y1="13" x2="9.5" y2="13" />
      <line x1="14" y1="13.5" x2="21.5" y2="21" />
      <line x1="21.5" y1="13.5" x2="14" y2="21" />
    </svg>
  );
}

export function CandlePatternsIcon({ size = 16 }: IconProps) {
  return (
    <svg {...p(size)}>
      <line x1="9" y1="5" x2="9" y2="23" />
      <rect x="6.5" y="9.5" width="5" height="9" rx="0.5" />
      <line x1="19" y1="4" x2="19" y2="22" />
      <rect x="16.5" y="7.5" width="5" height="8" rx="0.5" />
    </svg>
  );
}
