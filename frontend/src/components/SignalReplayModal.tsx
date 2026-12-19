'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  IChartApi,
  ISeriesApi,
  LineStyle,
  Logical,
  SeriesMarker,
  SeriesType,
  TickMarkType,
  UTCTimestamp,
  createChart,
} from 'lightweight-charts';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  GripHorizontal,
  RotateCcw,
  TrendingDown,
  TrendingUp,
  X,
  XCircle,
} from 'lucide-react';
import {
  DELTA_GST_RATE,
  DELTA_MAKER_FEE,
  DELTA_SPECS,
  DELTA_TAKER_FEE,
  USD_TO_INR,
  calcIsolatedLiquidationPrice,
  fetchWithTimeout,
} from '../lib/delta';
import { Candle, SymbolCode, TimeframeCode, TradeSignal } from '../types/trading';
import SignalTrustAndLotBadges from './SignalTrustAndLotBadges';

interface SignalReplayModalProps {
  isOpen?: boolean;
  signal: TradeSignal | null;
  symbol: SymbolCode;
  resolution: TimeframeCode;
  candles: Candle[];
  dark: boolean;
  onClose: () => void;
}

interface FrozenReplayData {
  key: string;
  signal: TradeSignal;
  windowCandles: Candle[];
  entryLocalIdx: number;
  exitLocalIdx: number;
  signalTime: number;
  outcome: 'TP_HIT' | 'SL_HIT' | 'STILL_OPEN';
  exitTime: number;
  exitPrice: number;
  mfeR: number;
  maeR: number;
}

function fmt(val: number | null | undefined, d = 2): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  return val.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtIST(unixSec: number, tickType?: TickMarkType): string {
  const date = new Date(unixSec * 1000);
  if (tickType === TickMarkType.DayOfMonth || tickType === TickMarkType.Month) {
    return date.toLocaleDateString('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
    });
  }
  return date.toLocaleTimeString('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function fmtISTFull(unixSec: number): string {
  return new Date(unixSec * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function buildFrozenReplay(
  key: string,
  signal: TradeSignal,
  sourceCandles: Candle[]
): FrozenReplayData | null {
  if (!sourceCandles || sourceCandles.length === 0) return null;

  let sigIdx = sourceCandles.findIndex((c) => c.time >= signal.timestamp);
  if (sigIdx < 0) sigIdx = sourceCandles.length - 1;

  const startIdx = Math.max(0, sigIdx - 30);
  const endIdx = Math.min(sourceCandles.length - 1, sigIdx + 45);
  // Shallow-clone candle objects so no upstream reference mutation affects frozen replay
  const windowCandles = sourceCandles.slice(startIdx, endIdx + 1).map((c) => ({ ...c }));
  const entryLocalIdx = sigIdx - startIdx;

  const riskUnit = Math.max(Math.abs(signal.entry_price - signal.stop_loss), 1e-6);
  let outcome: 'TP_HIT' | 'SL_HIT' | 'STILL_OPEN' = 'STILL_OPEN';
  let exitTime: number = windowCandles[windowCandles.length - 1]?.time ?? signal.timestamp;
  let exitPrice: number = windowCandles[windowCandles.length - 1]?.close ?? signal.entry_price;
  let exitLocalIdx = windowCandles.length - 1;
  let maxFavR = 0;
  let maxAdvR = 0;

  for (let k = sigIdx + 1; k <= endIdx; k++) {
    const b = sourceCandles[k];
    if (signal.side === 'LONG') {
      maxFavR = Math.max(maxFavR, (b.high - signal.entry_price) / riskUnit);
      maxAdvR = Math.max(maxAdvR, (signal.entry_price - b.low) / riskUnit);
      if (b.low <= signal.stop_loss) {
        outcome = 'SL_HIT';
        exitTime = b.time;
        exitPrice = signal.stop_loss;
        exitLocalIdx = k - startIdx;
        break;
      }
      if (b.high >= signal.take_profit) {
        outcome = 'TP_HIT';
        exitTime = b.time;
        exitPrice = signal.take_profit;
        exitLocalIdx = k - startIdx;
        break;
      }
    } else {
      maxFavR = Math.max(maxFavR, (signal.entry_price - b.low) / riskUnit);
      maxAdvR = Math.max(maxAdvR, (b.high - signal.entry_price) / riskUnit);
      if (b.high >= signal.stop_loss) {
        outcome = 'SL_HIT';
        exitTime = b.time;
        exitPrice = signal.stop_loss;
        exitLocalIdx = k - startIdx;
        break;
      }
      if (b.low <= signal.take_profit) {
        outcome = 'TP_HIT';
        exitTime = b.time;
        exitPrice = signal.take_profit;
        exitLocalIdx = k - startIdx;
        break;
      }
    }
  }

  return {
    key,
    signal: { ...signal },
    windowCandles,
    entryLocalIdx,
    exitLocalIdx,
    signalTime: windowCandles[entryLocalIdx]?.time ?? signal.timestamp,
    outcome,
    exitTime,
    exitPrice,
    mfeR: Number(maxFavR.toFixed(2)),
    maeR: Number(maxAdvR.toFixed(2)),
  };
}

function SignalReplayModalInner({
  isOpen,
  signal,
  symbol,
  resolution,
  candles,
  dark,
  onClose,
}: SignalReplayModalProps) {
  const modalOpen = isOpen ?? Boolean(signal);
  const spec = DELTA_SPECS[symbol];

  // Isolated local sizing & window-position state
  const [currency, setCurrency] = useState<'USD' | 'INR'>('USD');
  const [marginUsd, setMarginUsd] = useState<number>(500);
  const [leverage, setLeverage] = useState<number>(20);
  const [dragPos, setDragPos] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const [, setOverlayTick] = useState(0);

  // Frozen snapshot storage (never reacts to parent live WS candle updates while open)
  const frozenReplayRef = useRef<FrozenReplayData | null>(null);
  const [fetchedReplay, setFetchedReplay] = useState<FrozenReplayData | null>(null);

  const cardRef = useRef<HTMLDivElement>(null);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const seriesRef = useRef<ISeriesApi<SeriesType> | any>(null);

  const signalKey =
    modalOpen && signal
      ? `${symbol}:${resolution}:${signal.timestamp}:${signal.side}`
      : null;

  useEffect(() => {
    setLeverage((prev) => Math.min(prev, spec.maxLev));
  }, [spec.maxLev]);

  // Reset drag position when opening a signal
  useEffect(() => {
    setDragPos({ x: 0, y: 0 });
  }, [signalKey]);

  useEffect(() => {
    if (!modalOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [modalOpen, onClose]);

  // Capture initial frozen candle slice (-30 .. +45) when modal opens; fetch full archive once only if older than buffered window
  const candlesRef = useRef<Candle[]>(candles);
  candlesRef.current = candles;
  const signalRef = useRef<TradeSignal | null>(signal);
  signalRef.current = signal;

  if (signalKey && signal && frozenReplayRef.current?.key !== signalKey) {
    const coversSignal = candles.some((c) => Math.abs(c.time - signal.timestamp) <= 3600);
    if (coversSignal) {
      const initialSnap = buildFrozenReplay(signalKey, signal, candles);
      if (initialSnap) {
        frozenReplayRef.current = initialSnap;
      }
    }
  } else if (!signalKey && frozenReplayRef.current !== null) {
    frozenReplayRef.current = null;
  }

  useEffect(() => {
    if (!signalKey || !signalRef.current) {
      setFetchedReplay(null);
      return;
    }
    const curSig = signalRef.current;
    const snapCandles = candlesRef.current;
    const hasMatch = snapCandles.some((c) => Math.abs(c.time - curSig.timestamp) <= 3600);
    if (hasMatch) {
      setFetchedReplay(null);
      return;
    }

    let cancelled = false;
    fetchWithTimeout(`/api/candles/${symbol}?resolution=${resolution}&limit=5000&sync=false`, {}, 5000)
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => {
        if (!cancelled && j && Array.isArray(j.candles) && j.candles.length > 0) {
          const built = buildFrozenReplay(signalKey, curSig, j.candles);
          if (built) {
            frozenReplayRef.current = built;
            setFetchedReplay(built);
          }
        }
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [signalKey, symbol, resolution]);

  const replay: FrozenReplayData | null = useMemo(() => {
    if (!signalKey) return null;
    if (fetchedReplay && fetchedReplay.key === signalKey) return fetchedReplay;
    if (frozenReplayRef.current && frozenReplayRef.current.key === signalKey) {
      return frozenReplayRef.current;
    }
    return null;
  }, [signalKey, fetchedReplay]);

  // Isolated Trade Sizing & Fee/GST Calculator
  const calc = useMemo(() => {
    const activeSig = replay?.signal ?? signal;
    if (!activeSig) return null;
    const lev = Math.min(Math.max(1, leverage), spec.maxLev);
    const safeMargin = Math.max(1, marginUsd);
    const entry = activeSig.entry_price;
    const stop = activeSig.stop_loss;
    const tp = activeSig.take_profit;

    const rawNotional = safeMargin * lev;
    const rawLots = Math.max(1, Math.floor(rawNotional / Math.max(entry * spec.lot, 1e-6)));
    const actualNotional = rawLots * spec.lot * entry;
    const baseUnits = rawLots * spec.lot;

    const entryFeeWithGst = actualNotional * DELTA_TAKER_FEE * (1 + DELTA_GST_RATE);
    const tpExitFeeWithGst = rawLots * spec.lot * tp * DELTA_MAKER_FEE * (1 + DELTA_GST_RATE);
    const slExitFeeWithGst = rawLots * spec.lot * stop * DELTA_TAKER_FEE * (1 + DELTA_GST_RATE);

    const grossTp = activeSig.side === 'LONG' ? (tp - entry) * baseUnits : (entry - tp) * baseUnits;
    const grossSl = activeSig.side === 'LONG' ? (stop - entry) * baseUnits : (entry - stop) * baseUnits;

    const netTpUsd = grossTp - entryFeeWithGst - tpExitFeeWithGst;
    const netSlUsd = grossSl - entryFeeWithGst - slExitFeeWithGst;
    const tpRoiPct = safeMargin > 0 ? (netTpUsd / safeMargin) * 100 : 0;
    const slRoiPct = safeMargin > 0 ? (netSlUsd / safeMargin) * 100 : 0;

    const riskPerUnit = Math.abs(entry - stop);
    const rewardPerUnit = Math.abs(tp - entry);
    const rr = riskPerUnit > 0 ? rewardPerUnit / riskPerUnit : 0;
    const liqPx = calcIsolatedLiquidationPrice(activeSig.side, entry, lev, symbol);

    return {
      lots: rawLots,
      baseUnits,
      actualNotional,
      netTpUsd,
      netSlUsd,
      tpRoiPct,
      slRoiPct,
      rr,
      liqPx,
      tpTotalFeesGst: entryFeeWithGst + tpExitFeeWithGst,
      slTotalFeesGst: entryFeeWithGst + slExitFeeWithGst,
    };
  }, [replay, signal, marginUsd, leverage, spec, symbol]);

  const handleResetView = useCallback(() => {
    try {
      chartRef.current?.timeScale().fitContent();
      chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
      setOverlayTick((n) => (n + 1) % 1_000_000);
    } catch {
      // ignore unmounted
    }
  }, []);

  // Initialize Historical Window Chart ONCE per opened signal
  useEffect(() => {
    if (!signalKey || !replay || !containerRef.current || replay.windowCandles.length === 0) return;

    const activeSig = replay.signal;
    const bg = dark ? '#131722' : '#FFFFFF';
    const ink = dark ? '#F3F4F6' : '#0A0A0A';
    const borderCol = dark ? '#2A2E39' : '#E5E7EB';

    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: bg },
        textColor: ink,
        fontFamily: "'JetBrains Mono', monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted },
        horzLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted },
      },
      crosshair: { mode: CrosshairMode.Normal },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        axisPressedMouseMove: true,
        mouseWheel: true,
        pinch: true,
      },
      rightPriceScale: { borderColor: borderCol },
      timeScale: {
        borderColor: borderCol,
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (t: UTCTimestamp, tt: TickMarkType) => fmtIST(Number(t), tt),
      },
      localization: { timeFormatter: (t: UTCTimestamp) => fmtISTFull(Number(t)) },
      width: containerRef.current.clientWidth,
      height: 360,
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const cSeries = (chart as any).addCandlestickSeries({
      upColor: '#059669',
      downColor: '#DC2626',
      borderUpColor: '#059669',
      borderDownColor: '#DC2626',
      wickUpColor: '#059669',
      wickDownColor: '#DC2626',
    });

    chartRef.current = chart;
    seriesRef.current = cSeries;

    try {
      cSeries.setData(
        replay.windowCandles.map((c) => ({
          time: c.time as UTCTimestamp,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        }))
      );

      const markers: SeriesMarker<UTCTimestamp>[] = [
        {
          time: replay.signalTime as UTCTimestamp,
          position: activeSig.side === 'LONG' ? 'belowBar' : 'aboveBar',
          color: activeSig.side === 'LONG' ? '#059669' : '#DC2626',
          shape: activeSig.side === 'LONG' ? 'arrowUp' : 'arrowDown',
          text: `${activeSig.side} ENTRY ($${activeSig.entry_price.toFixed(2)})`,
        },
      ];
      if (replay.outcome !== 'STILL_OPEN') {
        markers.push({
          time: replay.exitTime as UTCTimestamp,
          position: activeSig.side === 'LONG' ? 'aboveBar' : 'belowBar',
          color: replay.outcome === 'TP_HIT' ? '#059669' : '#DC2626',
          shape: 'circle',
          text: replay.outcome === 'TP_HIT' ? 'TP HIT' : 'SL HIT',
        });
      }
      markers.sort((a, b) => Number(a.time) - Number(b.time));
      cSeries.setMarkers(markers);
      chart.timeScale().fitContent();
    } catch {
      // ignore unmounted chart errors
    }

    const syncZones = () => setOverlayTick((n) => (n + 1) % 1_000_000);
    chart.timeScale().subscribeVisibleLogicalRangeChange(syncZones);
    chart.timeScale().subscribeSizeChange(syncZones);

    const observer = new ResizeObserver(() => {
      if (!chartRef.current || !containerRef.current) return;
      try {
        chartRef.current.resize(containerRef.current.clientWidth, 360);
        syncZones();
      } catch {
        // ignore unmounted
      }
    });
    observer.observe(containerRef.current);

    syncZones();

    return () => {
      observer.disconnect();
      try {
        chart.timeScale().unsubscribeVisibleLogicalRangeChange(syncZones);
        chart.timeScale().unsubscribeSizeChange(syncZones);
      } catch {
        // ignore
      }
      seriesRef.current = null;
      chartRef.current = null;
      try {
        chart.remove();
      } catch {
        // ignore
      }
    };
  }, [signalKey, replay, dark]);

  // Freely Draggable Window Mouse Handlers (clamped safely inside viewport)
  const handleStartDrag = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      if (e.button !== 0 || !cardRef.current) return;
      e.preventDefault();
      const startMouseX = e.clientX;
      const startMouseY = e.clientY;
      const startOffsetX = dragPos.x;
      const startOffsetY = dragPos.y;
      const rect = cardRef.current.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const minLeft = rect.width <= vw - 16 ? 8 : vw - rect.width - 8;
      const maxLeft = rect.width <= vw - 16 ? vw - rect.width - 8 : 8;

      setDragging(true);
      document.body.style.userSelect = 'none';

      const onMove = (mv: MouseEvent) => {
        const rawDx = mv.clientX - startMouseX;
        const rawDy = mv.clientY - startMouseY;
        const clampedLeft = Math.min(maxLeft, Math.max(minLeft, rect.left + rawDx));
        const clampedTop = Math.min(vh - 52, Math.max(8, rect.top + rawDy));
        setDragPos({
          x: startOffsetX + (clampedLeft - rect.left),
          y: startOffsetY + (clampedTop - rect.top),
        });
      };

      const onUp = () => {
        setDragging(false);
        document.body.style.userSelect = '';
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
      };

      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    },
    [dragPos.x, dragPos.y]
  );

  if (!modalOpen || !signal) return null;

  const activeSig = replay?.signal ?? signal;
  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F9FAFB';
  const borderCol = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const fmtMoney = (usd: number, showSign = false) => {
    const val = currency === 'INR' ? usd * USD_TO_INR : usd;
    const prefix = showSign ? (val >= 0 ? '+' : '-') : val < 0 ? '-' : '';
    const sym = currency === 'INR' ? '₹' : '$';
    return `${prefix}${sym}${fmt(Math.abs(val), currency === 'INR' ? 0 : 2)}`;
  };

  // Compute SVG zone coordinates via logicalToCoordinate so panning/zooming off-edge renders smoothly
  let zoneCoords: {
    x1: number;
    x2: number;
    yEntry: number;
    yStop: number;
    yTarget: number;
  } | null = null;
  if (chartRef.current && seriesRef.current && replay) {
    try {
      const ts = chartRef.current.timeScale();
      const x1Raw =
        ts.logicalToCoordinate(replay.entryLocalIdx as Logical) ??
        ts.timeToCoordinate(replay.signalTime as UTCTimestamp);
      const endLocal =
        replay.outcome === 'STILL_OPEN'
          ? Math.max(replay.entryLocalIdx + 1, replay.windowCandles.length - 1)
          : replay.exitLocalIdx;
      const x2Raw =
        ts.logicalToCoordinate(endLocal as Logical) ??
        ts.timeToCoordinate(replay.exitTime as UTCTimestamp);
      const yEntry = seriesRef.current.priceToCoordinate(activeSig.entry_price);
      const yStop = seriesRef.current.priceToCoordinate(activeSig.stop_loss);
      const yTarget = seriesRef.current.priceToCoordinate(activeSig.take_profit);
      if (x1Raw !== null && x2Raw !== null && yEntry !== null && yStop !== null && yTarget !== null) {
        zoneCoords = {
          x1: x1Raw,
          x2: Math.max(x1Raw + 36, x2Raw),
          yEntry,
          yStop,
          yTarget,
        };
      }
    } catch {
      zoneCoords = null;
    }
  }

  return (
    <div
      className="qh-modal-backdrop"
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10000,
        background: 'rgba(10, 10, 10, 0.52)',
        backdropFilter: 'blur(5px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
      }}
    >
      <div
        ref={cardRef}
        className="qh-modal-card rounded-2xl"
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: 1120,
          maxHeight: '92vh',
          overflow: 'hidden',
          background: panelBg,
          border: `1px solid ${borderCol}`,
          boxShadow: '0 24px 64px rgba(0, 0, 0, 0.35)',
          color: ink,
          display: 'flex',
          flexDirection: 'column',
          transform: `translate3d(${dragPos.x}px, ${dragPos.y}px, 0)`,
          willChange: dragging ? 'transform' : undefined,
        }}
      >
        {/* Top Draggable Handle Bar */}
        <div
          onMouseDown={handleStartDrag}
          onDoubleClick={() => setDragPos({ x: 0, y: 0 })}
          title="Drag window anywhere · Double-click to re-center"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '7px 16px',
            borderBottom: `1px solid ${borderCol}`,
            background: surfaceBg,
            cursor: dragging ? 'grabbing' : 'grab',
            userSelect: 'none',
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 11, color: muted, fontWeight: 600 }}>
            <GripHorizontal size={15} strokeWidth={1.75} />
            <span>Drag window</span>
            <span style={{ opacity: 0.6 }}>· Double-click to re-center</span>
          </div>
          <button
            type="button"
            onMouseDown={(e) => e.stopPropagation()}
            onClick={onClose}
            aria-label="Close signal replay modal"
            style={{
              background: panelBg,
              color: ink,
              border: `1px solid ${borderCol}`,
              borderRadius: 7,
              width: 28,
              height: 28,
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: 'pointer',
              flexShrink: 0,
            }}
          >
            <X size={15} />
          </button>
        </div>

        {/* Scrollable Modal Content */}
        <div
          style={{
            overflowY: 'auto',
            padding: '18px 22px 22px',
            display: 'flex',
            flexDirection: 'column',
            gap: 16,
          }}
        >
          {/* Header Summary */}
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span
                style={{
                  fontSize: 11,
                  fontWeight: 700,
                  fontFamily: 'JetBrains Mono, monospace',
                  padding: '3px 9px',
                  borderRadius: 6,
                  color: activeSig.side === 'LONG' ? '#059669' : '#DC2626',
                  background: activeSig.side === 'LONG' ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)',
                }}
              >
                {activeSig.side === 'LONG' ? (
                  <TrendingUp size={12} style={{ display: 'inline', marginRight: 4 }} />
                ) : (
                  <TrendingDown size={12} style={{ display: 'inline', marginRight: 4 }} />
                )}
                {activeSig.side}
              </span>
              <h3 style={{ margin: 0, fontSize: 17, fontWeight: 700 }}>
                Signal Execution Replay · {symbol} ({resolution})
              </h3>
              {activeSig.alpha_score !== undefined && (
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    padding: '3px 8px',
                    borderRadius: 6,
                    background: surfaceBg,
                    border: `1px solid ${borderCol}`,
                  }}
                >
                  Alpha {activeSig.alpha_score}/100
                </span>
              )}
              {replay && (
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    fontSize: 11,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    padding: '3px 9px',
                    borderRadius: 6,
                    color: replay.outcome === 'TP_HIT' ? '#059669' : replay.outcome === 'SL_HIT' ? '#DC2626' : '#2563EB',
                    background:
                      replay.outcome === 'TP_HIT'
                        ? 'rgba(5,150,105,0.12)'
                        : replay.outcome === 'SL_HIT'
                        ? 'rgba(220,38,38,0.12)'
                        : 'rgba(37,99,235,0.12)',
                  }}
                >
                  {replay.outcome === 'TP_HIT' ? (
                    <CheckCircle2 size={12} />
                  ) : replay.outcome === 'SL_HIT' ? (
                    <XCircle size={12} />
                  ) : (
                    <Clock size={12} />
                  )}
                  {replay.outcome === 'TP_HIT'
                    ? 'Take-Profit Hit'
                    : replay.outcome === 'SL_HIT'
                    ? 'Stop-Loss Hit'
                    : 'Still Open'}
                </span>
              )}
            </div>
            <div style={{ fontSize: 12, color: muted, marginTop: 6 }}>
              {activeSig.human_summary || activeSig.reason} ·{' '}
              <strong style={{ color: ink }}>{fmtISTFull(activeSig.timestamp)}</strong> · Strategy:{' '}
              <span className="font-mono">{activeSig.strategy || 'rp-strategy'}</span>
            </div>
            {(activeSig.trust_grade || activeSig.lot_scale_label) && (
              <div style={{ marginTop: 10 }}>
                <SignalTrustAndLotBadges
                  dark={dark}
                  trustScore={activeSig.trust_score}
                  trustGrade={activeSig.trust_grade}
                  trustGates={activeSig.trust_gates}
                  lotScaleLabel={activeSig.lot_scale_label}
                  trendTier={activeSig.trend_tier}
                  riskPct={activeSig.risk_pct}
                  riskUsd={activeSig.risk_usd}
                  riskInr={activeSig.risk_inr}
                  recommendedLots={activeSig.recommended_lots}
                  recommendedQty={activeSig.recommended_qty}
                  unit={spec.unit}
                />
              </div>
            )}
          </div>

          {/* Isolated Trade Sizing & Leverage Calculator Bar */}
          <div
            style={{
              background: surfaceBg,
              border: `1px solid ${borderCol}`,
              borderRadius: 12,
              padding: 14,
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', border: `1px solid ${borderCol}`, borderRadius: 6, overflow: 'hidden' }}>
                  {(['USD', 'INR'] as const).map((cur) => (
                    <button
                      key={cur}
                      type="button"
                      onClick={() => setCurrency(cur)}
                      style={{
                        padding: '5px 10px',
                        border: 'none',
                        fontSize: 11,
                        fontWeight: 700,
                        fontFamily: 'JetBrains Mono, monospace',
                        cursor: 'pointer',
                        background: currency === cur ? (dark ? '#F3F4F6' : '#0A0A0A') : panelBg,
                        color: currency === cur ? (dark ? '#0B0E14' : '#FFFFFF') : muted,
                      }}
                    >
                      {cur === 'USD' ? '$ USD' : '₹ INR'}
                    </button>
                  ))}
                </div>

                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, fontWeight: 600, color: muted }}>
                  Capital / Margin:
                  <input
                    type="number"
                    min={10}
                    step="any"
                    value={currency === 'INR' ? Math.round(marginUsd * USD_TO_INR) : marginUsd}
                    onChange={(e) => {
                      const v = Number(e.target.value) || 0;
                      setMarginUsd(currency === 'INR' ? v / USD_TO_INR : v);
                    }}
                    style={{
                      width: 105,
                      padding: '5px 8px',
                      borderRadius: 6,
                      border: `1px solid ${borderCol}`,
                      background: panelBg,
                      color: ink,
                      fontFamily: 'JetBrains Mono, monospace',
                      fontSize: 12,
                      fontWeight: 700,
                    }}
                  />
                </label>

                <div style={{ display: 'flex', gap: 4 }}>
                  {[100, 500, 1000, 2500].map((amt) => (
                    <button
                      key={amt}
                      type="button"
                      onClick={() => setMarginUsd(amt)}
                      style={{
                        padding: '4px 8px',
                        borderRadius: 5,
                        border: `1px solid ${borderCol}`,
                        background: Math.round(marginUsd) === amt ? '#2563EB' : panelBg,
                        color: Math.round(marginUsd) === amt ? '#FFFFFF' : muted,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 10,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      {currency === 'INR' ? `₹${Math.round(amt * USD_TO_INR).toLocaleString('en-IN')}` : `$${amt}`}
                    </button>
                  ))}
                </div>
              </div>

              {/* Leverage Slider + Number Box */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 260 }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: muted }}>Leverage (Max {spec.maxLev}x):</span>
                <input
                  type="range"
                  min={1}
                  max={spec.maxLev}
                  value={leverage}
                  onChange={(e) => setLeverage(Number(e.target.value))}
                  style={{ flex: 1, minWidth: 110 }}
                />
                <input
                  type="number"
                  min={1}
                  max={spec.maxLev}
                  value={leverage}
                  onChange={(e) => setLeverage(Math.min(spec.maxLev, Math.max(1, Number(e.target.value) || 1)))}
                  style={{
                    width: 60,
                    padding: '4px 6px',
                    borderRadius: 6,
                    border: `1px solid ${borderCol}`,
                    background: panelBg,
                    color: '#2563EB',
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 12,
                    fontWeight: 700,
                    textAlign: 'center',
                  }}
                />
              </div>
            </div>

            {/* Live Sizing & Outcome Cards */}
            {calc && (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))', gap: 10 }}>
                <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: muted }}>POSITION SIZE &amp; NOTIONAL</div>
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 4 }}>
                    {calc.lots} Lots ({calc.baseUnits.toFixed(3)} {spec.unit})
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                    Notional: {fmtMoney(calc.actualNotional)}
                  </div>
                </div>

                <div style={{ background: panelBg, border: `1px solid rgba(5,150,105,0.4)`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#059669' }}>PROJECTED PROFIT IF TP HITS</div>
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#059669', marginTop: 4 }}>
                    {fmtMoney(calc.netTpUsd, true)} ({calc.tpRoiPct >= 0 ? '+' : ''}
                    {calc.tpRoiPct.toFixed(1)}%)
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                    After fees + 18% GST ({fmtMoney(calc.tpTotalFeesGst)})
                  </div>
                </div>

                <div style={{ background: panelBg, border: `1px solid rgba(220,38,38,0.4)`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#DC2626' }}>PROJECTED LOSS IF SL HITS</div>
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#DC2626', marginTop: 4 }}>
                    {fmtMoney(calc.netSlUsd, true)} ({calc.slRoiPct.toFixed(1)}%)
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                    After taker fees + GST ({fmtMoney(calc.slTotalFeesGst)})
                  </div>
                </div>

                <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: muted }}>RISK : REWARD &amp; REALIZED</div>
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 4 }}>
                    1 : {calc.rr.toFixed(2)}
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                    MFE <span style={{ color: '#059669' }}>+{replay?.mfeR.toFixed(2) ?? '0.00'}R</span> / MAE{' '}
                    <span style={{ color: '#DC2626' }}>-{replay?.maeR.toFixed(2) ?? '0.00'}R</span>
                  </div>
                </div>

                <div style={{ background: panelBg, border: `1px solid rgba(217,119,6,0.4)`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#D97706', display: 'flex', alignItems: 'center', gap: 4 }}>
                    <AlertTriangle size={11} /> EST. ISOLATED LIQ PRICE
                  </div>
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#D97706', marginTop: 4 }}>
                    ${fmt(calc.liqPx, symbol === 'XRPUSD' ? 4 : 2)}
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                    Entry ${fmt(activeSig.entry_price)} · MMR {(spec.mmr * 100).toFixed(2)}%
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Visual Historical Execution Chart + Entry/TP/SL Zone Overlay */}
          <div
            style={{
              border: `1px solid ${borderCol}`,
              borderRadius: 12,
              overflow: 'hidden',
              background: panelBg,
            }}
          >
            <div
              style={{
                padding: '9px 14px',
                borderBottom: `1px solid ${borderCol}`,
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                flexWrap: 'wrap',
                gap: 8,
                fontSize: 11,
                fontFamily: 'JetBrains Mono, monospace',
              }}
            >
              <span style={{ fontWeight: 700, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Activity size={13} /> Historical Execution Window (-30 to +45 bars)
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', color: muted }}>
                <span>
                  Entry: <strong style={{ color: '#2563EB' }}>${fmt(activeSig.entry_price)}</strong>
                </span>
                <span>
                  Stop-Loss: <strong style={{ color: '#DC2626' }}>${fmt(activeSig.stop_loss)}</strong>
                </span>
                <span>
                  Take-Profit: <strong style={{ color: '#059669' }}>${fmt(activeSig.take_profit)}</strong>
                </span>
                <button
                  type="button"
                  onClick={handleResetView}
                  title="Reset pan & zoom to full -30..+45 execution window"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    padding: '4px 9px',
                    borderRadius: 6,
                    border: `1px solid ${borderCol}`,
                    background: surfaceBg,
                    color: ink,
                    fontSize: 10,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    cursor: 'pointer',
                  }}
                >
                  <RotateCcw size={11} strokeWidth={1.75} />
                  Reset View
                </button>
              </div>
            </div>

            <div ref={wrapperRef} style={{ position: 'relative', width: '100%', height: 360 }}>
              <div ref={containerRef} style={{ width: '100%', height: 360 }} />
              <svg
                style={{
                  position: 'absolute',
                  inset: 0,
                  width: '100%',
                  height: '100%',
                  overflow: 'hidden',
                  pointerEvents: 'none',
                  zIndex: 10,
                }}
              >
                {zoneCoords && (
                  <g>
                    {/* Take-Profit Green Zone */}
                    <rect
                      x={zoneCoords.x1}
                      y={Math.min(zoneCoords.yEntry, zoneCoords.yTarget)}
                      width={zoneCoords.x2 - zoneCoords.x1}
                      height={Math.max(4, Math.abs(zoneCoords.yTarget - zoneCoords.yEntry))}
                      fill="rgba(5, 150, 105, 0.18)"
                      stroke="#059669"
                      strokeWidth={1.2}
                    />
                    {/* Stop-Loss Red Zone */}
                    <rect
                      x={zoneCoords.x1}
                      y={Math.min(zoneCoords.yEntry, zoneCoords.yStop)}
                      width={zoneCoords.x2 - zoneCoords.x1}
                      height={Math.max(4, Math.abs(zoneCoords.yStop - zoneCoords.yEntry))}
                      fill="rgba(220, 38, 38, 0.18)"
                      stroke="#DC2626"
                      strokeWidth={1.2}
                    />
                    {/* Entry Horizontal Line */}
                    <line
                      x1={zoneCoords.x1}
                      y1={zoneCoords.yEntry}
                      x2={zoneCoords.x2}
                      y2={zoneCoords.yEntry}
                      stroke="#2563EB"
                      strokeWidth={1.6}
                    />
                  </g>
                )}
              </svg>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

const SignalReplayModal = React.memo(SignalReplayModalInner, (prev, next) => {
  const prevOpen = prev.isOpen ?? Boolean(prev.signal);
  const nextOpen = next.isOpen ?? Boolean(next.signal);
  if (prevOpen !== nextOpen) return false;
  if (!prevOpen && !nextOpen) return prev.dark === next.dark;
  return (
    prev.signal?.timestamp === next.signal?.timestamp &&
    prev.signal?.side === next.signal?.side &&
    prev.symbol === next.symbol &&
    prev.resolution === next.resolution &&
    prev.dark === next.dark
  );
});

export default SignalReplayModal;
