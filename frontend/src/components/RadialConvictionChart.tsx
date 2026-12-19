'use client';

import React, { useState } from 'react';
import { RadarModeConsensus, RadarSpokeItem } from '../types/trading';

interface RadialConvictionChartProps {
  modeConsensus: RadarModeConsensus | null | undefined;
  dark: boolean;
  size?: number;
  compact?: boolean;
}

/**
 * Radial SVG radar chart plotting each strategy/indicator's directional conviction
 * from -100 (Short inner ring) through 0 (dashed Neutral ring) to +100 (Long outer ring).
 */
export default function RadialConvictionChart({
  modeConsensus,
  dark,
  size = 220,
  compact = false,
}: RadialConvictionChartProps) {
  const [hoveredSpoke, setHoveredSpoke] = useState<RadarSpokeItem | null>(null);
  const spokes = modeConsensus?.spokes || [];
  if (spokes.length === 0) {
    return (
      <div
        style={{
          height: size,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: 10,
          color: dark ? '#787B86' : '#6B7280',
        }}
      >
        Awaiting directional conviction spokes...
      </div>
    );
  }

  const cx = size / 2;
  const cy = size / 2;
  const maxR = size * (compact ? 0.34 : 0.36);
  const minR = maxR * 0.14;
  const ringClr = dark ? 'rgba(148, 163, 184, 0.22)' : 'rgba(100, 116, 139, 0.24)';
  const zeroRingClr = dark ? 'rgba(148, 163, 184, 0.45)' : 'rgba(100, 116, 139, 0.45)';
  const labelClr = dark ? '#9CA3AF' : '#4B5563';
  const netConv = Number(modeConsensus?.weighted_conviction || 0);
  const polyFill =
    netConv >= 12
      ? 'rgba(38, 166, 154, 0.24)'
      : netConv <= -12
        ? 'rgba(239, 83, 80, 0.24)'
        : 'rgba(100, 116, 139, 0.22)';
  const polyStroke =
    netConv >= 12 ? '#26A69A' : netConv <= -12 ? '#EF5350' : '#94A3B8';

  // Map -100..+100 conviction linearly onto [minR..maxR] so 0 sits at exact midpoint ring
  const convToRadius = (conv: number): number => {
    const clamped = Math.max(-100, Math.min(100, conv));
    const norm = (clamped + 100) / 200; // 0..1
    return minR + norm * (maxR - minR);
  };

  const zeroR = convToRadius(0);
  const pos50R = convToRadius(50);
  const neg50R = convToRadius(-50);

  const count = spokes.length;
  const points: { x: number; y: number; lx: number; ly: number; spoke: RadarSpokeItem; anchor: 'start' | 'middle' | 'end' }[] = spokes.map(
    (sp, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / count;
      const r = convToRadius(Number(sp.conviction || 0));
      const x = cx + r * Math.cos(angle);
      const y = cy + r * Math.sin(angle);
      const labelR = maxR + (compact ? 11 : 15);
      const lx = cx + labelR * Math.cos(angle);
      const ly = cy + labelR * Math.sin(angle);
      const cosA = Math.cos(angle);
      const anchor: 'start' | 'middle' | 'end' =
        cosA > 0.22 ? 'start' : cosA < -0.22 ? 'end' : 'middle';
      return { x, y, lx, ly, spoke: sp, anchor };
    }
  );

  const polygonPoints = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  const neutralPolyPoints = spokes
    .map((_, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / count;
      return `${(cx + zeroR * Math.cos(angle)).toFixed(1)},${(cy + zeroR * Math.sin(angle)).toFixed(1)}`;
    })
    .join(' ');

  return (
    <div style={{ position: 'relative', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label="Strategy Confluence Radial Radar"
        style={{ overflow: 'visible', display: 'block' }}
      >
        {/* Outer (+100 LONG), Mid (+50), 0 (Neutral dashed), -50, and Inner (-100 SHORT) rings */}
        <circle cx={cx} cy={cy} r={maxR} fill="none" stroke="rgba(38,166,154,0.34)" strokeWidth={1} />
        <circle cx={cx} cy={cy} r={pos50R} fill="none" stroke={ringClr} strokeWidth={0.8} />
        <polygon points={neutralPolyPoints} fill="none" stroke={zeroRingClr} strokeDasharray="3 3" strokeWidth={1} />
        <circle cx={cx} cy={cy} r={neg50R} fill="none" stroke={ringClr} strokeWidth={0.8} />
        <circle cx={cx} cy={cy} r={minR} fill="none" stroke="rgba(239,83,80,0.4)" strokeWidth={1} />

        {/* Reference scale tags */}
        <text x={cx + 3} y={cy - maxR + 8} fontSize={compact ? 7 : 8} fill="#26A69A" fontWeight={700}>
          +100
        </text>
        <text x={cx + 3} y={cy - zeroR + 8} fontSize={compact ? 7 : 8} fill={labelClr} fontWeight={600}>
          0
        </text>
        <text x={cx} y={cy + 3} textAnchor="middle" fontSize={compact ? 6.5 : 7.5} fill="#EF5350" fontWeight={700}>
          -100
        </text>

        {/* Spokes */}
        {points.map((pt) => {
          const angle = Math.atan2(pt.y - cy, pt.x - cx);
          const ox = cx + maxR * Math.cos(angle);
          const oy = cy + maxR * Math.sin(angle);
          const dotClr =
            pt.spoke.conviction >= 15 ? '#26A69A' : pt.spoke.conviction <= -15 ? '#EF5350' : '#94A3B8';
          return (
            <g
              key={pt.spoke.id}
              onMouseEnter={() => setHoveredSpoke(pt.spoke)}
              onMouseLeave={() => setHoveredSpoke(null)}
              style={{ cursor: 'pointer' }}
            >
              <line x1={cx} y1={cy} x2={ox} y2={oy} stroke={ringClr} strokeWidth={0.8} />
              <text
                x={pt.lx}
                y={pt.ly + 3}
                textAnchor={pt.anchor}
                fontSize={compact ? 7.5 : 9}
                fontWeight={700}
                fill={pt.spoke.conviction >= 15 ? '#26A69A' : pt.spoke.conviction <= -15 ? '#EF5350' : labelClr}
              >
                {pt.spoke.short_label}
              </text>
              <circle
                cx={pt.x}
                cy={pt.y}
                r={compact ? 2.7 : 3.6}
                fill={dotClr}
                stroke={dark ? '#131722' : '#FFFFFF'}
                strokeWidth={1.1}
              />
            </g>
          );
        })}

        {/* Directional polygon */}
        <polygon points={polygonPoints} fill={polyFill} stroke={polyStroke} strokeWidth={1.8} strokeLinejoin="round" />
      </svg>

      {hoveredSpoke && (
        <div
          style={{
            marginTop: 2,
            padding: '3px 7px',
            borderRadius: 4,
            fontSize: 9.5,
            background: dark ? 'rgba(30,34,45,0.95)' : '#F1F5F9',
            border: `1px solid ${dark ? '#2A2E39' : '#CBD5E1'}`,
            color: dark ? '#E2E8F0' : '#0F172A',
            textAlign: 'center',
            maxWidth: '100%',
          }}
        >
          <span style={{ fontWeight: 700 }}>{hoveredSpoke.name}</span>:{' '}
          <span style={{ fontWeight: 800, color: hoveredSpoke.conviction >= 15 ? '#26A69A' : hoveredSpoke.conviction <= -15 ? '#EF5350' : labelClr }}>
            {hoveredSpoke.conviction > 0 ? `+${hoveredSpoke.conviction}` : hoveredSpoke.conviction}
          </span>{' '}
          ({hoveredSpoke.active_signal} · WR {hoveredSpoke.win_rate.toFixed(0)}%)
        </div>
      )}
    </div>
  );
}
