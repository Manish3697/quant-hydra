'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { IChartApi, ISeriesApi, Logical, SeriesType, UTCTimestamp } from 'lightweight-charts';
import { Bell, Copy, GripVertical, Lock, Settings, Trash2, Unlock, X } from 'lucide-react';
import { DELTA_SPECS, formatSymbolPrice, getSymbolDecimals } from '../lib/delta';
import {
  Candle,
  ChartAnchor,
  DrawingItem,
  DrawingTool,
  MagnetStrength,
  OverlayPoint,
  PositionConfig,
  StrategyOverlays,
  SymbolCode,
} from '../types/trading';

interface DrawingOverlayProps {
  symbol: SymbolCode;
  chart: IChartApi | null;
  series: ISeriesApi<SeriesType> | null;
  candles: Candle[];
  overlays: OverlayPoint[];
  strategyOverlays?: StrategyOverlays;
  currentAtr?: number | null;
  showFvg: boolean;
  activeTool: DrawingTool;
  magnetMode: boolean;
  magnetStrength?: MagnetStrength;
  locked: boolean;
  hidden: boolean;
  dark: boolean;
  drawings: DrawingItem[];
  selectedId: string | null;
  onSelectDrawing: (id: string | null) => void;
  onAddDrawing: (item: DrawingItem) => void;
  onUpdateDrawing: (item: DrawingItem) => void;
  onDeleteDrawing: (id: string) => void;
  onCloneDrawing: (id: string) => void;
  onCreateAlert: (price: number, label: string) => void;
  onToolDone: () => void;
  barSeconds: number;
}

const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0];
const FIB_EXT_LEVELS = [0, 0.382, 0.5, 0.618, 1.0, 1.272, 1.618, 2.618];
const COLOR_SWATCHES = ['#0A0A0A', '#F3F4F6', '#059669', '#DC2626', '#2563EB', '#D97706', '#7C3AED'];

function estimateCandleAtr(candles: Candle[], period = 14): number | null {
  if (candles.length < 2) return null;
  const slice = candles.slice(-(period + 1));
  let sumTr = 0;
  let count = 0;
  for (let i = 1; i < slice.length; i++) {
    const cur = slice[i];
    const prevC = slice[i - 1].close;
    const tr = Math.max(cur.high - cur.low, Math.abs(cur.high - prevC), Math.abs(cur.low - prevC));
    if (Number.isFinite(tr) && tr > 0) {
      sumTr += tr;
      count++;
    }
  }
  return count > 0 ? sumTr / count : null;
}

function dashArray(style: 'solid' | 'dashed' | 'dotted'): string | undefined {
  if (style === 'dashed') return '6 4';
  if (style === 'dotted') return '2 3';
  return undefined;
}

function isCursorTool(tool: DrawingTool): tool is 'crosshair' | 'dot_cursor' | 'arrow_cursor' {
  return tool === 'crosshair' || tool === 'dot_cursor' || tool === 'arrow_cursor';
}

function isSingleClickTool(tool: DrawingTool): boolean {
  return [
    'long_pos',
    'short_pos',
    'hline',
    'vline',
    'crossline',
    'hray',
    'arrow_marker',
    'arrow_up',
    'arrow_down',
    'text',
    'anchored_text',
    'note',
    'price_note',
    'pin',
    'callout',
    'comment',
    'price_label',
    'signpost',
    'flag',
  ].includes(tool);
}

function requiredPointsForTool(tool: DrawingTool): number {
  if (['parallel_channel', 'flat_channel', 'disjoint_channel', 'pitchfork', 'schiff_pitchfork', 'triangle', 'rotated_rect', 'arc', 'curve', 'fib_extension'].includes(tool)) {
    return 3;
  }
  if (tool === 'elliott_correction') return 4;
  if (tool === 'xabcd' || tool === 'head_and_shoulders') return 5;
  if (tool === 'elliott_impulse') return 6;
  return 2;
}

function isFreehandTool(tool: DrawingTool): boolean {
  return tool === 'brush' || tool === 'highlighter';
}

function isMultiClickTool(tool: DrawingTool): boolean {
  return tool === 'path' || tool === 'polyline';
}

export default function DrawingOverlay({
  symbol,
  chart,
  series,
  candles,
  overlays,
  strategyOverlays,
  currentAtr = null,
  showFvg,
  activeTool,
  magnetMode,
  magnetStrength = 'strong',
  locked,
  hidden,
  dark,
  drawings,
  selectedId,
  onSelectDrawing,
  onAddDrawing,
  onUpdateDrawing,
  onDeleteDrawing,
  onCloneDrawing,
  onCreateAlert,
  onToolDone,
  barSeconds,
}: DrawingOverlayProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const [draftPoints, setDraftPoints] = useState<ChartAnchor[]>([]);
  const [hoverAnchor, setHoverAnchor] = useState<ChartAnchor | null>(null);
  const [isBrushing, setIsBrushing] = useState(false);
  const [settingsOpenId, setSettingsOpenId] = useState<string | null>(null);
  const [, setRenderTick] = useState(0);

  // Hover proximity state (`<= 8px` hit-test) — hides handles & pills until hovered or selected
  const [hoveredDrawingId, setHoveredDrawingId] = useState<string | null>(null);
  const hoveredDrawingIdRef = useRef<string | null>(null);

  // ── Movable floating toolbar state (SSR-safe hydration, persisted in localStorage) ──
  const DRAWING_BAR_STORAGE_KEY = 'quant_hydra_drawing_bar_pos_v2';
  const [floatingToolbarPos, setFloatingToolbarPos] = useState<{ x: number; y: number } | null>(null);
  const [draggingToolbar, setDraggingToolbar] = useState(false);
  const toolbarDragRef = useRef<{
    pointerId: number;
    startClientX: number;
    startClientY: number;
    startPosX: number;
    startPosY: number;
  } | null>(null);

  const clampToolbarPos = useCallback((x: number, y: number): { x: number; y: number } => {
    const cRect = containerRef.current?.getBoundingClientRect();
    const cW = cRect ? cRect.width : (typeof window !== 'undefined' ? window.innerWidth : 900);
    const cH = cRect ? cRect.height : (typeof window !== 'undefined' ? window.innerHeight : 540);
    const tbW = toolbarRef.current?.offsetWidth || 480;
    const tbH = toolbarRef.current?.offsetHeight || 40;
    return {
      x: Math.round(Math.min(Math.max(8, x), Math.max(8, cW - tbW - 8))),
      y: Math.round(Math.min(Math.max(8, y), Math.max(8, cH - tbH - 8))),
    };
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    try {
      const saved =
        window.localStorage.getItem(DRAWING_BAR_STORAGE_KEY) ||
        window.localStorage.getItem('qh_toolbar_pos');
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed.x === 'number' && typeof parsed.y === 'number' && parsed.x >= 0) {
          setFloatingToolbarPos(clampToolbarPos(parsed.x, parsed.y));
        }
      }
    } catch {
      // ignore corrupted storage
    }
  }, [clampToolbarPos]);

  // Active drag state
  const dragRef = useRef<{
    type: 'body' | 'point' | 'pos_entry' | 'pos_stop' | 'pos_target' | 'pos_width';
    drawingId: string;
    pointIdx?: number;
    startAnchor: ChartAnchor;
    origItem: DrawingItem;
  } | null>(null);

  const barIndexMapRef = useRef<Map<number, number>>(new Map());
  useEffect(() => {
    const m = new Map<number, number>();
    for (let i = 0; i < candles.length; i++) {
      m.set(candles[i].time, i);
    }
    barIndexMapRef.current = m;
  }, [candles]);

  const interactiveStateRef = useRef(false);
  interactiveStateRef.current =
    drawings.length > 0 || draftPoints.length > 0;

  useEffect(() => {
    if (!chart) return;
    let raf = 0;
    const handler = () => {
      if (!interactiveStateRef.current) return;
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        raf = 0;
        setRenderTick((n) => (n + 1) % 1_000_000);
      });
    };
    try {
      chart.timeScale().subscribeVisibleLogicalRangeChange(handler);
      chart.timeScale().subscribeSizeChange(handler);
    } catch {
      return;
    }
    return () => {
      if (raf) window.cancelAnimationFrame(raf);
      try {
        chart.timeScale().unsubscribeVisibleLogicalRangeChange(handler);
        chart.timeScale().unsubscribeSizeChange(handler);
      } catch {
        /* chart already disposed during tab switch */
      }
    };
  }, [chart]);

  useEffect(() => {
    setDraftPoints([]);
    setHoverAnchor(null);
    setIsBrushing(false);
  }, [activeTool]);

  const timeToX = useCallback(
    (t: number): number | null => {
      if (!chart) return null;
      try {
        const ts = chart.timeScale();
        const hit = barIndexMapRef.current.get(t);
        if (hit !== undefined) {
          const lx = ts.logicalToCoordinate(hit as Logical);
          if (lx !== null && Number.isFinite(lx)) return lx;
        }
        if (candles.length >= 2) {
          const first = candles[0].time;
          const last = candles[candles.length - 1].time;
          const xFirst = ts.logicalToCoordinate(0 as Logical);
          const xLast = ts.logicalToCoordinate((candles.length - 1) as Logical);
          if (xFirst !== null && xLast !== null && last !== first) {
            const idxEst =
              t >= first && t <= last
                ? ((t - first) / (last - first)) * (candles.length - 1)
                : t > last
                  ? (candles.length - 1) + (t - last) / Math.max(60, barSeconds)
                  : (t - first) / Math.max(60, barSeconds);
            const lx = ts.logicalToCoordinate(idxEst as Logical);
            if (lx !== null && Number.isFinite(lx)) return lx;
          }
        }
        const direct = ts.timeToCoordinate(t as UTCTimestamp);
        return direct !== null && Number.isFinite(direct) ? direct : null;
      } catch {
        return null;
      }
    },
    [chart, candles, barSeconds]
  );

  const priceToY = useCallback(
    (p: number): number | null => {
      if (!series) return null;
      try {
        const y = series.priceToCoordinate(p);
        return y !== null ? y : null;
      } catch {
        return null;
      }
    },
    [series]
  );

  const clientXYToAnchor = useCallback(
    (clientX: number, clientY: number, applyMagnet = true): ChartAnchor | null => {
      if (!chart || !series || !containerRef.current || candles.length === 0) return null;
      const rect = containerRef.current.getBoundingClientRect();
      const x = clientX - rect.left;
      const y = clientY - rect.top;

      let price = series.coordinateToPrice(y) as number | null;
      if (price === null || !Number.isFinite(price)) return null;

      let timeVal = chart.timeScale().coordinateToTime(x) as number | null;
      if (timeVal === null) {
        const last = candles[candles.length - 1];
        const first = candles[0];
        const xLast = timeToX(last.time);
        const xFirst = timeToX(first.time);
        if (xLast !== null && xFirst !== null && xLast !== xFirst) {
          const ratio = (x - xFirst) / (xLast - xFirst);
          const rawT = first.time + ratio * (last.time - first.time);
          timeVal = Math.round(rawT / barSeconds) * barSeconds;
        } else {
          timeVal = last.time;
        }
      }

      const effMagnet: MagnetStrength =
        !applyMagnet || !magnetMode || magnetStrength === 'off' ? 'off' : magnetStrength;

      if (effMagnet !== 'off' && candles.length > 0) {
        let nearest = candles[0];
        let minDt = Math.abs(candles[0].time - timeVal);
        for (let i = 1; i < candles.length; i++) {
          const dt = Math.abs(candles[i].time - timeVal);
          if (dt < minDt) {
            minDt = dt;
            nearest = candles[i];
          }
        }
        const candidates = [nearest.open, nearest.high, nearest.low, nearest.close];
        let bestP = candidates[0];
        let bestDist = Infinity;
        for (const c of candidates) {
          const cy = series.priceToCoordinate(c);
          if (cy !== null) {
            const dy = Math.abs(cy - y);
            if (dy < bestDist) {
              bestDist = dy;
              bestP = c;
            }
          }
        }
        if (effMagnet === 'strong' || bestDist <= 18) {
          timeVal = nearest.time;
          price = bestP;
        }
      }

      return { time: Number(timeVal), price: Number(price) };
    },
    [chart, series, candles, magnetMode, magnetStrength, barSeconds, timeToX]
  );

  const createNewDrawing = useCallback(
    (tool: Exclude<DrawingTool, 'crosshair' | 'dot_cursor' | 'arrow_cursor' | 'eraser'>, pts: ChartAnchor[]) => {
      const defaultStroke = dark ? '#D1D4DC' : '#0A0A0A';
      let posCfg: PositionConfig | undefined;

      if (tool === 'long_pos' || tool === 'short_pos') {
        const p1 = pts[0];
        const entry = p1.price;
        const resolvedAtr =
          currentAtr && Number.isFinite(currentAtr) && currentAtr > 0
            ? currentAtr
            : estimateCandleAtr(candles);
        const defaultStopDist =
          resolvedAtr && resolvedAtr > 0 ? 1.5 * resolvedAtr : entry * 0.008;

        const stop =
          pts[1]
            ? tool === 'long_pos'
              ? Math.min(pts[1].price, entry * 0.998)
              : Math.max(pts[1].price, entry * 1.002)
            : tool === 'long_pos'
            ? entry - defaultStopDist
            : entry + defaultStopDist;

        const riskDist = Math.max(Math.abs(entry - stop), entry * 0.002);
        const target = tool === 'long_pos' ? entry + riskDist * 2.5 : entry - riskDist * 2.5;
        const rightTime = pts[1] ? Math.max(p1.time + barSeconds * 24, pts[1].time) : p1.time + barSeconds * 24;
        const dec = getSymbolDecimals(symbol);
        posCfg = {
          entryPrice: Number(entry.toFixed(dec)),
          stopPrice: Number(stop.toFixed(dec)),
          targetPrice: Number(target.toFixed(dec)),
          rightTime,
          accountSize: 10000,
          riskPct: 1.0,
          fixedRiskUsd: 100,
          useFixedRisk: false,
          contractMultiplier: DELTA_SPECS[symbol]?.lot ?? 0.01,
        };
      }

      const defaultText =
        tool === 'text' || tool === 'anchored_text'
          ? 'Note'
          : tool === 'callout'
          ? 'Liquidity Callout'
          : tool === 'note' || tool === 'price_note' || tool === 'comment'
          ? 'Trade Thesis'
          : tool === 'signpost'
          ? 'Setup'
          : tool === 'flag'
          ? 'Key Level'
          : undefined;

      const item: DrawingItem = {
        id: `d_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        tool,
        points: pts,
        color: tool === 'highlighter' ? '#FF9800' : defaultStroke,
        fillColor: tool === 'highlighter' ? '#FF9800' : '#2962FF',
        fillOpacity: tool === 'highlighter' ? 0.35 : 0.14,
        lineWidth: tool === 'highlighter' ? 4 : 2,
        lineStyle: 'solid',
        locked: false,
        text: defaultText,
        position: posCfg,
      };
      onAddDrawing(item);
      onSelectDrawing(item.id);
    },
    [dark, barSeconds, symbol, currentAtr, candles, onAddDrawing, onSelectDrawing]
  );

  // ── Pointer Interactions (Create + Drag-to-Move + Resize Handles) ─────────
  const handleMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    if (e.target === e.currentTarget && isCursorTool(activeTool)) {
      onSelectDrawing(null);
      return;
    }
    if (isCursorTool(activeTool) || activeTool === 'eraser' || locked) return;
    const anchor = clientXYToAnchor(e.clientX, e.clientY);
    if (!anchor) return;

    if (isFreehandTool(activeTool)) {
      setIsBrushing(true);
      setDraftPoints([anchor]);
      return;
    }

    if (isSingleClickTool(activeTool)) {
      createNewDrawing(activeTool, [anchor]);
      onToolDone();
      return;
    }

    if (isMultiClickTool(activeTool)) {
      setDraftPoints((prev) => [...prev, anchor]);
      return;
    }

    const needed = requiredPointsForTool(activeTool);
    const next = [...draftPoints, anchor];
    if (next.length >= needed) {
      createNewDrawing(activeTool, next);
      setDraftPoints([]);
      setHoverAnchor(null);
      onToolDone();
    } else {
      setDraftPoints(next);
    }
  };

  const pointToSegmentDist = (px: number, py: number, x1: number, y1: number, x2: number, y2: number): number => {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const lenSq = dx * dx + dy * dy;
    if (lenSq <= 1e-6) return Math.hypot(px - x1, py - y1);
    const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq));
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  };

  const isCursorNearDrawing = useCallback(
    (mx: number, my: number, item: DrawingItem): boolean => {
      const thresh = 8;
      const cW = containerRef.current?.clientWidth || 1200;
      const coords = item.points
        .map((pt) => {
          const x = timeToX(pt.time);
          const y = priceToY(pt.price);
          return x !== null && y !== null ? { x, y, raw: pt } : null;
        })
        .filter((c): c is { x: number; y: number; raw: ChartAnchor } => c !== null);
      if (coords.length === 0) return false;
      const p1 = coords[0];
      const p2 = coords[1];
      const p3 = coords[2];

      if ((item.tool === 'long_pos' || item.tool === 'short_pos') && item.position) {
        const xLeft = p1.x;
        const xRight = timeToX(item.position.rightTime) ?? xLeft + 160;
        const width = Math.max(90, Math.abs(xRight - xLeft));
        const leftX = Math.min(xLeft, xRight);
        const yE = priceToY(item.position.entryPrice);
        const yS = priceToY(item.position.stopPrice);
        const yT = priceToY(item.position.targetPrice);
        if (yE === null || yS === null || yT === null) return false;
        const top = Math.min(yE, yS, yT) - thresh;
        const bot = Math.max(yE, yS, yT) + thresh;
        return mx >= leftX - thresh && mx <= leftX + width + thresh && my >= top && my <= bot;
      }

      if (item.tool === 'hline' || item.tool === 'hray') {
        const xStart = item.tool === 'hray' ? p1.x : 0;
        return Math.abs(my - p1.y) <= thresh && mx >= xStart - thresh;
      }
      if (item.tool === 'vline') {
        return Math.abs(mx - p1.x) <= thresh;
      }
      if (item.tool === 'crossline') {
        return Math.abs(my - p1.y) <= thresh || Math.abs(mx - p1.x) <= thresh;
      }
      if (['arrow_marker', 'arrow_up', 'arrow_down', 'pin', 'flag', 'signpost', 'text', 'anchored_text', 'note', 'price_note', 'callout', 'comment', 'price_label'].includes(item.tool)) {
        return Math.hypot(mx - p1.x, my - p1.y) <= 18 || (mx >= p1.x - thresh && mx <= p1.x + 120 && my >= p1.y - 20 && my <= p1.y + 12);
      }
      if ((isFreehandTool(item.tool) || isMultiClickTool(item.tool) || ['xabcd', 'head_and_shoulders', 'elliott_impulse', 'elliott_correction'].includes(item.tool)) && coords.length >= 2) {
        for (let i = 0; i < coords.length - 1; i++) {
          if (pointToSegmentDist(mx, my, coords[i].x, coords[i].y, coords[i + 1].x, coords[i + 1].y) <= thresh) return true;
        }
        return false;
      }
      if (!p2) return false;

      if (['trendline', 'ray', 'extended_line', 'infoline', 'trend_angle', 'arrow', 'regression_trend', 'forecast'].includes(item.tool)) {
        let x1 = p1.x, y1 = p1.y, x2 = p2.x, y2 = p2.y;
        if (item.tool === 'ray' || item.tool === 'extended_line') {
          const slope = (y2 - y1) / (x2 - x1 || 1);
          if (item.tool === 'extended_line') {
            x1 = 0;
            y1 = p1.y - p1.x * slope;
          }
          x2 = cW;
          y2 = p1.y + (cW - p1.x) * slope;
        }
        return pointToSegmentDist(mx, my, x1, y1, x2, y2) <= thresh;
      }
      if (['rect', 'rotated_rect', 'date_range', 'price_range', 'date_price_range', 'measure'].includes(item.tool)) {
        const rx = Math.min(p1.x, p2.x);
        const ry = Math.min(p1.y, p2.y);
        const rw = Math.max(6, Math.abs(p2.x - p1.x));
        const rh = Math.max(6, Math.abs(p2.y - p1.y));
        return mx >= rx - thresh && mx <= rx + rw + thresh && my >= ry - thresh && my <= ry + rh + thresh;
      }
      if (item.tool === 'circle' || item.tool === 'ellipse') {
        const cx = item.tool === 'circle' ? p1.x : (p1.x + p2.x) / 2;
        const cy = item.tool === 'circle' ? p1.y : (p1.y + p2.y) / 2;
        const rx = Math.max(4, item.tool === 'circle' ? Math.hypot(p2.x - p1.x, p2.y - p1.y) : Math.abs(p2.x - p1.x) / 2);
        const ry = Math.max(4, item.tool === 'circle' ? rx : Math.abs(p2.y - p1.y) / 2);
        const norm = ((mx - cx) / (rx + thresh)) ** 2 + ((my - cy) / (ry + thresh)) ** 2;
        return norm <= 1.0;
      }
      if (item.tool === 'triangle' && p3) {
        return (
          pointToSegmentDist(mx, my, p1.x, p1.y, p2.x, p2.y) <= thresh ||
          pointToSegmentDist(mx, my, p2.x, p2.y, p3.x, p3.y) <= thresh ||
          pointToSegmentDist(mx, my, p3.x, p3.y, p1.x, p1.y) <= thresh
        );
      }
      if (['parallel_channel', 'flat_channel', 'disjoint_channel'].includes(item.tool)) {
        const offsetY = p3 ? p3.y - p2.y : 40;
        if (pointToSegmentDist(mx, my, p1.x, p1.y, p2.x, p2.y) <= thresh) return true;
        if (pointToSegmentDist(mx, my, p1.x, p1.y + offsetY, p2.x, p2.y + offsetY) <= thresh) return true;
        const minX = Math.min(p1.x, p2.x) - thresh;
        const maxX = Math.max(p1.x, p2.x) + thresh;
        if (mx >= minX && mx <= maxX) {
          const t = (mx - p1.x) / (p2.x - p1.x || 1);
          const yRail = p1.y + t * (p2.y - p1.y);
          const yLow = Math.min(yRail, yRail + offsetY) - thresh;
          const yHi = Math.max(yRail, yRail + offsetY) + thresh;
          if (my >= yLow && my <= yHi) return true;
        }
        return false;
      }
      if ((item.tool === 'pitchfork' || item.tool === 'schiff_pitchfork') && p3) {
        const midX = (p2.x + p3.x) / 2;
        const midY = (p2.y + p3.y) / 2;
        const originX = item.tool === 'schiff_pitchfork' ? (p1.x + p2.x) / 2 : p1.x;
        const originY = item.tool === 'schiff_pitchfork' ? (p1.y + p2.y) / 2 : p1.y;
        const slope = midX !== originX ? (midY - originY) / (midX - originX) : 0;
        return (
          pointToSegmentDist(mx, my, originX, originY, cW, originY + slope * (cW - originX)) <= thresh ||
          pointToSegmentDist(mx, my, p2.x, p2.y, cW, p2.y + slope * (cW - p2.x)) <= thresh ||
          pointToSegmentDist(mx, my, p3.x, p3.y, cW, p3.y + slope * (cW - p3.x)) <= thresh
        );
      }
      if (item.tool === 'fib' || (item.tool === 'fib_extension' && p3)) {
        const leftX = item.tool === 'fib' ? Math.min(p1.x, p2.x) : Math.min(p1.x, p2.x, p3!.x);
        const rightX = item.tool === 'fib' ? Math.max(p1.x, p2.x, leftX + 80) : Math.max(p1.x, p2.x, p3!.x, leftX + 120);
        if (pointToSegmentDist(mx, my, p1.x, p1.y, p2.x, p2.y) <= thresh) return true;
        if (mx < leftX - thresh || mx > rightX + thresh) return false;
        if (item.tool === 'fib') {
          const pHigh = Math.max(p1.raw.price, p2.raw.price);
          const pLow = Math.min(p1.raw.price, p2.raw.price);
          const span = pHigh - pLow;
          return FIB_LEVELS.some((lvl) => {
            const pLvl = p1.raw.price > p2.raw.price ? pLow + span * lvl : pHigh - span * lvl;
            const ly = priceToY(pLvl);
            return ly !== null && Math.abs(my - ly) <= thresh;
          });
        }
        const moveSpan = p2.raw.price - p1.raw.price;
        return FIB_EXT_LEVELS.some((lvl) => {
          const ly = priceToY(p3!.raw.price + moveSpan * lvl);
          return ly !== null && Math.abs(my - ly) <= thresh;
        });
      }
      if (item.tool === 'arc' || item.tool === 'curve') {
        const cx = p3 ? p3.x : (p1.x + p2.x) / 2;
        const cy = p3 ? p3.y : Math.min(p1.y, p2.y) - 40;
        let prevX = p1.x;
        let prevY = p1.y;
        for (let step = 1; step <= 10; step++) {
          const t = step / 10;
          const qx = (1 - t) * (1 - t) * p1.x + 2 * (1 - t) * t * cx + t * t * p2.x;
          const qy = (1 - t) * (1 - t) * p1.y + 2 * (1 - t) * t * cy + t * t * p2.y;
          if (pointToSegmentDist(mx, my, prevX, prevY, qx, qy) <= thresh) return true;
          prevX = qx;
          prevY = qy;
        }
        return false;
      }
      return coords.some((c) => Math.hypot(mx - c.x, my - c.y) <= thresh);
    },
    [timeToX, priceToY]
  );

  useEffect(() => {
    const parent = containerRef.current?.parentElement;
    if (!parent) return;
    if (hidden || drawings.length === 0 || !isCursorTool(activeTool)) {
      if (hoveredDrawingIdRef.current !== null) {
        hoveredDrawingIdRef.current = null;
        setHoveredDrawingId(null);
      }
      return;
    }

    let rafId = 0;
    const onMove = (ev: MouseEvent) => {
      if (dragRef.current) return;
      const clientX = ev.clientX;
      const clientY = ev.clientY;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        const rect = containerRef.current?.getBoundingClientRect();
        if (!rect) return;
        const mx = clientX - rect.left;
        const my = clientY - rect.top;
        let matchId: string | null = null;
        for (let i = drawings.length - 1; i >= 0; i--) {
          if (isCursorNearDrawing(mx, my, drawings[i])) {
            matchId = drawings[i].id;
            break;
          }
        }
        if (hoveredDrawingIdRef.current !== matchId) {
          hoveredDrawingIdRef.current = matchId;
          setHoveredDrawingId(matchId);
        }
      });
    };

    const onLeave = () => {
      if (hoveredDrawingIdRef.current !== null) {
        hoveredDrawingIdRef.current = null;
        setHoveredDrawingId(null);
      }
    };

    parent.addEventListener('mousemove', onMove, { passive: true });
    parent.addEventListener('mouseleave', onLeave);
    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      parent.removeEventListener('mousemove', onMove);
      parent.removeEventListener('mouseleave', onLeave);
    };
  }, [drawings, hidden, activeTool, isCursorNearDrawing]);

  // Clear active drawing selection when clicking empty chart space
  useEffect(() => {
    if (!chart) return;
    const onChartClick = () => {
      if (isCursorTool(activeTool) && !dragRef.current && hoveredDrawingIdRef.current === null) {
        onSelectDrawing(null);
      }
    };
    try {
      chart.subscribeClick(onChartClick);
    } catch {
      return;
    }
    return () => {
      try {
        chart.unsubscribeClick(onChartClick);
      } catch {
        /* disposed */
      }
    };
  }, [chart, activeTool, onSelectDrawing]);

  const handleMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (drag) {
      const anchor = clientXYToAnchor(e.clientX, e.clientY, drag.type === 'point');
      if (!anchor) return;
      const orig = drag.origItem;
      if (orig.locked) return;

      if (drag.type === 'body') {
        const dt = anchor.time - drag.startAnchor.time;
        const dp = anchor.price - drag.startAnchor.price;
        const movedPts = orig.points.map((p) => ({
          time: p.time + dt,
          price: p.price + dp,
        }));
        const movedPos = orig.position
          ? {
              ...orig.position,
              entryPrice: orig.position.entryPrice + dp,
              stopPrice: orig.position.stopPrice + dp,
              targetPrice: orig.position.targetPrice + dp,
              rightTime: orig.position.rightTime + dt,
            }
          : undefined;
        onUpdateDrawing({ ...orig, points: movedPts, position: movedPos });
      } else if (drag.type === 'point' && drag.pointIdx !== undefined) {
        const updatedPts = orig.points.map((p, idx) =>
          idx === drag.pointIdx ? anchor : p
        );
        onUpdateDrawing({ ...orig, points: updatedPts });
      } else if (orig.position) {
        const pos = { ...orig.position };
        const pts = [...orig.points];
        if (drag.type === 'pos_entry') {
          const dp = anchor.price - pos.entryPrice;
          pos.entryPrice = anchor.price;
          pos.stopPrice += dp;
          pos.targetPrice += dp;
          if (pts[0]) pts[0] = { ...pts[0], price: anchor.price };
        } else if (drag.type === 'pos_stop') {
          pos.stopPrice = anchor.price;
        } else if (drag.type === 'pos_target') {
          pos.targetPrice = anchor.price;
        } else if (drag.type === 'pos_width') {
          pos.rightTime = Math.max(pts[0]?.time + barSeconds * 4, anchor.time);
        }
        onUpdateDrawing({ ...orig, points: pts, position: pos });
      }
      return;
    }

    if (isCursorTool(activeTool) || activeTool === 'eraser' || locked) return;
    const anchor = clientXYToAnchor(e.clientX, e.clientY, !isFreehandTool(activeTool));
    if (!anchor) return;

    if (isBrushing && isFreehandTool(activeTool)) {
      setDraftPoints((prev) => [...prev, anchor]);
    } else if (draftPoints.length > 0) {
      setHoverAnchor(anchor);
    }
  };

  const handleMouseUp = () => {
    if (dragRef.current) {
      dragRef.current = null;
      return;
    }
    if (isBrushing && isFreehandTool(activeTool) && !isCursorTool(activeTool) && activeTool !== 'eraser') {
      if (draftPoints.length >= 2) {
        createNewDrawing(activeTool, draftPoints);
      }
      setIsBrushing(false);
      setDraftPoints([]);
      onToolDone();
    }
  };

  const handleDoubleClick = (e: React.MouseEvent<SVGSVGElement>) => {
    if (isMultiClickTool(activeTool) && !isCursorTool(activeTool) && activeTool !== 'eraser' && draftPoints.length >= 2) {
      e.preventDefault();
      createNewDrawing(activeTool, draftPoints);
      setDraftPoints([]);
      setHoverAnchor(null);
      onToolDone();
    }
  };

  const startDrag = (
    e: React.MouseEvent,
    type: 'body' | 'point' | 'pos_entry' | 'pos_stop' | 'pos_target' | 'pos_width',
    item: DrawingItem,
    pointIdx?: number
  ) => {
    if (activeTool === 'eraser') {
      e.stopPropagation();
      onDeleteDrawing(item.id);
      return;
    }
    if (!isCursorTool(activeTool) || item.locked) return;
    e.stopPropagation();
    onSelectDrawing(item.id);
    const startAnchor = clientXYToAnchor(e.clientX, e.clientY, false);
    if (!startAnchor) return;
    dragRef.current = {
      type,
      drawingId: item.id,
      pointIdx,
      startAnchor,
      origItem: item,
    };
  };

  const labelBg = dark ? '#131722' : '#FFFFFF';
  const labelBorder = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const itemsToRender: DrawingItem[] = [...drawings];
  if (draftPoints.length > 0 && !isCursorTool(activeTool) && activeTool !== 'eraser') {
    const previewPts = hoverAnchor && !isBrushing ? [...draftPoints, hoverAnchor] : draftPoints;
    itemsToRender.push({
      id: '__draft__',
      tool: activeTool,
      points: previewPts,
      color: activeTool === 'highlighter' ? '#FF9800' : dark ? '#D1D4DC' : '#0A0A0A',
      fillColor: '#2962FF',
      fillOpacity: 0.14,
      lineWidth: activeTool === 'highlighter' ? 4 : 2,
      lineStyle: 'dashed',
    });
  }

  const selectedItem = drawings.find((d) => d.id === selectedId) || null;
  const settingsItem = drawings.find((d) => d.id === settingsOpenId) || null;

  const interactiveCreate = !isCursorTool(activeTool) && activeTool !== 'eraser' && !locked;

  return (
    <div
      ref={containerRef}
      style={{
        position: 'absolute',
        inset: 0,
        pointerEvents: 'none',
        zIndex: 15,
      }}
    >
      <svg
        data-qh-overlay="true"
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onDoubleClick={handleDoubleClick}
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          pointerEvents: interactiveCreate || dragRef.current ? 'auto' : 'none',
          cursor: interactiveCreate ? 'crosshair' : activeTool === 'eraser' ? 'not-allowed' : 'default',
        }}
      >
        <defs>
          <marker id="qh-arrow-head" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
            <path d="M0,0 L0,6 L6,3 z" fill="context-stroke" />
          </marker>
        </defs>

        {/* ── User Drawings ── */}
        {!hidden &&
          itemsToRender.map((item) => {
            const isSelected = item.id === selectedId;
            const isHovered = hoveredDrawingId === item.id;
            const isDraft = item.id === '__draft__';
            const showChrome = isSelected || isHovered || isDraft;
            const pointerEvt = (isCursorTool(activeTool) || activeTool === 'eraser') && !isDraft ? 'auto' : 'none';
            const dash = dashArray(item.lineStyle);

            const coords = item.points
              .map((p) => ({ x: timeToX(p.time), y: priceToY(p.price), raw: p }))
              .filter((c): c is { x: number; y: number; raw: ChartAnchor } => c.x !== null && c.y !== null);

            if (coords.length === 0) return null;
            const p1 = coords[0];
            const p2 = coords[1];
            const p3 = coords[2];

            // Position R:R Tool (Long / Short)
            if ((item.tool === 'long_pos' || item.tool === 'short_pos') && item.position) {
              const pos = item.position;
              const isLong = item.tool === 'long_pos';
              const xLeft = p1.x;
              const xRight = timeToX(pos.rightTime) ?? xLeft + 160;
              const width = Math.max(90, Math.abs(xRight - xLeft));
              const leftX = Math.min(xLeft, xRight);
              const yEntry = priceToY(pos.entryPrice);
              const yStop = priceToY(pos.stopPrice);
              const yTarget = priceToY(pos.targetPrice);
              if (yEntry === null || yStop === null || yTarget === null) return null;

              const riskPerUnit = Math.abs(pos.entryPrice - pos.stopPrice);
              const rewardPerUnit = Math.abs(pos.targetPrice - pos.entryPrice);
              const rr = riskPerUnit > 0 ? rewardPerUnit / riskPerUnit : 0;
              const riskUsd = pos.useFixedRisk ? pos.fixedRiskUsd : pos.accountSize * (pos.riskPct / 100);
              const denom = Math.max(riskPerUnit * pos.contractMultiplier, 1e-9);
              const lots = Math.max(1, Math.floor(riskUsd / denom));
              const actualRiskUsd = lots * pos.contractMultiplier * riskPerUnit;
              const profitUsd = lots * pos.contractMultiplier * rewardPerUnit;
              const targetPct = pos.entryPrice > 0 ? (rewardPerUnit / pos.entryPrice) * 100 : 0;
              const stopPct = pos.entryPrice > 0 ? (riskPerUnit / pos.entryPrice) * 100 : 0;

              return (
                <g
                  key={item.id}
                  style={{ pointerEvents: pointerEvt, cursor: 'move' }}
                  onMouseDown={(e) => startDrag(e, 'body', item)}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    onSelectDrawing(item.id);
                    setSettingsOpenId(item.id);
                  }}
                >
                  {/* Target Zone */}
                  <rect
                    x={leftX}
                    y={Math.min(yEntry, yTarget)}
                    width={width}
                    height={Math.max(4, Math.abs(yTarget - yEntry))}
                    fill="rgba(5, 150, 105, 0.18)"
                    stroke="#059669"
                    strokeWidth={showChrome ? 1.7 : 1}
                  />
                  {/* Stop Zone */}
                  <rect
                    x={leftX}
                    y={Math.min(yEntry, yStop)}
                    width={width}
                    height={Math.max(4, Math.abs(yStop - yEntry))}
                    fill="rgba(220, 38, 38, 0.18)"
                    stroke="#DC2626"
                    strokeWidth={showChrome ? 1.7 : 1}
                  />
                  {/* Entry line */}
                  <line x1={leftX} y1={yEntry} x2={leftX + width} y2={yEntry} stroke={ink} strokeWidth={showChrome ? 1.8 : 1.3} />

                  {/* Hover / Selected Only: Floating Target/Entry/Stop/R:R Pills & Handles */}
                  {showChrome && (
                    <>
                      {/* Target Pill */}
                      <rect x={leftX + 4} y={yTarget - 22} width={295} height={19} rx={4} fill="#059669" />
                      <text x={leftX + 10} y={yTarget - 9} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill="#FFFFFF">
                        Target: +{formatSymbolPrice(symbol, rewardPerUnit, false)} (+{targetPct.toFixed(2)}%) | Profit: +${profitUsd.toFixed(2)}
                      </text>

                      {/* Entry Pill */}
                      <rect x={leftX + 4} y={yEntry - 10} width={315} height={19} rx={4} fill={isLong ? '#065F46' : '#991B1B'} />
                      <text x={leftX + 10} y={yEntry + 3} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill="#FFFFFF">
                        Entry: ${formatSymbolPrice(symbol, pos.entryPrice)} | Qty: {lots} Lots | R:R {rr.toFixed(2)}
                      </text>

                      {/* Stop Pill */}
                      <rect x={leftX + 4} y={yStop + 4} width={275} height={19} rx={4} fill="#DC2626" />
                      <text x={leftX + 10} y={yStop + 17} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill="#FFFFFF">
                        Stop: -{formatSymbolPrice(symbol, riskPerUnit, false)} (-{stopPct.toFixed(2)}%) | Risk: -${actualRiskUsd.toFixed(2)}
                      </text>

                      <circle cx={leftX} cy={yEntry} r={6} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} style={{ cursor: 'ns-resize' }} onMouseDown={(e) => startDrag(e, 'pos_entry', item)} />
                      <circle cx={leftX + width / 2} cy={yTarget} r={6} fill="#059669" stroke="#FFFFFF" strokeWidth={2} style={{ cursor: 'ns-resize' }} onMouseDown={(e) => startDrag(e, 'pos_target', item)} />
                      <circle cx={leftX + width / 2} cy={yStop} r={6} fill="#DC2626" stroke="#FFFFFF" strokeWidth={2} style={{ cursor: 'ns-resize' }} onMouseDown={(e) => startDrag(e, 'pos_stop', item)} />
                      <circle cx={leftX + width} cy={yEntry} r={6} fill="#2563EB" stroke="#FFFFFF" strokeWidth={2} style={{ cursor: 'ew-resize' }} onMouseDown={(e) => startDrag(e, 'pos_width', item)} />
                    </>
                  )}
                </g>
              );
            }

            // Single-point tools
            if (item.tool === 'hline' || item.tool === 'hray') {
              const xStart = item.tool === 'hray' ? p1.x : 0;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={xStart} y1={p1.y} x2="100%" y2={p1.y} stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && (
                    <>
                      <rect x={8} y={p1.y - 11} width={88} height={18} rx={3} fill={labelBg} stroke={item.color} strokeWidth={1} />
                      <text x={14} y={p1.y + 2} fontSize={10} fontFamily="JetBrains Mono, monospace" fill={item.color}>
                        ${formatSymbolPrice(symbol, p1.raw.price)}
                      </text>
                      <circle cx={p1.x} cy={p1.y} r={5} fill="#2563EB" stroke="#FFFFFF" strokeWidth={1.5} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'vline') {
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'ew-resize' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={p1.x} y1={0} x2={p1.x} y2="100%" stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && <circle cx={p1.x} cy={p1.y} r={5} fill="#2563EB" stroke="#FFFFFF" strokeWidth={1.5} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />}
                </g>
              );
            }

            if (item.tool === 'crossline') {
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={0} y1={p1.y} x2="100%" y2={p1.y} stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  <line x1={p1.x} y1={0} x2={p1.x} y2="100%" stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && <circle cx={p1.x} cy={p1.y} r={5} fill="#2563EB" stroke="#FFFFFF" strokeWidth={1.5} />}
                </g>
              );
            }

            if (['arrow_marker', 'arrow_up', 'arrow_down', 'pin', 'flag', 'signpost'].includes(item.tool)) {
              const glyph =
                item.tool === 'arrow_up' ? '▲' : item.tool === 'arrow_down' ? '▼' : item.tool === 'pin' ? '📌' : item.tool === 'flag' ? '⚑' : item.tool === 'signpost' ? '🪧' : '➤';
              const col = item.tool === 'arrow_up' ? '#059669' : item.tool === 'arrow_down' ? '#DC2626' : item.color;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <text x={p1.x - 8} y={p1.y + 6} fontSize={18} fill={col}>{glyph}</text>
                  {showChrome && <circle cx={p1.x} cy={p1.y} r={10} fill="none" stroke="#2563EB" strokeDasharray="3 2" />}
                </g>
              );
            }

            if (['text', 'anchored_text', 'note', 'price_note', 'callout', 'comment', 'price_label'].includes(item.tool)) {
              const txt = item.tool === 'price_label' ? `$${formatSymbolPrice(symbol, p1.raw.price)}` : item.text || 'Note';
              return (
                <g
                  key={item.id}
                  style={{ pointerEvents: pointerEvt, cursor: 'move' }}
                  onMouseDown={(e) => startDrag(e, 'body', item)}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    setSettingsOpenId(item.id);
                  }}
                >
                  {(item.tool !== 'price_label' || showChrome) && (
                    <>
                      <rect x={p1.x} y={p1.y - 16} width={Math.max(64, txt.length * 7.4 + 16)} height={22} rx={4} fill={labelBg} stroke={showChrome ? '#2563EB' : item.color} strokeWidth={showChrome ? 1.5 : 1.1} />
                      <text x={p1.x + 8} y={p1.y - 2} fontSize={11} fontFamily="JetBrains Mono, monospace" fill={item.color}>
                        {txt}
                      </text>
                    </>
                  )}
                  {item.tool === 'price_label' && !showChrome && (
                    <circle cx={p1.x} cy={p1.y} r={3.5} fill={item.color} />
                  )}
                  {showChrome && <circle cx={p1.x} cy={p1.y} r={4.5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={1.8} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />}
                </g>
              );
            }

            // Freehand / Polyline / Path
            if ((isFreehandTool(item.tool) || isMultiClickTool(item.tool)) && coords.length >= 2) {
              const dStr = coords.map((c, idx) => `${idx === 0 ? 'M' : 'L'} ${c.x} ${c.y}`).join(' ');
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <path
                    d={dStr}
                    fill="none"
                    stroke={item.color}
                    strokeWidth={item.tool === 'highlighter' ? 12 : item.lineWidth}
                    strokeOpacity={item.tool === 'highlighter' ? 0.35 : 1}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeDasharray={dash}
                  />
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={4} fill="#2563EB" stroke="#FFFFFF" onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            // 2+ point tools
            if (!p2) return null;

            if (['trendline', 'ray', 'extended_line', 'infoline', 'trend_angle', 'arrow', 'regression_trend'].includes(item.tool)) {
              let x1 = p1.x, y1 = p1.y, x2 = p2.x, y2 = p2.y;
              if (item.tool === 'ray' || item.tool === 'extended_line') {
                const dx = x2 - x1 || 1;
                const dy = y2 - y1;
                const slope = dy / dx;
                const w = containerRef.current?.clientWidth || 1200;
                if (item.tool === 'extended_line') {
                  x1 = 0;
                  y1 = p1.y - p1.x * slope;
                }
                x2 = w;
                y2 = p1.y + (w - p1.x) * slope;
              }
              const dp = p2.raw.price - p1.raw.price;
              const pct = p1.raw.price !== 0 ? (dp / p1.raw.price) * 100 : 0;
              const angle = (Math.atan2(p1.y - p2.y, p2.x - p1.x) * 180) / Math.PI;
              const bars = Math.round(Math.abs(p2.raw.time - p1.raw.time) / barSeconds);

              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line
                    x1={x1}
                    y1={y1}
                    x2={x2}
                    y2={y2}
                    stroke={item.color}
                    strokeWidth={item.lineWidth}
                    strokeDasharray={dash}
                    markerEnd={item.tool === 'arrow' ? 'url(#qh-arrow-head)' : undefined}
                  />
                  {showChrome && (item.tool === 'infoline' || item.tool === 'trend_angle') && (
                    <>
                      <rect x={(p1.x + p2.x) / 2 - 75} y={(p1.y + p2.y) / 2 - 22} width={175} height={18} rx={3} fill={labelBg} stroke={item.color} />
                      <text x={(p1.x + p2.x) / 2 - 70} y={(p1.y + p2.y) / 2 - 9} fontSize={9.5} fontFamily="JetBrains Mono, monospace" fill={item.color}>
                        {item.tool === 'trend_angle'
                          ? `${angle.toFixed(1)}° (${bars} bars)`
                          : `${dp >= 0 ? '+' : '-'}$${formatSymbolPrice(symbol, Math.abs(dp), false)} (${pct.toFixed(2)}%) ${angle.toFixed(0)}° ${bars}b`}
                      </text>
                    </>
                  )}
                  {showChrome && (
                    <>
                      <circle cx={p1.x} cy={p1.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />
                      <circle cx={p2.x} cy={p2.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 1)} />
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'rect' || item.tool === 'rotated_rect') {
              const rx = Math.min(p1.x, p2.x);
              const ry = Math.min(p1.y, p2.y);
              const rw = Math.max(4, Math.abs(p2.x - p1.x));
              const rh = Math.max(4, Math.abs(p2.y - p1.y));
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <rect x={rx} y={ry} width={rw} height={rh} fill={item.fillColor} fillOpacity={item.fillOpacity} stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && (
                    <>
                      <circle cx={p1.x} cy={p1.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />
                      <circle cx={p2.x} cy={p2.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 1)} />
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'circle' || item.tool === 'ellipse') {
              const cx = item.tool === 'circle' ? p1.x : (p1.x + p2.x) / 2;
              const cy = item.tool === 'circle' ? p1.y : (p1.y + p2.y) / 2;
              const rx = item.tool === 'circle' ? Math.hypot(p2.x - p1.x, p2.y - p1.y) : Math.abs(p2.x - p1.x) / 2;
              const ry = item.tool === 'circle' ? rx : Math.abs(p2.y - p1.y) / 2;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <ellipse cx={cx} cy={cy} rx={Math.max(4, rx)} ry={Math.max(4, ry)} fill={item.fillColor} fillOpacity={item.fillOpacity} stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && (
                    <>
                      <circle cx={p1.x} cy={p1.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />
                      <circle cx={p2.x} cy={p2.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 1)} />
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'triangle' && p3) {
              const ptsAttr = `${p1.x},${p1.y} ${p2.x},${p2.y} ${p3.x},${p3.y}`;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <polygon points={ptsAttr} fill={item.fillColor} fillOpacity={item.fillOpacity} stroke={item.color} strokeWidth={item.lineWidth} />
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            if (['parallel_channel', 'flat_channel', 'disjoint_channel'].includes(item.tool)) {
              const offsetY = p3 ? p3.y - p2.y : 40;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y} stroke={item.color} strokeWidth={item.lineWidth} />
                  <line x1={p1.x} y1={p1.y + offsetY} x2={p2.x} y2={p2.y + offsetY} stroke={item.color} strokeWidth={item.lineWidth} />
                  <polygon
                    points={`${p1.x},${p1.y} ${p2.x},${p2.y} ${p2.x},${p2.y + offsetY} ${p1.x},${p1.y + offsetY}`}
                    fill={item.fillColor}
                    fillOpacity={item.fillOpacity}
                  />
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2962FF" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            if ((item.tool === 'pitchfork' || item.tool === 'schiff_pitchfork') && p3) {
              const midX = (p2.x + p3.x) / 2;
              const midY = (p2.y + p3.y) / 2;
              const originX = item.tool === 'schiff_pitchfork' ? (p1.x + p2.x) / 2 : p1.x;
              const originY = item.tool === 'schiff_pitchfork' ? (p1.y + p2.y) / 2 : p1.y;
              const slope = midX !== originX ? (midY - originY) / (midX - originX) : 0;
              const w = containerRef.current?.clientWidth || 1200;
              const extDx = w - originX;
              const yMedEnd = originY + slope * extDx;
              const yUpperEnd = p2.y + slope * (w - p2.x);
              const yLowerEnd = p3.y + slope * (w - p3.x);
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={p2.x} y1={p2.y} x2={p3.x} y2={p3.y} stroke={item.color} strokeWidth={1} strokeDasharray="3 3" opacity={0.65} />
                  <line x1={originX} y1={originY} x2={w} y2={yMedEnd} stroke={item.color} strokeWidth={item.lineWidth} />
                  <line x1={p2.x} y1={p2.y} x2={w} y2={yUpperEnd} stroke="#2962FF" strokeWidth={1.2} />
                  <line x1={p3.x} y1={p3.y} x2={w} y2={yLowerEnd} stroke="#2962FF" strokeWidth={1.2} />
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2962FF" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            if (item.tool === 'fib_extension' && p3) {
              const leftX = Math.min(p1.x, p2.x, p3.x);
              const rightX = Math.max(p1.x, p2.x, p3.x, leftX + 120);
              const moveSpan = p2.raw.price - p1.raw.price;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <polyline points={`${p1.x},${p1.y} ${p2.x},${p2.y} ${p3.x},${p3.y}`} fill="none" stroke={item.color} strokeWidth={1} strokeDasharray="3 3" opacity={0.55} />
                  {FIB_EXT_LEVELS.map((lvl) => {
                    const pLvl = p3.raw.price + moveSpan * lvl;
                    const ly = priceToY(pLvl);
                    if (ly === null) return null;
                    const col = lvl === 1.618 || lvl === 1.0 ? '#FF9800' : item.color;
                    return (
                      <g key={lvl}>
                        <line x1={leftX} y1={ly} x2={rightX} y2={ly} stroke={col} strokeWidth={lvl === 1.618 ? 1.5 : 1} />
                        {showChrome && (
                          <text x={leftX + 4} y={ly - 3} fontSize={10} fontFamily="JetBrains Mono, monospace" fill={col}>
                            {lvl} (${formatSymbolPrice(symbol, pLvl)})
                          </text>
                        )}
                      </g>
                    );
                  })}
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2962FF" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            if (['xabcd', 'head_and_shoulders', 'elliott_impulse', 'elliott_correction'].includes(item.tool)) {
              const ptsStr = coords.map((c) => `${c.x},${c.y}`).join(' ');
              const labels =
                item.tool === 'xabcd'
                  ? ['X', 'A', 'B', 'C', 'D']
                  : item.tool === 'head_and_shoulders'
                  ? ['LS', 'NL', 'HEAD', 'NL', 'RS']
                  : item.tool === 'elliott_impulse'
                  ? ['0', '(1)', '(2)', '(3)', '(4)', '(5)']
                  : ['0', '(A)', '(B)', '(C)'];
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  {item.tool === 'xabcd' && coords.length >= 3 && (
                    <polygon points={`${coords[0].x},${coords[0].y} ${coords[1].x},${coords[1].y} ${coords[2].x},${coords[2].y}`} fill={item.fillColor} fillOpacity={0.14} />
                  )}
                  {item.tool === 'xabcd' && coords.length >= 5 && (
                    <polygon points={`${coords[2].x},${coords[2].y} ${coords[3].x},${coords[3].y} ${coords[4].x},${coords[4].y}`} fill={item.fillColor} fillOpacity={0.14} />
                  )}
                  {item.tool === 'head_and_shoulders' && coords.length >= 4 && (
                    <line x1={coords[1].x} y1={coords[1].y} x2={coords[3].x} y2={coords[3].y} stroke="#FF9800" strokeWidth={1.3} strokeDasharray="4 3" />
                  )}
                  <polyline points={ptsStr} fill="none" stroke={item.color} strokeWidth={item.lineWidth} />
                  {showChrome && coords.map((c, idx) => (
                    <g key={idx}>
                      <circle cx={c.x} cy={c.y} r={4} fill="#2962FF" stroke="#FFFFFF" strokeWidth={1.5} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                      <text x={c.x + 6} y={c.y - 6} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill="#2962FF">
                        {labels[idx] || String(idx)}
                      </text>
                    </g>
                  ))}
                </g>
              );
            }

            if (item.tool === 'forecast') {
              const dp = p2.raw.price - p1.raw.price;
              const pct = p1.raw.price !== 0 ? (dp / p1.raw.price) * 100 : 0;
              const col = dp >= 0 ? '#26A69A' : '#EF5350';
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y} stroke={col} strokeWidth={2} markerEnd="url(#qh-arrow-head)" />
                  {showChrome && (
                    <>
                      <rect x={p2.x + 6} y={p2.y - 11} width={155} height={19} rx={4} fill={labelBg} stroke={col} />
                      <text x={p2.x + 12} y={p2.y + 2} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill={col}>
                        Forecast {dp >= 0 ? '+' : ''}{pct.toFixed(2)}%
                      </text>
                      {coords.map((c, idx) => (
                        <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2962FF" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                      ))}
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'date_range' || item.tool === 'price_range' || item.tool === 'date_price_range') {
              const rx = Math.min(p1.x, p2.x);
              const ry = Math.min(p1.y, p2.y);
              const rw = Math.max(6, Math.abs(p2.x - p1.x));
              const rh = Math.max(6, Math.abs(p2.y - p1.y));
              const dp = p2.raw.price - p1.raw.price;
              const pct = p1.raw.price !== 0 ? (dp / p1.raw.price) * 100 : 0;
              const bars = Math.round(Math.abs(p2.raw.time - p1.raw.time) / barSeconds);
              const minsTotal = Math.round((bars * barSeconds) / 60);
              const durLabel = minsTotal >= 1440 ? `${(minsTotal / 1440).toFixed(1)}d` : minsTotal >= 60 ? `${(minsTotal / 60).toFixed(1)}h` : `${minsTotal}m`;
              const col = item.tool === 'date_range' ? '#2962FF' : dp >= 0 ? '#26A69A' : '#EF5350';
              const text =
                item.tool === 'date_range'
                  ? `${bars} bars · ${durLabel}`
                  : item.tool === 'price_range'
                  ? `${dp >= 0 ? '+' : '-'}$${formatSymbolPrice(symbol, Math.abs(dp), false)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`
                  : `${dp >= 0 ? '+' : '-'}$${formatSymbolPrice(symbol, Math.abs(dp), false)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%) · ${bars}b (${durLabel})`;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <rect x={rx} y={ry} width={rw} height={rh} fill={col} fillOpacity={0.14} stroke={col} strokeWidth={1.2} />
                  {showChrome && (
                    <>
                      <rect x={rx} y={ry - 24} width={Math.max(145, text.length * 6.8 + 14)} height={20} rx={4} fill={labelBg} stroke={col} />
                      <text x={rx + 7} y={ry - 10} fontSize={10} fontWeight={700} fontFamily="JetBrains Mono, monospace" fill={col}>
                        {text}
                      </text>
                      {coords.map((c, idx) => (
                        <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2962FF" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                      ))}
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'arc' || item.tool === 'curve') {
              const cx = p3 ? p3.x : (p1.x + p2.x) / 2;
              const cy = p3 ? p3.y : Math.min(p1.y, p2.y) - 40;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <path d={`M ${p1.x} ${p1.y} Q ${cx} ${cy} ${p2.x} ${p2.y}`} fill="none" stroke={item.color} strokeWidth={item.lineWidth} strokeDasharray={dash} />
                  {showChrome && coords.map((c, idx) => (
                    <circle key={idx} cx={c.x} cy={c.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, idx)} />
                  ))}
                </g>
              );
            }

            if (item.tool === 'fib') {
              const leftX = Math.min(p1.x, p2.x);
              const rightX = Math.max(p1.x, p2.x, leftX + 80);
              const pHigh = Math.max(p1.raw.price, p2.raw.price);
              const pLow = Math.min(p1.raw.price, p2.raw.price);
              const span = pHigh - pLow;
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <line x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y} stroke={item.color} strokeWidth={1} strokeDasharray="3 3" opacity={0.5} />
                  {FIB_LEVELS.map((lvl) => {
                    const pLvl = p1.raw.price > p2.raw.price ? pLow + span * lvl : pHigh - span * lvl;
                    const ly = priceToY(pLvl);
                    if (ly === null) return null;
                    const col = lvl === 0.618 || lvl === 0.5 ? '#D97706' : item.color;
                    return (
                      <g key={lvl}>
                        <line x1={leftX} y1={ly} x2={rightX} y2={ly} stroke={col} strokeWidth={lvl === 0.618 ? 1.5 : 1} />
                        {showChrome && (
                          <text x={leftX + 4} y={ly - 3} fontSize={10} fontFamily="JetBrains Mono, monospace" fill={col}>
                            {lvl} (${formatSymbolPrice(symbol, pLvl)})
                          </text>
                        )}
                      </g>
                    );
                  })}
                  {showChrome && (
                    <>
                      <circle cx={p1.x} cy={p1.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 0)} />
                      <circle cx={p2.x} cy={p2.y} r={5} fill="#FFFFFF" stroke="#2563EB" strokeWidth={2} onMouseDown={(e) => startDrag(e, 'point', item, 1)} />
                    </>
                  )}
                </g>
              );
            }

            if (item.tool === 'measure') {
              const rx = Math.min(p1.x, p2.x);
              const ry = Math.min(p1.y, p2.y);
              const rw = Math.max(4, Math.abs(p2.x - p1.x));
              const rh = Math.max(4, Math.abs(p2.y - p1.y));
              const delta = p2.raw.price - p1.raw.price;
              const pct = p1.raw.price !== 0 ? (delta / p1.raw.price) * 100 : 0;
              const bars = Math.round(Math.abs(p2.raw.time - p1.raw.time) / barSeconds);
              const col = delta >= 0 ? '#059669' : '#DC2626';
              return (
                <g key={item.id} style={{ pointerEvents: pointerEvt, cursor: 'move' }} onMouseDown={(e) => startDrag(e, 'body', item)}>
                  <rect x={rx} y={ry} width={rw} height={rh} fill={delta >= 0 ? 'rgba(5,150,105,0.14)' : 'rgba(220,38,38,0.14)'} stroke={col} strokeWidth={1.2} />
                  {showChrome && (
                    <>
                      <rect x={rx} y={ry - 24} width={205} height={20} rx={4} fill={labelBg} stroke={col} />
                      <text x={rx + 6} y={ry - 10} fontSize={10} fontFamily="JetBrains Mono, monospace" fill={col}>
                        {delta >= 0 ? '+' : '-'}${formatSymbolPrice(symbol, Math.abs(delta), false)} ({pct >= 0 ? '+' : ''}{pct.toFixed(2)}%) · {bars} bars
                      </text>
                    </>
                  )}
                </g>
              );
            }

            return null;
          })}
      </svg>

      {/* ── Movable Top-Right Docked Properties Toolbar (below top bar, left of price scale) ── */}
      {selectedItem && !hidden && (() => {
        const cRect = containerRef.current?.getBoundingClientRect();
        const cW = cRect?.width || 900;
        const tbW = toolbarRef.current?.offsetWidth || 480;

        // Dock cleanly in top-right corner of the chart (left of ~78px right price scale)
        const defaultX = Math.max(8, Math.round(cW - tbW - 84));
        const defaultY = 10;

        const resolvedPos = floatingToolbarPos ? clampToolbarPos(floatingToolbarPos.x, floatingToolbarPos.y) : { x: defaultX, y: defaultY };

        return (
        <div
          ref={toolbarRef}
          style={{
            position: 'absolute',
            left: resolvedPos.x,
            top: resolvedPos.y,
            zIndex: 48,
            pointerEvents: 'auto',
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            padding: '5px 8px',
            borderRadius: 8,
            background: labelBg,
            border: `1px solid ${labelBorder}`,
            boxShadow: '0 8px 24px rgba(0,0,0,0.18)',
            fontSize: 11,
            userSelect: 'none',
            touchAction: 'none',
          }}
        >
          {/* Dedicated Left-Edge Pointer Drag Grip (double-click to reset) */}
          <div
            title="Drag anywhere inside chart (double-click to reset)"
            onDoubleClick={(e) => {
              e.stopPropagation();
              setFloatingToolbarPos(null);
              try {
                window.localStorage.removeItem(DRAWING_BAR_STORAGE_KEY);
                window.localStorage.removeItem('qh_toolbar_pos');
              } catch {
                /* ignore */
              }
            }}
            onPointerDown={(e) => {
              e.preventDefault();
              e.stopPropagation();
              e.currentTarget.setPointerCapture(e.pointerId);
              setDraggingToolbar(true);
              toolbarDragRef.current = {
                pointerId: e.pointerId,
                startClientX: e.clientX,
                startClientY: e.clientY,
                startPosX: resolvedPos.x,
                startPosY: resolvedPos.y,
              };
            }}
            onPointerMove={(e) => {
              const drag = toolbarDragRef.current;
              if (!drag || drag.pointerId !== e.pointerId) return;
              const nx = drag.startPosX + (e.clientX - drag.startClientX);
              const ny = drag.startPosY + (e.clientY - drag.startClientY);
              setFloatingToolbarPos(clampToolbarPos(nx, ny));
            }}
            onPointerUp={(e) => {
              const drag = toolbarDragRef.current;
              if (!drag || drag.pointerId !== e.pointerId) return;
              try {
                e.currentTarget.releasePointerCapture(e.pointerId);
              } catch {
                /* ignore */
              }
              const finalPos = clampToolbarPos(
                drag.startPosX + (e.clientX - drag.startClientX),
                drag.startPosY + (e.clientY - drag.startClientY)
              );
              setFloatingToolbarPos(finalPos);
              toolbarDragRef.current = null;
              setDraggingToolbar(false);
              try {
                window.localStorage.setItem(DRAWING_BAR_STORAGE_KEY, JSON.stringify(finalPos));
              } catch {
                /* ignore */
              }
            }}
            onPointerCancel={() => {
              toolbarDragRef.current = null;
              setDraggingToolbar(false);
            }}
            style={{
              cursor: draggingToolbar ? 'grabbing' : 'grab',
              color: '#9CA3AF',
              display: 'inline-flex',
              alignItems: 'center',
              padding: '2px 6px 2px 2px',
              borderRight: `1px solid ${labelBorder}`,
              marginRight: 2,
              touchAction: 'none',
            }}
          >
            <GripVertical size={15} strokeWidth={1.85} />
          </div>

          {/* Stroke Color Swatches */}
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }} title="Stroke Color">
            {COLOR_SWATCHES.slice(0, 5).map((sw) => (
              <button
                key={sw}
                title={`Stroke ${sw}`}
                onClick={() => onUpdateDrawing({ ...selectedItem, color: sw })}
                style={{
                  width: 14,
                  height: 14,
                  borderRadius: '50%',
                  background: sw,
                  border: selectedItem.color === sw ? '2px solid #2563EB' : `1px solid ${labelBorder}`,
                  cursor: 'pointer',
                  padding: 0,
                }}
              />
            ))}
          </div>

          {/* Fill Color + Opacity */}
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, paddingLeft: 4, borderLeft: `1px solid ${labelBorder}` }}>
            <input
              type="color"
              title="Fill Color"
              value={selectedItem.fillColor.startsWith('#') ? selectedItem.fillColor : '#2563EB'}
              onChange={(e) => onUpdateDrawing({ ...selectedItem, fillColor: e.target.value })}
              style={{ width: 18, height: 18, padding: 0, border: `1px solid ${labelBorder}`, borderRadius: 4, background: 'transparent', cursor: 'pointer' }}
            />
            <input
              type="range"
              min={0.05}
              max={0.6}
              step={0.05}
              value={selectedItem.fillOpacity}
              title={`Fill Opacity (${Math.round(selectedItem.fillOpacity * 100)}%)`}
              onChange={(e) => onUpdateDrawing({ ...selectedItem, fillOpacity: Number(e.target.value) })}
              style={{ width: 44 }}
            />
          </div>

          {/* Width */}
          <select
            value={selectedItem.lineWidth}
            onChange={(e) => onUpdateDrawing({ ...selectedItem, lineWidth: Number(e.target.value) as 1 | 2 | 3 | 4 })}
            style={{ background: 'transparent', color: ink, border: `1px solid ${labelBorder}`, borderRadius: 4, padding: '2px 4px', fontSize: 10 }}
          >
            <option value={1}>1px</option>
            <option value={2}>2px</option>
            <option value={3}>3px</option>
            <option value={4}>4px</option>
          </select>

          {/* Line Style */}
          <select
            value={selectedItem.lineStyle}
            onChange={(e) => onUpdateDrawing({ ...selectedItem, lineStyle: e.target.value as 'solid' | 'dashed' | 'dotted' })}
            style={{ background: 'transparent', color: ink, border: `1px solid ${labelBorder}`, borderRadius: 4, padding: '2px 4px', fontSize: 10 }}
          >
            <option value="solid">Solid</option>
            <option value="dashed">Dashed</option>
            <option value="dotted">Dotted</option>
          </select>

          <button
            title="Settings / Coordinates"
            onClick={() => setSettingsOpenId(selectedItem.id)}
            style={{ background: 'transparent', color: ink, border: 'none', cursor: 'pointer', padding: '3px 5px', display: 'inline-flex', alignItems: 'center' }}
          >
            <Settings size={14} strokeWidth={1.75} />
          </button>
          <button
            title="Create Price Alert"
            onClick={() => onCreateAlert(selectedItem.points[0].price, `${selectedItem.tool} alert`)}
            style={{ background: 'transparent', color: '#D97706', border: 'none', cursor: 'pointer', padding: '3px 5px', display: 'inline-flex', alignItems: 'center' }}
          >
            <Bell size={14} strokeWidth={1.75} />
          </button>
          <button
            title={selectedItem.locked ? 'Unlock' : 'Lock'}
            onClick={() => onUpdateDrawing({ ...selectedItem, locked: !selectedItem.locked })}
            style={{ background: 'transparent', color: ink, border: 'none', cursor: 'pointer', padding: '3px 5px', display: 'inline-flex', alignItems: 'center' }}
          >
            {selectedItem.locked ? <Lock size={14} strokeWidth={1.75} /> : <Unlock size={14} strokeWidth={1.75} />}
          </button>
          <button
            title="Clone (Ctrl+D)"
            onClick={() => onCloneDrawing(selectedItem.id)}
            style={{ background: 'transparent', color: ink, border: 'none', cursor: 'pointer', padding: '3px 5px', display: 'inline-flex', alignItems: 'center' }}
          >
            <Copy size={14} strokeWidth={1.75} />
          </button>
          <button
            title="Delete (Del)"
            onClick={() => onDeleteDrawing(selectedItem.id)}
            style={{ background: 'transparent', color: '#DC2626', border: 'none', cursor: 'pointer', padding: '3px 5px', display: 'inline-flex', alignItems: 'center' }}
          >
            <Trash2 size={14} strokeWidth={1.75} />
          </button>
        </div>
        );
      })()}

      {/* ── Settings / Position Customizer Modal ── */}
      {settingsItem && (
        <div
          style={{
            position: 'absolute',
            top: 64,
            right: 90,
            width: 310,
            zIndex: 45,
            pointerEvents: 'auto',
            background: labelBg,
            border: `1px solid ${labelBorder}`,
            borderRadius: 10,
            padding: 16,
            boxShadow: '0 14px 36px rgba(0,0,0,0.24)',
            color: ink,
            fontSize: 12,
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <strong style={{ fontSize: 13 }}>
              {settingsItem.position ? 'Position Customizer' : `Object Settings (${settingsItem.tool})`}
            </strong>
            <button onClick={() => setSettingsOpenId(null)} style={{ background: 'transparent', color: muted, border: 'none', cursor: 'pointer', display: 'inline-flex', alignItems: 'center' }}>
              <X size={15} strokeWidth={1.75} />
            </button>
          </div>

          {settingsItem.position ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
              {[
                { label: 'Account Size ($)', key: 'accountSize', val: settingsItem.position.accountSize },
                { label: 'Risk %', key: 'riskPct', val: settingsItem.position.riskPct },
                { label: 'Fixed Risk ($)', key: 'fixedRiskUsd', val: settingsItem.position.fixedRiskUsd },
                { label: 'Contract Multiplier', key: 'contractMultiplier', val: settingsItem.position.contractMultiplier },
                { label: 'Entry Price ($)', key: 'entryPrice', val: settingsItem.position.entryPrice },
                { label: 'Stop Price ($)', key: 'stopPrice', val: settingsItem.position.stopPrice },
                { label: 'Target Price ($)', key: 'targetPrice', val: settingsItem.position.targetPrice },
              ].map((fld) => (
                <label key={fld.key} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 11, color: muted }}>{fld.label}</span>
                  <input
                    type="number"
                    step="any"
                    value={fld.val}
                    onChange={(e) => {
                      const num = Number(e.target.value);
                      if (!Number.isFinite(num)) return;
                      onUpdateDrawing({
                        ...settingsItem,
                        position: { ...settingsItem.position!, [fld.key]: num },
                      });
                    }}
                    style={{
                      width: 120,
                      padding: '4px 7px',
                      borderRadius: 5,
                      border: `1px solid ${labelBorder}`,
                      background: 'transparent',
                      color: ink,
                      fontFamily: 'JetBrains Mono, monospace',
                      fontSize: 12,
                    }}
                  />
                </label>
              ))}
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11 }}>
                <input
                  type="checkbox"
                  checked={settingsItem.position.useFixedRisk}
                  onChange={(e) =>
                    onUpdateDrawing({
                      ...settingsItem,
                      position: { ...settingsItem.position!, useFixedRisk: e.target.checked },
                    })
                  }
                />
                Use Fixed Risk ($) instead of Risk %
              </label>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {settingsItem.text !== undefined && (
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={{ fontSize: 11, color: muted }}>Label Text</span>
                  <input
                    type="text"
                    value={settingsItem.text}
                    onChange={(e) => onUpdateDrawing({ ...settingsItem, text: e.target.value })}
                    style={{ padding: '5px 8px', borderRadius: 5, border: `1px solid ${labelBorder}`, background: 'transparent', color: ink }}
                  />
                </label>
              )}
              {settingsItem.points.slice(0, 3).map((pt, idx) => (
                <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                  <label style={{ fontSize: 10, color: muted }}>
                    P{idx + 1} Price
                    <input
                      type="number"
                      step="any"
                      value={pt.price}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (!Number.isFinite(v)) return;
                        const pts = settingsItem.points.map((p, k) => (k === idx ? { ...p, price: v } : p));
                        onUpdateDrawing({ ...settingsItem, points: pts });
                      }}
                      style={{ width: '100%', padding: '4px 6px', borderRadius: 4, border: `1px solid ${labelBorder}`, background: 'transparent', color: ink, fontFamily: 'JetBrains Mono, monospace' }}
                    />
                  </label>
                  <label style={{ fontSize: 10, color: muted }}>
                    P{idx + 1} Unix TS
                    <input
                      type="number"
                      value={pt.time}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        if (!Number.isFinite(v)) return;
                        const pts = settingsItem.points.map((p, k) => (k === idx ? { ...p, time: v } : p));
                        onUpdateDrawing({ ...settingsItem, points: pts });
                      }}
                      style={{ width: '100%', padding: '4px 6px', borderRadius: 4, border: `1px solid ${labelBorder}`, background: 'transparent', color: ink, fontFamily: 'JetBrains Mono, monospace' }}
                    />
                  </label>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
