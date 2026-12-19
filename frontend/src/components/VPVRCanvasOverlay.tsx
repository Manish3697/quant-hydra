'use client';

import React, { useEffect, useRef } from 'react';
import { IChartApi, ISeriesApi, Logical, MouseEventParams, SeriesType } from 'lightweight-charts';
import { formatSymbolPrice } from '../lib/delta';
import { HoveredSignalDetail, HoveredSignalState, mapSmcSignal, SmcShelf } from '../lib/smcSignals';
import {
  Candle,
  CandlestickPatternEvent,
  LuxSessionsData,
  LuxTrendlinesData,
  OrderBlocksIndicatorPayload,
  OverlayPoint,
  RedFolderEvent,
  StrategyOverlays,
  SymbolCode,
  TimesFMConeResponse,
  WhalePsychologyPayload,
} from '../types/trading';

export interface CanvasBadgeMarker {
  id?: string;
  time: number;
  position: 'aboveBar' | 'belowBar';
  color: string;
  text: string;
  price?: number;
  confirmTime?: number;
  detail?: string;
  priority?: number;
}

interface OrderFlowShelf {
  price_low: number;
  price_high: number;
  price_mid: number;
  total_volume: number;
  buy_volume: number;
  sell_volume: number;
  delta: number;
  delta_ratio: number;
  absorption: boolean;
  absorption_side: string;
  role: string;
}

interface OrderFlowSRPayload {
  shelves?: OrderFlowShelf[];
}

interface OrbHitMapPayload {
  capped_targets?: string[];
  targets?: Record<string, { price?: number | null; hit_rate_pct: number; samples: number; capped: boolean }>;
}

interface VPVRBin {
  price_low: number;
  price_high: number;
  price_mid: number;
  volume: number;
  buy_volume: number;
  sell_volume: number;
  in_value_area: boolean;
  is_poc: boolean;
}

interface VPVRPayload {
  poc?: number | null;
  vah?: number | null;
  val?: number | null;
  bins?: VPVRBin[];
}

interface IchimokuPayload {
  senkou_a?: (number | null)[];
  senkou_b?: (number | null)[];
  future_cloud?: { time: number; senkou_a: number | null; senkou_b: number | null }[];
}

interface PivotsPayload {
  latest?: Record<string, number | null>;
}

interface VPVRCanvasOverlayProps {
  symbol?: SymbolCode | string;
  chart: IChartApi | null;
  series: ISeriesApi<SeriesType> | null;
  timestamps: number[];
  candleTimes?: number[];
  candles?: Candle[];
  barSeconds?: number;
  dark?: boolean;
  vpvrData: VPVRPayload | null;
  ichimokuData: IchimokuPayload | null;
  pivotsData: PivotsPayload | null;
  luxTrendlinesData?: LuxTrendlinesData | null;
  luxSessionsData?: LuxSessionsData | null;
  orderflowData?: OrderFlowSRPayload | null;
  orbHitMapData?: OrbHitMapPayload | null;
  timesfmCone?: TimesFMConeResponse | null;
  whalePsychology?: WhalePsychologyPayload | null;
  orderBlocksData?: OrderBlocksIndicatorPayload | null;
  newsEvents?: RedFolderEvent[];
  overlays?: OverlayPoint[];
  strategyOverlays?: StrategyOverlays;
  canvasMarkers?: CanvasBadgeMarker[];
  patternEvents?: CandlestickPatternEvent[];
  showVpvr: boolean;
  showIchimoku: boolean;
  showPivots: boolean;
  showLuxTrendlines?: boolean;
  showLuxSessions?: boolean;
  showOrderflow?: boolean;
  showOrbHitMap?: boolean;
  showTimesfmCone?: boolean;
  showWhaleOverlays?: boolean;
  showOrderBlocks?: boolean;
  showNewsMarkers?: boolean;
  showFvg?: boolean;
  showStrategyOverlays?: boolean;
  showPatterns?: boolean;
  showMitigatedZones?: boolean;
  onHoverSignals?: (state: HoveredSignalState | null) => void;
}

const PIVOT_COLORS: Record<string, string> = {
  p: '#FF9800',
  r1: '#EF5350',
  r2: '#E53935',
  s1: '#26A69A',
  s2: '#00897B',
};

interface AABB {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

interface HoverHitTarget {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  source: 'tag' | 'ray' | 'zone' | 'pattern';
  signals: HoveredSignalDetail[];
  seg?: { x1: number; y1: number; x2: number; y2: number };
}

/**
 * Spatial hash grid over AABB boxes to keep candle-corridor & collision checks O(1) at 60fps.
 */
class CollisionGrid {
  private readonly cellSize: number;
  private readonly boxes: AABB[] = [];
  private readonly buckets = new Map<number, number[]>();

  constructor(cellSize = 24) {
    this.cellSize = cellSize;
  }

  private key(cx: number, cy: number): number {
    return ((cx + 512) << 12) | (cy + 512);
  }

  reset(): void {
    this.boxes.length = 0;
    this.buckets.clear();
  }

  intersects(x: number, y: number, w: number, h: number): boolean {
    const x1 = x;
    const y1 = y;
    const x2 = x + w;
    const y2 = y + h;
    const cs = this.cellSize;
    const cx0 = Math.floor(x1 / cs);
    const cx1 = Math.floor(x2 / cs);
    const cy0 = Math.floor(y1 / cs);
    const cy1 = Math.floor(y2 / cs);

    for (let cx = cx0; cx <= cx1; cx++) {
      for (let cy = cy0; cy <= cy1; cy++) {
        const list = this.buckets.get(this.key(cx, cy));
        if (!list) continue;
        for (let k = 0; k < list.length; k++) {
          const b = this.boxes[list[k]];
          if (x1 < b.x2 && x2 > b.x1 && y1 < b.y2 && y2 > b.y1) {
            return true;
          }
        }
      }
    }
    return false;
  }

  reserve(x: number, y: number, w: number, h: number): void {
    const idx = this.boxes.length;
    const x1 = x;
    const y1 = y;
    const x2 = x + w;
    const y2 = y + h;
    this.boxes.push({ x1, y1, x2, y2 });
    const cs = this.cellSize;
    const cx0 = Math.floor(x1 / cs);
    const cx1 = Math.floor(x2 / cs);
    const cy0 = Math.floor(y1 / cs);
    const cy1 = Math.floor(y2 / cs);

    for (let cx = cx0; cx <= cx1; cx++) {
      for (let cy = cy0; cy <= cy1; cy++) {
        const k = this.key(cx, cy);
        let list = this.buckets.get(k);
        if (!list) {
          list = [];
          this.buckets.set(k, list);
        }
        list.push(idx);
      }
    }
  }
}

function drawRoundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  const rad = Math.min(r, w * 0.5, h * 0.5);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.lineTo(x + w - rad, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
  ctx.lineTo(x + w, y + h - rad);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
  ctx.lineTo(x + rad, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
  ctx.lineTo(x, y + rad);
  ctx.quadraticCurveTo(x, y, x + rad, y);
  ctx.closePath();
}

function truncatePillText(ctx: CanvasRenderingContext2D, text: string, maxTextW: number): string {
  if (ctx.measureText(text).width <= maxTextW) return text;
  let end = text.length - 1;
  while (end > 2 && ctx.measureText(`${text.slice(0, end)}…`).width > maxTextW) {
    end -= 1;
  }
  return `${text.slice(0, Math.max(2, end))}…`;
}

interface RawShelfPillCandidate {
  barIdx: number;
  time: number;
  side: 'above' | 'below';
  shelf: SmcShelf;
  label: string;
  color: string;
  alpha: number;
  priority: number;
  detail: HoveredSignalDetail;
}

interface MergedShelfPill {
  barIdx: number;
  time: number;
  side: 'above' | 'below';
  shelf: SmcShelf;
  label: string;
  color: string;
  alpha: number;
  priority: number;
  details: HoveredSignalDetail[];
}

export default function VPVRCanvasOverlay({
  symbol = 'ETHUSD',
  chart,
  series,
  timestamps,
  candleTimes,
  candles = [],
  barSeconds = 900,
  dark = true,
  vpvrData,
  ichimokuData,
  pivotsData,
  luxTrendlinesData = null,
  luxSessionsData = null,
  orderflowData = null,
  orbHitMapData = null,
  timesfmCone = null,
  whalePsychology = null,
  orderBlocksData = null,
  newsEvents = [],
  overlays = [],
  strategyOverlays,
  canvasMarkers = [],
  patternEvents = [],
  showVpvr,
  showIchimoku,
  showPivots,
  showLuxTrendlines = false,
  showLuxSessions = false,
  showOrderflow = false,
  showOrbHitMap = false,
  showTimesfmCone = true,
  showWhaleOverlays = false,
  showOrderBlocks = false,
  showNewsMarkers = false,
  showFvg = false,
  showStrategyOverlays = false,
  showPatterns = false,
  showMitigatedZones = false,
  onHoverSignals,
}: VPVRCanvasOverlayProps) {
  const bgCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rafRef = useRef<number>(0);

  const barIndexMapRef = useRef<Map<number, number>>(new Map());
  const gridTimesRef = useRef<number[]>([]);
  const stepSecRef = useRef<number>(barSeconds || 900);

  const preindexedFvgsRef = useRef<
    { idx1: number; idx2: number; top: number; bottom: number; bull: boolean; mitigated: boolean }[]
  >([]);

  const candleCorridorGridRef = useRef<CollisionGrid>(new CollisionGrid(24));
  const rightAxisGridRef = useRef<CollisionGrid>(new CollisionGrid(24));
  const hoverHitsRef = useRef<HoverHitTarget[]>([]);
  const signalsByTimeRef = useRef<Map<number, HoveredSignalDetail[]>>(new Map());
  const onHoverSignalsRef = useRef(onHoverSignals);
  onHoverSignalsRef.current = onHoverSignals;
  const lastHoverSigKeyRef = useRef<string>('');
  const lastHoverPtRef = useRef<{ x: number; y: number }>({ x: -999, y: -999 });

  const renderDataRef = useRef({
    symbol,
    dark,
    timestamps,
    candles,
    vpvrData,
    ichimokuData,
    pivotsData,
    luxTrendlinesData,
    luxSessionsData,
    orderflowData,
    orbHitMapData,
    timesfmCone,
    whalePsychology,
    orderBlocksData,
    newsEvents,
    strategyOverlays,
    canvasMarkers,
    patternEvents,
    showVpvr,
    showIchimoku,
    showPivots,
    showLuxTrendlines,
    showLuxSessions,
    showOrderflow,
    showOrbHitMap,
    showTimesfmCone,
    showWhaleOverlays,
    showOrderBlocks,
    showNewsMarkers,
    showFvg,
    showStrategyOverlays,
    showPatterns,
    showMitigatedZones,
  });

  renderDataRef.current = {
    symbol,
    dark,
    timestamps,
    candles,
    vpvrData,
    ichimokuData,
    pivotsData,
    luxTrendlinesData,
    luxSessionsData,
    orderflowData,
    orbHitMapData,
    timesfmCone,
    whalePsychology,
    orderBlocksData,
    newsEvents,
    strategyOverlays,
    canvasMarkers,
    patternEvents,
    showVpvr,
    showIchimoku,
    showPivots,
    showLuxTrendlines,
    showLuxSessions,
    showOrderflow,
    showOrbHitMap,
    showTimesfmCone,
    showWhaleOverlays,
    showOrderBlocks,
    showNewsMarkers,
    showFvg,
    showStrategyOverlays,
    showPatterns,
    showMitigatedZones,
  };

  const timesSignature = `${(candleTimes ?? timestamps).length}:${(candleTimes ?? timestamps)[0] ?? 0}:${(candleTimes ?? timestamps)[(candleTimes ?? timestamps).length - 1] ?? 0}`;
  useEffect(() => {
    const grid = candleTimes && candleTimes.length > 0 ? candleTimes : timestamps;
    gridTimesRef.current = grid;
    const step = Math.max(60, Number(barSeconds) || 900);
    stepSecRef.current = step;
    const m = new Map<number, number>();
    for (let i = 0; i < grid.length; i++) {
      m.set(grid[i], i);
    }
    barIndexMapRef.current = m;
  }, [timesSignature, candleTimes, timestamps, barSeconds]);

  const closedFvgSig = `${overlays.length}:${candles.length}:${candles.length > 1 ? candles[candles.length - 2]?.time ?? 0 : 0}`;
  useEffect(() => {
    const map = barIndexMapRef.current;
    const grid = gridTimesRef.current;
    const step = stepSecRef.current;
    const t0 = grid.length > 0 ? grid[0] : 0;
    const maxTs = grid.length > 0 ? grid[grid.length - 1] : Infinity;
    const maxIdx = grid.length > 0 ? grid.length - 1 : Infinity;
    const closedCount = candles.length > 1 ? candles.length - 1 : candles.length;
    const items: { idx1: number; idx2: number; top: number; bottom: number; bull: boolean; mitigated: boolean }[] = [];

    for (let i = 0; i < overlays.length; i++) {
      const o = overlays[i];
      if (o.time > maxTs) continue;
      if (!(o.bull_fvg || o.bear_fvg) || o.fvg_top === null || o.fvg_bottom === null) continue;
      const hit = map.get(o.time);
      const idx1 = hit !== undefined ? hit : grid.length > 0 ? (o.time - t0) / step : i;
      if (idx1 > maxIdx) continue;
      const bull = Boolean(o.bull_fvg);
      let mitigated = Boolean((o as OverlayPoint & { fvg_mitigated?: boolean }).fvg_mitigated);
      if (!mitigated && closedCount > 0) {
        const startScan = Math.max(0, Math.floor(idx1) + 1);
        for (let k = startScan; k < closedCount; k++) {
          const ck = candles[k];
          if (!ck) continue;
          if (bull ? ck.low <= o.fvg_bottom : ck.high >= o.fvg_top) {
            mitigated = true;
            break;
          }
        }
      }
      items.push({
        idx1,
        idx2: Math.min(maxIdx, idx1 + 16),
        top: o.fvg_top,
        bottom: o.fvg_bottom,
        bull,
        mitigated,
      });
    }
    preindexedFvgsRef.current = items;
  }, [closedFvgSig, overlays, candles]);

  const scheduleDrawRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (!chart || !series) return;

    const drawFrame = () => {
      rafRef.current = 0;
      const bgCanvas = bgCanvasRef.current;
      const canvas = canvasRef.current;
      if (!bgCanvas || !canvas || !chart || !series) return;

      let el: HTMLElement | null = null;
      try {
        el = chart.chartElement();
      } catch {
        return;
      }
      if (!el) return;

      const w = el.clientWidth;
      const h = el.clientHeight;
      if (w < 120 || h < 80) return;

      const dpr = typeof window !== 'undefined' ? Math.max(1, window.devicePixelRatio || 1) : 1;
      const targetW = Math.round(w * dpr);
      const targetH = Math.round(h * dpr);
      if (bgCanvas.width !== targetW || bgCanvas.height !== targetH) {
        bgCanvas.width = targetW;
        bgCanvas.height = targetH;
      }
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }

      const bgCtx = bgCanvas.getContext('2d');
      const ctx = canvas.getContext('2d');
      if (!bgCtx || !ctx) return;
      bgCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      bgCtx.imageSmoothingEnabled = true;
      bgCtx.clearRect(0, 0, w, h);

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.imageSmoothingEnabled = true;
      ctx.clearRect(0, 0, w, h);

      const hoverHits = hoverHitsRef.current;
      hoverHits.length = 0;
      const sigTimeMap = signalsByTimeRef.current;
      sigTimeMap.clear();

      const d = renderDataRef.current;
      const hasMarkers = d.canvasMarkers.length > 0;
      const anyActive =
        d.showVpvr ||
        d.showIchimoku ||
        d.showPivots ||
        d.showLuxTrendlines ||
        d.showLuxSessions ||
        d.showOrderflow ||
        d.showOrbHitMap ||
        d.showTimesfmCone ||
        (d.showWhaleOverlays && !!d.whalePsychology) ||
        (d.showOrderBlocks && !!d.orderBlocksData) ||
        d.showFvg ||
        d.showStrategyOverlays ||
        hasMarkers ||
        (d.showPatterns && d.patternEvents.length > 0) ||
        (d.showNewsMarkers && d.newsEvents.length > 0);
      if (!anyActive) return;

      const ts = chart.timeScale();
      let lr: { from: number; to: number } | null = null;
      try {
        lr = ts.getVisibleLogicalRange();
      } catch {
        return;
      }
      if (!lr) return;

      let priceScaleW = 72;
      try {
        const pw = chart.priceScale('right')?.width();
        if (typeof pw === 'number' && Number.isFinite(pw) && pw > 30) priceScaleW = pw;
      } catch {
        // default fallback width
      }
      const plotRight = Math.max(80, w - priceScaleW);
      const plotBottom = Math.max(40, h - 26);

      const grid = gridTimesRef.current;
      const barMap = barIndexMapRef.current;
      const gridLen = grid.length;
      const step = stepSecRef.current;

      const idxOrigin = Math.max(0, Math.min(Math.max(0, gridLen - 1), Math.floor(lr.from)));
      const tsOpts = ts.options() as { barSpacing?: number };
      const optionBarSpacing =
        typeof tsOpts?.barSpacing === 'number' && Number.isFinite(tsOpts.barSpacing) && tsOpts.barSpacing > 0
          ? tsOpts.barSpacing
          : null;

      let xOrigin: number | null = null;
      let pxPerBar = optionBarSpacing ?? 8;
      try {
        xOrigin = ts.logicalToCoordinate(idxOrigin as Logical);
        const xNext = ts.logicalToCoordinate((idxOrigin + 1) as Logical);
        if (xOrigin !== null && xNext !== null && Number.isFinite(xNext - xOrigin) && xNext !== xOrigin) {
          pxPerBar = xNext - xOrigin;
        }
      } catch {
        return;
      }
      if (xOrigin === null || !Number.isFinite(xOrigin)) return;

      const barSpacing = optionBarSpacing ?? Math.abs(pxPerBar);
      const visFrom = Math.floor(lr.from) - 20;
      const visTo = Math.ceil(lr.to) + 20;

      const timeToIdx = (t: number): number | null => {
        const hit = barMap.get(t);
        if (hit !== undefined) return hit;
        if (gridLen === 0) return null;
        const tFirst = grid[0];
        const tLast = grid[gridLen - 1];
        if (t <= tFirst) return (t - tFirst) / step;
        if (t >= tLast) return gridLen - 1 + (t - tLast) / step;
        let lo = 0;
        let hi = gridLen - 1;
        while (lo <= hi) {
          const mid = (lo + hi) >> 1;
          if (grid[mid] === t) return mid;
          if (grid[mid] < t) lo = mid + 1;
          else hi = mid - 1;
        }
        const iL = Math.max(0, hi);
        const iR = Math.min(gridLen - 1, lo);
        const tL = grid[iL];
        const tR = grid[iR];
        if (tR <= tL) return iL;
        return iL + (t - tL) / (tR - tL);
      };

      const idxToX = (idx: number): number => (xOrigin as number) + (idx - idxOrigin) * pxPerBar;
      const timeToX = (t: number): number | null => {
        const idx = timeToIdx(t);
        return idx !== null ? idxToX(idx) : null;
      };
      const yOf = (px: number | null | undefined): number | null => {
        if (px === null || px === undefined || !Number.isFinite(px)) return null;
        try {
          const y = series.priceToCoordinate(px);
          return y !== null && Number.isFinite(y) ? y : null;
        } catch {
          return null;
        }
      };

      const recordCandleSignal = (t: number | undefined, sig: HoveredSignalDetail) => {
        if (!t || !Number.isFinite(t)) return;
        let list = sigTimeMap.get(t);
        if (!list) {
          list = [];
          sigTimeMap.set(t, list);
        }
        if (!list.some((x) => x.code === sig.code && x.side === sig.side && x.price === sig.price)) {
          list.push(sig);
        }
      };

      const corridorGrid = candleCorridorGridRef.current;
      const rightAxisGrid = rightAxisGridRef.current;
      corridorGrid.reset();
      rightAxisGrid.reset();

      // Seed visible candle wick + body spans into corridorGrid so pills never obstruct candlesticks
      const candlesArr = d.candles;
      const cStart = Math.max(0, visFrom);
      const cEnd = Math.min(candlesArr.length - 1, visTo);
      if (candlesArr.length > 0) {
        const halfBodyW = Math.max(3, barSpacing * 0.45);
        for (let i = cStart; i <= cEnd; i++) {
          const c = candlesArr[i];
          if (!c) continue;
          const cx = idxToX(i);
          if (cx < -halfBodyW || cx > plotRight + halfBodyW) continue;
          const yHigh = yOf(c.high);
          const yLow = yOf(c.low);
          if (yHigh === null || yLow === null) continue;
          const topSpan = Math.min(yHigh, yLow);
          const spanH = Math.max(4, Math.abs(yLow - yHigh));
          corridorGrid.reserve(cx - halfBodyW, topSpan - 6, halfBodyW * 2, spanH + 12);
        }
      }

      const inkColor = d.dark ? '#E5E7EB' : '#111827';
      const pillBgDark = d.dark ? 'rgba(19, 23, 34, 0.92)' : 'rgba(255, 255, 255, 0.95)';
      const pillFont = "600 10px 'JetBrains Mono', monospace";
      const pillPadX = 7;
      const pillPadY = 2;
      const pillH = 14; // 10px font + 2px top + 2px bottom padding
      const pillMaxW = 130;

      const drawStyledPill = (
        px: number,
        py: number,
        pw: number,
        text: string,
        borderClr: string,
        textClr: string,
        alpha = 1.0
      ) => {
        ctx.save();
        ctx.font = pillFont;
        ctx.globalAlpha = alpha;
        ctx.fillStyle = pillBgDark;
        drawRoundRect(ctx, px, py, pw, pillH, 3);
        ctx.fill();
        ctx.strokeStyle = borderClr;
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = textClr;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(text, px + pillPadX, py + pillH * 0.5 + 0.5);
        ctx.restore();
      };

      const drawConnectorToWick = (
        pillCenterX: number,
        pillEdgeY: number,
        anchorX: number,
        wickY: number,
        side: 'above' | 'below',
        color: string,
        alpha: number
      ) => {
        const dotY = side === 'above' ? wickY - 10 : wickY + 10;
        const clampedDotY = Math.max(3, Math.min(plotBottom - 3, dotY));
        const clampedAnchorX = Math.max(4, Math.min(plotRight - 4, anchorX));

        bgCtx.save();
        bgCtx.fillStyle = color;
        bgCtx.globalAlpha = 0.78 * alpha;
        bgCtx.beginPath();
        bgCtx.arc(clampedAnchorX, clampedDotY, 1.0, 0, Math.PI * 2); // 2px anchor dot 10px clear of wick
        bgCtx.fill();

        const validConn =
          side === 'above' ? pillEdgeY <= clampedDotY - 1 : pillEdgeY >= clampedDotY + 1;
        if (validConn) {
          bgCtx.strokeStyle = color;
          bgCtx.globalAlpha = 0.35 * alpha;
          bgCtx.lineWidth = 1;
          bgCtx.setLineDash([1.5, 2.5]);
          bgCtx.beginPath();
          bgCtx.moveTo(pillCenterX, pillEdgeY);
          bgCtx.lineTo(clampedAnchorX, clampedDotY);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
        }
        bgCtx.restore();
      };

      const placeRightPill = (
        desiredX: number,
        trueY: number,
        tw: number
      ): { px: number; py: number } | null => {
        const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
        const px = Math.max(4, Math.min(plotRight - pw - 4, desiredX));
        const baseY = Math.max(4, Math.min(plotBottom - pillH - 4, trueY - pillH * 0.5));
        const stepY = pillH + 5;
        const offsets = [0, -stepY, stepY, -stepY * 2, stepY * 2, -stepY * 3, stepY * 3, -stepY * 4, stepY * 4];
        for (let k = 0; k < offsets.length; k++) {
          const candY = baseY + offsets[k];
          if (candY < 4 || candY + pillH > plotBottom - 4) continue;
          if (!rightAxisGrid.intersects(px - 3, candY - 2, pw + 6, pillH + 4)) {
            rightAxisGrid.reserve(px - 3, candY - 2, pw + 6, pillH + 4);
            corridorGrid.reserve(px - 3, candY - 2, pw + 6, pillH + 4);
            return { px, py: candY };
          }
        }
        return null;
      };

      const placeZoneCornerPill = (
        desiredX: number,
        desiredY: number,
        tw: number
      ): { lx: number; ly: number } | null => {
        const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
        const lx = Math.max(4, Math.min(plotRight - pw - 4, desiredX));
        const stepY = pillH + 5;
        for (let k = 0; k < 4; k++) {
          const ly = desiredY + k * stepY;
          if (ly < 4 || ly + pillH > plotBottom - 4) continue;
          if (
            !corridorGrid.intersects(lx - 2, ly - 2, pw + 4, pillH + 4) &&
            !rightAxisGrid.intersects(lx - 2, ly - 2, pw + 4, pillH + 4)
          ) {
            corridorGrid.reserve(lx - 2, ly - 2, pw + 4, pillH + 4);
            rightAxisGrid.reserve(lx - 2, ly - 2, pw + 4, pillH + 4);
            return { lx, ly };
          }
        }
        return null;
      };

      bgCtx.save();
      bgCtx.beginPath();
      bgCtx.rect(0, 0, plotRight, plotBottom);
      bgCtx.clip();

      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, plotRight, plotBottom);
      ctx.clip();

      ctx.font = pillFont;

      // 1. LuxAlgo Sessions Boxes
      if (d.showLuxSessions && d.luxSessionsData?.sessions) {
        const sessions = d.luxSessionsData.sessions;
        const showMid = Boolean(d.luxSessionsData.show_midpoints);
        for (let i = 0; i < sessions.length; i++) {
          const sb = sessions[i];
          const i1 = timeToIdx(sb.t_start);
          const i2 = timeToIdx(sb.t_end);
          if (i1 === null || i2 === null) continue;
          if (Math.max(i1, i2) < visFrom || Math.min(i1, i2) > visTo) continue;

          const yTop = yOf(sb.high);
          const yBot = yOf(sb.low);
          if (yTop === null || yBot === null) continue;
          const x1 = idxToX(i1);
          const x2 = idxToX(i2);
          const leftX = Math.max(0, Math.min(x1, x2));
          const rightX = Math.min(plotRight, Math.max(x1, x2));
          const boxW = Math.max(4, rightX - leftX);
          if (rightX <= 0 || leftX >= plotRight) continue;
          const topY = Math.min(yTop, yBot);
          const boxH = Math.max(2, Math.abs(yBot - yTop));

          bgCtx.save();
          bgCtx.fillStyle = sb.color;
          bgCtx.fillRect(leftX, topY, boxW, boxH);
          bgCtx.strokeStyle = sb.border_color;
          bgCtx.lineWidth = 0.9;
          bgCtx.globalAlpha = 0.35;
          if (!sb.active) bgCtx.setLineDash([4, 3]);
          bgCtx.strokeRect(leftX, topY, boxW, boxH);

          bgCtx.setLineDash([]);
          bgCtx.globalAlpha = 0.65;
          bgCtx.lineWidth = 1;
          bgCtx.beginPath();
          bgCtx.moveTo(leftX, yTop);
          bgCtx.lineTo(rightX, yTop);
          bgCtx.moveTo(leftX, yBot);
          bgCtx.lineTo(rightX, yBot);
          bgCtx.stroke();

          if (showMid) {
            const yMid = yOf(sb.mid);
            if (yMid !== null) {
              bgCtx.globalAlpha = 0.45;
              bgCtx.lineWidth = 0.9;
              bgCtx.setLineDash([2, 3]);
              bgCtx.beginPath();
              bgCtx.moveTo(leftX, yMid);
              bgCtx.lineTo(rightX, yMid);
              bgCtx.stroke();
              bgCtx.setLineDash([]);
            }
          }
          bgCtx.restore();

          if (boxW >= 42) {
            const txt = truncatePillText(ctx, sb.name, pillMaxW - pillPadX * 2);
            const tw = ctx.measureText(txt).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const placedLbl = placeZoneCornerPill(leftX + 4, Math.max(4, topY + 3), tw);
            if (placedLbl) {
              drawStyledPill(placedLbl.lx, placedLbl.ly, pw, txt, sb.border_color, sb.border_color, 0.9);
            }
          }
        }
      }

      // 2. Fair Value Gaps (Under candles)
      if (d.showFvg && preindexedFvgsRef.current.length > 0) {
        const fvgs = preindexedFvgsRef.current;
        for (let i = 0; i < fvgs.length; i++) {
          const fvg = fvgs[i];
          if (fvg.mitigated && !d.showMitigatedZones) continue;
          if (fvg.idx2 < visFrom || fvg.idx1 > visTo) continue;
          const yTop = yOf(fvg.top);
          const yBot = yOf(fvg.bottom);
          if (yTop === null || yBot === null) continue;
          const x1 = idxToX(fvg.idx1);
          const x2 = idxToX(fvg.idx2);
          const bw = Math.max(10, x2 - x1);
          const topY = Math.min(yTop, yBot);
          const bh = Math.max(2, Math.abs(yBot - yTop));
          bgCtx.save();
          bgCtx.fillStyle = fvg.mitigated
            ? 'rgba(148, 163, 184, 0.08)'
            : fvg.bull
              ? 'rgba(5, 150, 105, 0.12)'
              : 'rgba(220, 38, 38, 0.12)';
          bgCtx.strokeStyle = fvg.mitigated
            ? 'rgba(148, 163, 184, 0.32)'
            : fvg.bull
              ? 'rgba(5, 150, 105, 0.38)'
              : 'rgba(220, 38, 38, 0.38)';
          bgCtx.lineWidth = 0.75;
          if (fvg.mitigated) bgCtx.setLineDash([3, 3]);
          bgCtx.fillRect(x1, topY, bw, bh);
          bgCtx.strokeRect(x1, topY, bw, bh);
          bgCtx.restore();
        }
      }

      // 3. Collect Shelf Pill Candidates & Draw Horizontal Level Rays Under Candles (1.0 active, 0.65 swept)
      const shelfCandidates: RawShelfPillCandidate[] = [];
      const levelDedup = new Set<string>();
      const maxGridTs = gridLen > 0 ? grid[gridLen - 1] : Infinity;
      const maxGridIdx = gridLen > 0 ? gridLen - 1 : Infinity;

      const addLevelWithRayAndPill = (spec: {
        id: string;
        code: 'EQH' | 'EQL' | 'INDUCEMENT' | 'Protected High' | 'Protected Low' | 'RP High' | 'RP Low';
        pillLabel: string;
        fullName: string;
        detail: string;
        side: 'BULLISH' | 'BEARISH';
        isBearHigh: boolean;
        price: number;
        t1: number;
        pillTime: number;
        t2: number;
        confirmedIdx?: number;
        confirmTime?: number;
        swept: boolean;
        sweptTime?: number | null;
        color: string;
        priority: number;
      }) => {
        if (!Number.isFinite(spec.price) || !Number.isFinite(spec.t1) || spec.t1 > maxGridTs) return;
        const dKey = `${spec.code}:${Math.round(spec.price * 100)}:${spec.t1}`;
        if (levelDedup.has(dKey)) return;
        levelDedup.add(dKey);

        const i1 = timeToIdx(spec.t1);
        if (i1 === null) return;
        const startIdx = Math.max(0, Math.round(i1));
        const checkAfterIdx = Math.max(
          startIdx,
          Math.round(spec.confirmedIdx ?? timeToIdx(spec.confirmTime || spec.t2 || spec.t1) ?? startIdx)
        );

        let isSwept = spec.swept;
        let sweepBarIdx: number = spec.sweptTime ? Math.round(timeToIdx(spec.sweptTime) ?? maxGridIdx) : maxGridIdx;
        if (!isSwept && candlesArr.length > 0) {
          const endScan = Math.min(candlesArr.length - 1, maxGridIdx);
          for (let k = checkAfterIdx + 1; k <= endScan; k++) {
            const bar = candlesArr[k];
            if (!bar) continue;
            if (spec.isBearHigh ? bar.high > spec.price : bar.low < spec.price) {
              isSwept = true;
              sweepBarIdx = k;
              break;
            }
          }
        } else if (isSwept && spec.sweptTime == null && spec.t2 > spec.t1) {
          sweepBarIdx = Math.round(timeToIdx(spec.t2) ?? maxGridIdx);
        }

        const endIdx = isSwept ? Math.min(maxGridIdx, Math.max(startIdx + 1, sweepBarIdx)) : maxGridIdx;
        const pillAlpha = isSwept ? 0.65 : 1.0;

        const sigDetail: HoveredSignalDetail = {
          id: spec.id,
          code: spec.code,
          fullName: spec.fullName,
          detail: `${spec.detail} · ${isSwept ? 'Swept' : 'Active'}`,
          category: 'level',
          side: spec.side,
          color: spec.color,
          price: spec.price,
          time: spec.pillTime,
          originTime: spec.t1,
          swept: isSwept,
        };
        // Only tag candle-anchored structures (Protected High/Low, Inducement) onto the origin bar column;
        // pure horizontal levels (EQH, EQL) trigger strictly by +-8px Y proximity or direct pill hover.
        if (
          spec.code === 'Protected High' ||
          spec.code === 'Protected Low' ||
          spec.code === 'INDUCEMENT' ||
          spec.code === 'RP High' ||
          spec.code === 'RP Low'
        ) {
          recordCandleSignal(spec.pillTime, sigDetail);
        }

        // Draw horizontal dashed liquidity/structure line under candles
        if (endIdx >= visFrom && i1 <= visTo) {
          const y = yOf(spec.price);
          if (y !== null && y >= 4 && y <= plotBottom - 4) {
            const x1 = Math.max(0, idxToX(i1));
            const x2 = Math.min(plotRight - 4, Math.max(x1 + 14, idxToX(endIdx)));
            bgCtx.save();
            bgCtx.strokeStyle = spec.color;
            bgCtx.globalAlpha = isSwept ? 0.42 : 0.85;
            bgCtx.lineWidth = isSwept ? 0.9 : 1.15;
            bgCtx.setLineDash([4, 4]);
            bgCtx.beginPath();
            bgCtx.moveTo(x1, y);
            bgCtx.lineTo(x2, y);
            bgCtx.stroke();
            bgCtx.setLineDash([]);
            bgCtx.restore();

            hoverHits.push({
              x1,
              y1: y - 8,
              x2,
              y2: y + 8,
              source: 'ray',
              signals: [sigDetail],
              seg: { x1, y1: y, x2, y2: y },
            });
          }
        }

        // Queue styled pill badge on Outer Shelf; if origin scrolled off left while ray stays visible, clamp anchor onto visible ray span
        const rawPillIdx = timeToIdx(spec.pillTime);
        if (rawPillIdx !== null && endIdx >= visFrom && rawPillIdx <= visTo) {
          const visAnchorIdx =
            rawPillIdx < visFrom
              ? Math.min(endIdx, Math.max(Math.max(0, Math.floor(lr.from) + 2), Math.round(rawPillIdx)))
              : Math.round(rawPillIdx);
          const safeBarIdx = Math.max(0, Math.min(candlesArr.length - 1, visAnchorIdx));
          shelfCandidates.push({
            barIdx: safeBarIdx,
            time: candlesArr[safeBarIdx]?.time ?? spec.pillTime,
            side: spec.isBearHigh ? 'above' : 'below',
            shelf: 'outer',
            label: spec.pillLabel,
            color: spec.color,
            alpha: pillAlpha,
            priority: spec.priority,
            detail: sigDetail,
          });
        }
      };

      if (d.showWhaleOverlays && d.whalePsychology) {
        const liqLines = d.whalePsychology.liquidity_lines || [];
        for (let i = 0; i < liqLines.length; i++) {
          const ln = liqLines[i];
          const isEqh = ln.kind !== 'EQL';
          const code = isEqh ? 'EQH' : 'EQL';
          const formattedPx = formatSymbolPrice(d.symbol, ln.price, false);
          addLevelWithRayAndPill({
            id: ln.id || `wp_${code}_${ln.t1}`,
            code,
            pillLabel: `$$$ ${code} ${formattedPx}`,
            fullName: isEqh ? 'Equal Highs Liquidity' : 'Equal Lows Liquidity',
            detail: ln.detail || (isEqh ? 'Equal Highs (<= 0.15*ATR(14))' : 'Equal Lows (<= 0.15*ATR(14))'),
            side: isEqh ? 'BEARISH' : 'BULLISH',
            isBearHigh: isEqh,
            price: ln.price,
            t1: ln.t1,
            pillTime: ln.pivot2_time ?? ln.t1,
            t2: ln.t2,
            confirmedIdx: ln.confirmed_idx,
            swept: Boolean(ln.swept),
            sweptTime: ln.swept_time ?? null,
            color: isEqh ? '#EF5350' : '#26A69A',
            priority: 0,
          });
        }

        const idmLevels = d.whalePsychology.inducement_levels || [];
        for (let i = 0; i < idmLevels.length; i++) {
          const il = idmLevels[i];
          const isBear = String(il.side).toUpperCase() === 'BEARISH';
          const fallbackT1 = gridLen > 0 ? grid[Math.max(0, gridLen - 16)] : 0;
          const t1Val = il.t1 ?? fallbackT1;
          addLevelWithRayAndPill({
            id: il.id || `idm_${il.side}_${t1Val}`,
            code: 'INDUCEMENT',
            pillLabel: 'INDUCEMENT',
            fullName: 'Internal Inducement',
            detail: il.detail || il.label || (isBear ? 'Internal Bearish Inducement' : 'Internal Bullish Inducement'),
            side: isBear ? 'BEARISH' : 'BULLISH',
            isBearHigh: isBear,
            price: il.price,
            t1: t1Val,
            pillTime: t1Val,
            t2: il.t2 ?? maxGridTs,
            confirmedIdx: il.confirmed_idx,
            swept: Boolean(il.swept),
            sweptTime: il.swept_time ?? null,
            color: '#F59E0B',
            priority: 0,
          });
        }
      }

      // Extract Protected High / Protected Low markers into level rays + Outer Shelf pills
      const remainingCanvasMarkers: CanvasBadgeMarker[] = [];
      for (let i = 0; i < d.canvasMarkers.length; i++) {
        const m = d.canvasMarkers[i];
        const mapped = mapSmcSignal(m.text, undefined, m.detail);
        if (mapped.suppressLabel) continue;
        if (mapped.code === 'RP High' || mapped.code === 'RP Low') {
          const hasMatchingRay = (d.strategyOverlays?.lines || []).some(
            (ln) => ln.label === mapped.code && ln.p1?.time === m.time
          );
          if (hasMatchingRay) continue;
        }
        if (
          mapped.code === 'Protected High' ||
          mapped.code === 'Protected Low' ||
          mapped.code === 'INDUCEMENT' ||
          mapped.code === 'RP High' ||
          mapped.code === 'RP Low'
        ) {
          const mi = timeToIdx(m.time);
          const bar = mi !== null && Math.round(mi) >= 0 && Math.round(mi) < candlesArr.length ? candlesArr[Math.round(mi)] : null;
          const isBearHigh = mapped.code === 'Protected High' || mapped.code === 'RP High' || m.position === 'aboveBar';
          const lvlPrice =
            m.price !== undefined && Number.isFinite(m.price)
              ? m.price
              : bar
                ? isBearHigh
                  ? bar.high
                  : bar.low
                : NaN;
          if (Number.isFinite(lvlPrice)) {
            const confIdx = m.confirmTime ? timeToIdx(m.confirmTime) : mi;
            addLevelWithRayAndPill({
              id: m.id || `${mapped.code}_${m.time}`,
              code: mapped.code as 'Protected High' | 'Protected Low' | 'INDUCEMENT' | 'RP High' | 'RP Low',
              pillLabel: mapped.label,
              fullName: mapped.fullName,
              detail: m.detail || mapped.detail,
              side: isBearHigh ? 'BEARISH' : 'BULLISH',
              isBearHigh,
              price: lvlPrice,
              t1: m.time,
              pillTime: m.time,
              t2: maxGridTs,
              confirmedIdx: confIdx !== null ? Math.round(confIdx) : undefined,
              confirmTime: m.confirmTime,
              swept: false,
              color: m.color,
              priority: 0,
            });
            continue;
          }
        }
        remainingCanvasMarkers.push(m);
      }

      // 4. Strategy Zones & Trendlines
      if (d.showStrategyOverlays && d.strategyOverlays) {
        const sZones = d.strategyOverlays.zones || [];
        for (let i = 0; i < sZones.length; i++) {
          const z = sZones[i];
          const isMit = Boolean(z.mitigated) || (z.label || '').includes('[Mitigated]');
          if (isMit && !d.showMitigatedZones) continue;
          const i1 = timeToIdx(z.t1);
          const i2 = timeToIdx(z.t2);
          if (i1 === null || i2 === null) continue;
          if (Math.max(i1, i2) < visFrom || Math.min(i1, i2) > visTo) continue;
          const y1 = yOf(z.top);
          const y2 = yOf(z.bottom);
          if (y1 === null || y2 === null) continue;
          const x1 = idxToX(i1);
          const x2 = idxToX(i2);
          const lx = Math.min(x1, x2);
          const topY = Math.min(y1, y2);
          const zw = Math.max(8, Math.abs(x2 - x1));
          const zh = Math.max(4, Math.abs(y2 - y1));

          bgCtx.save();
          bgCtx.fillStyle = isMit ? 'rgba(148, 163, 184, 0.10)' : z.color;
          bgCtx.strokeStyle = isMit ? 'rgba(148, 163, 184, 0.40)' : z.color.replace(/0\.\d+\)/, '0.45)');
          bgCtx.lineWidth = z.tier === 'EXTREME_ORIGIN' ? 1.2 : 0.8;
          if (isMit) bgCtx.setLineDash([4, 3]);
          bgCtx.fillRect(lx, topY, zw, zh);
          bgCtx.strokeRect(lx, topY, zw, zh);
          bgCtx.restore();

          const zoneMapped = mapSmcSignal(z.label || 'Zone');
          const zoneDetail: HoveredSignalDetail = {
            id: `zone_${z.id || i}`,
            code: zoneMapped.code,
            fullName: zoneMapped.fullName,
            detail: `${zoneMapped.detail} ($${formatSymbolPrice(d.symbol, z.bottom, false)}–$${formatSymbolPrice(d.symbol, z.top, false)})`,
            category: 'zone',
            side: (z.label || '').toUpperCase().includes('SUPPLY') || (z.label || '').toUpperCase().includes('BEAR') ? 'BEARISH' : 'BULLISH',
            color: inkColor,
            price: (z.top + z.bottom) * 0.5,
            priceRange: [Math.min(z.bottom, z.top), Math.max(z.bottom, z.top)],
            time: z.t1,
            originTime: z.t1,
            swept: isMit,
            isZone: true,
          };
          hoverHits.push({
            x1: lx,
            y1: topY,
            x2: lx + zw,
            y2: topY + zh,
            source: 'zone',
            signals: [zoneDetail],
          });

          if (z.label) {
            const mapped = zoneMapped;
            if (!mapped.suppressLabel) {
              const txt = truncatePillText(ctx, mapped.label, pillMaxW - pillPadX * 2);
              const tw = ctx.measureText(txt).width;
              const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
              const placedLbl = placeZoneCornerPill(Math.max(4, lx + 4), topY + 3, tw);
              if (placedLbl) {
                const clr = isMit ? (d.dark ? '#9CA3AF' : '#64748B') : inkColor;
                drawStyledPill(placedLbl.lx, placedLbl.ly, pw, txt, clr, clr, isMit ? 0.65 : 0.92);
                hoverHits.push({
                  x1: placedLbl.lx - 2,
                  y1: placedLbl.ly - 2,
                  x2: placedLbl.lx + pw + 2,
                  y2: placedLbl.ly + pillH + 2,
                  source: 'tag',
                  signals: [zoneDetail],
                });
              }
            }
          }
        }

        const sLines = d.strategyOverlays.lines || [];
        for (let i = 0; i < sLines.length; i++) {
          const ln = sLines[i];
          const mapped = mapSmcSignal(ln.label, undefined, ln.detail);
          if (mapped.suppressLabel) continue;
          if (
            mapped.code === 'EQH' ||
            mapped.code === 'EQL' ||
            mapped.code === 'INDUCEMENT' ||
            mapped.code === 'Protected High' ||
            mapped.code === 'Protected Low' ||
            mapped.code === 'RP High' ||
            mapped.code === 'RP Low'
          ) {
            const isBearHigh = mapped.code === 'EQH' || mapped.code === 'Protected High' || mapped.code === 'RP High';
            const formattedPx = formatSymbolPrice(d.symbol, ln.p2.price, false);
            addLevelWithRayAndPill({
              id: ln.id || `stln_${mapped.code}_${ln.p1.time}`,
              code: mapped.code as 'EQH' | 'EQL' | 'INDUCEMENT' | 'Protected High' | 'Protected Low' | 'RP High' | 'RP Low',
              pillLabel:
                mapped.code === 'EQH' || mapped.code === 'EQL'
                  ? `$$$ ${mapped.code} ${formattedPx}`
                  : mapped.label,
              fullName: mapped.fullName,
              detail: ln.detail || mapped.detail,
              side: isBearHigh ? 'BEARISH' : 'BULLISH',
              isBearHigh,
              price: ln.p2.price,
              t1: ln.p1.time,
              pillTime: ln.p1.time,
              t2: ln.p2.time,
              swept: Boolean(ln.swept),
              color: ln.color,
              priority: 1,
            });
            continue;
          }

          const i1 = timeToIdx(ln.p1.time);
          const i2 = timeToIdx(ln.p2.time);
          if (i1 === null || i2 === null) continue;
          if (Math.max(i1, i2) < visFrom || Math.min(i1, i2) > visTo) continue;
          const y1 = yOf(ln.p1.price);
          const y2 = yOf(ln.p2.price);
          if (y1 === null || y2 === null) continue;
          const x1 = idxToX(i1);
          const x2 = idxToX(i2);

          bgCtx.save();
          bgCtx.strokeStyle = ln.color;
          bgCtx.lineWidth = 1.3;
          bgCtx.globalAlpha = 0.82;
          if (ln.style === 'dashed') bgCtx.setLineDash([5, 4]);
          bgCtx.beginPath();
          bgCtx.moveTo(x1, y1);
          bgCtx.lineTo(x2, y2);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();

          const sigDetail: HoveredSignalDetail = {
            id: ln.id || `ln_${i}_${ln.p1.time}`,
            code: mapped.code,
            fullName: mapped.fullName,
            detail: `${ln.detail || mapped.detail} @ $${formatSymbolPrice(d.symbol, ln.p2.price, false)}`,
            category: 'level',
            side: ln.color === '#EF5350' || ln.color === '#DC2626' || ln.color === '#F43F5E' ? 'BEARISH' : 'BULLISH',
            color: ln.color,
            price: ln.p2.price,
            time: ln.p2.time,
            originTime: ln.p1.time,
          };

          if (ln.label) {
            const txt = truncatePillText(ctx, mapped.label, pillMaxW - pillPadX * 2);
            const tw = ctx.measureText(txt).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const isDiagonalTl = ln.label.startsWith('QHS UTL') || ln.label.startsWith('QHS LTL');
            const isRightLabel =
              ln.label.includes('EQ') ||
              ln.label.startsWith('TP1') ||
              ln.label.startsWith('TP2') ||
              ln.label.startsWith('QHS SL') ||
              x2 >= plotRight - 84;
            if (isDiagonalTl) {
              if (y2 > 10 && y2 < plotBottom - 10 && ln.style !== 'dashed') {
                const placed = placeRightPill(Math.max(4, x2 + 4), y2, tw);
                if (placed) {
                  drawStyledPill(placed.px, placed.py, pw, txt, ln.color, ln.color, 0.95);
                  hoverHits.push({
                    x1: placed.px - 2,
                    y1: placed.py - 2,
                    x2: placed.px + pw + 2,
                    y2: placed.py + pillH + 2,
                    source: 'tag',
                    signals: [sigDetail],
                  });
                }
              }
            } else if (isRightLabel) {
              const placed = placeRightPill(plotRight - pw - 6, y2, tw);
              if (placed) {
                drawStyledPill(placed.px, placed.py, pw, txt, ln.color, ln.color, 1.0);
                hoverHits.push({
                  x1: placed.px - 2,
                  y1: placed.py - 2,
                  x2: placed.px + pw + 2,
                  y2: placed.py + pillH + 2,
                  source: 'tag',
                  signals: [sigDetail],
                });
              }
            } else {
              const midX = Math.max(4, Math.min(plotRight - pw - 4, (x1 + x2) * 0.5 - pw * 0.5));
              const py = Math.max(4, Math.min(plotBottom - pillH - 4, y2 - pillH - 4));
              if (
                !corridorGrid.intersects(midX - 2, py - 2, pw + 4, pillH + 4) &&
                !rightAxisGrid.intersects(midX - 2, py - 2, pw + 4, pillH + 4)
              ) {
                corridorGrid.reserve(midX - 2, py - 2, pw + 4, pillH + 4);
                rightAxisGrid.reserve(midX - 2, py - 2, pw + 4, pillH + 4);
                drawStyledPill(midX, py, pw, txt, ln.color, ln.color, 0.95);
                hoverHits.push({
                  x1: midX - 2,
                  y1: py - 2,
                  x2: midX + pw + 2,
                  y2: py + pillH + 2,
                  source: 'tag',
                  signals: [sigDetail],
                });
              }
            }
          }
          const segLeft = Math.min(x1, x2);
          const segRight = Math.max(x1, x2);
          hoverHits.push({
            x1: segLeft,
            y1: Math.min(y1, y2) - 8,
            x2: segRight,
            y2: Math.max(y1, y2) + 8,
            source: 'ray',
            signals: [sigDetail],
            seg: x1 <= x2 ? { x1, y1, x2, y2 } : { x1: x2, y1: y2, x2: x1, y2: y1 },
          });
        }
      }

      // 5. Ichimoku Cloud Shading
      if (d.showIchimoku && d.ichimokuData && d.timestamps.length > 1) {
        const sa = d.ichimokuData.senkou_a || [];
        const sb = d.ichimokuData.senkou_b || [];
        const maxLen = Math.min(d.timestamps.length, sa.length, sb.length);
        const startI = Math.max(0, visFrom);
        const endI = Math.min(maxLen - 1, visTo);
        const pts: { x: number; ya: number; yb: number; bull: boolean }[] = [];

        for (let i = startI; i <= endI; i++) {
          const a = sa[i];
          const b = sb[i];
          if (a === null || a === undefined || b === null || b === undefined) continue;
          const x = timeToX(d.timestamps[i]);
          const ya = yOf(a);
          const yb = yOf(b);
          if (x !== null && ya !== null && yb !== null) {
            pts.push({ x, ya, yb, bull: a >= b });
          }
        }
        const fut = d.ichimokuData.future_cloud || [];
        for (let i = 0; i < fut.length; i++) {
          const f = fut[i];
          if (f.senkou_a === null || f.senkou_b === null) continue;
          const fi = timeToIdx(f.time);
          if (fi === null || fi < visFrom || fi > visTo) continue;
          const ya = yOf(f.senkou_a);
          const yb = yOf(f.senkou_b);
          if (ya !== null && yb !== null) {
            pts.push({ x: idxToX(fi), ya, yb, bull: f.senkou_a >= f.senkou_b });
          }
        }
        for (let i = 0; i < pts.length - 1; i++) {
          const p1 = pts[i];
          const p2 = pts[i + 1];
          bgCtx.fillStyle = p2.bull ? 'rgba(38, 166, 154, 0.14)' : 'rgba(239, 83, 80, 0.14)';
          bgCtx.beginPath();
          bgCtx.moveTo(p1.x, p1.ya);
          bgCtx.lineTo(p2.x, p2.ya);
          bgCtx.lineTo(p2.x, p2.yb);
          bgCtx.lineTo(p1.x, p1.yb);
          bgCtx.closePath();
          bgCtx.fill();
        }
      }

      // 6. LuxAlgo Trendlines (UTL/LTL pills + Break pills into Shelf Candidates)
      if (d.showLuxTrendlines && d.luxTrendlinesData) {
        const segs = d.luxTrendlinesData.segments || [];
        let activeUpperId: string | null = null;
        let activeLowerId: string | null = null;
        for (let i = segs.length - 1; i >= 0; i--) {
          if (!activeUpperId && segs[i].side === 'UPPER' && !segs[i].broken) activeUpperId = segs[i].id;
          if (!activeLowerId && segs[i].side === 'LOWER' && !segs[i].broken) activeLowerId = segs[i].id;
        }
        if (!activeUpperId) {
          for (let i = segs.length - 1; i >= 0; i--) {
            if (segs[i].side === 'UPPER') {
              activeUpperId = segs[i].id;
              break;
            }
          }
        }
        if (!activeLowerId) {
          for (let i = segs.length - 1; i >= 0; i--) {
            if (segs[i].side === 'LOWER') {
              activeLowerId = segs[i].id;
              break;
            }
          }
        }

        for (let i = 0; i < segs.length; i++) {
          const seg = segs[i];
          const i1 = timeToIdx(seg.t1);
          const i2 = timeToIdx(seg.t2);
          if (i1 === null || i2 === null) continue;
          if (Math.max(i1, i2) < visFrom || Math.min(i1, i2) > visTo) continue;
          const y1 = yOf(seg.p1);
          const y2 = yOf(seg.p2);
          if (y1 === null || y2 === null) continue;
          const x1 = idxToX(i1);
          const x2 = idxToX(i2);
          const clr = seg.side === 'UPPER' ? '#26A69A' : '#EF5350';
          const isActive = seg.id === activeUpperId || seg.id === activeLowerId;

          bgCtx.save();
          bgCtx.strokeStyle = clr;
          bgCtx.lineWidth = isActive ? 1.8 : 1.15;
          bgCtx.globalAlpha = isActive ? 0.92 : 0.48;
          if (seg.broken && !isActive) bgCtx.setLineDash([4, 4]);
          bgCtx.beginPath();
          bgCtx.moveTo(x1, y1);
          bgCtx.lineTo(x2, y2);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();

          const tlLineDetail: HoveredSignalDetail = {
            id: `tl_${seg.id}`,
            code: seg.side === 'UPPER' ? 'UTL' : 'LTL',
            fullName: seg.side === 'UPPER' ? 'Upper Trendline' : 'Lower Trendline',
            detail: `${seg.side === 'UPPER' ? 'UTL' : 'LTL'} $${formatSymbolPrice(d.symbol, seg.p2, false)} (${seg.broken ? 'Broken' : 'Active'})`,
            category: 'level',
            side: seg.side === 'UPPER' ? 'BEARISH' : 'BULLISH',
            color: clr,
            price: seg.p2,
            time: seg.t2,
            originTime: seg.t1,
          };
          hoverHits.push({
            x1: Math.min(x1, x2),
            y1: Math.min(y1, y2) - 8,
            x2: Math.max(x1, x2),
            y2: Math.max(y1, y2) + 8,
            source: 'ray',
            signals: [tlLineDetail],
            seg: x1 <= x2 ? { x1, y1, x2, y2 } : { x1: x2, y1: y2, x2: x1, y2: y1 },
          });

          if (isActive && y2 > 10 && y2 < plotBottom - 10 && x2 > 20) {
            const rawTag = `${seg.side === 'UPPER' ? 'UTL' : 'LTL'} ${formatSymbolPrice(d.symbol, seg.p2, false)}`;
            const tag = truncatePillText(ctx, rawTag, pillMaxW - pillPadX * 2);
            const tw = ctx.measureText(tag).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const placed = placeRightPill(Math.max(4, x2 + 4), y2, tw);
            if (placed) {
              drawStyledPill(placed.px, placed.py, pw, tag, clr, clr, 1.0);
              hoverHits.push({
                x1: placed.px - 2,
                y1: placed.py - 2,
                x2: placed.px + pw + 2,
                y2: placed.py + pillH + 2,
                source: 'tag',
                signals: [tlLineDetail],
              });
            }
          }
        }

        const breaks = d.luxTrendlinesData.breaks || [];
        for (let i = 0; i < breaks.length; i++) {
          const br = breaks[i];
          const bi = timeToIdx(br.time);
          if (bi === null || bi < visFrom || bi > visTo) continue;
          const bIdx = Math.max(0, Math.min(candlesArr.length - 1, Math.round(bi)));
          const isBull = br.side === 'BULL_BREAK';
          const accent = isBull ? '#26A69A' : '#EF5350';
          const lbl = br.label || 'B';
          const brDetail: HoveredSignalDetail = {
            id: `luxbrk_${br.time}`,
            code: lbl,
            fullName: isBull ? 'Bullish Trendline Break' : 'Bearish Trendline Break',
            detail: `Break @ $${formatSymbolPrice(d.symbol, br.price, false)}`,
            category: 'structure',
            side: isBull ? 'BULLISH' : 'BEARISH',
            color: accent,
            price: br.price,
            time: br.time,
          };
          recordCandleSignal(br.time, brDetail);
          shelfCandidates.push({
            barIdx: bIdx,
            time: br.time,
            side: isBull ? 'below' : 'above',
            shelf: 'inner',
            label: lbl,
            color: accent,
            alpha: 1.0,
            priority: 3,
            detail: brDetail,
          });
        }
      }

      // 7. Collect Strategy/Entry Markers into Shelf Candidates
      for (let i = 0; i < remainingCanvasMarkers.length; i++) {
        const m = remainingCanvasMarkers[i];
        const mi = timeToIdx(m.time);
        if (mi === null || mi < visFrom || mi > visTo) continue;
        const cIdx = Math.max(0, Math.min(candlesArr.length - 1, Math.round(mi)));
        const mapped = mapSmcSignal(m.text, undefined, m.detail);
        if (mapped.suppressLabel) continue;
        const above = m.position === 'aboveBar';
        const sigDetail: HoveredSignalDetail = {
          id: m.id || `mk_${m.time}_${mapped.code}`,
          code: mapped.code,
          fullName: mapped.fullName,
          detail: m.detail || mapped.detail,
          category: mapped.category,
          side: above ? 'BEARISH' : 'BULLISH',
          color: m.color,
          price: m.price ?? null,
          time: m.time,
        };
        recordCandleSignal(m.time, sigDetail);
        shelfCandidates.push({
          barIdx: cIdx,
          time: m.time,
          side: above ? 'above' : 'below',
          shelf: mapped.shelf,
          label: mapped.label,
          color: m.color,
          alpha: 1.0,
          priority: m.priority ?? (mapped.code === 'FAKEOUT' || mapped.code === 'FAKEOUT SWEEP' ? 0 : 2),
          detail: sigDetail,
        });
      }

      // 8. Collect Whale Single-Bar Trap Events (INDUCEMENT, FAKEOUT, FAKEOUT SWEEP, ABSORB, SWEPT, NEWS DRIFT)
      if (d.showWhaleOverlays && d.whalePsychology) {
        const trapMarkers = d.whalePsychology.trap_markers || [];
        for (let i = 0; i < trapMarkers.length; i++) {
          const tm = trapMarkers[i];
          if (tm.time > maxGridTs) continue;
          const idx = timeToIdx(tm.time);
          if (idx === null || idx < visFrom || idx > visTo) continue;
          const cIdx = Math.max(0, Math.min(candlesArr.length - 1, Math.round(idx)));
          const isBull = tm.side === 'BULLISH' || tm.side === 'LONG';
          const kind = String(tm.kind || '');
          const mapped = mapSmcSignal(tm.label || kind, kind, tm.detail);
          if (mapped.suppressLabel) continue;

          const accent =
            kind === 'INDUCEMENT_TRAP'
              ? '#F97316'
              : kind === 'FAKEOUT_SWEEP' || kind === 'FAKEOUT'
                ? '#A855F7'
                : kind === 'POST_NEWS_DRIFT'
                  ? '#38BDF8'
                  : kind === 'ABSORB'
                    ? '#F59E0B'
                    : isBull
                      ? '#26A69A'
                      : '#EF5350';

          const notes: string[] = [];
          if (tm.vol_ratio) notes.push(`Rel Vol ${tm.vol_ratio}x`);
          if (tm.swept_level) notes.push(`Swept $${formatSymbolPrice(d.symbol, tm.swept_level, false)}`);

          const sigDetail: HoveredSignalDetail = {
            id: `tm_${tm.time}_${kind}`,
            code: mapped.code,
            fullName: mapped.fullName,
            detail: tm.detail || tm.label || mapped.detail,
            category: mapped.category,
            side: isBull ? 'BULLISH' : 'BEARISH',
            color: accent,
            price: tm.price,
            time: tm.time,
            confluenceNotes: notes.length > 0 ? notes : undefined,
          };
          recordCandleSignal(tm.time, sigDetail);
          shelfCandidates.push({
            barIdx: cIdx,
            time: tm.time,
            side: isBull ? 'below' : 'above',
            shelf: mapped.shelf,
            label: mapped.label,
            color: accent,
            alpha: 1.0,
            priority: mapped.shelf === 'outer' ? 1 : 0,
            detail: sigDetail,
          });
        }
      }

      // 9. Collect Candlestick Pattern Pills (DOJI, ENG, etc.) -> Restored Across All Zoom Levels
      if (d.showPatterns && d.patternEvents.length > 0) {
        for (let i = 0; i < d.patternEvents.length; i++) {
          const ev = d.patternEvents[i];
          const pi = timeToIdx(ev.time);
          if (pi === null || pi < visFrom || pi > visTo) continue;
          const cIdx = Math.max(0, Math.min(candlesArr.length - 1, Math.round(pi)));
          const above = ev.position === 'aboveBar';
          const bar = cIdx >= 0 && cIdx < candlesArr.length ? candlesArr[cIdx] : null;
          const codeLabel = String(ev.code || ev.name || 'PAT').trim();

          const patDetail: HoveredSignalDetail = {
            id: `pat_${ev.time}_${codeLabel}`,
            code: codeLabel,
            fullName: ev.name,
            detail: `ATR Body ${ev.atr_body_ratio}x · Rel Vol ${ev.volume_ratio}x${ev.hist_win_rate_5bar_pct !== null ? ` · 5-Bar Win ${ev.hist_win_rate_5bar_pct}% (${ev.hist_sample_count})` : ''}`,
            category: 'pattern',
            side: ev.bias === 'BEARISH' ? 'BEARISH' : ev.bias === 'BULLISH' ? 'BULLISH' : 'NEUTRAL',
            color: ev.color,
            price: bar ? (above ? bar.high : bar.low) : ev.price,
            time: ev.time,
            confluenceNotes: ev.confluence_reasons,
          };
          recordCandleSignal(ev.time, patDetail);
          shelfCandidates.push({
            barIdx: cIdx,
            time: ev.time,
            side: above ? 'above' : 'below',
            shelf: 'inner',
            label: codeLabel,
            color: ev.color,
            alpha: 1.0,
            priority: 3,
            detail: patDetail,
          });
        }
      }

      // 10. Merge Same-Candle Pills (` | `) & Organize into 2 Clean Shelf Rows Above & 2 Below
      const mergedMap = new Map<string, RawShelfPillCandidate[]>();
      for (let i = 0; i < shelfCandidates.length; i++) {
        const c = shelfCandidates[i];
        const mKey = `${c.barIdx}:${c.side}`;
        let arr = mergedMap.get(mKey);
        if (!arr) {
          arr = [];
          mergedMap.set(mKey, arr);
        }
        if (!arr.some((x) => x.label.toUpperCase() === c.label.toUpperCase())) {
          arr.push(c);
        }
      }

      const mergedByBucket: Record<'above:inner' | 'above:outer' | 'below:inner' | 'below:outer', MergedShelfPill[]> = {
        'above:inner': [],
        'above:outer': [],
        'below:inner': [],
        'below:outer': [],
      };

      mergedMap.forEach((items) => {
        items.sort((a, b) => a.priority - b.priority);
        const shelf: SmcShelf = items.some((x) => x.shelf === 'outer') ? 'outer' : 'inner';
        const first = items[0];
        const combinedLabel = items.map((x) => x.label).join(' | ');
        const maxAlpha = items.reduce((m, x) => Math.max(m, x.alpha), 0);
        const merged: MergedShelfPill = {
          barIdx: first.barIdx,
          time: first.time,
          side: first.side,
          shelf,
          label: combinedLabel,
          color: first.color,
          alpha: maxAlpha,
          priority: first.priority,
          details: items.map((x) => x.detail),
        };
        mergedByBucket[`${first.side}:${shelf}`].push(merged);
      });

      // Precompute Local Swing Wick Envelope (±4 bars) so pills stay strictly outside the candle price corridor
      const envHighCache = new Map<number, number>();
      const envLowCache = new Map<number, number>();
      const getLocalEnvelope = (barIdx: number): { topY: number; botY: number } | null => {
        if (candlesArr.length === 0) return null;
        if (envHighCache.has(barIdx)) {
          return { topY: envHighCache.get(barIdx)!, botY: envLowCache.get(barIdx)! };
        }
        const lo = Math.max(0, barIdx - 4);
        const hi = Math.min(candlesArr.length - 1, barIdx + 4);
        let maxPx = -Infinity;
        let minPx = Infinity;
        for (let k = lo; k <= hi; k++) {
          const bk = candlesArr[k];
          if (!bk) continue;
          if (bk.high > maxPx) maxPx = bk.high;
          if (bk.low < minPx) minPx = bk.low;
        }
        const yTop = yOf(maxPx);
        const yBot = yOf(minPx);
        if (yTop === null || yBot === null) return null;
        envHighCache.set(barIdx, yTop);
        envLowCache.set(barIdx, yBot);
        return { topY: yTop, botY: yBot };
      };

      // Place pills left-to-right across ALL shelves with >= 6px horizontal & >= 3px vertical gap (nudging ±16px)
      const allPlacedShelfBoxes: AABB[] = [];
      const nudges = [0, 4, -4, 8, -8, 12, -12, 16, -16];

      const tryPlaceOnShelf = (
        pw: number,
        anchorX: number,
        py: number
      ): number | null => {
        if (py < 4 || py + pillH > plotBottom - 4) return null;
        for (let ni = 0; ni < nudges.length; ni++) {
          const candX = Math.max(4, Math.min(plotRight - pw - 4, anchorX - pw * 0.5 + nudges[ni]));
          let conflict = false;
          for (let b = 0; b < allPlacedShelfBoxes.length; b++) {
            const box = allPlacedShelfBoxes[b];
            const horizOverlap = candX < box.x2 + 6 && candX + pw + 6 > box.x1;
            const vertOverlap = py < box.y2 + 3 && py + pillH + 3 > box.y1;
            if (horizOverlap && vertOverlap) {
              conflict = true;
              break;
            }
          }
          if (
            !conflict &&
            !corridorGrid.intersects(candX - 2, py - 2, pw + 4, pillH + 4) &&
            !rightAxisGrid.intersects(candX - 2, py - 2, pw + 4, pillH + 4)
          ) {
            allPlacedShelfBoxes.push({ x1: candX, y1: py, x2: candX + pw, y2: py + pillH });
            rightAxisGrid.reserve(candX - 2, py - 2, pw + 4, pillH + 4);
            return candX;
          }
        }
        return null;
      };

      const renderShelfBucket = (bucketKey: 'above:inner' | 'above:outer' | 'below:inner' | 'below:outer') => {
        const list = mergedByBucket[bucketKey];
        list.sort((a, b) => a.barIdx - b.barIdx);
        for (let i = 0; i < list.length; i++) {
          const pill = list[i];
          const bar = candlesArr[pill.barIdx];
          if (!bar) continue;
          const anchorX = idxToX(pill.barIdx);
          if (anchorX < 4 || anchorX > plotRight - 4) continue;
          const wickY = yOf(pill.side === 'above' ? bar.high : bar.low);
          const env = getLocalEnvelope(pill.barIdx);
          if (wickY === null || !env) continue;

          const txt = truncatePillText(ctx, pill.label, pillMaxW - pillPadX * 2);
          const tw = ctx.measureText(txt).width;
          const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);

          const primaryOffset = pill.shelf === 'inner' ? 14 : 38;
          const altOffset = pill.shelf === 'inner' ? 38 : 14;

          const computePy = (offset: number) =>
            pill.side === 'above'
              ? Math.max(4, Math.min(wickY - 14 - pillH, env.topY - offset - pillH))
              : Math.min(plotBottom - pillH - 4, Math.max(wickY + 14, env.botY + offset));

          const pyPrimary = computePy(primaryOffset);
          let placedX = tryPlaceOnShelf(pw, anchorX, pyPrimary);
          let finalPy = pyPrimary;

          // If primary shelf is horizontally saturated within ±16px, try the companion shelf row (still max 2 rows)
          if (placedX === null) {
            const pyAlt = computePy(altOffset);
            placedX = tryPlaceOnShelf(pw, anchorX, pyAlt);
            if (placedX !== null) finalPy = pyAlt;
          }
          if (placedX === null) continue;

          const pillEdgeY = pill.side === 'above' ? finalPy + pillH : finalPy;
          drawConnectorToWick(
            placedX + pw * 0.5,
            pillEdgeY,
            anchorX,
            wickY,
            pill.side,
            pill.color,
            pill.alpha
          );
          drawStyledPill(placedX, finalPy, pw, txt, pill.color, pill.color, pill.alpha);

          hoverHits.push({
            x1: placedX - 3,
            y1: finalPy - 3,
            x2: placedX + pw + 3,
            y2: finalPy + pillH + 3,
            source: 'tag',
            signals: pill.details,
          });
        }
      };

      // Inner shelves first (14px), then Outer shelves (38px)
      renderShelfBucket('above:inner');
      renderShelfBucket('above:outer');
      renderShelfBucket('below:inner');
      renderShelfBucket('below:outer');

      // 11. VPVR Right-Edge Histogram & Rounded POC Pill
      if (d.showVpvr && d.vpvrData?.bins && d.vpvrData.bins.length > 0) {
        const bins = d.vpvrData.bins;
        let maxVol = 0;
        for (let i = 0; i < bins.length; i++) {
          if ((bins[i].volume || 0) > maxVol) maxVol = bins[i].volume || 0;
        }
        if (maxVol > 0) {
          const maxBarW = Math.min(130, Math.round(plotRight * 0.22));
          for (let i = 0; i < bins.length; i++) {
            const b = bins[i];
            const yTop = yOf(b.price_high);
            const yBot = yOf(b.price_low);
            if (yTop === null || yBot === null) continue;
            const yMin = Math.min(yTop, yBot);
            const barH = Math.max(2, Math.abs(yBot - yTop) - 1);
            const totalW = (b.volume / maxVol) * maxBarW;
            const buyW = b.volume > 0 ? (b.buy_volume / b.volume) * totalW : totalW * 0.5;
            const sellW = Math.max(0, totalW - buyW);
            const alpha = b.is_poc ? 0.85 : b.in_value_area ? 0.55 : 0.28;
            bgCtx.fillStyle = `rgba(239, 83, 80, ${alpha})`;
            bgCtx.fillRect(plotRight - totalW, yMin, sellW, barH);
            bgCtx.fillStyle = `rgba(38, 166, 154, ${alpha})`;
            bgCtx.fillRect(plotRight - buyW, yMin, buyW, barH);
          }

          const pocY = yOf(d.vpvrData.poc);
          if (pocY !== null && pocY > 8 && pocY < plotBottom) {
            bgCtx.save();
            bgCtx.strokeStyle = '#FF9800';
            bgCtx.lineWidth = 1.25;
            bgCtx.setLineDash([5, 3]);
            bgCtx.beginPath();
            bgCtx.moveTo(0, pocY);
            bgCtx.lineTo(plotRight, pocY);
            bgCtx.stroke();
            bgCtx.setLineDash([]);
            bgCtx.restore();
            const pocTw = ctx.measureText('POC').width;
            const pw = Math.ceil(pocTw) + pillPadX * 2;
            const placed = placeRightPill(plotRight - pw - 6, pocY, pocTw);
            if (placed) {
              drawStyledPill(placed.px, placed.py, pw, 'POC', '#FF9800', '#FF9800', 1.0);
            }
          }
        }
      }

      // 12. Auto Floor Pivot Levels
      if (d.showPivots && d.pivotsData?.latest) {
        for (const [k, val] of Object.entries(d.pivotsData.latest)) {
          const y = yOf(val);
          if (y === null || y < 10 || y > plotBottom) continue;
          const clr = PIVOT_COLORS[k] || '#787B86';
          bgCtx.save();
          bgCtx.strokeStyle = clr;
          bgCtx.lineWidth = 0.9;
          bgCtx.globalAlpha = 0.65;
          bgCtx.setLineDash([4, 4]);
          bgCtx.beginPath();
          bgCtx.moveTo(0, y);
          bgCtx.lineTo(plotRight, y);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();

          const lblTxt = truncatePillText(
            ctx,
            `${k.toUpperCase()} $${formatSymbolPrice(d.symbol, Number(val), false)}`,
            pillMaxW - pillPadX * 2
          );
          const tw = ctx.measureText(lblTxt).width;
          const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
          const placed = placeZoneCornerPill(6, Math.max(4, Math.min(plotBottom - pillH - 4, y - pillH * 0.5)), tw);
          if (placed) {
            drawStyledPill(placed.lx, placed.ly, pw, lblTxt, clr, clr, 0.95);
          }
        }
      }

      // 13. OrderFlow Volume S/R Shelves
      if (d.showOrderflow && d.orderflowData?.shelves && d.orderflowData.shelves.length > 0) {
        const shelves = d.orderflowData.shelves;
        for (let i = 0; i < shelves.length; i++) {
          const sh = shelves[i];
          const yTop = yOf(sh.price_high);
          const yBot = yOf(sh.price_low);
          const yMid = yOf(sh.price_mid);
          if (yTop === null || yBot === null || yMid === null) continue;
          const isSup = sh.role === 'SUPPORT';
          const bandY = Math.min(yTop, yBot);
          const bandH = Math.max(4, Math.abs(yBot - yTop));
          bgCtx.save();
          bgCtx.fillStyle = isSup ? 'rgba(16, 185, 129, 0.12)' : 'rgba(239, 68, 68, 0.12)';
          bgCtx.fillRect(plotRight * 0.45, bandY, plotRight * 0.55, bandH);
          bgCtx.strokeStyle = isSup ? 'rgba(16, 185, 129, 0.6)' : 'rgba(239, 68, 68, 0.6)';
          bgCtx.lineWidth = sh.absorption ? 1.3 : 0.8;
          bgCtx.setLineDash([4, 3]);
          bgCtx.beginPath();
          bgCtx.moveTo(plotRight * 0.45, yMid);
          bgCtx.lineTo(plotRight, yMid);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();
          if (sh.absorption) {
            const txt = truncatePillText(
              ctx,
              `${sh.delta_ratio.toFixed(1)}x ${isSup ? 'BUY ABS' : 'SELL ABS'}`,
              pillMaxW - pillPadX * 2
            );
            const tw = ctx.measureText(txt).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const col = isSup ? '#10B981' : '#EF4444';
            const placed = placeRightPill(plotRight - pw - 6, yMid, tw);
            if (placed) {
              drawStyledPill(placed.px, placed.py, pw, txt, col, col, 1.0);
            }
          }
        }
      }

      // 14. ORB Hit-Rate Map Levels
      if (d.showOrbHitMap && d.orbHitMapData?.targets) {
        const targets = d.orbHitMapData.targets;
        (['PDH', 'VWAP', 'PDL'] as const).forEach((tk) => {
          const item = targets[tk];
          if (!item || item.price === null || item.price === undefined) return;
          const y = yOf(item.price);
          if (y === null || y < 8 || y > plotBottom) return;
          const col = item.capped ? '#F59E0B' : tk === 'PDH' ? '#EF4444' : tk === 'PDL' ? '#10B981' : '#A855F7';
          bgCtx.save();
          bgCtx.strokeStyle = col;
          bgCtx.lineWidth = 1;
          bgCtx.setLineDash([2, 4]);
          bgCtx.beginPath();
          bgCtx.moveTo(plotRight * 0.65, y);
          bgCtx.lineTo(plotRight, y);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();

          const lbl = `ORB ${tk} ${item.hit_rate_pct.toFixed(0)}%`;
          const tw = ctx.measureText(lbl).width;
          const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
          const placed = placeRightPill(plotRight - pw - 6, y, tw);
          if (placed) {
            drawStyledPill(placed.px, placed.py, pw, lbl, col, col, 1.0);
          }
        });
      }

      // 15. TimesFM 2.5 Range Cone
      if (d.showTimesfmCone && d.timesfmCone?.available && d.timesfmCone.bands && d.timesfmCone.bands.length > 0 && grid.length > 0) {
        const bands = d.timesfmCone.bands;
        const lastIdx = grid.length - 1;
        const xLast = chart.timeScale().logicalToCoordinate(lastIdx as Logical);
        const yLast = yOf(d.timesfmCone.last_close);
        if (xLast !== null && yLast !== null) {
          const upperPts: { x: number; y: number }[] = [{ x: xLast, y: yLast }];
          const lowerPts: { x: number; y: number }[] = [];
          const innerUp: { x: number; y: number }[] = [{ x: xLast, y: yLast }];
          const innerLo: { x: number; y: number }[] = [];
          const midPts: { x: number; y: number }[] = [{ x: xLast, y: yLast }];

          for (let i = 0; i < bands.length; i++) {
            const b = bands[i];
            const xb = chart.timeScale().logicalToCoordinate((lastIdx + b.step) as Logical);
            const yp90 = yOf(b.p90);
            const yp75 = yOf(b.p75);
            const yp50 = yOf(b.p50);
            const yp25 = yOf(b.p25);
            const yp10 = yOf(b.p10);
            if (xb === null || yp90 === null || yp10 === null || yp50 === null) continue;
            upperPts.push({ x: xb, y: yp90 });
            lowerPts.push({ x: xb, y: yp10 });
            midPts.push({ x: xb, y: yp50 });
            if (yp75 !== null && yp25 !== null) {
              innerUp.push({ x: xb, y: yp75 });
              innerLo.push({ x: xb, y: yp25 });
            }
          }

          if (upperPts.length > 1 && lowerPts.length > 0) {
            bgCtx.save();
            bgCtx.beginPath();
            upperPts.forEach((p, i) => (i === 0 ? bgCtx.moveTo(p.x, p.y) : bgCtx.lineTo(p.x, p.y)));
            for (let i = lowerPts.length - 1; i >= 0; i--) bgCtx.lineTo(lowerPts[i].x, lowerPts[i].y);
            bgCtx.closePath();
            bgCtx.fillStyle = d.dark ? 'rgba(59, 130, 246, 0.14)' : 'rgba(37, 99, 235, 0.11)';
            bgCtx.fill();

            if (innerUp.length > 1 && innerLo.length > 0) {
              bgCtx.beginPath();
              innerUp.forEach((p, i) => (i === 0 ? bgCtx.moveTo(p.x, p.y) : bgCtx.lineTo(p.x, p.y)));
              for (let i = innerLo.length - 1; i >= 0; i--) bgCtx.lineTo(innerLo[i].x, innerLo[i].y);
              bgCtx.closePath();
              bgCtx.fillStyle = d.dark ? 'rgba(59, 130, 246, 0.18)' : 'rgba(37, 99, 235, 0.14)';
              bgCtx.fill();
            }

            bgCtx.strokeStyle = 'rgba(16, 185, 129, 0.65)';
            bgCtx.lineWidth = 1;
            bgCtx.setLineDash([3, 3]);
            bgCtx.beginPath();
            upperPts.forEach((p, i) => (i === 0 ? bgCtx.moveTo(p.x, p.y) : bgCtx.lineTo(p.x, p.y)));
            bgCtx.stroke();

            bgCtx.strokeStyle = 'rgba(239, 68, 68, 0.65)';
            bgCtx.beginPath();
            bgCtx.moveTo(xLast, yLast);
            lowerPts.forEach((p) => bgCtx.lineTo(p.x, p.y));
            bgCtx.stroke();

            bgCtx.setLineDash([]);
            bgCtx.strokeStyle = '#3B82F6';
            bgCtx.lineWidth = 1.4;
            bgCtx.beginPath();
            midPts.forEach((p, i) => (i === 0 ? bgCtx.moveTo(p.x, p.y) : bgCtx.lineTo(p.x, p.y)));
            bgCtx.stroke();
            bgCtx.restore();

            const lastUp = upperPts[upperPts.length - 1];
            const lastLo = lowerPts[lowerPts.length - 1];
            const p90Txt = `P90 $${formatSymbolPrice(d.symbol, Number(d.timesfmCone.p90_terminal || 0), false)}`;
            const p90Tw = ctx.measureText(p90Txt).width;
            const p90Pw = Math.min(pillMaxW, Math.ceil(p90Tw) + pillPadX * 2);
            const p90Placed = placeRightPill(lastUp.x + 4, lastUp.y, p90Tw);
            if (p90Placed) {
              drawStyledPill(p90Placed.px, p90Placed.py, p90Pw, p90Txt, '#10B981', '#10B981', 1.0);
            }
            const p10Txt = `P10 $${formatSymbolPrice(d.symbol, Number(d.timesfmCone.p10_terminal || 0), false)}`;
            const p10Tw = ctx.measureText(p10Txt).width;
            const p10Pw = Math.min(pillMaxW, Math.ceil(p10Tw) + pillPadX * 2);
            const p10Placed = placeRightPill(lastLo.x + 4, lastLo.y, p10Tw);
            if (p10Placed) {
              drawStyledPill(p10Placed.px, p10Placed.py, p10Pw, p10Txt, '#EF4444', '#EF4444', 1.0);
            }
          }
        }
      }

      // 16. Order Blocks & 50% Equilibrium
      if (d.showOrderBlocks && d.orderBlocksData) {
        const obs = d.orderBlocksData.order_blocks || [];
        for (let i = 0; i < obs.length; i++) {
          const ob = obs[i];
          if (ob.mitigated && !d.showMitigatedZones) continue;
          const i1 = timeToIdx(ob.t1);
          const i2 = timeToIdx(ob.end_time || ob.t2);
          if (i1 === null || i2 === null) continue;
          if (Math.max(i1, i2) < visFrom || Math.min(i1, i2) > visTo) continue;
          const y1 = yOf(ob.top);
          const y2 = yOf(ob.bottom);
          if (y1 === null || y2 === null) continue;
          const x1 = idxToX(i1);
          const x2 = idxToX(Math.max(i2, Math.min(visTo, i1 + 6)));
          const lx = Math.min(x1, x2);
          const topY = Math.min(y1, y2);
          const zw = Math.max(10, Math.abs(x2 - x1));
          const zh = Math.max(4, Math.abs(y2 - y1));

          bgCtx.save();
          bgCtx.fillStyle = ob.mitigated ? 'rgba(148, 163, 184, 0.10)' : ob.color;
          bgCtx.strokeStyle = ob.mitigated
            ? 'rgba(148, 163, 184, 0.40)'
            : ob.dir === 'BULL'
              ? '#10B981'
              : '#F43F5E';
          bgCtx.lineWidth = ob.tier === 'EXTREME_ORIGIN' && !ob.mitigated ? 1.25 : 0.8;
          if (ob.mitigated) bgCtx.setLineDash([4, 3]);
          bgCtx.fillRect(lx, topY, zw, zh);
          bgCtx.strokeRect(lx, topY, zw, zh);
          bgCtx.restore();

          const obMapped = mapSmcSignal(ob.label || 'Order Block');
          const obDetail: HoveredSignalDetail = {
            id: `ob_${ob.id || i}`,
            code: obMapped.code,
            fullName: obMapped.fullName,
            detail: `${obMapped.detail} ($${formatSymbolPrice(d.symbol, ob.bottom, false)}–$${formatSymbolPrice(d.symbol, ob.top, false)})`,
            category: 'zone',
            side: ob.dir === 'BULL' ? 'BULLISH' : 'BEARISH',
            color: ob.dir === 'BULL' ? '#10B981' : '#F43F5E',
            price: (ob.top + ob.bottom) * 0.5,
            priceRange: [Math.min(ob.bottom, ob.top), Math.max(ob.bottom, ob.top)],
            time: ob.t1,
            originTime: ob.t1,
            swept: Boolean(ob.mitigated),
            isZone: true,
          };
          hoverHits.push({
            x1: lx,
            y1: topY,
            x2: lx + zw,
            y2: topY + zh,
            source: 'zone',
            signals: [obDetail],
          });

          if (ob.label) {
            const txt = truncatePillText(ctx, obMapped.label, pillMaxW - pillPadX * 2);
            const tw = ctx.measureText(txt).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const placedLbl = placeZoneCornerPill(Math.max(4, lx + 4), topY + 2, tw);
            if (placedLbl) {
              const clr = ob.mitigated ? (d.dark ? '#9CA3AF' : '#64748B') : inkColor;
              drawStyledPill(placedLbl.lx, placedLbl.ly, pw, txt, clr, clr, ob.mitigated ? 0.65 : 0.92);
              hoverHits.push({
                x1: placedLbl.lx - 2,
                y1: placedLbl.ly - 2,
                x2: placedLbl.lx + pw + 2,
                y2: placedLbl.ly + pillH + 2,
                source: 'tag',
                signals: [obDetail],
              });
            }
          }
        }
        const eqPx = d.orderBlocksData.current_pd?.equilibrium;
        if (eqPx !== undefined && Number.isFinite(eqPx)) {
          const yEq = yOf(eqPx);
          if (yEq !== null && yEq >= 4 && yEq <= plotBottom - 4) {
            bgCtx.save();
            bgCtx.strokeStyle = '#38BDF8';
            bgCtx.lineWidth = 1.1;
            bgCtx.setLineDash([6, 4]);
            bgCtx.beginPath();
            bgCtx.moveTo(0, yEq);
            bgCtx.lineTo(plotRight, yEq);
            bgCtx.stroke();
            bgCtx.setLineDash([]);
            bgCtx.restore();

            const eqDetail: HoveredSignalDetail = {
              id: `eq50_${Math.round(eqPx * 100)}`,
              code: '50% EQ',
              fullName: '50% Equilibrium',
              detail: `Midpoint Equilibrium @ $${formatSymbolPrice(d.symbol, eqPx, false)}`,
              category: 'level',
              side: 'NEUTRAL',
              color: '#38BDF8',
              price: eqPx,
            };
            hoverHits.push({
              x1: 0,
              y1: yEq - 8,
              x2: plotRight,
              y2: yEq + 8,
              source: 'ray',
              signals: [eqDetail],
              seg: { x1: 0, y1: yEq, x2: plotRight, y2: yEq },
            });

            const eqTxt = truncatePillText(
              ctx,
              `50% EQ $${formatSymbolPrice(d.symbol, eqPx, false)}`,
              pillMaxW - pillPadX * 2
            );
            const tw = ctx.measureText(eqTxt).width;
            const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
            const placed = placeRightPill(plotRight - pw - 6, yEq, tw);
            if (placed) {
              drawStyledPill(placed.px, placed.py, pw, eqTxt, '#38BDF8', '#38BDF8', 1.0);
              hoverHits.push({
                x1: placed.px - 2,
                y1: placed.py - 2,
                x2: placed.px + pw + 2,
                y2: placed.py + pillH + 2,
                source: 'tag',
                signals: [eqDetail],
              });
            }
          }
        }
      }

      // 17. Red Folder Vertical News Markers
      if (d.showNewsMarkers && d.newsEvents.length > 0) {
        for (let i = 0; i < d.newsEvents.length; i++) {
          const ev = d.newsEvents[i];
          const ni = timeToIdx(ev.timestamp);
          if (ni === null || ni < visFrom || ni > visTo) continue;
          const x = idxToX(ni);
          if (x < 2 || x > plotRight - 2) continue;

          bgCtx.save();
          bgCtx.strokeStyle = '#EF5350';
          bgCtx.globalAlpha = 0.5;
          bgCtx.lineWidth = 1;
          bgCtx.setLineDash([4, 4]);
          bgCtx.beginPath();
          bgCtx.moveTo(x, 0);
          bgCtx.lineTo(x, plotBottom);
          bgCtx.stroke();
          bgCtx.setLineDash([]);
          bgCtx.restore();

          const lbl = `NEWS ${ev.currency || 'USD'}`;
          const tw = ctx.measureText(lbl).width;
          const pw = Math.min(pillMaxW, Math.ceil(tw) + pillPadX * 2);
          const badgeX = Math.max(4, Math.min(plotRight - pw - 4, x - pw * 0.5));
          const badgeY = plotBottom - pillH - 8;
          if (!rightAxisGrid.intersects(badgeX - 2, badgeY - 2, pw + 4, pillH + 4)) {
            rightAxisGrid.reserve(badgeX - 2, badgeY - 2, pw + 4, pillH + 4);
            drawStyledPill(badgeX, badgeY, pw, lbl, '#DC2626', '#EF5350', 0.95);
            hoverHits.push({
              x1: badgeX - 2,
              y1: badgeY - 2,
              x2: badgeX + pw + 2,
              y2: badgeY + pillH + 2,
              source: 'tag',
              signals: [
                {
                  id: `news_${ev.id}`,
                  code: lbl,
                  fullName: ev.title,
                  detail: `${ev.currency} Red-Folder Event @ ${ev.ist_time_label}`,
                  category: 'event',
                  side: 'NEUTRAL',
                  color: '#EF5350',
                  time: ev.timestamp,
                },
              ],
            });
          }
        }
      }

      bgCtx.restore();
      ctx.restore();
    };

    const scheduleDraw = () => {
      if (rafRef.current) return;
      rafRef.current = window.requestAnimationFrame(drawFrame);
    };
    scheduleDrawRef.current = scheduleDraw;

    const ts = chart.timeScale();
    let el: HTMLElement | null = null;
    try {
      el = chart.chartElement();
      ts.subscribeVisibleLogicalRangeChange(scheduleDraw);
      ts.subscribeSizeChange(scheduleDraw);
      series.subscribeDataChanged(scheduleDraw);
    } catch {
      return;
    }

    const ro = el ? new ResizeObserver(scheduleDraw) : null;
    if (el && ro) ro.observe(el);

    const onPointerMoveDrag = (ev: PointerEvent) => {
      if (ev.buttons !== 0) scheduleDraw();
    };
    const onDblClick = () => scheduleDraw();
    const onWheel = () => scheduleDraw();

    const onCrosshairHover = (param: MouseEventParams) => {
      const cb = onHoverSignalsRef.current;
      if (!cb) return;
      const pt = param.point;
      if (!pt || !Number.isFinite(pt.x) || !Number.isFinite(pt.y)) {
        if (lastHoverSigKeyRef.current !== '') {
          lastHoverSigKeyRef.current = '';
          cb(null);
        }
        return;
      }

      const hits = hoverHitsRef.current;
      const tsNum = param.time !== undefined && param.time !== null ? Number(param.time) : NaN;
      const validBarTs = Number.isFinite(tsNum) && tsNum > 0 ? tsNum : null;

      // 1. Direct Pill Hover Override: lock tooltip strictly to that specific pill badge
      for (let i = hits.length - 1; i >= 0; i--) {
        const hBox = hits[i];
        if (hBox.source === 'tag' && pt.x >= hBox.x1 && pt.x <= hBox.x2 && pt.y >= hBox.y1 && pt.y <= hBox.y2 && hBox.signals.length > 0) {
          const locked = hBox.signals[0];
          const sigKey = `TAG:${hBox.signals.map((s) => `${s.code}:${s.time ?? 0}:${s.price ?? 0}`).join('|')}`;
          const dx = Math.abs(pt.x - lastHoverPtRef.current.x);
          const dy = Math.abs(pt.y - lastHoverPtRef.current.y);
          if (sigKey === lastHoverSigKeyRef.current && dx < 8 && dy < 8) return;
          lastHoverSigKeyRef.current = sigKey;
          lastHoverPtRef.current = { x: pt.x, y: pt.y };
          cb({
            signals: hBox.signals,
            candleTime: validBarTs ?? locked.time ?? null,
            candleSignals: hBox.signals,
            levelSignals: [],
            lockedPill: locked,
            x: pt.x,
            y: pt.y,
            source: 'tag',
          });
          return;
        }
      }

      // 2. Section A: Strictly vertical candle-anchored signals on hovered bar timestamp
      const candleSignals: HoveredSignalDetail[] = [];
      if (validBarTs !== null) {
        const barSignals = signalsByTimeRef.current.get(validBarTs);
        if (barSignals && barSignals.length > 0) {
          for (let i = 0; i < barSignals.length; i++) {
            const s = barSignals[i];
            if (s.isZone || s.category === 'zone') continue;
            if (!candleSignals.some((x) => x.code === s.code && x.price === s.price && x.time === s.time)) {
              candleSignals.push(s);
            }
          }
        }
      }

      // 3. Section B: Proximity-triggered horizontal levels (+-8px vertically) & price zones (cursor inside box)
      const levelSignals: HoveredSignalDetail[] = [];
      let levelSource: 'ray' | 'zone' = 'ray';
      for (let i = hits.length - 1; i >= 0; i--) {
        const hBox = hits[i];
        if (hBox.source !== 'ray' && hBox.source !== 'zone') continue;
        let isHit = false;
        if (hBox.source === 'zone') {
          isHit = pt.x >= hBox.x1 && pt.x <= hBox.x2 && pt.y >= hBox.y1 && pt.y <= hBox.y2;
        } else if (hBox.seg) {
          if (pt.x >= hBox.seg.x1 && pt.x <= hBox.seg.x2) {
            const spanX = hBox.seg.x2 - hBox.seg.x1;
            const t = spanX > 1e-6 ? Math.max(0, Math.min(1, (pt.x - hBox.seg.x1) / spanX)) : 0;
            const lineY = hBox.seg.y1 + (hBox.seg.y2 - hBox.seg.y1) * t;
            isHit = Math.abs(pt.y - lineY) <= 8;
          }
        } else {
          isHit = pt.x >= hBox.x1 && pt.x <= hBox.x2 && pt.y >= hBox.y1 && pt.y <= hBox.y2;
        }
        if (!isHit) continue;
        levelSource = hBox.source;
        for (let sIdx = 0; sIdx < hBox.signals.length; sIdx++) {
          const sig = hBox.signals[sIdx];
          if (!levelSignals.some((x) => x.code === sig.code && x.price === sig.price && x.time === sig.time)) {
            levelSignals.push(sig);
          }
        }
      }

      const matched = [...candleSignals, ...levelSignals];
      if (matched.length === 0) {
        if (lastHoverSigKeyRef.current !== '') {
          lastHoverSigKeyRef.current = '';
          cb(null);
        }
        return;
      }

      const primarySource = candleSignals.length > 0 ? 'candle' : levelSource;
      const sigKey = `C:${validBarTs ?? 0}:${candleSignals.map((s) => `${s.code}:${s.time ?? 0}`).join('|')}|L:${levelSignals.map((s) => `${s.code}:${s.price ?? 0}`).join('|')}`;
      const dx = Math.abs(pt.x - lastHoverPtRef.current.x);
      const dy = Math.abs(pt.y - lastHoverPtRef.current.y);
      if (sigKey === lastHoverSigKeyRef.current && dx < 12 && dy < 12) return;

      lastHoverSigKeyRef.current = sigKey;
      lastHoverPtRef.current = { x: pt.x, y: pt.y };
      cb({
        signals: matched,
        candleTime: validBarTs,
        candleSignals,
        levelSignals,
        lockedPill: null,
        x: pt.x,
        y: pt.y,
        source: primarySource,
      });
    };

    const onPointerLeave = () => {
      if (lastHoverSigKeyRef.current !== '') {
        lastHoverSigKeyRef.current = '';
        onHoverSignalsRef.current?.(null);
      }
    };

    try {
      chart.subscribeCrosshairMove(onCrosshairHover);
    } catch {
      // ignore disposed chart
    }
    el?.addEventListener('pointermove', onPointerMoveDrag, { passive: true });
    el?.addEventListener('pointerleave', onPointerLeave, { passive: true });
    el?.addEventListener('dblclick', onDblClick, { passive: true });
    el?.addEventListener('wheel', onWheel, { passive: true });

    scheduleDraw();

    return () => {
      if (rafRef.current) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
      ro?.disconnect();
      el?.removeEventListener('pointermove', onPointerMoveDrag);
      el?.removeEventListener('pointerleave', onPointerLeave);
      el?.removeEventListener('dblclick', onDblClick);
      el?.removeEventListener('wheel', onWheel);
      try {
        chart.unsubscribeCrosshairMove(onCrosshairHover);
        ts.unsubscribeVisibleLogicalRangeChange(scheduleDraw);
        ts.unsubscribeSizeChange(scheduleDraw);
        series.unsubscribeDataChanged(scheduleDraw);
      } catch {
        // chart disposed
      }
    };
  }, [chart, series]);

  useEffect(() => {
    scheduleDrawRef.current();
  }, [
    symbol,
    dark,
    timestamps,
    candles,
    vpvrData,
    ichimokuData,
    pivotsData,
    luxTrendlinesData,
    luxSessionsData,
    orderflowData,
    orbHitMapData,
    timesfmCone,
    whalePsychology,
    orderBlocksData,
    newsEvents,
    overlays,
    strategyOverlays,
    canvasMarkers,
    patternEvents,
    showVpvr,
    showIchimoku,
    showPivots,
    showLuxTrendlines,
    showLuxSessions,
    showOrderflow,
    showOrbHitMap,
    showTimesfmCone,
    showWhaleOverlays,
    showOrderBlocks,
    showNewsMarkers,
    showFvg,
    showStrategyOverlays,
    showPatterns,
    showMitigatedZones,
  ]);

  if (!chart || !series) return null;

  return (
    <>
      <canvas
        ref={bgCanvasRef}
        data-qh-layer="bg-overlays"
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          pointerEvents: 'none',
          zIndex: 0,
        }}
      />
      <canvas
        ref={canvasRef}
        data-qh-layer="fg-labels"
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          pointerEvents: 'none',
          zIndex: 8,
        }}
      />
    </>
  );
}
