'use client';

import React, { useEffect, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  IChartApi,
  LineStyle,
  LogicalRange,
  UTCTimestamp,
  createChart,
} from 'lightweight-charts';
import { Eye, EyeOff, GripHorizontal, Settings, X } from 'lucide-react';
import { ActiveIndicator, Candle } from '../types/trading';

interface OscillatorSubPanesProps {
  oscillators: ActiveIndicator[];
  candles?: Candle[];
  timestamps: number[];
  indData: Record<string, Record<string, unknown>>;
  mainChart: IChartApi | null;
  dark: boolean;
  isFullscreen?: boolean;
  hideAllOverlays: boolean;
  savedHeights?: Record<string, number>;
  volumeUpdaterRef?: React.MutableRefObject<((liveBar: Candle) => void) | null>;
  onHeightChange?: (uid: string, height: number) => void;
  onToggleVisible: (uid: string) => void;
  onOpenSettings: (uid: string) => void;
  onRemoveIndicator: (uid: string) => void;
}

function fmtVal(v: unknown, decimals = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  if (Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (Math.abs(v) >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
  return v.toFixed(decimals);
}

function lastFinite(arr: unknown): number | null {
  if (!Array.isArray(arr)) return null;
  for (let i = arr.length - 1; i >= 0; i--) {
    const v = arr[i];
    if (typeof v === 'number' && Number.isFinite(v)) return v;
  }
  return null;
}

function SingleOscillatorPane({
  ind,
  timestamps,
  payload,
  mainChart,
  dark,
  defaultHeight,
  onHeightChange,
  syncRef,
  suppressSubUntilRef,
  subChartsRef,
  onToggleVisible,
  onOpenSettings,
  onRemoveIndicator,
  volumeUpdaterRef,
}: {
  ind: ActiveIndicator;
  timestamps: number[];
  payload: Record<string, unknown>;
  mainChart: IChartApi | null;
  dark: boolean;
  defaultHeight: number;
  onHeightChange?: (uid: string, height: number) => void;
  syncRef: React.MutableRefObject<boolean>;
  suppressSubUntilRef: React.MutableRefObject<number>;
  subChartsRef: React.MutableRefObject<Map<string, IChartApi>>;
  onToggleVisible: (uid: string) => void;
  onOpenSettings: (uid: string) => void;
  onRemoveIndicator: (uid: string) => void;
  volumeUpdaterRef?: React.MutableRefObject<((liveBar: Candle) => void) | null>;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(defaultHeight);

  useEffect(() => {
    setHeight(defaultHeight);
  }, [defaultHeight]);

  const bgColor = dark ? '#131722' : '#FFFFFF';
  const gridColor = dark ? '#1E222D' : '#F3F4F6';
  const borderColor = dark ? '#2A2E39' : '#E5E7EB';
  const textColor = dark ? '#787B86' : '#6B7280';

  useEffect(() => {
    if (!containerRef.current || timestamps.length === 0) return;

    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: bgColor },
        textColor: dark ? '#D1D4DC' : '#0A0A0A',
        fontFamily: "'JetBrains Mono', monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: gridColor, style: LineStyle.Dotted },
        horzLines: { color: gridColor, style: LineStyle.Dotted },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#787B86', style: LineStyle.Dashed, width: 1 },
        horzLine: { color: '#787B86', style: LineStyle.Dashed, width: 1 },
      },
      rightPriceScale: {
        borderColor,
        minimumWidth: 70,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderColor,
        visible: false,
        rightOffset: 12,
        fixRightEdge: false,
      },
      width: containerRef.current.clientWidth,
      height,
    });

    subChartsRef.current.set(ind.uid, chart);

    const toLineData = (vals: unknown) => {
      if (!Array.isArray(vals)) return [];
      const out: ({ time: UTCTimestamp; value: number } | { time: UTCTimestamp })[] = [];
      const len = Math.min(timestamps.length, vals.length);
      for (let i = 0; i < len; i++) {
        const v = vals[i];
        if (typeof v === 'number' && Number.isFinite(v)) {
          out.push({ time: timestamps[i] as UTCTimestamp, value: v });
        } else {
          out.push({ time: timestamps[i] as UTCTimestamp });
        }
      }
      return out;
    };

    const addRefLine = (seriesObj: ReturnType<typeof chart.addLineSeries>, price: number, color: string) => {
      seriesObj.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
      });
    };

    if (ind.id === 'volume') {
      const volArr = (payload.volume as (number | null)[] | undefined) || [];
      const dirArr = (payload.color_dir as number[] | undefined) || [];
      const hist = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceLineVisible: false });
      hist.setData(
        timestamps.map((t, i) => {
          const v = volArr[i];
          if (typeof v !== 'number' || !Number.isFinite(v)) {
            return { time: t as UTCTimestamp };
          }
          return {
            time: t as UTCTimestamp,
            value: v,
            color: (dirArr[i] ?? 1) >= 0 ? 'rgba(38, 166, 154, 0.55)' : 'rgba(239, 83, 80, 0.55)',
          };
        })
      );
      const ma = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      ma.setData(toLineData(payload.vol_ma));
      if (volumeUpdaterRef) {
        volumeUpdaterRef.current = (liveBar: Candle) => {
          try {
            hist.update({
              time: liveBar.time as UTCTimestamp,
              value: liveBar.volume,
              color: liveBar.close >= liveBar.open ? 'rgba(38, 166, 154, 0.55)' : 'rgba(239, 83, 80, 0.55)',
            });
          } catch {
            // series disposed or out-of-order bar
          }
        };
      }
    } else if (ind.id === 'rsi') {
      const lRsi = chart.addLineSeries({ color: ind.color || '#7E57C2', lineWidth: 2, priceLineVisible: false });
      lRsi.setData(toLineData(payload.rsi));
      addRefLine(lRsi, 70, 'rgba(239, 83, 80, 0.55)');
      addRefLine(lRsi, 50, 'rgba(120, 123, 134, 0.3)');
      addRefLine(lRsi, 30, 'rgba(38, 166, 154, 0.55)');
      const lMa = chart.addLineSeries({ color: '#FFEB3B', lineWidth: 1, priceLineVisible: false });
      lMa.setData(toLineData(payload.rsi_ma));
    } else if (ind.id === 'macd') {
      const histArr = (payload.hist as (number | null)[] | undefined) || [];
      const colArr = (payload.hist_color as string[] | undefined) || [];
      const hist = chart.addHistogramSeries({ priceLineVisible: false });
      hist.setData(
        timestamps.map((t, i) => {
          const v = histArr[i];
          if (typeof v !== 'number' || !Number.isFinite(v)) {
            return { time: t as UTCTimestamp };
          }
          return {
            time: t as UTCTimestamp,
            value: v,
            color: colArr[i] || '#26A69A',
          };
        })
      );
      const lMacd = chart.addLineSeries({ color: '#2962FF', lineWidth: 2, priceLineVisible: false });
      lMacd.setData(toLineData(payload.macd));
      addRefLine(lMacd, 0, 'rgba(120, 123, 134, 0.35)');
      const lSig = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      lSig.setData(toLineData(payload.signal));
    } else if (ind.id === 'atr') {
      const lAtr = chart.addLineSeries({ color: ind.color || '#B71C1C', lineWidth: 2, priceLineVisible: false });
      lAtr.setData(toLineData(payload.atr));
    } else if (ind.id === 'stoch_rsi') {
      const lK = chart.addLineSeries({ color: '#2962FF', lineWidth: 2, priceLineVisible: false });
      lK.setData(toLineData(payload.k));
      addRefLine(lK, 80, 'rgba(239, 83, 80, 0.55)');
      addRefLine(lK, 20, 'rgba(38, 166, 154, 0.55)');
      const lD = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      lD.setData(toLineData(payload.d));
    } else if (ind.id === 'adx_dmi') {
      const lAdx = chart.addLineSeries({ color: '#EF5350', lineWidth: 2, priceLineVisible: false });
      lAdx.setData(toLineData(payload.adx));
      addRefLine(lAdx, 25, 'rgba(255, 152, 0, 0.45)');
      const lPlus = chart.addLineSeries({ color: '#26A69A', lineWidth: 1, priceLineVisible: false });
      lPlus.setData(toLineData(payload.plus_di));
      const lMinus = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      lMinus.setData(toLineData(payload.minus_di));
    } else if (ind.id === 'obv') {
      const lObv = chart.addLineSeries({ color: '#2962FF', lineWidth: 2, priceLineVisible: false });
      lObv.setData(toLineData(payload.obv));
      const lMa = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      lMa.setData(toLineData(payload.obv_ma));
    } else if (ind.id === 'mfi') {
      const lMfi = chart.addLineSeries({ color: '#7E57C2', lineWidth: 2, priceLineVisible: false });
      lMfi.setData(toLineData(payload.mfi));
      addRefLine(lMfi, 80, 'rgba(239, 83, 80, 0.55)');
      addRefLine(lMfi, 20, 'rgba(38, 166, 154, 0.55)');
    } else if (ind.id === 'squeeze_momentum') {
      const hArr = (payload.histogram as (number | null)[] | undefined) || [];
      const colArr = (payload.colors as string[] | undefined) || [];
      const hist = chart.addHistogramSeries({ priceLineVisible: false });
      hist.setData(
        timestamps.map((t, i) => {
          const v = hArr[i];
          if (typeof v !== 'number' || !Number.isFinite(v)) {
            return { time: t as UTCTimestamp };
          }
          return {
            time: t as UTCTimestamp,
            value: v,
            color: colArr[i] || (v >= 0 ? '#26A69A' : '#EF5350'),
          };
        })
      );
      addRefLine(chart.addLineSeries({ color: 'rgba(245,158,11,0.5)', lineWidth: 1, priceLineVisible: false }), 0, 'rgba(245,158,11,0.45)');
    } else if (ind.id === 'wavetrend') {
      const lWt1 = chart.addLineSeries({ color: ind.color || '#29B6F6', lineWidth: 2, priceLineVisible: false });
      lWt1.setData(toLineData(payload.wt1));
      addRefLine(lWt1, 60, 'rgba(239, 83, 80, 0.65)');
      addRefLine(lWt1, 53, 'rgba(239, 83, 80, 0.35)');
      addRefLine(lWt1, 0, 'rgba(120, 123, 134, 0.3)');
      addRefLine(lWt1, -53, 'rgba(38, 166, 154, 0.35)');
      addRefLine(lWt1, -60, 'rgba(38, 166, 154, 0.65)');
      const lWt2 = chart.addLineSeries({ color: '#FF9800', lineWidth: 1, priceLineVisible: false });
      lWt2.setData(toLineData(payload.wt2));
    } else if (ind.id === 'knn_grader') {
      const wrArr = (payload.win_pcts as (number | null)[] | undefined) || [];
      const lWr = chart.addLineSeries({ color: ind.color || '#EC4899', lineWidth: 2, priceLineVisible: false });
      lWr.setData(toLineData(wrArr));
      addRefLine(lWr, 65, 'rgba(38, 166, 154, 0.55)');
      addRefLine(lWr, 50, 'rgba(120, 123, 134, 0.4)');
    }

    // Align initial visible range immediately to mainChart without bouncing stale sub-ranges back
    suppressSubUntilRef.current = performance.now() + 300;
    if (mainChart) {
      syncRef.current = true;
      try {
        const range = mainChart.timeScale().getVisibleLogicalRange();
        if (range) chart.timeScale().setVisibleLogicalRange(range);
      } catch {
        // ignore if main chart empty
      } finally {
        syncRef.current = false;
      }
    }

    const onSubRange = (range: LogicalRange | null) => {
      if (!range || syncRef.current || performance.now() < suppressSubUntilRef.current || !mainChart) return;
      syncRef.current = true;
      try {
        mainChart.timeScale().setVisibleLogicalRange(range);
        subChartsRef.current.forEach((other, uid) => {
          if (uid !== ind.uid) other.timeScale().setVisibleLogicalRange(range);
        });
      } catch {
        // disposed
      } finally {
        syncRef.current = false;
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onSubRange);

    let roRafId = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(roRafId);
      roRafId = requestAnimationFrame(() => {
        roRafId = 0;
        if (!containerRef.current) return;
        const w = containerRef.current.clientWidth;
        if (w > 0) {
          suppressSubUntilRef.current = performance.now() + 300;
          syncRef.current = true;
          try {
            chart.resize(w, height);
            chart.timeScale().applyOptions({ rightOffset: 12, fixRightEdge: false });
            if (mainChart) {
              const r = mainChart.timeScale().getVisibleLogicalRange();
              if (r) chart.timeScale().setVisibleLogicalRange(r);
            }
          } catch {
            // disposed
          } finally {
            syncRef.current = false;
          }
        }
      });
    });
    ro.observe(containerRef.current);

    return () => {
      cancelAnimationFrame(roRafId);
      ro.disconnect();
      subChartsRef.current.delete(ind.uid);
      if (ind.id === 'volume' && volumeUpdaterRef) {
        volumeUpdaterRef.current = null;
      }
      try {
        chart.timeScale().unsubscribeVisibleLogicalRangeChange(onSubRange);
      } catch {
        // ignore
      }
      chart.remove();
    };
  }, [ind, timestamps, payload, dark, bgColor, gridColor, borderColor, mainChart, height, syncRef, suppressSubUntilRef, subChartsRef, volumeUpdaterRef]);

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const startH = height;
    let latestH = height;
    const onMove = (mv: MouseEvent) => {
      latestH = Math.max(100, Math.min(300, startH + (mv.clientY - startY)));
      setHeight(latestH);
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      if (onHeightChange) onHeightChange(ind.uid, latestH);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  // Build compact live readout string
  let readout = '';
  if (ind.id === 'volume') readout = `Vol ${fmtVal(lastFinite(payload.volume), 0)} · MA ${fmtVal(lastFinite(payload.vol_ma), 0)}`;
  else if (ind.id === 'rsi') readout = `RSI ${fmtVal(lastFinite(payload.rsi), 2)} · MA ${fmtVal(lastFinite(payload.rsi_ma), 2)}`;
  else if (ind.id === 'macd') readout = `MACD ${fmtVal(lastFinite(payload.macd), 2)} · Sig ${fmtVal(lastFinite(payload.signal), 2)} · Hist ${fmtVal(lastFinite(payload.hist), 2)}`;
  else if (ind.id === 'atr') readout = `ATR ${fmtVal(lastFinite(payload.atr), 2)} (${fmtVal(lastFinite(payload.atr_pct), 2)}%)`;
  else if (ind.id === 'stoch_rsi') readout = `%K ${fmtVal(lastFinite(payload.k), 1)} · %D ${fmtVal(lastFinite(payload.d), 1)}`;
  else if (ind.id === 'adx_dmi') readout = `ADX ${fmtVal(lastFinite(payload.adx), 1)} · +DI ${fmtVal(lastFinite(payload.plus_di), 1)} · -DI ${fmtVal(lastFinite(payload.minus_di), 1)}`;
  else if (ind.id === 'obv') readout = `OBV ${fmtVal(lastFinite(payload.obv), 0)}`;
  else if (ind.id === 'mfi') readout = `MFI ${fmtVal(lastFinite(payload.mfi), 1)}`;
  else if (ind.id === 'squeeze_momentum') {
    const sqLat = (payload.latest as { state?: string; histogram?: number | null } | undefined) || {};
    readout = `${sqLat.state || 'SQZ'} · Mom ${fmtVal(sqLat.histogram, 3)}`;
  } else if (ind.id === 'wavetrend') {
    const wtLat = (payload.latest as { wt1?: number | null; wt2?: number | null } | undefined) || {};
    readout = `WT1 ${fmtVal(wtLat.wt1, 1)} · WT2 ${fmtVal(wtLat.wt2, 1)}`;
  } else if (ind.id === 'knn_grader') {
    const kLat = (payload.latest as { grade?: number; win_pct?: number } | undefined) || {};
    readout = `Grade ${kLat.grade ?? 2}/4 · Win ${fmtVal(kLat.win_pct, 1)}%`;
  }

  return (
    <div style={{ borderTop: `1px solid ${borderColor}`, position: 'relative', background: bgColor }}>
      {/* Oscillator Pane Overlay Header */}
      <div
        style={{
          position: 'absolute',
          top: 5,
          left: 12,
          zIndex: 12,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 10,
          padding: '2px 8px',
          borderRadius: 4,
          background: dark ? 'rgba(30, 34, 45, 0.88)' : 'rgba(255, 255, 255, 0.9)',
          border: `1px solid ${borderColor}`,
          fontSize: 10,
          fontFamily: 'JetBrains Mono, monospace',
        }}
      >
        <span style={{ fontWeight: 700, color: dark ? '#D1D4DC' : '#0A0A0A' }}>{ind.name}</span>
        <span style={{ color: '#2962FF', fontWeight: 600 }}>{readout}</span>
        <button
          type="button"
          onClick={() => onToggleVisible(ind.uid)}
          title={ind.visible ? 'Hide pane' : 'Show pane'}
          style={{ background: 'transparent', border: 'none', color: textColor, cursor: 'pointer', padding: 1, display: 'inline-flex' }}
        >
          {ind.visible ? <Eye size={11} /> : <EyeOff size={11} />}
        </button>
        <button
          type="button"
          onClick={() => onOpenSettings(ind.uid)}
          title="Configure parameters"
          style={{ background: 'transparent', border: 'none', color: textColor, cursor: 'pointer', padding: 1, display: 'inline-flex' }}
        >
          <Settings size={11} />
        </button>
        <button
          type="button"
          onClick={() => onRemoveIndicator(ind.uid)}
          title="Remove pane"
          style={{ background: 'transparent', border: 'none', color: '#EF5350', cursor: 'pointer', padding: 1, display: 'inline-flex' }}
        >
          <X size={11} />
        </button>
      </div>

      <div ref={containerRef} style={{ width: '100%', height }} />

      {/* Bottom Resize Handle */}
      <div
        onMouseDown={startResize}
        title="Drag to resize pane"
        style={{
          height: 6,
          cursor: 'ns-resize',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: dark ? '#1E222D' : '#F3F4F6',
          borderTop: `1px solid ${borderColor}`,
        }}
      >
        <GripHorizontal size={12} style={{ color: textColor, opacity: 0.6 }} />
      </div>
    </div>
  );
}

export default function OscillatorSubPanes({
  oscillators,
  timestamps,
  indData,
  mainChart,
  dark,
  isFullscreen = false,
  hideAllOverlays,
  savedHeights,
  volumeUpdaterRef,
  onHeightChange,
  onToggleVisible,
  onOpenSettings,
  onRemoveIndicator,
}: OscillatorSubPanesProps) {
  const syncRef = useRef(false);
  const suppressSubUntilRef = useRef(0);
  const subChartsRef = useRef<Map<string, IChartApi>>(new Map());

  useEffect(() => {
    if (!mainChart) return;
    const onMainRange = (range: LogicalRange | null) => {
      if (!range || syncRef.current) return;
      suppressSubUntilRef.current = performance.now() + 250;
      syncRef.current = true;
      try {
        subChartsRef.current.forEach((sub) => {
          sub.timeScale().setVisibleLogicalRange(range);
        });
      } catch {
        // ignore disposed chart
      } finally {
        syncRef.current = false;
      }
    };
    const ts = mainChart.timeScale();
    ts.subscribeVisibleLogicalRangeChange(onMainRange);
    return () => {
      try {
        ts.unsubscribeVisibleLogicalRangeChange(onMainRange);
      } catch {
        // disposed
      }
    };
  }, [mainChart]);

  if (hideAllOverlays) return null;
  const visibleOsc = oscillators.filter((o) => o.visible);
  if (visibleOsc.length === 0) return null;

  const paneDefaultHeight = isFullscreen
    ? visibleOsc.length >= 3
      ? 105
      : visibleOsc.length === 2
      ? 125
      : 145
    : 145;

  return (
    <div className="shrink-0 w-full flex flex-col">
      {visibleOsc.map((ind) => (
        <SingleOscillatorPane
          key={ind.uid}
          ind={ind}
          timestamps={timestamps}
          payload={indData[ind.id] || {}}
          mainChart={mainChart}
          dark={dark}
          defaultHeight={
            savedHeights && typeof savedHeights[ind.uid] === 'number'
              ? Math.max(100, Math.min(300, savedHeights[ind.uid]))
              : paneDefaultHeight
          }
          onHeightChange={onHeightChange}
          syncRef={syncRef}
          suppressSubUntilRef={suppressSubUntilRef}
          subChartsRef={subChartsRef}
          onToggleVisible={onToggleVisible}
          onOpenSettings={onOpenSettings}
          onRemoveIndicator={onRemoveIndicator}
          volumeUpdaterRef={volumeUpdaterRef}
        />
      ))}
    </div>
  );
}
