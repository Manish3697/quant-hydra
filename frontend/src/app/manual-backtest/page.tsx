'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  IChartApi,
  ISeriesApi,
  LineStyle,
  SeriesMarker,
  SeriesType,
  TickMarkType,
  UTCTimestamp,
  createChart,
} from 'lightweight-charts';
import {
  ChevronLeft,
  ChevronRight,
  ChevronsRight,
  Crosshair,
  Download,
  Eye,
  EyeOff,
  FastForward,
  FileJson,
  Magnet,
  Moon,
  Pause,
  Play,
  RotateCcw,
  SkipForward,
  Square,
  Sun,
  Trash2,
} from 'lucide-react';
import {
  FibIcon,
  HorizontalLineIcon,
  LongPosIcon,
  MeasureIcon,
  ShortPosIcon,
  TrendlineIcon,
} from '../../components/TradingIcons';
import HydraLogo from '../../components/HydraLogo';
import DrawingOverlay from '../../components/DrawingOverlay';
import { fetchWithTimeout } from '../../lib/delta';
import {
  Candle,
  DrawingItem,
  DrawingTool,
  OverlayPoint,
  SignalsResponse,
  StrategyId,
  SymbolCode,
  TimeframeCode,
} from '../../types/trading';

const SYMBOLS: SymbolCode[] = ['ETHUSD', 'BTCUSD', 'XAUTUSD', 'SOLUSD', 'ZECUSD', 'XRPUSD'];
const TIMEFRAMES: { label: string; value: TimeframeCode; secs: number }[] = [
  { label: '5m', value: '5m', secs: 300 },
  { label: '15m', value: '15m', secs: 900 },
  { label: '1h', value: '1h', secs: 3600 },
  { label: '4h', value: '4h', secs: 14400 },
];

const SPECS: Record<SymbolCode, { lot: number; maxLev: number; mmr: number }> = {
  ETHUSD: { lot: 0.01, maxLev: 200, mmr: 0.0025 },
  BTCUSD: { lot: 0.001, maxLev: 200, mmr: 0.0025 },
  XAUTUSD: { lot: 0.001, maxLev: 100, mmr: 0.005 },
  SOLUSD: { lot: 1.0, maxLev: 100, mmr: 0.005 },
  ZECUSD: { lot: 0.1, maxLev: 100, mmr: 0.005 },
  XRPUSD: { lot: 1.0, maxLev: 100, mmr: 0.005 },
};

interface SimPosition {
  id: number;
  side: 'LONG' | 'SHORT';
  orderType: 'market' | 'limit';
  status: 'OPEN' | 'PENDING';
  lots: number;
  leverage: number;
  entryPrice: number;
  stopLoss: number | null;
  takeProfit: number | null;
  liqPrice: number;
  initialMargin: number;
  entryFeeWithGst: number;
  openedTime: number;
}

interface SimClosedTrade {
  id: number;
  side: 'LONG' | 'SHORT';
  lots: number;
  leverage: number;
  entryPrice: number;
  exitPrice: number;
  openedTime: number;
  closedTime: number;
  feesWithGst: number;
  netPnl: number;
  exitReason: 'TP_HIT' | 'SL_HIT' | 'LIQUIDATED' | 'MANUAL_CLOSE';
}

function fmt(val: number | null | undefined, d = 2): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  return val.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtIST(unixSec: number, tickType?: TickMarkType): string {
  const date = new Date(unixSec * 1000);
  if (tickType === TickMarkType.DayOfMonth || tickType === TickMarkType.Month) {
    return date.toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' });
  }
  return date.toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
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

export default function ManualBacktestPage() {
  const [dark, setDark] = useState(false);
  const [symbol, setSymbol] = useState<SymbolCode>('ETHUSD');
  const [resolution, setResolution] = useState<TimeframeCode>('15m');
  const [startBalance, setStartBalance] = useState<number>(10000);
  const [balance, setBalance] = useState<number>(10000);
  const [peakEquity, setPeakEquity] = useState<number>(10000);
  const [maxDdPct, setMaxDdPct] = useState<number>(0);

  // Replay State
  const [allCandles, setAllCandles] = useState<Candle[]>([]);
  const [signalsResp, setSignalsResp] = useState<SignalsResponse | null>(null);
  const [replayIndex, setReplayIndex] = useState<number>(100);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<1 | 2 | 5 | 10>(1);
  const [showOverlay, setShowOverlay] = useState(true);
  const [strategyOverlay, setStrategyOverlay] = useState<StrategyId>('rp-strategy');

  // Drawings
  const [activeTool, setActiveTool] = useState<DrawingTool>('crosshair');
  const [drawings, setDrawings] = useState<DrawingItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [magnetMode, setMagnetMode] = useState(false);

  // Manual Execution Ticket
  const [side, setSide] = useState<'LONG' | 'SHORT'>('LONG');
  const [orderType, setOrderType] = useState<'market' | 'limit'>('market');
  const [leverage, setLeverage] = useState<number>(20);
  const [lots, setLots] = useState<number>(25);
  const [limitPx, setLimitPx] = useState<string>('');
  const [slInput, setSlInput] = useState<string>('');
  const [tpInput, setTpInput] = useState<string>('');
  const [positions, setPositions] = useState<SimPosition[]>([]);
  const [closedTrades, setClosedTrades] = useState<SimClosedTrade[]>([]);
  const [equityHistory, setEquityHistory] = useState<{ time: number; equity: number }[]>([]);
  const [notice, setNotice] = useState<string | null>(null);

  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const candleSeriesRef = useRef<ISeriesApi<SeriesType> | any>(null);
  const [chartVersion, setChartVersion] = useState(0);
  const [isScrolledAway, setIsScrolledAway] = useState(false);

  const barSeconds = useMemo(
    () => TIMEFRAMES.find((t) => t.value === resolution)?.secs ?? 900,
    [resolution]
  );

  // Fetch Historical Data for Studio
  const loadHistory = useCallback(async () => {
    setPlaying(false);
    try {
      const [cRes, sRes] = await Promise.all([
        fetchWithTimeout(`/api/candles/${symbol}?resolution=${resolution}&limit=1500&sync=true`, {}, 5000),
        fetchWithTimeout(`/api/signals/${symbol}?resolution=${resolution}&strategy=${strategyOverlay}&sync=false`, {}, 5000),
      ]);
      if (cRes.ok) {
        const cJson = await cRes.json();
        const rows: Candle[] = cJson.candles || [];
        setAllCandles(rows);
        setReplayIndex(Math.min(Math.max(60, Math.floor(rows.length * 0.45)), Math.max(0, rows.length - 1)));
        setNotice(null);
      } else {
        setNotice(`API error HTTP ${cRes.status} — retrying in 3s…`);
      }
      if (sRes.ok) setSignalsResp(await sRes.json());
    } catch {
      setNotice('API Offline (Port 8000) — retrying in 3s…');
    }
  }, [symbol, resolution, strategyOverlay]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  useEffect(() => {
    if (allCandles.length > 0) return;
    const retryId = setInterval(() => {
      loadHistory();
    }, 3000);
    return () => clearInterval(retryId);
  }, [allCandles.length, loadHistory]);

  const resetSession = (newStartBal = startBalance) => {
    setPlaying(false);
    setBalance(newStartBal);
    setPeakEquity(newStartBal);
    setMaxDdPct(0);
    setPositions([]);
    setClosedTrades([]);
    setEquityHistory([]);
    setNotice(`Session reset ($${fmt(newStartBal, 0)})`);
  };

  // Strict Zero-Spoiler Slice
  const visibleCandles = useMemo(
    () => allCandles.slice(0, Math.max(1, replayIndex + 1)),
    [allCandles, replayIndex]
  );
  const currentBar = visibleCandles[visibleCandles.length - 1] ?? null;

  const visibleOverlays: OverlayPoint[] = useMemo(() => {
    if (!currentBar || !signalsResp?.overlays) return [];
    return signalsResp.overlays.filter((o) => o.time <= currentBar.time);
  }, [signalsResp, currentBar]);

  // Process Bar Step Simulation (Limit Fills, Liquidations, SL, TP + 18% GST)
  const evaluateBarTransition = useCallback(
    (bar: Candle, curPositions: SimPosition[], curBalance: number, curPeak: number, curMaxDd: number) => {
      const spec = SPECS[symbol];
      const takerFee = 0.0005;
      const makerFee = 0.0002;
      const gstRate = 0.18;

      let nextBal = curBalance;
      const remaining: SimPosition[] = [];
      const newlyClosed: SimClosedTrade[] = [];

      for (const p of curPositions) {
        let activeP = { ...p };

        // 1. Check pending limit fill
        if (activeP.status === 'PENDING') {
          const filled =
            (activeP.side === 'LONG' && bar.low <= activeP.entryPrice) ||
            (activeP.side === 'SHORT' && bar.high >= activeP.entryPrice);
          if (!filled) {
            remaining.push(activeP);
            continue;
          }
          activeP.status = 'OPEN';
          activeP.openedTime = bar.time;
        }

        // 2. Check Virtual Liquidation FIRST
        const hitLiq =
          (activeP.side === 'LONG' && bar.low <= activeP.liqPrice) ||
          (activeP.side === 'SHORT' && bar.high >= activeP.liqPrice);

        if (hitLiq) {
          const exitFeeGst = activeP.lots * spec.lot * activeP.liqPrice * takerFee * (1 + gstRate);
          const loss = -(activeP.initialMargin + activeP.entryFeeWithGst + exitFeeGst);
          nextBal = Math.max(0, nextBal + loss);
          newlyClosed.push({
            id: activeP.id,
            side: activeP.side,
            lots: activeP.lots,
            leverage: activeP.leverage,
            entryPrice: activeP.entryPrice,
            exitPrice: activeP.liqPrice,
            openedTime: activeP.openedTime,
            closedTime: bar.time,
            feesWithGst: Number((activeP.entryFeeWithGst + exitFeeGst).toFixed(4)),
            netPnl: Number(loss.toFixed(4)),
            exitReason: 'LIQUIDATED',
          });
          continue;
        }

        // 3. Check Stop-Loss
        const hitSl =
          activeP.stopLoss !== null &&
          ((activeP.side === 'LONG' && bar.low <= activeP.stopLoss) ||
            (activeP.side === 'SHORT' && bar.high >= activeP.stopLoss));
        if (hitSl && activeP.stopLoss !== null) {
          const exitPx = activeP.stopLoss;
          const exitFeeGst = activeP.lots * spec.lot * exitPx * takerFee * (1 + gstRate);
          const gross =
            activeP.side === 'LONG'
              ? (exitPx - activeP.entryPrice) * activeP.lots * spec.lot
              : (activeP.entryPrice - exitPx) * activeP.lots * spec.lot;
          const net = gross - activeP.entryFeeWithGst - exitFeeGst;
          nextBal += net;
          newlyClosed.push({
            id: activeP.id,
            side: activeP.side,
            lots: activeP.lots,
            leverage: activeP.leverage,
            entryPrice: activeP.entryPrice,
            exitPrice: exitPx,
            openedTime: activeP.openedTime,
            closedTime: bar.time,
            feesWithGst: Number((activeP.entryFeeWithGst + exitFeeGst).toFixed(4)),
            netPnl: Number(net.toFixed(4)),
            exitReason: 'SL_HIT',
          });
          continue;
        }

        // 4. Check Take-Profit
        const hitTp =
          activeP.takeProfit !== null &&
          ((activeP.side === 'LONG' && bar.high >= activeP.takeProfit) ||
            (activeP.side === 'SHORT' && bar.low <= activeP.takeProfit));
        if (hitTp && activeP.takeProfit !== null) {
          const exitPx = activeP.takeProfit;
          const exitFeeGst = activeP.lots * spec.lot * exitPx * makerFee * (1 + gstRate);
          const gross =
            activeP.side === 'LONG'
              ? (exitPx - activeP.entryPrice) * activeP.lots * spec.lot
              : (activeP.entryPrice - exitPx) * activeP.lots * spec.lot;
          const net = gross - activeP.entryFeeWithGst - exitFeeGst;
          nextBal += net;
          newlyClosed.push({
            id: activeP.id,
            side: activeP.side,
            lots: activeP.lots,
            leverage: activeP.leverage,
            entryPrice: activeP.entryPrice,
            exitPrice: exitPx,
            openedTime: activeP.openedTime,
            closedTime: bar.time,
            feesWithGst: Number((activeP.entryFeeWithGst + exitFeeGst).toFixed(4)),
            netPnl: Number(net.toFixed(4)),
            exitReason: 'TP_HIT',
          });
          continue;
        }

        remaining.push(activeP);
      }

      const nextPeak = Math.max(curPeak, nextBal);
      const dd = nextPeak > 0 ? ((nextPeak - nextBal) / nextPeak) * 100 : 0;
      const nextMaxDd = Math.max(curMaxDd, dd);

      return { remaining, newlyClosed, nextBal, nextPeak, nextMaxDd };
    },
    [symbol]
  );

  const stepForward = useCallback(
    (bars = 1) => {
      if (allCandles.length === 0) return;
      const targetIdx = Math.min(allCandles.length - 1, replayIndex + bars);
      if (targetIdx <= replayIndex) {
        setPlaying(false);
        return;
      }

      let curPos = positions;
      let curBal = balance;
      let curPeak = peakEquity;
      let curDd = maxDdPct;
      const newClosed: SimClosedTrade[] = [];
      const newEqPoints: { time: number; equity: number }[] = [];

      for (let idx = replayIndex + 1; idx <= targetIdx; idx++) {
        const b = allCandles[idx];
        const res = evaluateBarTransition(b, curPos, curBal, curPeak, curDd);
        curPos = res.remaining;
        curBal = res.nextBal;
        curPeak = res.nextPeak;
        curDd = res.nextMaxDd;
        newClosed.push(...res.newlyClosed);
        newEqPoints.push({ time: b.time, equity: Number(curBal.toFixed(2)) });
      }

      setPositions(curPos);
      setBalance(curBal);
      setPeakEquity(curPeak);
      setMaxDdPct(curDd);
      if (newClosed.length > 0) setClosedTrades((prev) => [...newClosed, ...prev]);
      setEquityHistory((prev) => [...prev, ...newEqPoints]);
      setReplayIndex(targetIdx);
    },
    [allCandles, replayIndex, positions, balance, peakEquity, maxDdPct, evaluateBarTransition]
  );

  useEffect(() => {
    if (!playing) return;
    const ms = Math.max(70, Math.round(700 / speed));
    const id = setInterval(() => stepForward(1), ms);
    return () => clearInterval(id);
  }, [playing, speed, stepForward]);

  const placeManualReplayOrder = () => {
    if (!currentBar) return;
    const spec = SPECS[symbol];
    const lev = Math.min(Math.max(1, leverage), spec.maxLev);
    const qty = Math.max(1, Math.floor(lots));
    const entry = orderType === 'market' ? currentBar.close : Number(limitPx) || currentBar.close;
    const notional = qty * spec.lot * entry;
    const initMargin = notional / lev;
    const feeRate = orderType === 'market' ? 0.0005 : 0.0002;
    const entryFeeGst = notional * feeRate * 1.18;

    const usedM = positions.reduce((acc, p) => acc + p.initialMargin, 0);
    if (initMargin + entryFeeGst > balance - usedM) {
      setNotice(`Insufficient replay margin (need $${fmt(initMargin + entryFeeGst)})`);
      return;
    }

    const liq =
      side === 'LONG'
        ? entry * (1 - 1 / lev + spec.mmr)
        : entry * (1 + 1 / lev - spec.mmr);

    const pos: SimPosition = {
      id: Date.now(),
      side,
      orderType,
      status: orderType === 'market' ? 'OPEN' : 'PENDING',
      lots: qty,
      leverage: lev,
      entryPrice: Number(entry.toFixed(4)),
      stopLoss: slInput ? Number(slInput) : null,
      takeProfit: tpInput ? Number(tpInput) : null,
      liqPrice: Number(liq.toFixed(4)),
      initialMargin: Number(initMargin.toFixed(4)),
      entryFeeWithGst: Number(entryFeeGst.toFixed(4)),
      openedTime: currentBar.time,
    };
    setPositions((prev) => [pos, ...prev]);
    setNotice(`${orderType.toUpperCase()} ${side} ${qty} lots @ $${fmt(entry)} (${lev}x) · Liq $${fmt(liq)}`);
  };

  const closeReplayPosNow = (id: number) => {
    if (!currentBar) return;
    const p = positions.find((x) => x.id === id);
    if (!p) return;
    const spec = SPECS[symbol];
    if (p.status === 'PENDING') {
      setPositions((prev) => prev.filter((x) => x.id !== id));
      return;
    }
    const exitPx = currentBar.close;
    const exitFeeGst = p.lots * spec.lot * exitPx * 0.0005 * 1.18;
    const gross = p.side === 'LONG' ? (exitPx - p.entryPrice) * p.lots * spec.lot : (p.entryPrice - exitPx) * p.lots * spec.lot;
    const net = gross - p.entryFeeWithGst - exitFeeGst;
    setBalance((b) => b + net);
    setClosedTrades((prev) => [
      {
        id: p.id,
        side: p.side,
        lots: p.lots,
        leverage: p.leverage,
        entryPrice: p.entryPrice,
        exitPrice: exitPx,
        openedTime: p.openedTime,
        closedTime: currentBar.time,
        feesWithGst: Number((p.entryFeeWithGst + exitFeeGst).toFixed(4)),
        netPnl: Number(net.toFixed(4)),
        exitReason: 'MANUAL_CLOSE',
      },
      ...prev,
    ]);
    setPositions((prev) => prev.filter((x) => x.id !== id));
  };

  // Init Chart
  useEffect(() => {
    if (!chartContainerRef.current) return;
    const bg = dark ? '#131722' : '#FFFFFF';
    const ink = dark ? '#F3F4F6' : '#0A0A0A';
    const border = dark ? '#2A2E39' : '#E5E7EB';

    const chart = createChart(chartContainerRef.current, {
      layout: { background: { type: ColorType.Solid, color: bg }, textColor: ink, fontFamily: "'JetBrains Mono', monospace", fontSize: 11 },
      grid: { vertLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted }, horzLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: border },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, tickMarkFormatter: (t: UTCTimestamp, tt: TickMarkType) => fmtIST(Number(t), tt) },
      localization: { timeFormatter: (t: UTCTimestamp) => fmtISTFull(Number(t)) },
      width: chartContainerRef.current.clientWidth,
      height: 520,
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
    candleSeriesRef.current = cSeries;
    setChartVersion((v) => v + 1);

    const onScrollRange = () => {
      if (!chartRef.current) return;
      try {
        setIsScrolledAway(chartRef.current.timeScale().scrollPosition() < -1.5);
      } catch {
        /* ignore */
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onScrollRange);

    const obs = new ResizeObserver(() => {
      if (!chartRef.current || !chartContainerRef.current) return;
      try { chartRef.current.resize(chartContainerRef.current.clientWidth, 520); } catch { /* ignore */ }
    });
    obs.observe(chartContainerRef.current);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.shiftKey && e.key === 'ArrowRight') {
        e.preventDefault();
        try {
          chartRef.current?.timeScale().scrollToRealTime();
          setIsScrolledAway(false);
        } catch {
          /* ignore */
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);

    return () => {
      window.removeEventListener('keydown', onKeyDown);
      obs.disconnect();
      try { chart.timeScale().unsubscribeVisibleLogicalRangeChange(onScrollRange); } catch { /* ignore */ }
      candleSeriesRef.current = null;
      chartRef.current = null;
      try { chart.remove(); } catch { /* ignore */ }
    };
  }, [dark]);

  useEffect(() => {
    if (!candleSeriesRef.current || visibleCandles.length === 0) return;
    candleSeriesRef.current.setData(
      visibleCandles.map((c) => ({ time: c.time as UTCTimestamp, open: c.open, high: c.high, low: c.low, close: c.close }))
    );

    if (showOverlay && currentBar && signalsResp?.signals) {
      const visibleTimes = new Set(visibleCandles.map((c) => c.time));
      const markers: SeriesMarker<UTCTimestamp>[] = signalsResp.signals
        .filter((s) => visibleTimes.has(s.timestamp))
        .map((s) => ({
          time: s.timestamp as UTCTimestamp,
          position: s.side === 'LONG' ? 'belowBar' : 'aboveBar',
          color: s.side === 'LONG' ? '#059669' : '#DC2626',
          shape: s.side === 'LONG' ? 'arrowUp' : 'arrowDown',
          text: s.side,
        }));
      candleSeriesRef.current.setMarkers(markers);
    } else {
      candleSeriesRef.current.setMarkers([]);
    }
  }, [visibleCandles, showOverlay, currentBar, signalsResp, chartVersion]);

  // Export Journal (.csv / .json)
  const exportJournal = (format: 'csv' | 'json') => {
    const content =
      format === 'json'
        ? JSON.stringify({ symbol, resolution, startBalance, finalBalance: balance, trades: closedTrades }, null, 2)
        : [
            'id,side,lots,leverage,entryPrice,exitPrice,openedTime,closedTime,feesWithGst,netPnl,exitReason',
            ...closedTrades.map((t) =>
              [t.id, t.side, t.lots, t.leverage, t.entryPrice, t.exitPrice, t.openedTime, t.closedTime, t.feesWithGst, t.netPnl, t.exitReason].join(',')
            ),
          ].join('\n');

    const blob = new Blob([content], { type: format === 'json' ? 'application/json' : 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `QuantHydra_ManualReplay_${symbol}_${resolution}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // Scorecard stats
  const wins = closedTrades.filter((t) => t.netPnl > 0);
  const losses = closedTrades.filter((t) => t.netPnl <= 0);
  const winRate = closedTrades.length > 0 ? (wins.length / closedTrades.length) * 100 : 0;
  const grossW = wins.reduce((a, b) => a + b.netPnl, 0);
  const grossL = Math.abs(losses.reduce((a, b) => a + b.netPnl, 0));
  const profitFactor = grossL > 0 ? grossW / grossL : grossW > 0 ? 99.99 : 0;
  const liqCount = closedTrades.filter((t) => t.exitReason === 'LIQUIDATED').length;

  const spec = SPECS[symbol];
  const unrealPnl = currentBar
    ? positions.reduce((acc, p) => {
        if (p.status !== 'OPEN') return acc;
        const g = p.side === 'LONG' ? (currentBar.close - p.entryPrice) * p.lots * spec.lot : (p.entryPrice - currentBar.close) * p.lots * spec.lot;
        return acc + g - p.entryFeeWithGst;
      }, 0)
    : 0;

  const bgCanvas = dark ? '#0B0E14' : '#FFFFFF';
  const bgPanel = dark ? '#131722' : '#FFFFFF';
  const bgSurface = dark ? '#1A1F2E' : '#F9FAFB';
  const border = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  return (
    <div style={{ minHeight: '100vh', background: bgCanvas, color: ink }}>
      {/* Studio Header & Setup Bar */}
      <header style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', padding: '10px 20px', borderBottom: `1px solid ${border}`, background: bgPanel, gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <HydraLogo size={30} dark={dark} />
          <div>
            <div style={{ fontSize: 14, fontWeight: 700 }}>Manual Backtest &amp; Bar Replay Studio</div>
            <div style={{ fontSize: 10, color: muted }}>Zero-Spoiler Historical Execution · Virtual Delta Margin</div>
          </div>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <select value={symbol} onChange={(e) => setSymbol(e.target.value as SymbolCode)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 12, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>
            {SYMBOLS.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <select value={resolution} onChange={(e) => setResolution(e.target.value as TimeframeCode)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 12, fontWeight: 600, fontFamily: 'JetBrains Mono, monospace' }}>
            {TIMEFRAMES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select>
          <select value={strategyOverlay} onChange={(e) => setStrategyOverlay(e.target.value as StrategyId)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
            <option value="rp-strategy">Overlay: RP Strategy</option>
            <option value="qhs-strategy">Overlay: QHS Strategy</option>
            <option value="brad-goh-market-structure">Overlay: Brad Goh Structure</option>
            <option value="session-orb">Overlay: Session ORB</option>
          </select>
          <button onClick={() => setShowOverlay((s) => !s)} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 9px', fontSize: 11, cursor: 'pointer' }}>
            {showOverlay ? <Eye size={13} /> : <EyeOff size={13} />} Overlays
          </button>
          <input type="number" value={startBalance} onChange={(e) => setStartBalance(Number(e.target.value) || 10000)} style={{ width: 85, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 12, fontFamily: 'JetBrains Mono, monospace' }} />
          <button onClick={() => resetSession(startBalance)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 9px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}>
            <RotateCcw size={12} /> Reset
          </button>
          <button onClick={() => setDark((d) => !d)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 9px', cursor: 'pointer', display: 'inline-flex', alignItems: 'center' }}>
            {dark ? <Sun size={14} /> : <Moon size={14} />}
          </button>
        </div>
      </header>

      {/* Studio Main Grid */}
      <div style={{ maxWidth: 1540, margin: '0 auto', padding: 16, display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 340px', gap: 16 }}>
        {/* LEFT: Playback Controls + Zero-Spoiler Chart + Scorecard */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {/* Playback Bar */}
          <div style={{ background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, padding: '8px 14px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, fontSize: 12, fontFamily: 'JetBrains Mono, monospace' }}>
            <button onClick={() => setReplayIndex((i) => Math.max(20, i - 1))} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 5, padding: '5px 9px', cursor: 'pointer' }}>
              <ChevronLeft size={13} /> -1 Bar
            </button>
            <button onClick={() => setPlaying((p) => !p)} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: '#2563EB', color: '#FFFFFF', border: 'none', borderRadius: 5, padding: '5px 12px', fontWeight: 700, cursor: 'pointer' }}>
              {playing ? <Pause size={13} /> : <Play size={13} />} {playing ? 'Pause' : 'Play'}
            </button>
            <button onClick={() => stepForward(1)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 5, padding: '5px 9px', cursor: 'pointer' }}>
              +1 Bar <ChevronRight size={13} />
            </button>
            <button onClick={() => stepForward(4)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 5, padding: '5px 9px', cursor: 'pointer' }}>
              +4 Bars (1H) <FastForward size={13} />
            </button>
            {([1, 2, 5, 10] as const).map((sp) => (
              <button key={sp} onClick={() => setSpeed(sp)} style={{ background: speed === sp ? (dark ? '#F3F4F6' : '#0A0A0A') : bgSurface, color: speed === sp ? (dark ? '#0B0E14' : '#FFFFFF') : muted, border: `1px solid ${border}`, borderRadius: 4, padding: '4px 7px', cursor: 'pointer' }}>
                {sp}x
              </button>
            ))}
            <input type="range" min={30} max={Math.max(30, allCandles.length - 1)} value={replayIndex} onChange={(e) => setReplayIndex(Number(e.target.value))} style={{ flex: 1 }} />
            <span style={{ fontSize: 11, color: muted }}>
              {currentBar ? `${fmtISTFull(currentBar.time)} · $${fmt(currentBar.close)}` : 'Loading…'}
            </span>
          </div>

          {/* Chart + Drawing Tools */}
          <div style={{ background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, overflow: 'hidden', display: 'flex' }}>
            <div style={{ width: 46, borderRight: `1px solid ${border}`, display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '8px 4px', gap: 6 }}>
              {[
                { id: 'crosshair' as DrawingTool, icon: <Crosshair size={15} />, lbl: 'Crosshair' },
                { id: 'trendline' as DrawingTool, icon: <TrendlineIcon size={15} />, lbl: 'Trendline' },
                { id: 'hline' as DrawingTool, icon: <HorizontalLineIcon size={15} />, lbl: 'H-Line' },
                { id: 'fib' as DrawingTool, icon: <FibIcon size={15} />, lbl: 'Fib' },
                { id: 'long_pos' as DrawingTool, icon: <LongPosIcon size={15} />, lbl: 'Long R:R' },
                { id: 'short_pos' as DrawingTool, icon: <ShortPosIcon size={15} />, lbl: 'Short R:R' },
                { id: 'rect' as DrawingTool, icon: <Square size={14} />, lbl: 'Zone' },
                { id: 'measure' as DrawingTool, icon: <MeasureIcon size={15} />, lbl: 'Measure' },
              ].map((t) => (
                <button key={t.id} title={t.lbl} onClick={() => setActiveTool(t.id)} style={{ width: 34, height: 30, borderRadius: 5, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: `1px solid ${activeTool === t.id ? ink : 'transparent'}`, background: activeTool === t.id ? bgSurface : 'transparent', color: activeTool === t.id ? ink : muted, cursor: 'pointer' }}>
                  {t.icon}
                </button>
              ))}
              <button title="Magnet" onClick={() => setMagnetMode((m) => !m)} style={{ width: 34, height: 28, borderRadius: 5, border: 'none', background: magnetMode ? 'rgba(37,99,235,0.14)' : 'transparent', color: magnetMode ? '#2563EB' : muted, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
                <Magnet size={14} />
              </button>
              <button title="Clear Drawings" onClick={() => setDrawings([])} style={{ width: 34, height: 28, borderRadius: 5, border: 'none', background: 'transparent', color: '#DC2626', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
                <Trash2 size={14} />
              </button>
            </div>

            <div style={{ flex: 1, position: 'relative' }}>
              <div ref={chartContainerRef} style={{ width: '100%', height: 520 }} />
              {visibleCandles.length > 0 && (
                <div
                  className="qh-scroll-btn-wrap"
                  style={{ position: 'absolute', bottom: 34, right: 78, zIndex: 25, pointerEvents: 'auto' }}
                >
                  <div
                    className="qh-scroll-tooltip"
                    style={{
                      position: 'absolute',
                      bottom: '120%',
                      right: 0,
                      whiteSpace: 'nowrap',
                      background: '#0A0A0A',
                      color: '#FFFFFF',
                      fontSize: 11,
                      fontFamily: 'JetBrains Mono, monospace',
                      fontWeight: 600,
                      padding: '5px 9px',
                      borderRadius: 6,
                      boxShadow: '0 6px 18px rgba(0,0,0,0.28)',
                      border: '1px solid #2A2E39',
                    }}
                  >
                    Scroll to the most recent bar | Alt + Shift + →
                  </div>
                  <button
                    type="button"
                    aria-label="Scroll to the most recent bar"
                    onClick={() => {
                      try {
                        chartRef.current?.timeScale().scrollToRealTime();
                        setIsScrolledAway(false);
                      } catch {
                        // ignore
                      }
                    }}
                    style={{
                      width: 30,
                      height: 30,
                      borderRadius: '50%',
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      cursor: 'pointer',
                      opacity: isScrolledAway ? 1 : 0.42,
                      background: isScrolledAway ? '#2563EB' : bgPanel,
                      color: isScrolledAway ? '#FFFFFF' : ink,
                      border: `1px solid ${isScrolledAway ? '#2563EB' : border}`,
                      boxShadow: isScrolledAway ? '0 4px 14px rgba(37,99,235,0.4)' : '0 2px 8px rgba(0,0,0,0.12)',
                      transition: 'all 0.15s ease',
                    }}
                  >
                    <ChevronsRight size={15} strokeWidth={2} />
                  </button>
                </div>
              )}
              <DrawingOverlay
                symbol={symbol}
                chart={chartRef.current}
                series={candleSeriesRef.current}
                candles={visibleCandles}
                overlays={visibleOverlays}
                strategyOverlays={showOverlay ? signalsResp?.strategy_overlays : undefined}
                showFvg={showOverlay}
                activeTool={activeTool}
                magnetMode={magnetMode}
                locked={false}
                hidden={false}
                dark={dark}
                drawings={drawings}
                selectedId={selectedId}
                onSelectDrawing={setSelectedId}
                onAddDrawing={(it) => setDrawings((p) => [...p, it])}
                onUpdateDrawing={(it) => setDrawings((p) => p.map((x) => (x.id === it.id ? it : x)))}
                onDeleteDrawing={(id) => setDrawings((p) => p.filter((x) => x.id !== id))}
                onCloneDrawing={() => {}}
                onCreateAlert={() => {}}
                onToolDone={() => setActiveTool('crosshair')}
                barSeconds={barSeconds}
              />
            </div>
          </div>

          {/* Live Session Scorecard & Journal Export */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10 }}>
            <div className="stat-card">
              <div style={{ fontSize: 10, color: muted }}>VIRTUAL EQUITY</div>
              <div style={{ fontSize: 18, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>${fmt(balance + unrealPnl)}</div>
            </div>
            <div className="stat-card">
              <div style={{ fontSize: 10, color: muted }}>WIN RATE</div>
              <div style={{ fontSize: 18, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>{fmt(winRate, 1)}% ({closedTrades.length}T)</div>
            </div>
            <div className="stat-card">
              <div style={{ fontSize: 10, color: muted }}>PROFIT FACTOR</div>
              <div style={{ fontSize: 18, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: profitFactor >= 1.3 ? '#059669' : ink }}>{fmt(profitFactor, 2)}</div>
            </div>
            <div className="stat-card">
              <div style={{ fontSize: 10, color: muted }}>MAX DD / LIQS</div>
              <div style={{ fontSize: 18, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#DC2626' }}>-{fmt(maxDdPct, 2)}% · {liqCount} Liq</div>
            </div>
          </div>

          {/* Journal Table + Export */}
          <div className="chart-container">
            <div style={{ padding: '10px 16px', borderBottom: `1px solid ${border}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 13, fontWeight: 700 }}>Manual Replay Trade Journal ({closedTrades.length})</span>
              <div style={{ display: 'flex', gap: 8 }}>
                <button onClick={() => exportJournal('csv')} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 5, padding: '4px 10px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}>
                  <Download size={12} /> Export .CSV
                </button>
                <button onClick={() => exportJournal('json')} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 5, padding: '4px 10px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}>
                  <FileJson size={12} /> Export .JSON
                </button>
              </div>
            </div>
            <div style={{ maxHeight: 210, overflowY: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11, textAlign: 'left' }}>
                <thead>
                  <tr style={{ background: bgSurface, borderBottom: `1px solid ${border}`, color: muted }}>
                    <th style={{ padding: '8px 10px' }}>Side/Lev</th>
                    <th style={{ padding: '8px 10px' }}>Lots</th>
                    <th style={{ padding: '8px 10px' }}>Entry → Exit</th>
                    <th style={{ padding: '8px 10px' }}>Fees+GST</th>
                    <th style={{ padding: '8px 10px' }}>Net PnL</th>
                    <th style={{ padding: '8px 10px' }}>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {closedTrades.length === 0 ? (
                    <tr><td colSpan={6} style={{ padding: 18, textAlign: 'center', color: muted }}>Step bars forward and place trades on the right ticket.</td></tr>
                  ) : (
                    closedTrades.map((t) => (
                      <tr key={t.id} style={{ borderBottom: `1px solid ${border}` }}>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: t.side === 'LONG' ? '#059669' : '#DC2626' }}>{t.side} {t.leverage}x</td>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{t.lots}</td>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace' }}>${fmt(t.entryPrice)} → ${fmt(t.exitPrice)}</td>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace', color: muted }}>${fmt(t.feesWithGst, 4)}</td>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: t.netPnl >= 0 ? '#059669' : '#DC2626' }}>{t.netPnl >= 0 ? '+' : ''}${fmt(t.netPnl)}</td>
                        <td style={{ padding: '8px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{t.exitReason}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        {/* RIGHT SIDEBAR: MANUAL VIRTUAL EXECUTION TICKET */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <strong style={{ fontSize: 13 }}>Replay Virtual Order Ticket</strong>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
              <button onClick={() => setSide('LONG')} style={{ padding: '8px 0', borderRadius: 6, border: 'none', fontWeight: 700, fontSize: 12, cursor: 'pointer', background: side === 'LONG' ? '#059669' : bgSurface, color: side === 'LONG' ? '#FFFFFF' : muted }}>Long</button>
              <button onClick={() => setSide('SHORT')} style={{ padding: '8px 0', borderRadius: 6, border: 'none', fontWeight: 700, fontSize: 12, cursor: 'pointer', background: side === 'SHORT' ? '#DC2626' : bgSurface, color: side === 'SHORT' ? '#FFFFFF' : muted }}>Short</button>
            </div>

            <select value={orderType} onChange={(e) => setOrderType(e.target.value as 'market' | 'limit')} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px', fontSize: 12 }}>
              <option value="market">Market Order (0.05% + GST)</option>
              <option value="limit">Limit Order (0.02% + GST)</option>
            </select>

            {orderType === 'limit' && (
              <input type="number" step="any" placeholder={currentBar ? currentBar.close.toFixed(2) : 'Limit Price'} value={limitPx} onChange={(e) => setLimitPx(e.target.value)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontSize: 12 }} />
            )}

            <div>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, marginBottom: 4 }}>
                <span style={{ color: muted }}>Leverage (Max {spec.maxLev}x)</span>
                <strong style={{ fontFamily: 'JetBrains Mono, monospace', color: '#2563EB' }}>{leverage}x</strong>
              </div>
              <input type="range" min={1} max={spec.maxLev} value={Math.min(leverage, spec.maxLev)} onChange={(e) => setLeverage(Number(e.target.value))} style={{ width: '100%' }} />
            </div>

            <label style={{ fontSize: 11, color: muted }}>
              Lots ({spec.lot} {symbol.replace('USD', '')}/lot)
              <input type="number" min={1} value={lots} onChange={(e) => setLots(Math.max(1, Math.floor(Number(e.target.value) || 1)))} style={{ width: '100%', marginTop: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontSize: 12 }} />
            </label>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <input type="number" step="any" placeholder="Stop-Loss $" value={slInput} onChange={(e) => setSlInput(e.target.value)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }} />
              <input type="number" step="any" placeholder="Take-Profit $" value={tpInput} onChange={(e) => setTpInput(e.target.value)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }} />
            </div>

            <button onClick={placeManualReplayOrder} style={{ padding: '9px 0', borderRadius: 6, border: 'none', fontWeight: 700, fontSize: 12, cursor: 'pointer', background: side === 'LONG' ? '#059669' : '#DC2626', color: '#FFFFFF' }}>
              Execute Replay {side}
            </button>

            {notice && <div style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: muted }}>{notice}</div>}
          </div>

          {/* Active Replay Positions */}
          <div style={{ background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, padding: 14 }}>
            <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 8 }}>Active Replay Positions ({positions.length})</div>
            {positions.length === 0 ? (
              <div style={{ fontSize: 11, color: muted }}>No open positions.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {positions.map((p) => {
                  const u = currentBar && p.status === 'OPEN'
                    ? (p.side === 'LONG' ? (currentBar.close - p.entryPrice) * p.lots * spec.lot : (p.entryPrice - currentBar.close) * p.lots * spec.lot) - p.entryFeeWithGst
                    : 0;
                  return (
                    <div key={p.id} style={{ background: bgSurface, border: `1px solid ${border}`, borderRadius: 6, padding: 8, fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontWeight: 700 }}>
                        <span style={{ color: p.side === 'LONG' ? '#059669' : '#DC2626' }}>{p.side} {p.lots} ({p.leverage}x) [{p.status}]</span>
                        <span style={{ color: u >= 0 ? '#059669' : '#DC2626' }}>{u >= 0 ? '+' : ''}${fmt(u)}</span>
                      </div>
                      <div style={{ color: muted, marginTop: 3 }}>Entry ${fmt(p.entryPrice)} · Liq ${fmt(p.liqPrice)}</div>
                      <button onClick={() => closeReplayPosNow(p.id)} style={{ marginTop: 6, width: '100%', padding: '4px 0', borderRadius: 4, border: `1px solid ${border}`, background: bgPanel, color: '#DC2626', fontSize: 10, fontWeight: 700, cursor: 'pointer' }}>
                        {p.status === 'PENDING' ? 'Cancel Limit' : 'Close at Replay Price'}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
