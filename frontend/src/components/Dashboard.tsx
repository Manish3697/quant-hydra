'use client';

import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  IChartApi,
  IPriceLine,
  ISeriesApi,
  LineStyle,
  PriceScaleMode,
  SeriesType,
  TickMarkType,
  UTCTimestamp,
  createChart,
} from 'lightweight-charts';
import {
  Activity,
  AlarmClockPlus,
  BarChart2,
  Bell,
  Camera,
  ChevronDown,
  Cpu,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FlaskConical,
  HelpCircle,
  Info,
  Lock,
  Maximize2,
  Menu,
  Minimize2,
  Moon,
  Pause,
  Play,
  Plus,
  Power,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Search,
  Settings,
  SkipForward,
  Sun,
  Trash2,
  Unlock,
  X,
} from 'lucide-react';
import {
  AnchoredTextIcon,
  ArcIcon,
  ArrowCursorIcon,
  ArrowDownIcon,
  ArrowIcon,
  ArrowMarkerIcon,
  ArrowUpIcon,
  BrushIcon,
  CalloutIcon,
  CandlePatternsIcon,
  CircleIcon,
  CrosshairIcon,
  CrossLineIcon,
  CurveIcon,
  DatePriceRangeIcon,
  DateRangeIcon,
  DisjointChannelIcon,
  DotCursorIcon,
  EllipseIcon,
  ElliottCorrectionIcon,
  ElliottImpulseIcon,
  EraserIcon,
  ExtendedLineIcon,
  FibExtensionIcon,
  FibIcon,
  FlagIcon,
  FlatChannelIcon,
  ForecastIcon,
  HeadAndShouldersIcon,
  HighlighterIcon,
  HorizontalLineIcon,
  HorizontalRayIcon,
  IndicatorsFxIcon,
  InfoLineIcon,
  LongPosIcon,
  MagnetIcon,
  MeasureIcon,
  NoteIcon,
  ParallelChannelIcon,
  PathIcon,
  PitchforkIcon,
  PolylineIcon,
  PriceLabelIcon,
  PriceRangeIcon,
  RayIcon,
  RectIcon,
  RegressionTrendIcon,
  RotatedRectIcon,
  SchiffPitchforkIcon,
  ShortPosIcon,
  StayInDrawingIcon,
  TextAnnotationIcon,
  TrendAngleIcon,
  TrendlineIcon,
  TriangleIcon,
  VerticalLineIcon,
  XABCDIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from './TradingIcons';
import {
  ActiveIndicator,
  ActiveWorkspaceTab,
  AlertConditionCode,
  BradGohSuiteKey,
  BradGohSuiteState,
  Candle,
  CandlestickPatternEvent,
  CandlestickPatternsResponse,
  ChartStyle,
  ConfluenceRadarResponse,
  DrawingItem,
  DrawingTool,
  IndicatorCatalogItem,
  IndicatorComputeResponse,
  LatestFeatures,
  LuxSessionBox,
  LuxSessionsData,
  LuxTrendlinesData,
  MagnetStrength,
  MultiWorkspaceStore,
  OrderBlockItem,
  OverlayPoint,
  PriceAlert,
  QhsSlopeMode,
  QuantConsensusResponse,
  RadarViewMode,
  RedFolderCalendarResponse,
  RedFolderEvent,
  ResearchLabOverviewResponse,
  SignalsResponse,
  StrategyId,
  StrategyOverlays,
  SymbolCode,
  ThemeMode,
  Ticker,
  TimeframeCode,
  TimesFMConeResponse,
  TradeGuardStatusResponse,
  TradeSignal,
  WhalePsychologyPayload,
  WorkspaceState,
  WorkspaceTabConfig,
} from '../types/trading';
import { WS_BASE, fetchWithTimeout, formatSymbolPrice, getSymbolDecimals, getSymbolMinMove, getWsBase } from '../lib/delta';
import { HoveredSignalState, formatSignalHeaderTitle } from '../lib/smcSignals';
import HydraLogo from './HydraLogo';
import DrawingOverlay from './DrawingOverlay';
import BacktestLab from './BacktestLab';
import AIStrategyLab from './AIStrategyLab';
import QuantumConsensusPanel from './QuantumConsensusPanel';
import SignalReplayModal from './SignalReplayModal';
import SystemGuideModal from './SystemGuideModal';
import SignalTrustAndLotBadges from './SignalTrustAndLotBadges';
import IndicatorsModal from './IndicatorsModal';
import OscillatorSubPanes from './OscillatorSubPanes';
import VPVRCanvasOverlay, { CanvasBadgeMarker } from './VPVRCanvasOverlay';
import ConfluenceRadarCard from './ConfluenceRadarCard';
import ResearchLabPanel from './ResearchLabPanel';

const SYMBOLS: SymbolCode[] = ['ETHUSD', 'BTCUSD', 'XAUTUSD', 'SOLUSD', 'ZECUSD', 'XRPUSD'];
const TIMEFRAMES: { label: string; value: TimeframeCode; secs: number }[] = [
  { label: '1m', value: '1m', secs: 60 },
  { label: '3m', value: '3m', secs: 180 },
  { label: '5m', value: '5m', secs: 300 },
  { label: '15m', value: '15m', secs: 900 },
  { label: '30m', value: '30m', secs: 1800 },
  { label: '1h', value: '1h', secs: 3600 },
  { label: '4h', value: '4h', secs: 14400 },
  { label: '1D', value: '1d', secs: 86400 },
];

import { ChevronsRight, Clipboard, Layers } from 'lucide-react';

const WORKSPACE_STORAGE_KEY = 'qh_workspace_v2';
const MULTI_WORKSPACE_STORAGE_KEY = 'qh_multi_workspaces_v1';

const DEFAULT_BRAD_GOH_SUITE: BradGohSuiteState = {
  crt: true,
  market_structure: true,
  market_shift_scalper: true,
  liquidity_targeting: true,
  dlc_mechanical: true,
  order_blocks_pd: true,
};

const CLEAN_OFF_BRAD_GOH_SUITE: BradGohSuiteState = {
  crt: false,
  market_structure: false,
  market_shift_scalper: false,
  liquidity_targeting: false,
  dlc_mechanical: false,
  order_blocks_pd: false,
};

const BRAD_GOH_SUITE_OPTIONS: { key: BradGohSuiteKey; label: string; badge: string }[] = [
  { key: 'crt', label: 'Candle Range Theory (CRT)', badge: 'HTF' },
  { key: 'market_structure', label: 'Market Structure (External + Internal)', badge: '1H/15m' },
  { key: 'market_shift_scalper', label: 'Market Shift Scalper (1H -> 15m -> 5m)', badge: 'M5' },
  { key: 'liquidity_targeting', label: 'Liquidity Targeting & Cascade', badge: 'LIQ' },
  { key: 'dlc_mechanical', label: 'DLC Mechanical System', badge: 'DLC' },
  { key: 'order_blocks_pd', label: '3-Rule Order Blocks & 50% Premium/Discount', badge: 'OB/PD' },
];

function normalizeBradGohSuite(raw?: Partial<BradGohSuiteState> | null): BradGohSuiteState {
  if (!raw || typeof raw !== 'object') return { ...DEFAULT_BRAD_GOH_SUITE };
  return {
    crt: typeof raw.crt === 'boolean' ? raw.crt : true,
    market_structure: typeof raw.market_structure === 'boolean' ? raw.market_structure : true,
    market_shift_scalper: typeof raw.market_shift_scalper === 'boolean' ? raw.market_shift_scalper : true,
    liquidity_targeting: typeof raw.liquidity_targeting === 'boolean' ? raw.liquidity_targeting : true,
    dlc_mechanical: typeof raw.dlc_mechanical === 'boolean' ? raw.dlc_mechanical : true,
    order_blocks_pd: typeof raw.order_blocks_pd === 'boolean' ? raw.order_blocks_pd : true,
  };
}

function serializeBradGohQuery(suite: BradGohSuiteState): string {
  const enabled = (Object.keys(suite) as BradGohSuiteKey[]).filter((k) => Boolean(suite[k]));
  return enabled.length > 0 ? enabled.join(',') : 'none';
}

const DEFAULT_ACTIVE_INDICATORS: ActiveIndicator[] = [
  { uid: 'ema_20', id: 'ema_20', name: 'EMA 20', pane: 'overlay', visible: true, color: '#FF9800', params: { length: 20 } },
  { uid: 'ema_50', id: 'ema_50', name: 'EMA 50', pane: 'overlay', visible: true, color: '#AB47BC', params: { length: 50 } },
  { uid: 'ema_200', id: 'ema_200', name: 'EMA 200', pane: 'overlay', visible: true, color: '#EF5350', params: { length: 200 } },
  { uid: 'vwap', id: 'vwap', name: 'Session VWAP', pane: 'overlay', visible: true, color: '#FFEB3B', params: { show_bands: true } },
  { uid: 'lux_trendlines', id: 'lux_trendlines', name: 'LuxAlgo Trendlines with Breaks', pane: 'overlay', visible: true, color: '#26A69A', params: { length: 14, slope_mult: 1.0, calc_method: 'ATR', backpaint: false } },
  { uid: 'lux_sessions', id: 'lux_sessions', name: 'LuxAlgo Sessions', pane: 'overlay', visible: true, color: '#2962FF', params: { show_midpoints: true, show_sydney: true, show_tokyo: true, show_london: true, show_ny: true } },
  { uid: 'whale_liquidity', id: 'whale_liquidity', name: 'Whale & Bank Liquidity', pane: 'overlay', visible: false, color: '#F59E0B', params: { eq_atr_mult: 0.15, sweep_vol_mult: 1.6, absorb_vol_mult: 1.8 } },
  { uid: 'volume', id: 'volume', name: 'Volume + MA 20', pane: 'oscillator', visible: true, color: '#26A69A', params: { ma_length: 20 } },
  { uid: 'rsi', id: 'rsi', name: 'RSI (14)', pane: 'oscillator', visible: true, color: '#7E57C2', params: { length: 14, ma_length: 14 } },
];

function loadWorkspaceState(): Partial<WorkspaceState> | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Partial<WorkspaceState>) : null;
  } catch {
    return null;
  }
}

function hydrateActiveIndicators(ws: Partial<WorkspaceState> | null): ActiveIndicator[] {
  const visMap = (ws?.indicatorVisibilityMap && typeof ws.indicatorVisibilityMap === 'object')
    ? ws.indicatorVisibilityMap
    : {};
  const baseList: ActiveIndicator[] = Array.isArray(ws?.activeIndicators)
    ? ws!.activeIndicators.map((a) => ({
        ...a,
        visible: typeof visMap[a.uid] === 'boolean'
          ? visMap[a.uid]
          : typeof visMap[a.id] === 'boolean'
            ? visMap[a.id]
            : Boolean(a.visible),
      }))
    : DEFAULT_ACTIVE_INDICATORS.map((a) => ({
        ...a,
        visible: typeof visMap[a.uid] === 'boolean'
          ? visMap[a.uid]
          : typeof visMap[a.id] === 'boolean'
            ? visMap[a.id]
            : a.visible,
      }));

  // One-time migration for pre-v3 snapshots missing whale_liquidity
  const ver = Number(ws?.version || 0);
  if (Array.isArray(ws?.activeIndicators) && ver < 3 && !baseList.some((a) => a.id === 'whale_liquidity')) {
    const vis = typeof ws?.whalePsychologyVisible === 'boolean'
      ? ws.whalePsychologyVisible
      : typeof visMap['whale_liquidity'] === 'boolean'
        ? visMap['whale_liquidity']
        : false;
    baseList.push({
      uid: 'whale_liquidity',
      id: 'whale_liquidity',
      name: 'Whale & Bank Liquidity',
      pane: 'overlay',
      visible: vis,
      color: '#F59E0B',
      params: { eq_atr_mult: 0.15, sweep_vol_mult: 1.6, absorb_vol_mult: 1.8 },
    });
  }
  return baseList;
}

function loadLegacyDrawingsMap(): Record<string, DrawingItem[]> {
  if (typeof window === 'undefined') return {};
  const map: Record<string, DrawingItem[]> = {};
  for (const sym of SYMBOLS) {
    try {
      const raw = window.localStorage.getItem(`qh_drawings_${sym}`);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed) && parsed.length > 0) map[sym] = parsed;
      }
    } catch {
      // ignore corrupted legacy drawing
    }
  }
  return map;
}

function buildWorkspaceTabPreset(
  id: string,
  name: string,
  preset: 'active' | 'clean',
  legacyWs?: Partial<WorkspaceState> | null,
  seedSymbol: SymbolCode = 'ETHUSD',
  seedResolution: TimeframeCode = '15m'
): WorkspaceTabConfig {
  const nowTs = Date.now();
  if (preset === 'clean') {
    return {
      id,
      name,
      updated_at: nowTs,
      symbol: seedSymbol,
      resolution: seedResolution,
      chartStyle: 'candles',
      activeStrategy: 'none',
      qhsSlopeMode: 'ATR',
      bradGohSuite: { ...CLEAN_OFF_BRAD_GOH_SUITE },
      entryMode: 'aggressive',
      strictTrendOnly: false,
      activeIndicators: [],
      fvgAdded: false,
      fvgVisible: false,
      stratVisible: false,
      hideAllOverlays: false,
      showTimesfmCone: false,
      barCloseCountdownEnabled: true,
      showMitigatedZones: false,
      patternsEnabled: false,
      patternsHighConfluence: true,
      patternsZoneOnly: true,
      patternsMinVol: 1.2,
      patternsSelected: [],
      showNewsMarkers: false,
      newsIncludeMajor: false,
      drawingsBySymbol: {},
      panels: {
        indicatorsCollapsed: false,
        radarCollapsed: false,
        votesOpen: false,
        patternsDrawerOpen: false,
        subPaneHeights: {},
      },
    };
  }

  const wsSym = legacyWs?.symbol && SYMBOLS.includes(legacyWs.symbol) ? legacyWs.symbol : seedSymbol;
  const wsRes = legacyWs?.resolution && TIMEFRAMES.some((t) => t.value === legacyWs.resolution) ? legacyWs.resolution : seedResolution;
  const wsStyle = legacyWs?.chartStyle && ['candles', 'hollow', 'line', 'area'].includes(legacyWs.chartStyle) ? legacyWs.chartStyle : 'candles';
  return {
    id,
    name,
    updated_at: Number(legacyWs?.updated_at || nowTs),
    symbol: wsSym,
    resolution: wsRes,
    chartStyle: wsStyle,
    activeStrategy: (legacyWs?.selectedStrategy || legacyWs?.activeStrategy || 'rp-strategy') as StrategyId,
    qhsSlopeMode:
      legacyWs?.qhsSlopeMode === 'Stdev' || legacyWs?.qhsSlopeMode === 'Linreg'
        ? legacyWs.qhsSlopeMode
        : 'ATR',
    bradGohSuite: normalizeBradGohSuite(legacyWs?.bradGohSuite),
    entryMode: 'aggressive',
    strictTrendOnly: false,
    activeIndicators: hydrateActiveIndicators(legacyWs || null),
    fvgAdded: typeof legacyWs?.fvgAdded === 'boolean' ? legacyWs.fvgAdded : true,
    fvgVisible: typeof legacyWs?.fvgVisible === 'boolean' ? legacyWs.fvgVisible : true,
    stratVisible: typeof legacyWs?.stratVisible === 'boolean' ? legacyWs.stratVisible : true,
    hideAllOverlays: Boolean(legacyWs?.hideAllOverlays ?? false),
    showTimesfmCone:
      typeof legacyWs?.timesFmRangeConeEnabled === 'boolean'
        ? legacyWs.timesFmRangeConeEnabled
        : typeof legacyWs?.showTimesfmCone === 'boolean'
          ? legacyWs.showTimesfmCone
          : true,
    barCloseCountdownEnabled: typeof legacyWs?.barCloseCountdownEnabled === 'boolean' ? legacyWs.barCloseCountdownEnabled : true,
    showMitigatedZones: typeof legacyWs?.showMitigatedZones === 'boolean' ? legacyWs.showMitigatedZones : false,
    patternsEnabled: typeof legacyWs?.patternsEnabled === 'boolean' ? legacyWs.patternsEnabled : true,
    patternsHighConfluence: typeof legacyWs?.patternsHighConfluence === 'boolean' ? legacyWs.patternsHighConfluence : true,
    patternsZoneOnly: typeof legacyWs?.patternsZoneOnly === 'boolean' ? legacyWs.patternsZoneOnly : true,
    patternsMinVol:
      typeof legacyWs?.patternsMinVol === 'number' && Number.isFinite(legacyWs.patternsMinVol)
        ? legacyWs.patternsMinVol
        : 1.2,
    patternsSelected: Array.isArray(legacyWs?.selectedPatterns)
      ? legacyWs!.selectedPatterns
      : Array.isArray(legacyWs?.patternsSelected)
        ? legacyWs!.patternsSelected
        : [],
    showNewsMarkers: typeof legacyWs?.showNewsMarkers === 'boolean' ? legacyWs.showNewsMarkers : true,
    newsIncludeMajor: Boolean(legacyWs?.newsIncludeMajor ?? false),
    drawingsBySymbol: loadLegacyDrawingsMap(),
    panels: {
      indicatorsCollapsed: Boolean(legacyWs?.panels?.indicatorsCollapsed ?? false),
      radarCollapsed: Boolean(legacyWs?.panels?.radarCollapsed ?? false),
      votesOpen: Boolean(legacyWs?.panels?.votesOpen ?? false),
      patternsDrawerOpen: Boolean(legacyWs?.panels?.patternsDrawerOpen ?? false),
      subPaneHeights:
        legacyWs?.panels?.subPaneHeights && typeof legacyWs.panels.subPaneHeights === 'object'
          ? legacyWs.panels.subPaneHeights
          : {},
    },
  };
}

function normalizeWorkspaceTabConfig(raw: Partial<WorkspaceTabConfig>, fallbackIdx = 1): WorkspaceTabConfig {
  const id = typeof raw.id === 'string' && raw.id ? raw.id : `ws-${fallbackIdx}`;
  const name = typeof raw.name === 'string' && raw.name.trim() ? raw.name.trim() : `Workspace ${fallbackIdx}`;
  return {
    id,
    name,
    updated_at: Number(raw.updated_at || Date.now()),
    symbol: raw.symbol && SYMBOLS.includes(raw.symbol) ? raw.symbol : 'ETHUSD',
    resolution: raw.resolution && TIMEFRAMES.some((t) => t.value === raw.resolution) ? raw.resolution : '15m',
    chartStyle: raw.chartStyle && ['candles', 'hollow', 'line', 'area'].includes(raw.chartStyle) ? raw.chartStyle : 'candles',
    activeStrategy: (raw.activeStrategy || 'none') as StrategyId,
    qhsSlopeMode: raw.qhsSlopeMode === 'Stdev' || raw.qhsSlopeMode === 'Linreg' ? raw.qhsSlopeMode : 'ATR',
    bradGohSuite: {
      crt: Boolean(raw.bradGohSuite?.crt ?? false),
      market_structure: Boolean(raw.bradGohSuite?.market_structure ?? false),
      market_shift_scalper: Boolean(raw.bradGohSuite?.market_shift_scalper ?? false),
      liquidity_targeting: Boolean(raw.bradGohSuite?.liquidity_targeting ?? false),
      dlc_mechanical: Boolean(raw.bradGohSuite?.dlc_mechanical ?? false),
      order_blocks_pd: Boolean(raw.bradGohSuite?.order_blocks_pd ?? false),
    },
    entryMode: raw.entryMode === 'conservative' ? 'conservative' : 'aggressive',
    strictTrendOnly: Boolean(raw.strictTrendOnly ?? false),
    activeIndicators: Array.isArray(raw.activeIndicators) ? raw.activeIndicators : [],
    fvgAdded: Boolean(raw.fvgAdded ?? false),
    fvgVisible: Boolean(raw.fvgVisible ?? false),
    stratVisible: Boolean(raw.stratVisible ?? false),
    hideAllOverlays: Boolean(raw.hideAllOverlays ?? false),
    showTimesfmCone: Boolean(raw.showTimesfmCone ?? false),
    barCloseCountdownEnabled: typeof raw.barCloseCountdownEnabled === 'boolean' ? raw.barCloseCountdownEnabled : true,
    showMitigatedZones: Boolean(raw.showMitigatedZones ?? false),
    patternsEnabled: Boolean(raw.patternsEnabled ?? false),
    patternsHighConfluence: typeof raw.patternsHighConfluence === 'boolean' ? raw.patternsHighConfluence : true,
    patternsZoneOnly: typeof raw.patternsZoneOnly === 'boolean' ? raw.patternsZoneOnly : true,
    patternsMinVol:
      typeof raw.patternsMinVol === 'number' && Number.isFinite(raw.patternsMinVol) ? raw.patternsMinVol : 1.2,
    patternsSelected: Array.isArray(raw.patternsSelected) ? raw.patternsSelected : [],
    showNewsMarkers: Boolean(raw.showNewsMarkers ?? false),
    newsIncludeMajor: Boolean(raw.newsIncludeMajor ?? false),
    drawingsBySymbol:
      raw.drawingsBySymbol && typeof raw.drawingsBySymbol === 'object' ? raw.drawingsBySymbol : {},
    panels: {
      indicatorsCollapsed: Boolean(raw.panels?.indicatorsCollapsed ?? false),
      radarCollapsed: Boolean(raw.panels?.radarCollapsed ?? false),
      votesOpen: Boolean(raw.panels?.votesOpen ?? false),
      patternsDrawerOpen: Boolean(raw.panels?.patternsDrawerOpen ?? false),
      subPaneHeights:
        raw.panels?.subPaneHeights && typeof raw.panels.subPaneHeights === 'object'
          ? raw.panels.subPaneHeights
          : {},
    },
  };
}

function loadMultiWorkspaceStore(): MultiWorkspaceStore {
  const defaultStore = (): MultiWorkspaceStore => {
    const legacyWs = loadWorkspaceState();
    const ws1 = buildWorkspaceTabPreset('ws-1', 'Workspace 1', 'active', legacyWs, 'ETHUSD', '15m');
    const ws2 = buildWorkspaceTabPreset('ws-2', 'Workspace 2', 'clean', null, ws1.symbol, ws1.resolution);
    return {
      version: 1,
      activeWorkspaceId: ws1.id,
      workspaces: [ws1, ws2],
    };
  };

  if (typeof window === 'undefined') {
    return defaultStore();
  }
  try {
    const raw = window.localStorage.getItem(MULTI_WORKSPACE_STORAGE_KEY);
    if (!raw) {
      const seeded = defaultStore();
      window.localStorage.setItem(MULTI_WORKSPACE_STORAGE_KEY, JSON.stringify(seeded));
      return seeded;
    }
    const parsed = JSON.parse(raw) as Partial<MultiWorkspaceStore>;
    if (!parsed || !Array.isArray(parsed.workspaces) || parsed.workspaces.length === 0) {
      const seeded = defaultStore();
      window.localStorage.setItem(MULTI_WORKSPACE_STORAGE_KEY, JSON.stringify(seeded));
      return seeded;
    }
    const cleanList = parsed.workspaces.map((w, idx) => normalizeWorkspaceTabConfig(w, idx + 1));
    const activeId =
      typeof parsed.activeWorkspaceId === 'string' &&
      cleanList.some((w) => w.id === parsed.activeWorkspaceId)
        ? parsed.activeWorkspaceId
        : cleanList[0].id;
    return {
      version: 1,
      activeWorkspaceId: activeId,
      workspaces: cleanList,
    };
  } catch {
    return defaultStore();
  }
}

function getActiveWorkspaceTab(store: MultiWorkspaceStore): WorkspaceTabConfig {
  return store.workspaces.find((w) => w.id === store.activeWorkspaceId) || store.workspaces[0];
}

function buildCausalAtrCone(bars: Candle[], barSecs: number, horizon = 12): TimesFMConeResponse | null {
  if (!bars || bars.length < 15) return null;
  const tail = bars.slice(-Math.min(bars.length, 150));
  const lastBar = tail[tail.length - 1];
  const lastClose = lastBar.close;
  if (!Number.isFinite(lastClose) || lastClose <= 0) return null;
  let trSum = 0;
  const look = Math.min(14, tail.length - 1);
  for (let i = tail.length - look; i < tail.length; i++) {
    const prevC = tail[i - 1]?.close ?? tail[i].open;
    const tr = Math.max(tail[i].high - tail[i].low, Math.abs(tail[i].high - prevC), Math.abs(tail[i].low - prevC));
    trSum += tr;
  }
  const atr = Math.max(lastClose * 0.004, look > 0 ? trSum / look : lastClose * 0.005);
  const stepSigma = atr * 0.65;
  const bands: TimesFMConeResponse['bands'] = [];
  for (let h = 1; h <= horizon; h++) {
    const scale = Math.sqrt(h) * 1.12;
    const p10 = Math.max(lastClose * 0.05, lastClose - 1.2816 * stepSigma * scale);
    const p25 = Math.max(lastClose * 0.05, lastClose - 0.6745 * stepSigma * scale);
    const p75 = lastClose + 0.6745 * stepSigma * scale;
    const p90 = lastClose + 1.2816 * stepSigma * scale;
    bands.push({ step: h, time: lastBar.time + h * barSecs, p10, p25, p50: lastClose, p75, p90 });
  }
  const term = bands[bands.length - 1];
  return {
    available: true,
    model_source: 'replay_causal_atr_fallback',
    resolution: `${barSecs}s`,
    horizon,
    last_ts: lastBar.time,
    last_close: lastClose,
    p10_terminal: term.p10,
    p50_terminal: term.p50,
    p90_terminal: term.p90,
    upper_envelope: term.p90,
    lower_envelope: term.p10,
    bands,
  };
}

interface ToolGroup {
  id: 'cursors' | 'lines' | 'fib_gann' | 'shapes' | 'text' | 'patterns_waves' | 'prediction';
  label: string;
  items: { id: DrawingTool; label: string; shortcut?: string; icon: (s?: number) => React.ReactNode }[];
}

const TOOL_GROUPS: ToolGroup[] = [
  {
    id: 'cursors',
    label: 'Cursors',
    items: [
      { id: 'crosshair', label: 'Cross', shortcut: 'Esc', icon: (s = 16) => <CrosshairIcon size={s} /> },
      { id: 'dot_cursor', label: 'Dot', icon: (s = 16) => <DotCursorIcon size={s} /> },
      { id: 'arrow_cursor', label: 'Arrow', icon: (s = 16) => <ArrowCursorIcon size={s} /> },
      { id: 'eraser', label: 'Eraser', icon: (s = 16) => <EraserIcon size={s} /> },
    ],
  },
  {
    id: 'lines',
    label: 'Trend Line Tools',
    items: [
      { id: 'trendline', label: 'Trend Line', shortcut: 'Alt+T', icon: (s = 16) => <TrendlineIcon size={s} /> },
      { id: 'ray', label: 'Ray', icon: (s = 16) => <RayIcon size={s} /> },
      { id: 'infoline', label: 'Info Line', icon: (s = 16) => <InfoLineIcon size={s} /> },
      { id: 'extended_line', label: 'Extended Line', icon: (s = 16) => <ExtendedLineIcon size={s} /> },
      { id: 'trend_angle', label: 'Trend Angle', icon: (s = 16) => <TrendAngleIcon size={s} /> },
      { id: 'hline', label: 'Horizontal Line', shortcut: 'Alt+Shift+H', icon: (s = 16) => <HorizontalLineIcon size={s} /> },
      { id: 'hray', label: 'Horizontal Ray', shortcut: 'Alt+J', icon: (s = 16) => <HorizontalRayIcon size={s} /> },
      { id: 'vline', label: 'Vertical Line', shortcut: 'Alt+V', icon: (s = 16) => <VerticalLineIcon size={s} /> },
      { id: 'crossline', label: 'Cross Line', shortcut: 'Alt+C', icon: (s = 16) => <CrossLineIcon size={s} /> },
      { id: 'parallel_channel', label: 'Parallel Channel', icon: (s = 16) => <ParallelChannelIcon size={s} /> },
      { id: 'regression_trend', label: 'Regression Trend', icon: (s = 16) => <RegressionTrendIcon size={s} /> },
      { id: 'flat_channel', label: 'Flat Top/Bottom', icon: (s = 16) => <FlatChannelIcon size={s} /> },
      { id: 'disjoint_channel', label: 'Disjoint Channel', icon: (s = 16) => <DisjointChannelIcon size={s} /> },
    ],
  },
  {
    id: 'fib_gann',
    label: 'Gann and Fibonacci Tools',
    items: [
      { id: 'fib', label: 'Fib Retracement', shortcut: 'Alt+F', icon: (s = 16) => <FibIcon size={s} /> },
      { id: 'fib_extension', label: 'Trend-Based Fib Extension', icon: (s = 16) => <FibExtensionIcon size={s} /> },
      { id: 'pitchfork', label: 'Pitchfork', icon: (s = 16) => <PitchforkIcon size={s} /> },
      { id: 'schiff_pitchfork', label: 'Schiff Pitchfork', icon: (s = 16) => <SchiffPitchforkIcon size={s} /> },
    ],
  },
  {
    id: 'shapes',
    label: 'Geometric Shapes',
    items: [
      { id: 'brush', label: 'Brush', icon: (s = 16) => <BrushIcon size={s} /> },
      { id: 'highlighter', label: 'Highlighter', icon: (s = 16) => <HighlighterIcon size={s} /> },
      { id: 'rect', label: 'Rectangle', shortcut: 'Alt+Shift+R', icon: (s = 16) => <RectIcon size={s} /> },
      { id: 'rotated_rect', label: 'Rotated Rectangle', icon: (s = 16) => <RotatedRectIcon size={s} /> },
      { id: 'circle', label: 'Circle', icon: (s = 16) => <CircleIcon size={s} /> },
      { id: 'ellipse', label: 'Ellipse', icon: (s = 16) => <EllipseIcon size={s} /> },
      { id: 'triangle', label: 'Triangle', icon: (s = 16) => <TriangleIcon size={s} /> },
      { id: 'path', label: 'Path', icon: (s = 16) => <PathIcon size={s} /> },
      { id: 'polyline', label: 'Polyline', icon: (s = 16) => <PolylineIcon size={s} /> },
      { id: 'arc', label: 'Arc', icon: (s = 16) => <ArcIcon size={s} /> },
      { id: 'curve', label: 'Curve', icon: (s = 16) => <CurveIcon size={s} /> },
      { id: 'arrow', label: 'Arrow', icon: (s = 16) => <ArrowIcon size={s} /> },
      { id: 'arrow_marker', label: 'Arrow Marker', icon: (s = 16) => <ArrowMarkerIcon size={s} /> },
      { id: 'arrow_up', label: 'Arrow Mark Up', icon: (s = 16) => <ArrowUpIcon size={s} /> },
      { id: 'arrow_down', label: 'Arrow Mark Down', icon: (s = 16) => <ArrowDownIcon size={s} /> },
    ],
  },
  {
    id: 'text',
    label: 'Annotation Tools',
    items: [
      { id: 'text', label: 'Text', icon: (s = 16) => <TextAnnotationIcon size={s} /> },
      { id: 'anchored_text', label: 'Anchored Text', icon: (s = 16) => <AnchoredTextIcon size={s} /> },
      { id: 'callout', label: 'Callout', icon: (s = 16) => <CalloutIcon size={s} /> },
      { id: 'price_label', label: 'Price Label', icon: (s = 16) => <PriceLabelIcon size={s} /> },
      { id: 'note', label: 'Note', icon: (s = 16) => <NoteIcon size={s} /> },
      { id: 'price_note', label: 'Price Note', icon: (s = 16) => <PriceLabelIcon size={s} /> },
      { id: 'pin', label: 'Pin', icon: (s = 16) => <FlagIcon size={s} /> },
      { id: 'comment', label: 'Comment', icon: (s = 16) => <CalloutIcon size={s} /> },
      { id: 'signpost', label: 'Signpost', icon: (s = 16) => <NoteIcon size={s} /> },
      { id: 'flag', label: 'Flag Mark', icon: (s = 16) => <FlagIcon size={s} /> },
    ],
  },
  {
    id: 'patterns_waves',
    label: 'Patterns',
    items: [
      { id: 'xabcd', label: 'XABCD Pattern', icon: (s = 16) => <XABCDIcon size={s} /> },
      { id: 'head_and_shoulders', label: 'Head and Shoulders', icon: (s = 16) => <HeadAndShouldersIcon size={s} /> },
      { id: 'elliott_impulse', label: 'Elliott Impulse Wave (12345)', icon: (s = 16) => <ElliottImpulseIcon size={s} /> },
      { id: 'elliott_correction', label: 'Elliott Correction Wave (ABC)', icon: (s = 16) => <ElliottCorrectionIcon size={s} /> },
    ],
  },
  {
    id: 'prediction',
    label: 'Prediction and Measurement Tools',
    items: [
      { id: 'long_pos', label: 'Long Position', icon: (s = 16) => <LongPosIcon size={s} /> },
      { id: 'short_pos', label: 'Short Position', icon: (s = 16) => <ShortPosIcon size={s} /> },
      { id: 'forecast', label: 'Forecast', icon: (s = 16) => <ForecastIcon size={s} /> },
      { id: 'date_range', label: 'Date Range', icon: (s = 16) => <DateRangeIcon size={s} /> },
      { id: 'price_range', label: 'Price Range', icon: (s = 16) => <PriceRangeIcon size={s} /> },
      { id: 'date_price_range', label: 'Date & Price Range', icon: (s = 16) => <DatePriceRangeIcon size={s} /> },
    ],
  },
];

function fmt(val: number | null | undefined, d = 2): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  return val.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtPrice(val: number | null | undefined, sym: SymbolCode): string {
  return formatSymbolPrice(sym, val, true);
}

function fmtPct(val: number | null | undefined, d = 4): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  const pct = val * 100;
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(d)}%`;
}

function fmtISTAxis(unixSec: number, tickType?: TickMarkType): string {
  const date = new Date(unixSec * 1000);
  if (tickType === TickMarkType.DayOfMonth || tickType === TickMarkType.Month || tickType === TickMarkType.Year) {
    return date.toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' });
  }
  return date.toLocaleTimeString('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

const IST_DATE_TIME_FMT = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Kolkata',
  weekday: 'short',
  day: '2-digit',
  month: 'short',
  year: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const IST_COMPACT_FMT = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

function formatISTDateTime(unixSec: number): string {
  if (!Number.isFinite(unixSec) || unixSec <= 0) return '';
  const parts = IST_DATE_TIME_FMT.formatToParts(new Date(unixSec * 1000));
  const get = (t: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === t)?.value ?? '';
  return `${get('weekday')} ${get('day')} ${get('month')} '${get('year')} ${get('hour')}:${get('minute')}`;
}

function formatISTCompact(unixSec: number): string {
  if (!Number.isFinite(unixSec) || unixSec <= 0) return '';
  const parts = IST_COMPACT_FMT.formatToParts(new Date(unixSec * 1000));
  const get = (t: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === t)?.value ?? '';
  return `${get('day')} ${get('month')} ${get('hour')}:${get('minute')} IST`;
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

function fmtISTTimeWithSec(epochMs: number): string {
  if (!Number.isFinite(epochMs) || epochMs <= 0) return 'Never';
  return `${new Date(epochMs).toLocaleTimeString('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })} IST`;
}

const MAX_CLOCK_OFFSET_MS = 5000;

function clampClockOffsetMs(rawOffsetMs: number): number {
  if (!Number.isFinite(rawOffsetMs)) return 0;
  return Math.max(-MAX_CLOCK_OFFSET_MS, Math.min(MAX_CLOCK_OFFSET_MS, rawOffsetMs));
}

function normalizeUnixSec(rawTime: number): number {
  if (!Number.isFinite(rawTime) || rawTime <= 0) return 0;
  if (rawTime > 100_000_000_000_000) return Math.floor(rawTime / 1_000_000);
  return rawTime > 1e12 ? Math.floor(rawTime / 1000) : Math.floor(rawTime);
}

function floorBucketSec(rawTime: number, stepSecs: number): number {
  const tsSec = normalizeUnixSec(rawTime);
  if (tsSec <= 0 || stepSecs <= 0) return 0;
  return Math.floor(tsSec / stepSecs) * stepSecs;
}

function getSyncedClockBucketSec(offsetMs: number, stepSecs: number): {
  syncedNowMs: number;
  syncedNowSec: number;
  currentActiveBucketSec: number;
} {
  const syncedNowMs = Date.now() + clampClockOffsetMs(offsetMs);
  const syncedNowSec = Math.floor(syncedNowMs / 1000);
  const safeStep = Math.max(1, stepSecs);
  const currentActiveBucketSec = Math.floor(syncedNowSec / safeStep) * safeStep;
  return { syncedNowMs, syncedNowSec, currentActiveBucketSec };
}

function mergeClosedRestWithLiveCandle(
  restBars: Candle[],
  inMemoryLive: Candle | null,
  currentActiveBucketSec: number
): Candle[] {
  const validNonFuture = restBars.filter((c) => c.time > 0 && c.time <= currentActiveBucketSec);
  if (inMemoryLive && inMemoryLive.time === currentActiveBucketSec) {
    // Lock the forming active candle in memory and refresh ONLY closed historical bars (< active bucket)
    const closedOnly = validNonFuture.filter((c) => c.time < currentActiveBucketSec);
    return dedupeAscByTime([...closedOnly, { ...inMemoryLive }]);
  }
  return dedupeAscByTime(validNonFuture);
}

function fmtCountdown(secs: number, timeframeSecs = 900): string {
  const s = Math.max(0, Math.floor(secs));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return timeframeSecs >= 3600 || h > 0 ? `${pad(h)}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

function dedupeAscByTime<T extends { time: number }>(rows: T[]): T[] {
  if (rows.length <= 1) return rows;
  const map = new Map<number, T>();
  for (const r of rows) {
    if (Number.isFinite(r.time) && r.time > 0) {
      map.set(r.time, r);
    }
  }
  const sorted = Array.from(map.values()).sort((a, b) => a.time - b.time);
  const out: T[] = [];
  let prevTime = -Infinity;
  for (const item of sorted) {
    if (item.time > prevTime) {
      out.push(item);
      prevTime = item.time;
    }
  }
  return out;
}

function hasRealOhlcvRange(c: { high: number; low: number; volume?: number }): boolean {
  return c.high > c.low || (Number.isFinite(c.volume) && (c.volume ?? 0) > 0);
}

function pickBetterCandle(existing: Candle | undefined, candidate: Candle): Candle {
  if (!existing) return candidate;
  const exReal = hasRealOhlcvRange(existing);
  const candReal = hasRealOhlcvRange(candidate);
  if (candReal && !exReal) return candidate;
  if (exReal && !candReal) return existing;
  const exSpan = existing.high > existing.low;
  const candSpan = candidate.high > candidate.low;
  if (candSpan && !exSpan) return candidate;
  if (exSpan && !candSpan) return existing;
  const exVol = Number.isFinite(existing.volume) ? existing.volume : 0;
  const candVol = Number.isFinite(candidate.volume) ? candidate.volume : 0;
  if (candVol !== exVol) return candVol > exVol ? candidate : existing;
  return candidate;
}

function isFlatZeroRangeBar(c: { high: number; low: number; volume?: number }): boolean {
  const zeroRange = !(c.high > c.low);
  const zeroVol = !(Number.isFinite(c.volume) && (c.volume ?? 0) > 0);
  return zeroRange || zeroVol;
}

function stripTrailingFlatBars<T extends { time: number; high: number; low: number; volume?: number }>(
  rows: T[],
  currentActiveBucketSec = Infinity
): {
  bars: T[];
  strippedTail: T | null;
} {
  if (rows.length === 0) return { bars: rows, strippedTail: null };
  let endIdx = rows.length;
  let strippedTail: T | null = null;
  while (
    endIdx > 1 &&
    rows[endIdx - 1].time >= currentActiveBucketSec &&
    isFlatZeroRangeBar(rows[endIdx - 1])
  ) {
    if (!strippedTail) strippedTail = rows[endIdx - 1];
    endIdx -= 1;
  }
  return { bars: endIdx === rows.length ? rows : rows.slice(0, endIdx), strippedTail };
}

function lastFiniteVal(arr: unknown): number | null {
  if (!Array.isArray(arr)) return null;
  for (let i = arr.length - 1; i >= 0; i--) {
    const v = arr[i];
    if (typeof v === 'number' && Number.isFinite(v)) return v;
  }
  return null;
}

function sessionSubtitle(session: string): string {
  if (session === 'ASIA') return '05:30–12:30 IST';
  if (session === 'LONDON') return '12:30–18:30 IST';
  if (session === 'NY_OVERLAP') return '18:30–22:30 IST';
  if (session === 'OFF_PEAK') return '22:30–05:30 IST';
  return 'IST Session';
}

export default function Dashboard() {
  // ── Synchronous Lazy Multi-Workspace Hydration (prevents mount overwrites) ─
  const initMultiStoreRef = useRef<MultiWorkspaceStore | null>(null);
  if (initMultiStoreRef.current === null) {
    initMultiStoreRef.current = loadMultiWorkspaceStore();
  }
  const initStore = initMultiStoreRef.current;
  const initWs = getActiveWorkspaceTab(initStore);

  const [multiWorkspaces, setMultiWorkspaces] = useState<MultiWorkspaceStore>(initStore);
  const [renamingWsId, setRenamingWsId] = useState<string | null>(null);
  const [renameWsDraft, setRenameWsDraft] = useState<string>('');
  const drawingsBySymbolRef = useRef<Record<string, DrawingItem[]>>({ ...(initWs.drawingsBySymbol || {}) });
  const prevSymbolForDrawingsRef = useRef<SymbolCode>(initWs.symbol);
  const isSwitchingWorkspaceRef = useRef<boolean>(false);

  const [theme, setTheme] = useState<ThemeMode>(() => {
    const ws = loadWorkspaceState();
    if (ws?.theme === 'light' || ws?.theme === 'dark') return ws.theme;
    if (typeof window !== 'undefined') {
      const legacy = window.localStorage.getItem('qh_theme');
      if (legacy === 'light' || legacy === 'dark') return legacy;
    }
    return 'dark';
  });
  const [guideOpen, setGuideOpen] = useState(false);
  const dark = theme === 'dark';

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-theme', theme);
      window.localStorage.setItem('qh_theme', theme);
    }
  }, [theme]);

  // ── Navigation / Symbol / Timeframe / Style / Strategy Overlay ────────────
  const [activeTab, setActiveTab] = useState<ActiveWorkspaceTab>(() => {
    const ws = loadWorkspaceState();
    return ws?.activeTab && ['workbench', 'features', 'backtest', 'ai-lab', 'research-lab'].includes(ws.activeTab)
      ? ws.activeTab
      : 'workbench';
  });
  const [symbol, setSymbol] = useState<SymbolCode>(initWs.symbol);
  const [resolution, setResolution] = useState<TimeframeCode>(initWs.resolution);
  const [chartStyle, setChartStyle] = useState<ChartStyle>(initWs.chartStyle);
  const [activeStrategy, setActiveStrategy] = useState<StrategyId>(initWs.activeStrategy);
  const [qhsSlopeMode, setQhsSlopeMode] = useState<QhsSlopeMode>(initWs.qhsSlopeMode || 'ATR');
  const [bradGohSuite, setBradGohSuite] = useState<BradGohSuiteState>(() => ({ ...initWs.bradGohSuite }));
  const [bradGohMenuOpen, setBradGohMenuOpen] = useState<boolean>(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  // ── Full Technical Indicator Suite + Patterns State ───────────────────────
  const [indModalOpen, setIndModalOpen] = useState(false);
  const [activeIndicators, setActiveIndicators] = useState<ActiveIndicator[]>(() => [...initWs.activeIndicators]);
  const [indCatalog, setIndCatalog] = useState<IndicatorCatalogItem[]>([]);
  const [indData, setIndData] = useState<Record<string, Record<string, unknown>>>({});
  const [indTimestamps, setIndTimestamps] = useState<number[]>([]);
  const [indKey, setIndKey] = useState<string>('');
  const [indReplayEndTs, setIndReplayEndTs] = useState<number>(0);
  const [indSettingsId, setIndSettingsId] = useState<string | null>(null);
  const [stackCollapsed, setStackCollapsed] = useState<boolean>(initWs.panels.indicatorsCollapsed);
  const [radarCollapsed, setRadarCollapsed] = useState<boolean>(initWs.panels.radarCollapsed);
  const [radarVotesOpen, setRadarVotesOpen] = useState<boolean>(initWs.panels.votesOpen);
  const [subPaneHeights, setSubPaneHeights] = useState<Record<string, number>>(() => ({
    ...(initWs.panels.subPaneHeights || {}),
  }));
  const [hideAllOverlays, setHideAllOverlays] = useState<boolean>(initWs.hideAllOverlays);
  const [snapMenuOpen, setSnapMenuOpen] = useState(false);

  const workspaceDidMountRef = useRef(false);
  const workspaceUpdatedAtRef = useRef<number>(Number(loadWorkspaceState()?.updated_at || initWs.updated_at || 0));
  const workspaceSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const [patternsOpen, setPatternsOpen] = useState<boolean>(initWs.panels.patternsDrawerOpen);
  const [patternsEnabled, setPatternsEnabled] = useState<boolean>(initWs.patternsEnabled);
  const [patternsHighConfluence, setPatternsHighConfluence] = useState<boolean>(initWs.patternsHighConfluence);
  const [patternsZoneOnly, setPatternsZoneOnly] = useState<boolean>(initWs.patternsZoneOnly);
  const [patternsMinVol, setPatternsMinVol] = useState<number>(initWs.patternsMinVol);
  const [patternsSelected, setPatternsSelected] = useState<string[]>(() => [...initWs.patternsSelected]);
  const [patternsData, setPatternsData] = useState<CandlestickPatternsResponse | null>(null);
  const [hoveredPattern, setHoveredPattern] = useState<CandlestickPatternEvent | null>(null);
  const [hoveredSignalState, setHoveredSignalState] = useState<HoveredSignalState | null>(null);

  const [newsData, setNewsData] = useState<RedFolderCalendarResponse | null>(null);
  const [newsOpen, setNewsOpen] = useState(false);
  const [newsAlignLeft, setNewsAlignLeft] = useState(true);
  const [newsIncludeMajor, setNewsIncludeMajor] = useState<boolean>(initWs.newsIncludeMajor);
  const [showNewsMarkers, setShowNewsMarkers] = useState<boolean>(initWs.showNewsMarkers);
  const [confluenceRadar, setConfluenceRadar] = useState<ConfluenceRadarResponse | null>(null);
  const [researchOverview, setResearchOverview] = useState<ResearchLabOverviewResponse | null>(null);
  const [researchLoading, setResearchLoading] = useState(false);
  const [researchDrawerOpen, setResearchDrawerOpen] = useState(false);
  const [shutdownArmed, setShutdownArmed] = useState(false);
  const [radarMode, setRadarMode] = useState<RadarViewMode>('indicators');
  const [tradeGuard, setTradeGuard] = useState<TradeGuardStatusResponse | null>(null);
  const [timesfmCone, setTimesfmCone] = useState<TimesFMConeResponse | null>(null);
  const [showTimesfmCone, setShowTimesfmCone] = useState<boolean>(initWs.showTimesfmCone);
  const [barCloseCountdownEnabled, setBarCloseCountdownEnabled] = useState<boolean>(initWs.barCloseCountdownEnabled);
  const [showMitigatedZones, setShowMitigatedZones] = useState<boolean>(initWs.showMitigatedZones);

  const [fvgAdded, setFvgAdded] = useState<boolean>(initWs.fvgAdded);
  const [fvgVisible, setFvgVisible] = useState<boolean>(initWs.fvgVisible);
  const [stratVisible, setStratVisible] = useState<boolean>(initWs.stratVisible);

  // ── Drawing State + TradingView Left Toolbar ──────────────────────────────
  const [activeTool, setActiveTool] = useState<DrawingTool>('crosshair');
  const [groupLastTool, setGroupLastTool] = useState<Record<ToolGroup['id'], DrawingTool>>({
    cursors: 'crosshair',
    lines: 'trendline',
    fib_gann: 'fib',
    shapes: 'rect',
    text: 'text',
    patterns_waves: 'xabcd',
    prediction: 'long_pos',
  });
  const [openFlyout, setOpenFlyout] = useState<ToolGroup['id'] | 'magnet' | null>(null);
  const [drawings, setDrawings] = useState<DrawingItem[]>(() => [
    ...((initWs.drawingsBySymbol && initWs.drawingsBySymbol[initWs.symbol]) || []),
  ]);
  const [redoStack, setRedoStack] = useState<DrawingItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [magnetStrength, setMagnetStrength] = useState<MagnetStrength>('off');
  const [stayInDrawingMode, setStayInDrawingMode] = useState(false);
  const [drawLocked, setDrawLocked] = useState(false);
  const [drawHidden, setDrawHidden] = useState(false);
  const [alerts, setAlerts] = useState<PriceAlert[]>([]);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [navDrawerOpen, setNavDrawerOpen] = useState(false);
  const [symbolSearchOpen, setSymbolSearchOpen] = useState(false);
  const [symbolQuery, setSymbolQuery] = useState('');
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [marketInfoExpanded, setMarketInfoExpanded] = useState(true);
  const [candleStyleOpen, setCandleStyleOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [alertsDrawerOpen, setAlertsDrawerOpen] = useState(false);
  const [alertModalOpen, setAlertModalOpen] = useState(false);
  const [alertDraftCondition, setAlertDraftCondition] = useState<AlertConditionCode>('CROSSING');
  const [alertDraftPrice, setAlertDraftPrice] = useState<string>('');
  const [alertDraftColor, setAlertDraftColor] = useState<string>('#FF9800');
  const [alertDraftMessage, setAlertDraftMessage] = useState<string>('');
  const [chartContextMenu, setChartContextMenu] = useState<{ x: number; y: number; price: number | null } | null>(null);
  const alertPriceLinesRef = useRef<IPriceLine[]>([]);
  const livePriceLineRef = useRef<IPriceLine | null>(null);
  const firedAlertIdsRef = useRef<Set<string | number>>(new Set());

  // Isolate drawings per workspace + symbol cleanly
  useEffect(() => {
    if (isSwitchingWorkspaceRef.current) {
      isSwitchingWorkspaceRef.current = false;
      prevSymbolForDrawingsRef.current = symbol;
      return;
    }
    const prevSym = prevSymbolForDrawingsRef.current;
    if (prevSym !== symbol) {
      prevSymbolForDrawingsRef.current = symbol;
      const savedList = drawingsBySymbolRef.current[symbol] || [];
      setDrawings(savedList);
      setRedoStack([]);
      setSelectedId(null);
    }
  }, [symbol]);

  useEffect(() => {
    drawingsBySymbolRef.current = {
      ...drawingsBySymbolRef.current,
      [symbol]: drawings,
    };
  }, [symbol, drawings]);

  const showToast = useCallback((msg: string) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(null), 3500);
  }, []);

  const handleCloseSignalReplay = useCallback(() => {
    setInspectedSignal(null);
  }, []);

  // ── Price Scale & Clock ───────────────────────────────────────────────────
  const [priceScaleMode, setPriceScaleMode] = useState<'normal' | 'percent' | 'log'>('normal');
  const [autoScale, setAutoScale] = useState(true);
  const [istClock, setIstClock] = useState('');

  // ── Data State ────────────────────────────────────────────────────────────
  const [candles, setCandles] = useState<Candle[]>([]);
  const [ticker, setTicker] = useState<Ticker>({});
  const [regime, setRegime] = useState<string>('—');
  const [regimeAdx, setRegimeAdx] = useState<number | null>(null);
  const [signalsResp, setSignalsResp] = useState<SignalsResponse | null>(null);
  const [consensusResp, setConsensusResp] = useState<QuantConsensusResponse | null>(null);
  const [consensusLoading, setConsensusLoading] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [connStatus, setConnStatus] = useState<'CONNECTING' | 'LIVE' | 'CACHED' | 'OFFLINE'>('CONNECTING');
  const fetchSeqRef = useRef(0);
  const capTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const snapshotAbortRef = useRef<AbortController | null>(null);
  const snapshotInFlightRef = useRef(false);
  const healthProbeInFlightRef = useRef(false);
  const connStatusRef = useRef(connStatus);
  connStatusRef.current = connStatus;
  const consensusAbortRef = useRef<AbortController | null>(null);
  const indicatorsAbortRef = useRef<AbortController | null>(null);
  const patternsAbortRef = useRef<AbortController | null>(null);
  const confluenceAbortRef = useRef<AbortController | null>(null);
  const researchAbortRef = useRef<AbortController | null>(null);
  const coneAbortRef = useRef<AbortController | null>(null);
  const activeSymbolRef = useRef<SymbolCode>(symbol);
  activeSymbolRef.current = symbol;
  const activeResolutionRef = useRef<TimeframeCode>(resolution);
  activeResolutionRef.current = resolution;
  const prevRenderedSymbolRef = useRef<SymbolCode>(symbol);
  const candlesCacheRef = useRef<Map<string, Candle[]>>(new Map());
  const loadedPairKeyRef = useRef<string>('');
  const lastChartBarTimeRef = useRef<number>(0);
  const [snapshotRev, setSnapshotRev] = useState(0);
  const scrollPositionRef = useRef<number>(0);
  const isUserScrolledLeftRef = useRef<boolean>(false);
  const lastRenderedPairForSeriesRef = useRef<string>('');
  const lastFitPairRef = useRef<string>('');
  const lastRenderedIndDataRef = useRef<unknown>(null);
  const lastRenderedSignalsRef = useRef<unknown>(null);
  const lastRenderedIndicatorsRef = useRef<unknown>(null);
  const lastRenderedHideOverlaysRef = useRef<boolean>(false);
  const lastRenderedStratVisibleRef = useRef<boolean>(true);
  const lastRenderedStrategyRef = useRef<string>('');
  const [secondsRemaining, setSecondsRemaining] = useState<number>(0);
  const [secondsTo1hClose, setSecondsTo1hClose] = useState<number>(0);
  const [hoveredCandle, setHoveredCandle] = useState<Candle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [liveBarHeader, setLiveBarHeader] = useState<Candle | null>(null);
  const [tickLatencyMs, setTickLatencyMs] = useState<number | null>(null);
  const [lastTickTsMs, setLastTickTsMs] = useState<number | null>(null);
  const [wsDisconnectReason, setWsDisconnectReason] = useState<string | null>(null);
  const [restBridgeActive, setRestBridgeActive] = useState<boolean>(false);
  const [manualReconnecting, setManualReconnecting] = useState<boolean>(false);
  const [sendingDailyReport, setSendingDailyReport] = useState(false);
  const [accountEquity, setAccountEquity] = useState<number>(1000);
  const [strictTrendOnly, setStrictTrendOnly] = useState<boolean>(false);
  const [entryMode, setEntryMode] = useState<'aggressive' | 'conservative'>('aggressive');

  const multiWorkspacesRef = useRef<MultiWorkspaceStore>(multiWorkspaces);
  multiWorkspacesRef.current = multiWorkspaces;

  const buildCurrentWorkspaceTab = useCallback(
    (id: string, name: string, updatedAt: number): WorkspaceTabConfig => {
      const mergedDrawings: Record<string, DrawingItem[]> = {
        ...drawingsBySymbolRef.current,
        [symbol]: drawings,
      };
      return {
        id,
        name,
        updated_at: updatedAt,
        symbol,
        resolution,
        chartStyle,
        activeStrategy,
        qhsSlopeMode,
        bradGohSuite,
        entryMode,
        strictTrendOnly,
        activeIndicators,
        fvgAdded,
        fvgVisible,
        stratVisible,
        hideAllOverlays,
        showTimesfmCone,
        barCloseCountdownEnabled,
        showMitigatedZones,
        patternsEnabled,
        patternsHighConfluence,
        patternsZoneOnly,
        patternsMinVol,
        patternsSelected,
        showNewsMarkers,
        newsIncludeMajor,
        drawingsBySymbol: mergedDrawings,
        panels: {
          indicatorsCollapsed: stackCollapsed,
          radarCollapsed,
          votesOpen: radarVotesOpen,
          patternsDrawerOpen: patternsOpen,
          subPaneHeights,
        },
      };
    },
    [
      symbol,
      resolution,
      chartStyle,
      activeStrategy,
      qhsSlopeMode,
      bradGohSuite,
      entryMode,
      strictTrendOnly,
      activeIndicators,
      fvgAdded,
      fvgVisible,
      stratVisible,
      hideAllOverlays,
      showTimesfmCone,
      barCloseCountdownEnabled,
      showMitigatedZones,
      patternsEnabled,
      patternsHighConfluence,
      patternsZoneOnly,
      patternsMinVol,
      patternsSelected,
      showNewsMarkers,
      newsIncludeMajor,
      drawings,
      stackCollapsed,
      radarCollapsed,
      radarVotesOpen,
      patternsOpen,
      subPaneHeights,
    ]
  );

  const hydrateFromWorkspaceTab = useCallback((tab: WorkspaceTabConfig) => {
    isSwitchingWorkspaceRef.current = true;
    const symNext = tab.symbol && SYMBOLS.includes(tab.symbol) ? tab.symbol : 'ETHUSD';
    const nextDrawingsMap = { ...(tab.drawingsBySymbol || {}) };
    drawingsBySymbolRef.current = nextDrawingsMap;
    prevSymbolForDrawingsRef.current = symNext;

    setSymbol(symNext);
    setResolution(tab.resolution && TIMEFRAMES.some((t) => t.value === tab.resolution) ? tab.resolution : '15m');
    setChartStyle(tab.chartStyle && ['candles', 'hollow', 'line', 'area'].includes(tab.chartStyle) ? tab.chartStyle : 'candles');
    setActiveStrategy((tab.activeStrategy || 'none') as StrategyId);
    setQhsSlopeMode(tab.qhsSlopeMode === 'Stdev' || tab.qhsSlopeMode === 'Linreg' ? tab.qhsSlopeMode : 'ATR');
    setBradGohSuite({ ...tab.bradGohSuite });
    setEntryMode(tab.entryMode === 'conservative' ? 'conservative' : 'aggressive');
    setStrictTrendOnly(Boolean(tab.strictTrendOnly));
    setActiveIndicators(Array.isArray(tab.activeIndicators) ? [...tab.activeIndicators] : []);
    setFvgAdded(Boolean(tab.fvgAdded));
    setFvgVisible(Boolean(tab.fvgVisible));
    setStratVisible(Boolean(tab.stratVisible));
    setHideAllOverlays(Boolean(tab.hideAllOverlays));
    setShowTimesfmCone(Boolean(tab.showTimesfmCone));
    setBarCloseCountdownEnabled(typeof tab.barCloseCountdownEnabled === 'boolean' ? tab.barCloseCountdownEnabled : true);
    setShowMitigatedZones(Boolean(tab.showMitigatedZones));
    setPatternsEnabled(Boolean(tab.patternsEnabled));
    setPatternsHighConfluence(Boolean(tab.patternsHighConfluence));
    setPatternsZoneOnly(Boolean(tab.patternsZoneOnly));
    setPatternsMinVol(Number.isFinite(tab.patternsMinVol) ? tab.patternsMinVol : 1.2);
    setPatternsSelected(Array.isArray(tab.patternsSelected) ? [...tab.patternsSelected] : []);
    setShowNewsMarkers(Boolean(tab.showNewsMarkers));
    setNewsIncludeMajor(Boolean(tab.newsIncludeMajor));
    setStackCollapsed(Boolean(tab.panels?.indicatorsCollapsed ?? false));
    setRadarCollapsed(Boolean(tab.panels?.radarCollapsed ?? false));
    setRadarVotesOpen(Boolean(tab.panels?.votesOpen ?? false));
    setPatternsOpen(Boolean(tab.panels?.patternsDrawerOpen ?? false));
    setSubPaneHeights({ ...(tab.panels?.subPaneHeights || {}) });
    setDrawings([...(nextDrawingsMap[symNext] || [])]);
    setRedoStack([]);
    setSelectedId(null);
    setBradGohMenuOpen(false);
    setHoveredSignalState(null);
    setHoveredPattern(null);
    setReplayActive(false);
    setReplayPlaying(false);
    setSnapshotRev((r) => r + 1);
  }, []);

  const persistStoreNow = useCallback((store: MultiWorkspaceStore) => {
    if (typeof window === 'undefined') return;
    try {
      window.localStorage.setItem(MULTI_WORKSPACE_STORAGE_KEY, JSON.stringify(store));
    } catch {
      // ignore storage quota errors
    }
  }, []);

  const handleSelectWorkspace = useCallback(
    (targetId: string) => {
      const store = multiWorkspacesRef.current;
      if (targetId === store.activeWorkspaceId) return;
      const curTab = store.workspaces.find((w) => w.id === store.activeWorkspaceId);
      const nextList = store.workspaces.map((w) =>
        w.id === store.activeWorkspaceId && curTab
          ? buildCurrentWorkspaceTab(curTab.id, curTab.name, Date.now())
          : w
      );
      const targetTab = nextList.find((w) => w.id === targetId);
      if (!targetTab) return;
      const nextStore: MultiWorkspaceStore = {
        version: 1,
        activeWorkspaceId: targetTab.id,
        workspaces: nextList,
      };
      multiWorkspacesRef.current = nextStore;
      setMultiWorkspaces(nextStore);
      persistStoreNow(nextStore);
      hydrateFromWorkspaceTab(targetTab);
    },
    [buildCurrentWorkspaceTab, hydrateFromWorkspaceTab, persistStoreNow]
  );

  const handleAddWorkspace = useCallback(() => {
    const store = multiWorkspacesRef.current;
    const curTab = store.workspaces.find((w) => w.id === store.activeWorkspaceId);
    const updatedList = store.workspaces.map((w) =>
      w.id === store.activeWorkspaceId && curTab
        ? buildCurrentWorkspaceTab(curTab.id, curTab.name, Date.now())
        : w
    );
    let idx = updatedList.length + 1;
    const usedNames = new Set(updatedList.map((w) => w.name.toLowerCase()));
    while (usedNames.has(`workspace ${idx}`)) idx += 1;
    const newId = `ws-${Date.now()}-${idx}`;
    const newTab = buildWorkspaceTabPreset(
      newId,
      `Workspace ${idx}`,
      'clean',
      null,
      symbol,
      resolution
    );
    const nextStore: MultiWorkspaceStore = {
      version: 1,
      activeWorkspaceId: newTab.id,
      workspaces: [...updatedList, newTab],
    };
    multiWorkspacesRef.current = nextStore;
    setMultiWorkspaces(nextStore);
    persistStoreNow(nextStore);
    hydrateFromWorkspaceTab(newTab);
  }, [buildCurrentWorkspaceTab, hydrateFromWorkspaceTab, persistStoreNow, symbol, resolution]);

  const handleRenameWorkspace = useCallback(
    (wsId: string, nextName: string) => {
      const clean = nextName.trim();
      setRenamingWsId(null);
      if (!clean) return;
      const store = multiWorkspacesRef.current;
      const nextStore: MultiWorkspaceStore = {
        ...store,
        workspaces: store.workspaces.map((w) => (w.id === wsId ? { ...w, name: clean, updated_at: Date.now() } : w)),
      };
      multiWorkspacesRef.current = nextStore;
      setMultiWorkspaces(nextStore);
      persistStoreNow(nextStore);
    },
    [persistStoreNow]
  );

  const handleCloseWorkspace = useCallback(
    (wsId: string) => {
      const store = multiWorkspacesRef.current;
      if (store.workspaces.length <= 1) return;
      const closeIdx = store.workspaces.findIndex((w) => w.id === wsId);
      if (closeIdx < 0) return;
      const closingActive = wsId === store.activeWorkspaceId;
      const remaining = store.workspaces.filter((w) => w.id !== wsId);
      const nextActive = closingActive
        ? remaining[Math.max(0, Math.min(closeIdx, remaining.length - 1))]
        : remaining.find((w) => w.id === store.activeWorkspaceId) || remaining[0];
      const nextStore: MultiWorkspaceStore = {
        version: 1,
        activeWorkspaceId: nextActive.id,
        workspaces: remaining,
      };
      multiWorkspacesRef.current = nextStore;
      setMultiWorkspaces(nextStore);
      persistStoreNow(nextStore);
      if (closingActive) {
        hydrateFromWorkspaceTab(nextActive);
      }
    },
    [hydrateFromWorkspaceTab, persistStoreNow]
  );

  const applyWorkspaceSnapshot = useCallback((ws: Partial<WorkspaceState>) => {
    if (!ws || typeof ws !== 'object') return;
    if (ws.theme === 'light' || ws.theme === 'dark') setTheme(ws.theme);
    if (ws.symbol && SYMBOLS.includes(ws.symbol)) setSymbol(ws.symbol);
    if (ws.resolution && TIMEFRAMES.some((t) => t.value === ws.resolution)) setResolution(ws.resolution);
    if (ws.chartStyle && ['candles', 'hollow', 'line', 'area'].includes(ws.chartStyle)) setChartStyle(ws.chartStyle);
    const stratChoice = ws.selectedStrategy || ws.activeStrategy;
    if (stratChoice) setActiveStrategy(stratChoice);
    if (ws.qhsSlopeMode === 'ATR' || ws.qhsSlopeMode === 'Stdev' || ws.qhsSlopeMode === 'Linreg') {
      setQhsSlopeMode(ws.qhsSlopeMode);
    }
    if (ws.bradGohSuite && typeof ws.bradGohSuite === 'object') {
      setBradGohSuite(normalizeBradGohSuite(ws.bradGohSuite));
    }
    if (ws.activeTab && ['workbench', 'features', 'backtest', 'ai-lab', 'research-lab'].includes(ws.activeTab)) {
      setActiveTab(ws.activeTab);
    } else if ((ws.activeTab as string | undefined) === 'paper') {
      setActiveTab('workbench');
    }
    if (Array.isArray(ws.activeIndicators) || ws.indicatorVisibilityMap) {
      setActiveIndicators(hydrateActiveIndicators(ws));
    }
    if (typeof ws.fvgAdded === 'boolean') setFvgAdded(ws.fvgAdded);
    if (typeof ws.fvgVisible === 'boolean') setFvgVisible(ws.fvgVisible);
    if (typeof ws.stratVisible === 'boolean') setStratVisible(ws.stratVisible);
    if (typeof ws.hideAllOverlays === 'boolean') setHideAllOverlays(ws.hideAllOverlays);
    if (typeof ws.timesFmRangeConeEnabled === 'boolean') setShowTimesfmCone(ws.timesFmRangeConeEnabled);
    else if (typeof ws.showTimesfmCone === 'boolean') setShowTimesfmCone(ws.showTimesfmCone);
    if (typeof ws.barCloseCountdownEnabled === 'boolean') setBarCloseCountdownEnabled(ws.barCloseCountdownEnabled);
    if (typeof ws.showMitigatedZones === 'boolean') setShowMitigatedZones(ws.showMitigatedZones);
    if (typeof ws.patternsEnabled === 'boolean') setPatternsEnabled(ws.patternsEnabled);
    if (typeof ws.patternsHighConfluence === 'boolean') setPatternsHighConfluence(ws.patternsHighConfluence);
    if (typeof ws.patternsZoneOnly === 'boolean') setPatternsZoneOnly(ws.patternsZoneOnly);
    if (typeof ws.patternsMinVol === 'number' && Number.isFinite(ws.patternsMinVol)) setPatternsMinVol(ws.patternsMinVol);
    if (Array.isArray(ws.selectedPatterns)) setPatternsSelected(ws.selectedPatterns);
    else if (Array.isArray(ws.patternsSelected)) setPatternsSelected(ws.patternsSelected);
    if (typeof ws.showNewsMarkers === 'boolean') setShowNewsMarkers(ws.showNewsMarkers);
    if (typeof ws.newsIncludeMajor === 'boolean') setNewsIncludeMajor(ws.newsIncludeMajor);
    if (ws.panels && typeof ws.panels === 'object') {
      if (typeof ws.panels.indicatorsCollapsed === 'boolean') setStackCollapsed(ws.panels.indicatorsCollapsed);
      if (typeof ws.panels.radarCollapsed === 'boolean') setRadarCollapsed(ws.panels.radarCollapsed);
      if (typeof ws.panels.votesOpen === 'boolean') setRadarVotesOpen(ws.panels.votesOpen);
      if (typeof ws.panels.patternsDrawerOpen === 'boolean') setPatternsOpen(ws.panels.patternsDrawerOpen);
      if (ws.panels.subPaneHeights && typeof ws.panels.subPaneHeights === 'object') {
        setSubPaneHeights(ws.panels.subPaneHeights);
      }
    }
    if (typeof ws.updated_at === 'number' && Number.isFinite(ws.updated_at)) {
      workspaceUpdatedAtRef.current = ws.updated_at;
    }
  }, []);

  // Reconcile local workspace with SQLite /api/workspace/state ONLY on brand-new local storage
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const hasLocalMulti = Boolean(window.localStorage.getItem(MULTI_WORKSPACE_STORAGE_KEY));
    const localTs = Number(loadWorkspaceState()?.updated_at || 0);
    if (hasLocalMulti && localTs > 0) return;
    const ctrl = new AbortController();
    fetchWithTimeout('/api/workspace/state?workspace_id=default', { signal: ctrl.signal }, 3500)
      .then((r) => (r.ok ? r.json() : null))
      .then((res: { found?: boolean; updated_at?: number; state?: Partial<WorkspaceState> } | null) => {
        if (!res || !res.found || !res.state || ctrl.signal.aborted) return;
        const remoteTs = Number(res.updated_at || res.state.updated_at || 0);
        if (res.state.multiWorkspaces && Array.isArray(res.state.multiWorkspaces.workspaces) && res.state.multiWorkspaces.workspaces.length > 0) {
          const cleanList = res.state.multiWorkspaces.workspaces.map((w, idx) => normalizeWorkspaceTabConfig(w, idx + 1));
          const activeId =
            cleanList.some((w) => w.id === res.state!.multiWorkspaces!.activeWorkspaceId)
              ? res.state.multiWorkspaces.activeWorkspaceId
              : cleanList[0].id;
          const nextStore: MultiWorkspaceStore = {
            version: 1,
            activeWorkspaceId: activeId,
            workspaces: cleanList,
          };
          multiWorkspacesRef.current = nextStore;
          setMultiWorkspaces(nextStore);
          persistStoreNow(nextStore);
          hydrateFromWorkspaceTab(getActiveWorkspaceTab(nextStore));
        } else if (localTs === 0 || remoteTs > Math.max(localTs, workspaceUpdatedAtRef.current)) {
          applyWorkspaceSnapshot({ ...res.state, updated_at: remoteTs });
          try {
            window.localStorage.setItem(
              WORKSPACE_STORAGE_KEY,
              JSON.stringify({ ...res.state, updated_at: remoteTs })
            );
          } catch {
            // ignore storage quota
          }
        }
      })
      .catch(() => {
        /* stay on local workspace snapshot cleanly offline */
      });

    return () => ctrl.abort();
  }, [applyWorkspaceSnapshot, hydrateFromWorkspaceTab, persistStoreNow]);

  // Synchronous localStorage save (multi-workspace isolated + active snapshot) & debounced SQLite auto-save
  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (!workspaceDidMountRef.current) {
      workspaceDidMountRef.current = true;
      return;
    }
    const nowTs = Date.now();
    const curStore = multiWorkspacesRef.current;
    const curTabMeta = curStore.workspaces.find((w) => w.id === curStore.activeWorkspaceId) || curStore.workspaces[0];
    const updatedTab = buildCurrentWorkspaceTab(curTabMeta.id, curTabMeta.name, nowTs);
    const nextMultiStore: MultiWorkspaceStore = {
      version: 1,
      activeWorkspaceId: updatedTab.id,
      workspaces: curStore.workspaces.map((w) => (w.id === updatedTab.id ? updatedTab : w)),
    };
    multiWorkspacesRef.current = nextMultiStore;
    persistStoreNow(nextMultiStore);

    const indicatorVisibilityMap: Record<string, boolean> = {};
    activeIndicators.forEach((a) => {
      indicatorVisibilityMap[a.uid] = Boolean(a.visible);
      indicatorVisibilityMap[a.id] = Boolean(a.visible);
    });
    const whaleInd = activeIndicators.find((a) => a.id === 'whale_liquidity');
    const whalePsychologyVisible = Boolean((whaleInd && whaleInd.visible) || (activeStrategy === 'whale-bank-liquidity' && stratVisible));

    const snapshot: WorkspaceState = {
      version: 3,
      updated_at: nowTs,
      theme,
      symbol,
      resolution,
      chartStyle,
      activeStrategy,
      selectedStrategy: activeStrategy,
      qhsSlopeMode,
      bradGohSuite,
      activeTab,
      activeIndicators,
      indicatorVisibilityMap,
      fvgAdded,
      fvgVisible,
      stratVisible,
      hideAllOverlays,
      timesFmRangeConeEnabled: showTimesfmCone,
      showTimesfmCone,
      whalePsychologyVisible,
      barCloseCountdownEnabled,
      showMitigatedZones,
      patternsEnabled,
      patternsHighConfluence,
      patternsZoneOnly,
      patternsMinVol,
      patternsSelected,
      selectedPatterns: patternsSelected,
      showNewsMarkers,
      newsIncludeMajor,
      multiWorkspaces: nextMultiStore,
      panels: {
        indicatorsCollapsed: stackCollapsed,
        radarCollapsed,
        votesOpen: radarVotesOpen,
        patternsDrawerOpen: patternsOpen,
        subPaneHeights,
      },
    };
    workspaceUpdatedAtRef.current = nowTs;
    try {
      window.localStorage.setItem(WORKSPACE_STORAGE_KEY, JSON.stringify(snapshot));
    } catch {
      // ignore quota errors
    }
    if (workspaceSaveTimerRef.current) clearTimeout(workspaceSaveTimerRef.current);
    workspaceSaveTimerRef.current = setTimeout(() => {
      fetchWithTimeout(
        '/api/workspace/state',
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          keepalive: true,
          body: JSON.stringify({
            workspace_id: 'default',
            updated_at: nowTs,
            state: snapshot,
          }),
        },
        3500
      ).catch(() => {
        /* localStorage already updated */
      });
    }, 150);
    return () => {
      if (workspaceSaveTimerRef.current) clearTimeout(workspaceSaveTimerRef.current);
    };
  }, [
    theme,
    symbol,
    resolution,
    chartStyle,
    activeStrategy,
    qhsSlopeMode,
    bradGohSuite,
    entryMode,
    strictTrendOnly,
    activeTab,
    activeIndicators,
    fvgAdded,
    fvgVisible,
    stratVisible,
    hideAllOverlays,
    showTimesfmCone,
    barCloseCountdownEnabled,
    showMitigatedZones,
    patternsEnabled,
    patternsHighConfluence,
    patternsZoneOnly,
    patternsMinVol,
    patternsSelected,
    patternsOpen,
    showNewsMarkers,
    newsIncludeMajor,
    drawings,
    stackCollapsed,
    radarCollapsed,
    radarVotesOpen,
    subPaneHeights,
    buildCurrentWorkspaceTab,
    persistStoreNow,
  ]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    try {
      const savedEq = Number(window.localStorage.getItem('qh_account_equity'));
      if (Number.isFinite(savedEq) && savedEq >= 1) setAccountEquity(savedEq);
      if (window.localStorage.getItem('qh_strict_trend_only') === 'true') {
        setStrictTrendOnly(true);
      }
      const savedMode = window.localStorage.getItem('qh_entry_mode');
      if (savedMode === 'conservative' || savedMode === 'aggressive') {
        setEntryMode(savedMode);
      }
    } catch {
      // ignore storage access issues
    }
  }, []);

  // ── Bar Replay State ──────────────────────────────────────────────────────
  const [replayActive, setReplayActive] = useState(false);
  const [replayIndex, setReplayIndex] = useState<number>(0);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<1 | 3 | 5>(1);
  const [replayQueryEndTs, setReplayQueryEndTs] = useState<number>(0);
  const [replaySignalsResp, setReplaySignalsResp] = useState<SignalsResponse | null>(null);
  const [replaySignalsEndTs, setReplaySignalsEndTs] = useState<number>(0);
  const [confluenceEndTs, setConfluenceEndTs] = useState<number>(0);
  const replaySignalsAbortRef = useRef<AbortController | null>(null);
  const visibleLastTsRef = useRef<number>(0);
  const [isScrolledAway, setIsScrolledAway] = useState(false);
  const [inspectedSignal, setInspectedSignal] = useState<TradeSignal | null>(null);

  // ── Chart Refs ────────────────────────────────────────────────────────────
  const chartWrapperRef = useRef<HTMLDivElement>(null);
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const mainSeriesRef = useRef<ISeriesApi<SeriesType> | any>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const overlaySeriesMapRef = useRef<Map<string, any[]>>(new Map());
  // Active-bar incremental updaters populated once per closed-bar render (avoids full setData() on ticks)
  const activeOverlayUpdatersRef = useRef<((liveBar: Candle) => void)[]>([]);
  const activeVolumeUpdaterRef = useRef<((liveBar: Candle) => void) | null>(null);
  const formingCandleRef = useRef<{ pairKey: string; bar: Candle } | null>(null);
  const recentClosedCandlesRef = useRef<Map<string, Candle[]>>(new Map());
  const scheduledGapBackfillRef = useRef<Map<string, number>>(new Map());
  const backfillFnRef = useRef<(explicitFromTs?: number) => Promise<void>>(async () => {});
  const candlesRef = useRef<Candle[]>(candles);
  candlesRef.current = candles;
  const backfillAbortRef = useRef<AbortController | null>(null);
  const backfillInFlightRef = useRef<boolean>(false);
  const backfillLastRunRef = useRef<number>(0);
  const preserveLogicalRangeNextRenderRef = useRef<{ from: number; to: number } | null>(null);
  const wsReconnectTriggerRef = useRef<(() => void) | null>(null);
  const wsForceResetRef = useRef<(() => void) | null>(null);
  const chartStyleRef = useRef<ChartStyle>(chartStyle);
  chartStyleRef.current = chartStyle;
  const replayActiveRef = useRef<boolean>(replayActive);
  replayActiveRef.current = replayActive;
  const activeStrategyRef = useRef<StrategyId>(activeStrategy);
  activeStrategyRef.current = activeStrategy;
  const qhsSlopeModeRef = useRef<QhsSlopeMode>(qhsSlopeMode);
  qhsSlopeModeRef.current = qhsSlopeMode;
  const bradGohSuiteRef = useRef<BradGohSuiteState>(bradGohSuite);
  bradGohSuiteRef.current = bradGohSuite;
  const entryModeRef = useRef<'aggressive' | 'conservative'>(entryMode);
  entryModeRef.current = entryMode;
  const accountEquityRef = useRef<number>(accountEquity);
  accountEquityRef.current = accountEquity;
  const strictTrendOnlyRef = useRef<boolean>(strictTrendOnly);
  strictTrendOnlyRef.current = strictTrendOnly;
  const patternsByTimeRef = useRef<Map<number, CandlestickPatternEvent>>(new Map());
  const barsByTimeRef = useRef<Map<number, Candle>>(new Map());
  const priceBadgeRef = useRef<HTMLDivElement>(null);
  const latestCloseRef = useRef<number | null>(null);
  const badgeRafRef = useRef<number>(0);
  const serverClockOffsetMsRef = useRef<number>(0);
  const hasServerOffsetRef = useRef<boolean>(false);
  const lastTradeIdRef = useRef<string>('');
  const lastCountdownSecRef = useRef<number>(-1);
  const last1hCountdownSecRef = useRef<number>(-1);
  const [chartVersion, setChartVersion] = useState(0);

  const barSeconds = useMemo(
    () => TIMEFRAMES.find((t) => t.value === resolution)?.secs ?? 900,
    [resolution]
  );

  const recordRecentClosedCandle = useCallback(
    (pairKey: string, bar: Candle | null | undefined, currentActiveBucketSec: number) => {
      if (
        !bar ||
        !Number.isFinite(bar.time) ||
        bar.time <= 0 ||
        bar.time >= currentActiveBucketSec ||
        !Number.isFinite(bar.open) ||
        !Number.isFinite(bar.high) ||
        !Number.isFinite(bar.low) ||
        !Number.isFinite(bar.close)
      ) {
        return;
      }
      const existing = recentClosedCandlesRef.current.get(pairKey) ?? [];
      const byTime = new Map<number, Candle>();
      for (let i = 0; i < existing.length; i++) {
        byTime.set(existing[i].time, existing[i]);
      }
      byTime.set(bar.time, pickBetterCandle(byTime.get(bar.time), { ...bar }));
      const next = Array.from(byTime.values())
        .sort((a, b) => a.time - b.time)
        .slice(-5);
      recentClosedCandlesRef.current.set(pairKey, next);
    },
    []
  );

  const mergeCandlesWithRecentClosed = useCallback(
    (
      pairKey: string,
      restBars: Candle[],
      inMemoryLive: Candle | null,
      currentActiveBucketSec: number
    ): Candle[] => {
      const byTime = new Map<number, Candle>();
      const recent = recentClosedCandlesRef.current.get(pairKey) ?? [];
      for (let i = 0; i < recent.length; i++) {
        const b = recent[i];
        if (Number.isFinite(b.time) && b.time > 0 && b.time < currentActiveBucketSec) {
          byTime.set(b.time, pickBetterCandle(byTime.get(b.time), { ...b }));
        }
      }
      for (let i = 0; i < restBars.length; i++) {
        const b = restBars[i];
        if (
          Number.isFinite(b.time) &&
          b.time > 0 &&
          b.time <= currentActiveBucketSec &&
          Number.isFinite(b.open) &&
          Number.isFinite(b.high) &&
          Number.isFinite(b.low) &&
          Number.isFinite(b.close)
        ) {
          if (inMemoryLive && inMemoryLive.time === currentActiveBucketSec && b.time === currentActiveBucketSec) {
            continue;
          }
          byTime.set(b.time, pickBetterCandle(byTime.get(b.time), { ...b }));
        }
      }
      if (inMemoryLive && inMemoryLive.time === currentActiveBucketSec) {
        byTime.set(inMemoryLive.time, { ...inMemoryLive });
      }
      return Array.from(byTime.values()).sort((a, b) => a.time - b.time);
    },
    []
  );

  const enforceCandleContinuity = useCallback(
    (
      inputCandles: Candle[],
      stepSecs: number,
      currentActiveBucketSec: number,
      pairKeyOverride?: string,
      allowScheduleBackfill = true
    ): Candle[] => {
      if (!Array.isArray(inputCandles) || inputCandles.length === 0 || stepSecs <= 0) {
        return inputCandles;
      }
      const pairKey = pairKeyOverride || `${activeSymbolRef.current}:${activeResolutionRef.current}`;
      const sorted = dedupeAscByTime(inputCandles);
      if (sorted.length === 0) return sorted;

      const recentMap = new Map<number, Candle>();
      const recentList = recentClosedCandlesRef.current.get(pairKey) ?? [];
      for (let i = 0; i < recentList.length; i++) {
        recentMap.set(recentList[i].time, recentList[i]);
      }

      const MAX_SYNTH_BARS = 5000;
      let synthCount = 0;
      let earliestGapTs: number | null = null;
      const out: Candle[] = [sorted[0]];

      for (let i = 1; i < sorted.length; i++) {
        const curr = sorted[i];
        let prev = out[out.length - 1];
        while (curr.time - prev.time > stepSecs && synthCount < MAX_SYNTH_BARS) {
          const missingTs = prev.time + stepSecs;
          if (missingTs >= curr.time || missingTs >= currentActiveBucketSec) break;
          const localBar = recentMap.get(missingTs);
          if (localBar && localBar.time === missingTs) {
            out.push({ ...localBar });
            prev = localBar;
          } else {
            if (earliestGapTs === null) earliestGapTs = missingTs;
            const synth: Candle = {
              time: missingTs,
              open: prev.close,
              high: prev.close,
              low: prev.close,
              close: prev.close,
              volume: 0,
            };
            out.push(synth);
            prev = synth;
          }
          synthCount += 1;
        }
        out.push(curr);
      }

      // Fill recent closed trailing gaps (< currentActiveBucketSec) up to 16 bars if REST lagged on the latest closed candle
      let lastBar = out[out.length - 1];
      if (
        lastBar &&
        lastBar.time < currentActiveBucketSec &&
        currentActiveBucketSec - lastBar.time > stepSecs &&
        currentActiveBucketSec - lastBar.time <= stepSecs * 16
      ) {
        let tailMissingTs = lastBar.time + stepSecs;
        while (tailMissingTs < currentActiveBucketSec && synthCount < MAX_SYNTH_BARS) {
          const localBar = recentMap.get(tailMissingTs);
          if (localBar && localBar.time === tailMissingTs) {
            out.push({ ...localBar });
            lastBar = localBar;
          } else {
            if (earliestGapTs === null) earliestGapTs = tailMissingTs;
            const synth: Candle = {
              time: tailMissingTs,
              open: lastBar.close,
              high: lastBar.close,
              low: lastBar.close,
              close: lastBar.close,
              volume: 0,
            };
            out.push(synth);
            lastBar = synth;
          }
          synthCount += 1;
          tailMissingTs += stepSecs;
        }
      }

      if (allowScheduleBackfill && earliestGapTs !== null && !backfillInFlightRef.current && typeof window !== 'undefined') {
        const gapKey = `${pairKey}:${earliestGapTs}`;
        const nowMs = Date.now();
        const prevScheduled = scheduledGapBackfillRef.current.get(gapKey) ?? 0;
        if (nowMs - prevScheduled > 15_000) {
          scheduledGapBackfillRef.current.set(gapKey, nowMs);
          if (scheduledGapBackfillRef.current.size > 40) {
            const oldestKey = scheduledGapBackfillRef.current.keys().next().value;
            if (oldestKey) scheduledGapBackfillRef.current.delete(oldestKey);
          }
          const fromTs = Math.max(0, earliestGapTs - stepSecs);
          setTimeout(() => {
            if (`${activeSymbolRef.current}:${activeResolutionRef.current}` === pairKey) {
              void backfillFnRef.current(fromTs);
            }
          }, 50);
        }
      }

      return out;
    },
    []
  );

  const applySeriesDataWithPreservedRange = useCallback(
    (bars: Candle[], pairKey: string, currentActiveBucketSec: number) => {
      if (!chartRef.current || !mainSeriesRef.current) return;
      try {
        const ts = chartRef.current.timeScale();
        const sameRenderedPair = lastRenderedPairForSeriesRef.current === pairKey;
        const savedRange = sameRenderedPair ? ts.getVisibleLogicalRange() : null;
        if (savedRange) {
          preserveLogicalRangeNextRenderRef.current = { from: savedRange.from, to: savedRange.to };
        }
        const isCandleStyle = chartStyleRef.current !== 'line' && chartStyleRef.current !== 'area';
        const { bars: seriesBars } = isCandleStyle
          ? stripTrailingFlatBars(bars, currentActiveBucketSec)
          : { bars };
        if (seriesBars.length === 0) return;
        if (chartStyleRef.current === 'line' || chartStyleRef.current === 'area') {
          mainSeriesRef.current.setData(seriesBars.map((c) => ({ time: c.time as UTCTimestamp, value: c.close })));
        } else {
          mainSeriesRef.current.setData(
            seriesBars.map((c) => ({
              time: c.time as UTCTimestamp,
              open: c.open,
              high: c.high,
              low: c.low,
              close: c.close,
            }))
          );
        }
        lastChartBarTimeRef.current = seriesBars[seriesBars.length - 1].time;
        if (savedRange) {
          ts.setVisibleLogicalRange(savedRange);
        }
      } catch {
        /* ignore chart unmounted race */
      }
    },
    []
  );

  const syncLivePriceLine = useCallback((price: number | null, isUp = true) => {
    const series = mainSeriesRef.current;
    if (!series || price === null || !Number.isFinite(price) || price <= 0) return;
    const color = isUp ? '#26A69A' : '#EF5350';
    try {
      if (livePriceLineRef.current) {
        livePriceLineRef.current.applyOptions({ price, color });
      } else {
        livePriceLineRef.current = series.createPriceLine({
          price,
          color,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: false,
          title: '',
        });
      }
    } catch {
      /* ignore disposed series race */
    }
  }, []);

  const syncPriceBadgePosition = useCallback(() => {
    cancelAnimationFrame(badgeRafRef.current);
    badgeRafRef.current = requestAnimationFrame(() => {
      const badgeEl = priceBadgeRef.current;
      const chart = chartRef.current;
      const series = mainSeriesRef.current;
      const container = chartContainerRef.current;
      const latestPx = latestCloseRef.current;
      if (!badgeEl || !chart || !series || !container || latestPx === null || !Number.isFinite(latestPx)) {
        if (badgeEl) badgeEl.style.opacity = '0';
        return;
      }
      try {
        const y = series.priceToCoordinate(latestPx);
        const h = container.clientHeight;
        let scaleW = 70;
        try {
          const pw = chart.priceScale('right')?.width?.();
          if (typeof pw === 'number' && Number.isFinite(pw) && pw >= 48) scaleW = pw;
        } catch {
          /* ignore */
        }
        if (y === null || !Number.isFinite(Number(y)) || Number(y) < 12 || Number(y) > h - 26) {
          badgeEl.style.opacity = '0';
          return;
        }
        badgeEl.style.top = `${Number(y)}px`;
        badgeEl.style.width = `${scaleW}px`;
        badgeEl.style.opacity = '1';
      } catch {
        badgeEl.style.opacity = '0';
      }
    });
  }, []);

  useEffect(() => {
    const updateClock = () => {
      const now = new Date().toLocaleTimeString('en-IN', {
        timeZone: 'Asia/Kolkata',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      });
      setIstClock(`${now} UTC+5:30 (IST)`);
    };
    updateClock();
    const t = setInterval(updateClock, 1000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    const timeframeMs = Math.max(60, barSeconds) * 1000;
    const tickCountdown = () => {
      const nowSyncedMs = Date.now() + clampClockOffsetMs(serverClockOffsetMsRef.current);
      const currentBucketStartMs = Math.floor(nowSyncedMs / timeframeMs) * timeframeMs;
      const remainingSec = Math.max(0, Math.ceil((currentBucketStartMs + timeframeMs - nowSyncedMs) / 1000));
      if (remainingSec !== lastCountdownSecRef.current) {
        lastCountdownSecRef.current = remainingSec;
        setSecondsRemaining(remainingSec);
      }
      const hourMs = 3_600_000;
      const currentHourStartMs = Math.floor(nowSyncedMs / hourMs) * hourMs;
      const remaining1hSec = Math.max(0, Math.ceil((currentHourStartMs + hourMs - nowSyncedMs) / 1000));
      if (remaining1hSec !== last1hCountdownSecRef.current) {
        last1hCountdownSecRef.current = remaining1hSec;
        setSecondsTo1hClose(remaining1hSec);
      }
    };
    lastCountdownSecRef.current = -1;
    last1hCountdownSecRef.current = -1;
    tickCountdown();
    const id = setInterval(tickCountdown, 250);
    return () => clearInterval(id);
  }, [barSeconds]);

  // ── Drawing History Helpers ───────────────────────────────────────────────
  const handleAddDrawing = useCallback((item: DrawingItem) => {
    setDrawings((prev) => [...prev, item]);
    setRedoStack([]);
  }, []);

  const handleUpdateDrawing = useCallback((updated: DrawingItem) => {
    setDrawings((prev) => prev.map((d) => (d.id === updated.id ? updated : d)));
  }, []);

  const handleDeleteDrawing = useCallback((id: string) => {
    setDrawings((prev) => prev.filter((d) => d.id !== id));
    setSelectedId((cur) => (cur === id ? null : cur));
  }, []);

  const handleCloneDrawing = useCallback((id: string) => {
    setDrawings((prev) => {
      const src = prev.find((d) => d.id === id);
      if (!src) return prev;
      const dp = src.points[0] ? src.points[0].price * 0.002 : 2;
      const cloned: DrawingItem = {
        ...src,
        id: `d_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        points: src.points.map((p) => ({ time: p.time + barSeconds * 2, price: p.price + dp })),
        position: src.position
          ? {
              ...src.position,
              entryPrice: src.position.entryPrice + dp,
              stopPrice: src.position.stopPrice + dp,
              targetPrice: src.position.targetPrice + dp,
            }
          : undefined,
      };
      setSelectedId(cloned.id);
      return [...prev, cloned];
    });
  }, [barSeconds]);

  const undoDrawing = useCallback(() => {
    setDrawings((prev) => {
      if (prev.length === 0) return prev;
      const last = prev[prev.length - 1];
      setRedoStack((r) => [...r, last]);
      return prev.slice(0, -1);
    });
  }, []);

  const redoDrawing = useCallback(() => {
    setRedoStack((prev) => {
      if (prev.length === 0) return prev;
      const item = prev[prev.length - 1];
      setDrawings((d) => [...d, item]);
      return prev.slice(0, -1);
    });
  }, []);

  // ── Keyboard Shortcuts ────────────────────────────────────────────────────
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;

      if (e.key === 'Escape') {
        setActiveTool('crosshair');
        setSelectedId(null);
        setOpenFlyout(null);
        setSnapMenuOpen(false);
        setPatternsOpen(false);
        setBradGohMenuOpen(false);
        setNavDrawerOpen(false);
        setSymbolSearchOpen(false);
        setPlusMenuOpen(false);
        setCandleStyleOpen(false);
        setSettingsOpen(false);
        setAlertModalOpen(false);
        setChartContextMenu(null);
        return;
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && selectedId) {
        e.preventDefault();
        handleDeleteDrawing(selectedId);
        return;
      }
      if (e.ctrlKey && e.key.toLowerCase() === 'z') { e.preventDefault(); undoDrawing(); return; }
      if (e.ctrlKey && e.key.toLowerCase() === 'y') { e.preventDefault(); redoDrawing(); return; }
      if (e.ctrlKey && e.key.toLowerCase() === 'd' && selectedId) { e.preventDefault(); handleCloneDrawing(selectedId); return; }
      if (e.altKey && e.shiftKey && e.key.toLowerCase() === 'r') { e.preventDefault(); setActiveTool('rect'); return; }
      if (e.altKey && e.shiftKey && e.key === 'ArrowRight') {
        e.preventDefault();
        try {
          const ts = chartRef.current?.timeScale();
          isUserScrolledLeftRef.current = false;
          scrollPositionRef.current = 0;
          ts?.applyOptions({ shiftVisibleRangeOnNewBar: true });
          ts?.scrollToRealTime();
          setIsScrolledAway(false);
        } catch {
          // ignore
        }
        return;
      }
      if (e.altKey && e.shiftKey && e.key.toLowerCase() === 'h') { e.preventDefault(); setActiveTool('hline'); return; }
      if (e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 't') { e.preventDefault(); setActiveTool('trendline'); }
        else if (k === 'h') { e.preventDefault(); setHideAllOverlays((h) => !h); }
        else if (k === 'j') { e.preventDefault(); setActiveTool('hray'); }
        else if (k === 'v') { e.preventDefault(); setActiveTool('vline'); }
        else if (k === 'c') { e.preventDefault(); setActiveTool('crossline'); }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedId, handleDeleteDrawing, handleCloneDrawing, undoDrawing, redoDrawing]);

  const lastRenderedChartSymbolRef = useRef<SymbolCode>(symbol);

  // ── Load Snapshot (StrictMode-safe with AbortController & hard 3.0s CONNECTING ceiling) ──
  const fetchSnapshot = useCallback(async () => {
    const reqSymbol = symbol;
    const reqResolution = resolution;
    const pairKey = `${reqSymbol}:${reqResolution}`;
    const symbolChanged = prevRenderedSymbolRef.current !== reqSymbol;

    snapshotAbortRef.current?.abort();
    indicatorsAbortRef.current?.abort();
    patternsAbortRef.current?.abort();
    confluenceAbortRef.current?.abort();
    researchAbortRef.current?.abort();
    coneAbortRef.current?.abort();

    const ctrl = new AbortController();
    snapshotAbortRef.current = ctrl;
    const seq = ++fetchSeqRef.current;
    snapshotInFlightRef.current = true;

    // Immediately swap from client cache OR purge stale symbol state so old prices never bleed across symbols
    const cachedBars = candlesCacheRef.current.get(pairKey);
    const preservedLiveBeforeFetch =
      !symbolChanged
        ? formingCandleRef.current?.pairKey === pairKey
          ? formingCandleRef.current.bar
          : cachedBars && cachedBars.length > 0
            ? cachedBars[cachedBars.length - 1]
            : candlesRef.current.length > 0
              ? candlesRef.current[candlesRef.current.length - 1]
              : null
        : null;
    lastMainSeriesSigRef.current = '';
    lastChartBarTimeRef.current = 0;
    if (symbolChanged) {
      formingCandleRef.current = null;
      lastTradeIdRef.current = '';
      setLiveBarHeader(null);
    }

    if (cachedBars && cachedBars.length > 0) {
      const cleanCached = dedupeAscByTime(cachedBars);
      loadedPairKeyRef.current = pairKey;
      setCandles(cleanCached);
      lastChartBarTimeRef.current = cleanCached[cleanCached.length - 1].time;
      setSnapshotRev((r) => r + 1);
    } else if (symbolChanged) {
      loadedPairKeyRef.current = '';
      setCandles([]);
    } else {
      loadedPairKeyRef.current = '';
    }

    if (symbolChanged) {
      prevRenderedSymbolRef.current = reqSymbol;
      setTicker({});
      setSignalsResp(null);
      setIndData({});
      setIndTimestamps([]);
      setIndKey('');
      setPatternsData(null);
      patternsByTimeRef.current.clear();
      setTimesfmCone(null);
      setConfluenceRadar(null);
      setAutoScale(true);
      try {
        chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
      } catch {
        /* chart unmounted */
      }
    }

    if (capTimerRef.current) clearTimeout(capTimerRef.current);
    capTimerRef.current = setTimeout(() => {
      if (fetchSeqRef.current === seq && !ctrl.signal.aborted) {
        setConnStatus((prev) => (prev === 'CONNECTING' ? 'OFFLINE' : prev));
        setError((prev) => prev || 'API Offline (Port 8000 timed out) — Retrying automatically…');
        setLoading(false);
      }
    }, 5000);

    setLoading(!(cachedBars && cachedBars.length > 0));
    let healthSucceeded = false;

    const healthPromise = fetchWithTimeout('/api/health', { signal: ctrl.signal }, 2500)
      .then(async (r) => {
        if (!r.ok) throw new Error(`Health HTTP ${r.status}`);
        const hJson = await r.json().catch(() => ({}));
        healthSucceeded = true;
        if (capTimerRef.current) {
          clearTimeout(capTimerRef.current);
          capTimerRef.current = null;
        }
        if (fetchSeqRef.current === seq && !ctrl.signal.aborted) {
          const wsUp = Boolean(hJson?.ws_connected);
          setWsConnected((prev) => wsUp || prev);
          setRestBridgeActive(Boolean(hJson?.rest_bridge_active));
          if (hJson?.last_tick_ts_ms) setLastTickTsMs(Number(hJson.last_tick_ts_ms));
          if (hJson?.disconnect_reason) setWsDisconnectReason(String(hJson.disconnect_reason));
          setConnStatus((prev) => (wsUp || prev === 'LIVE' || hJson?.status === 'ok' ? 'LIVE' : 'CACHED'));
          setError(null);
          wsReconnectTriggerRef.current?.();
        }
        return hJson;
      })
      .catch(() => null);

    try {
      const bgModsParam = serializeBradGohQuery(bradGohSuite);
      const [hJson, candlesRes, marketRes, sigRes] = await Promise.all([
        healthPromise,
        fetchWithTimeout(`/api/candles/${reqSymbol}?resolution=${reqResolution}&limit=800&sync=true`, { signal: ctrl.signal }, 6000).catch(() => null),
        fetchWithTimeout(`/api/market/${reqSymbol}?resolution=${reqResolution}&candle_count=200&sync=false`, { signal: ctrl.signal }, 4000).catch(() => null),
        fetchWithTimeout(`/api/signals/${reqSymbol}?resolution=${reqResolution}&strategy=${activeStrategy}&account_equity=${accountEquity}&strict_trend_only=${strictTrendOnly}&entry_mode=${entryMode}&brad_goh_modules=${encodeURIComponent(bgModsParam)}&qhs_slope_mode=${encodeURIComponent(qhsSlopeMode)}&sync=false`, { signal: ctrl.signal }, 5000).catch(() => null),
      ]);

      if (capTimerRef.current) {
        clearTimeout(capTimerRef.current);
        capTimerRef.current = null;
      }
      if (
        fetchSeqRef.current !== seq ||
        ctrl.signal.aborted ||
        reqSymbol !== activeSymbolRef.current ||
        reqResolution !== activeResolutionRef.current
      ) {
        return;
      }

      const candlesOk = Boolean(candlesRes && candlesRes.ok);
      const marketOk = Boolean(marketRes && marketRes.ok);
      if (!healthSucceeded && !hJson && !candlesOk && !marketOk) {
        throw new Error('Cannot reach Quant Hydra API (port 8000)');
      }

      if (candlesRes && candlesRes.ok) {
        const cJson = await candlesRes.json();
        const rawBars: Candle[] = Array.isArray(cJson?.candles) ? cJson.candles : [];
        const stepR = TIMEFRAMES.find((t) => t.value === reqResolution)?.secs ?? 900;
        const { currentActiveBucketSec } = getSyncedClockBucketSec(serverClockOffsetMsRef.current, stepR);
        const mappedBars = rawBars
          .map((c) => ({ ...c, time: floorBucketSec(c.time, stepR) }))
          .filter(
            (c) =>
              Number.isFinite(c.time) &&
              c.time > 0 &&
              c.time <= currentActiveBucketSec &&
              Number.isFinite(c.open) &&
              Number.isFinite(c.high) &&
              Number.isFinite(c.low) &&
              Number.isFinite(c.close)
          );
        if (!symbolChanged && formingCandleRef.current?.pairKey === pairKey && formingCandleRef.current.bar.time < currentActiveBucketSec) {
          recordRecentClosedCandle(pairKey, formingCandleRef.current.bar, currentActiveBucketSec);
        }
        if (!symbolChanged && cachedBars && cachedBars.length > 0) {
          const tailSlice = cachedBars.slice(-5);
          for (let i = 0; i < tailSlice.length; i++) {
            if (tailSlice[i].time < currentActiveBucketSec && hasRealOhlcvRange(tailSlice[i])) {
              recordRecentClosedCandle(pairKey, tailSlice[i], currentActiveBucketSec);
            }
          }
        }
        const curFormingLive =
          !symbolChanged && formingCandleRef.current?.pairKey === pairKey
            ? formingCandleRef.current.bar
            : preservedLiveBeforeFetch;
        const liveToKeep =
          !symbolChanged && curFormingLive && curFormingLive.time === currentActiveBucketSec
            ? curFormingLive
            : null;
        const mergedWithClosed = mergeCandlesWithRecentClosed(pairKey, mappedBars, liveToKeep, currentActiveBucketSec);
        const continuousBars = enforceCandleContinuity(mergedWithClosed, stepR, currentActiveBucketSec, pairKey);
        const { bars: cleanBars, strippedTail } = stripTrailingFlatBars(continuousBars, currentActiveBucketSec);
        const rawTail = continuousBars[continuousBars.length - 1];
        if (rawTail && Number.isFinite(rawTail.close) && rawTail.close > 0) {
          latestCloseRef.current = rawTail.close;
          syncLivePriceLine(rawTail.close, rawTail.close >= rawTail.open);
        }
        if (strippedTail && !(strippedTail.high > strippedTail.low)) {
          formingCandleRef.current = { pairKey, bar: strippedTail };
          setLiveBarHeader(strippedTail);
        } else if (liveToKeep) {
          formingCandleRef.current = { pairKey, bar: liveToKeep };
          setLiveBarHeader(liveToKeep);
        } else {
          formingCandleRef.current = null;
          setLiveBarHeader(null);
        }
        const barMap = new Map<number, Candle>();
        for (let i = 0; i < cleanBars.length; i++) {
          barMap.set(cleanBars[i].time, cleanBars[i]);
        }
        if (strippedTail) barMap.set(strippedTail.time, strippedTail);
        barsByTimeRef.current = barMap;
        candlesCacheRef.current.set(pairKey, cleanBars);
        loadedPairKeyRef.current = pairKey;
        lastChartBarTimeRef.current = cleanBars.length > 0 ? cleanBars[cleanBars.length - 1].time : 0;
        if (!symbolChanged && lastRenderedPairForSeriesRef.current === pairKey) {
          applySeriesDataWithPreservedRange(cleanBars, pairKey, currentActiveBucketSec);
        }
        setCandles(cleanBars);
        setSnapshotRev((r) => r + 1);
      } else if (cachedBars && cachedBars.length > 0) {
        loadedPairKeyRef.current = pairKey;
      }

      let resolvedWsUp = Boolean(hJson?.ws_connected);
      if (marketRes && marketRes.ok) {
        try {
          const mJson = await marketRes.json();
          if (reqSymbol === activeSymbolRef.current) {
            setTicker(mJson.ticker || {});
            setRegime(mJson.regime || '—');
            setRegimeAdx(typeof mJson.regime_metrics?.adx === 'number' ? mJson.regime_metrics.adx : null);
          }
          resolvedWsUp = Boolean(mJson.ws_connected) || resolvedWsUp;
          setWsConnected(resolvedWsUp);
        } catch {
          // ignore malformed market payload
        }
      }
      setConnStatus((prev) => (resolvedWsUp || healthSucceeded || prev === 'LIVE' ? 'LIVE' : 'CACHED'));
      setError(null);

      if (sigRes && sigRes.ok) {
        try {
          const sJson = await sigRes.json();
          if (reqSymbol === activeSymbolRef.current && reqResolution === activeResolutionRef.current) {
            setSignalsResp(sJson && typeof sJson === 'object' ? sJson : null);
          }
        } catch {
          setSignalsResp(null);
        }
      } else {
        setSignalsResp(null);
      }
      setLoading(false);
    } catch (err) {
      if (capTimerRef.current) {
        clearTimeout(capTimerRef.current);
        capTimerRef.current = null;
      }
      // Silently ignore canceled/aborted requests on tab switches or symbol changes
      if (ctrl.signal.aborted || (err instanceof Error && err.name === 'AbortError')) return;
      if (fetchSeqRef.current !== seq) return;
      setWsConnected(false);
      setConnStatus('OFFLINE');
      setError(`${err instanceof Error ? err.message : 'Cannot reach Quant Hydra API (port 8000)'} — Retrying automatically…`);
      setLoading(false);
    } finally {
      if (fetchSeqRef.current === seq) {
        snapshotInFlightRef.current = false;
      }
    }
  }, [
    symbol,
    resolution,
    activeStrategy,
    qhsSlopeMode,
    bradGohSuite,
    accountEquity,
    strictTrendOnly,
    entryMode,
    recordRecentClosedCandle,
    mergeCandlesWithRecentClosed,
    enforceCandleContinuity,
    applySeriesDataWithPreservedRange,
  ]);

  const handleRetryConnection = useCallback(async () => {
    if (healthProbeInFlightRef.current) return false;
    healthProbeInFlightRef.current = true;
    setConnStatus((prev) => (prev === 'OFFLINE' ? 'CONNECTING' : prev));
    try {
      const r = await fetchWithTimeout('/api/health', {}, 2000);
      if (!r.ok) throw new Error(`Health HTTP ${r.status}`);
      const hJson = await r.json().catch(() => ({}));
      setError(null);
      setWsConnected(Boolean(hJson?.ws_connected));
      setRestBridgeActive(Boolean(hJson?.rest_bridge_active));
      if (hJson?.disconnect_reason) {
        setWsDisconnectReason(String(hJson.disconnect_reason));
      } else {
        setWsDisconnectReason(null);
      }
      setConnStatus('LIVE');
      wsReconnectTriggerRef.current?.();
      if (!snapshotInFlightRef.current) {
        void fetchSnapshot();
      }
      return true;
    } catch {
      setWsConnected(false);
      setConnStatus('OFFLINE');
      setError('Cannot reach Quant Hydra API (port 8000) — Retrying automatically…');
      return false;
    } finally {
      healthProbeInFlightRef.current = false;
    }
  }, [fetchSnapshot]);

  const handleForceWsReconnectAndSync = useCallback(async () => {
    setManualReconnecting(true);
    setWsDisconnectReason(null);
    setTickLatencyMs(null);
    setConnStatus('CONNECTING');
    try {
      const reqSym = activeSymbolRef.current;
      const reqRes = activeResolutionRef.current;
      await fetchWithTimeout(
        `/api/ws/reconnect?symbol=${encodeURIComponent(reqSym)}&resolution=${encodeURIComponent(reqRes)}`,
        { method: 'POST' },
        3000
      ).catch(() => null);
      wsForceResetRef.current?.();
      await Promise.allSettled([backfillFnRef.current?.() ?? Promise.resolve(), fetchSnapshot()]);
      showToast('WebSocket reset & live candle sync triggered.');
    } finally {
      setManualReconnecting(false);
    }
  }, [fetchSnapshot, showToast]);

  const backfillMissingCandles = useCallback(async (explicitFromTs?: number) => {
    if (typeof window === 'undefined' || replayActiveRef.current) return;
    const nowMs = Date.now();
    if (!explicitFromTs && (backfillInFlightRef.current || nowMs - backfillLastRunRef.current < 1500)) {
      return;
    }
    const reqSymbol = activeSymbolRef.current;
    const reqResolution = activeResolutionRef.current;
    const pairKey = `${reqSymbol}:${reqResolution}`;
    const stepSecs = TIMEFRAMES.find((t) => t.value === reqResolution)?.secs ?? 900;
    const existing = candlesCacheRef.current.get(pairKey) || candlesRef.current || [];
    if (existing.length === 0) return;

    const lastKnownTs = existing[existing.length - 1].time;
    const fromTs =
      explicitFromTs && explicitFromTs > 0
        ? Math.max(0, Math.floor(explicitFromTs))
        : Math.max(0, lastKnownTs - stepSecs);
    const toTs = Math.floor(Date.now() / 1000) + stepSecs;

    backfillAbortRef.current?.abort();
    const ctrl = new AbortController();
    backfillAbortRef.current = ctrl;
    backfillInFlightRef.current = true;
    backfillLastRunRef.current = nowMs;

    try {
      const candlesRes = await fetchWithTimeout(
        `/api/candles/${reqSymbol}?resolution=${reqResolution}&from=${fromTs}&to=${toTs}&backfill=true&limit=2000&sync=true`,
        { signal: ctrl.signal },
        6000
      );
      if (!candlesRes.ok || ctrl.signal.aborted) return;
      if (reqSymbol !== activeSymbolRef.current || reqResolution !== activeResolutionRef.current) return;

      const cJson = await candlesRes.json();
      const rawFetched: Candle[] = Array.isArray(cJson?.candles) ? cJson.candles : [];
      const { currentActiveBucketSec } = getSyncedClockBucketSec(serverClockOffsetMsRef.current, stepSecs);
      const cleanFetched = rawFetched
        .map((c) => ({ ...c, time: floorBucketSec(c.time, stepSecs) }))
        .filter(
          (c) =>
            Number.isFinite(c.time) &&
            c.time > 0 &&
            c.time <= currentActiveBucketSec &&
            Number.isFinite(c.open) &&
            Number.isFinite(c.high) &&
            Number.isFinite(c.low) &&
            Number.isFinite(c.close)
        );
      if (cleanFetched.length === 0) return;

      const latestList = candlesCacheRef.current.get(pairKey) || candlesRef.current || [];
      if (formingCandleRef.current?.pairKey === pairKey && formingCandleRef.current.bar.time < currentActiveBucketSec) {
        recordRecentClosedCandle(pairKey, formingCandleRef.current.bar, currentActiveBucketSec);
      }
      const latestTail = latestList.length > 0 ? latestList[latestList.length - 1] : null;
      const inMemoryLive =
        formingCandleRef.current?.pairKey === pairKey &&
        formingCandleRef.current.bar.time === currentActiveBucketSec
          ? formingCandleRef.current.bar
          : latestTail && latestTail.time === currentActiveBucketSec
            ? latestTail
            : null;
      const closedExisting = latestList.filter((c) => c.time > 0 && c.time < currentActiveBucketSec);
      const closedFetched = cleanFetched.filter((c) => c.time < currentActiveBucketSec);
      const combinedClosed = mergeClosedRestWithLiveCandle(
        [...closedExisting, ...closedFetched],
        null,
        currentActiveBucketSec
      );
      const mergedAll = mergeCandlesWithRecentClosed(
        pairKey,
        inMemoryLive ? combinedClosed : [...combinedClosed, ...cleanFetched],
        inMemoryLive,
        currentActiveBucketSec
      );
      const slicedAll = mergedAll.length > 2500 ? mergedAll.slice(-2500) : mergedAll;
      const continuousAll = enforceCandleContinuity(slicedAll, stepSecs, currentActiveBucketSec, pairKey, false);
      const { bars: merged, strippedTail: strippedBackfillTail } = stripTrailingFlatBars(
        continuousAll,
        currentActiveBucketSec
      );
      if (merged.length === 0) return;

      const prevTail = latestList[latestList.length - 1];
      const nextTail = merged[merged.length - 1];
      const changed =
        merged.length !== latestList.length ||
        !prevTail ||
        prevTail.time !== nextTail.time ||
        prevTail.close !== nextTail.close ||
        prevTail.high !== nextTail.high ||
        prevTail.low !== nextTail.low ||
        Boolean(explicitFromTs);
      if (!changed) return;

      candlesCacheRef.current.set(pairKey, merged);
      loadedPairKeyRef.current = pairKey;
      lastChartBarTimeRef.current = nextTail.time;
      const barMap = new Map<number, Candle>();
      for (let i = 0; i < merged.length; i++) {
        barMap.set(merged[i].time, merged[i]);
      }
      if (strippedBackfillTail) {
        barMap.set(strippedBackfillTail.time, strippedBackfillTail);
        formingCandleRef.current = { pairKey, bar: strippedBackfillTail };
        setLiveBarHeader(strippedBackfillTail);
      }
      barsByTimeRef.current = barMap;
      const trueLatestClose = (strippedBackfillTail ?? nextTail).close;
      const trueLatestOpen = (strippedBackfillTail ?? nextTail).open;
      latestCloseRef.current = trueLatestClose;
      syncLivePriceLine(trueLatestClose, trueLatestClose >= trueLatestOpen);

      applySeriesDataWithPreservedRange(merged, pairKey, currentActiveBucketSec);

      setCandles(merged);
      setSnapshotRev((r) => r + 1);
      setConnStatus((prev) => (prev === 'OFFLINE' ? 'LIVE' : prev));
      setError(null);

      // Re-sync strategy signals & overlays across the newly backfilled candle series
      try {
        const bgModsParam = serializeBradGohQuery(bradGohSuiteRef.current);
        const sigRes = await fetchWithTimeout(
          `/api/signals/${reqSymbol}?resolution=${reqResolution}&strategy=${activeStrategyRef.current}&account_equity=${accountEquityRef.current}&strict_trend_only=${strictTrendOnlyRef.current}&entry_mode=${entryModeRef.current}&brad_goh_modules=${encodeURIComponent(bgModsParam)}&qhs_slope_mode=${encodeURIComponent(qhsSlopeModeRef.current)}&sync=false`,
          { signal: ctrl.signal },
          4000
        );
        if (sigRes.ok && !ctrl.signal.aborted && reqSymbol === activeSymbolRef.current && reqResolution === activeResolutionRef.current) {
          const sJson = await sigRes.json();
          if (sJson && typeof sJson === 'object') setSignalsResp(sJson);
        }
      } catch {
        /* non-blocking signals refresh */
      }
    } catch {
      /* ignore transient network/abort errors during reconnect */
    } finally {
      backfillInFlightRef.current = false;
    }
  }, [
    recordRecentClosedCandle,
    mergeCandlesWithRecentClosed,
    enforceCandleContinuity,
    applySeriesDataWithPreservedRange,
    syncLivePriceLine,
  ]);
  backfillFnRef.current = backfillMissingCandles;

  useEffect(() => {
    if (typeof window === 'undefined' || typeof document === 'undefined') return;
    const triggerRecoveryIfNeeded = (forceWsReset = false) => {
      if (forceWsReset) {
        wsForceResetRef.current?.();
      } else {
        wsReconnectTriggerRef.current?.();
      }
      if (connStatusRef.current !== 'LIVE' || candlesRef.current.length === 0) {
        void handleRetryConnection();
      } else {
        void backfillMissingCandles();
      }
    };
    const onOnline = () => {
      triggerRecoveryIfNeeded(true);
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        triggerRecoveryIfNeeded(false);
      }
    };
    const onFocus = () => {
      if (connStatusRef.current !== 'LIVE' || candlesRef.current.length === 0) {
        void handleRetryConnection();
      } else {
        wsReconnectTriggerRef.current?.();
      }
    };
    window.addEventListener('online', onOnline);
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [backfillMissingCandles, handleRetryConnection]);

  useEffect(() => {
    setReplayActive(false);
    setReplayPlaying(false);
    fetchSnapshot();
    return () => {
      snapshotAbortRef.current?.abort();
      if (capTimerRef.current) {
        clearTimeout(capTimerRef.current);
        capTimerRef.current = null;
      }
    };
  }, [fetchSnapshot]);

  const fetchConsensus = useCallback(async () => {
    consensusAbortRef.current?.abort();
    const ctrl = new AbortController();
    consensusAbortRef.current = ctrl;
    setConsensusLoading(true);
    try {
      const res = await fetchWithTimeout(
        `/api/quant/consensus/${symbol}?resolution=${resolution}&strategy=${activeStrategy}&account_equity=${accountEquity}&strict_trend_only=${strictTrendOnly}`,
        { signal: ctrl.signal },
        5000
      );
      if (res.ok && !ctrl.signal.aborted) {
        const json: QuantConsensusResponse = await res.json();
        setConsensusResp(json);
      }
    } catch (err) {
      if (ctrl.signal.aborted || (err instanceof Error && err.name === 'AbortError')) return;
      /* keep previous consensus snapshot cleanly offline */
    } finally {
      if (!ctrl.signal.aborted) {
        setConsensusLoading(false);
      }
    }
  }, [symbol, resolution, activeStrategy, accountEquity, strictTrendOnly, entryMode]);

  useEffect(() => {
    if (activeTab === 'features') {
      fetchConsensus();
    }
    return () => {
      consensusAbortRef.current?.abort();
    };
  }, [activeTab, fetchConsensus]);

  // ── Full Technical Indicator Suite & Candlestick Pattern Fetchers ──────────
  const closedBarCount = candles.length > 1 ? candles.length - 1 : candles.length;
  const lastClosedBarTs = candles.length > 1 ? candles[candles.length - 2].time : candles[0]?.time ?? 0;
  const lastClosedBarClose = candles.length > 1 ? candles[candles.length - 2].close : candles[0]?.close ?? 0;
  // Memoize closed bars (bars[0..n-2]) so live intra-bar ticks on bars[n-1] never trigger indicator refetches
  const closedBars = useMemo(
    () => (candles.length > 1 ? candles.slice(0, -1) : candles),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [symbol, resolution, closedBarCount, lastClosedBarTs, lastClosedBarClose]
  );
  const lastCandleTs = candles.length > 0 ? candles[candles.length - 1].time : 0;
  const visibleLastTs = useMemo(() => {
    if (!replayActive || candles.length === 0) return 0;
    const idx = Math.min(candles.length - 1, Math.max(0, replayIndex));
    return candles[idx]?.time ?? 0;
  }, [replayActive, replayIndex, candles]);
  visibleLastTsRef.current = replayActive ? visibleLastTs : 0;

  useEffect(() => {
    if (!replayActive || visibleLastTs <= 0) {
      setReplayQueryEndTs(0);
      setReplaySignalsResp(null);
      setReplaySignalsEndTs(0);
      setIndReplayEndTs(0);
      setConfluenceEndTs(0);
      replaySignalsAbortRef.current?.abort();
      return;
    }
    const tid = setTimeout(() => {
      setReplayQueryEndTs(visibleLastTs);
    }, 100);
    return () => clearTimeout(tid);
  }, [replayActive, visibleLastTs]);

  useEffect(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    const reqStrat = activeStrategy;
    const reqEndTs = replayActive ? replayQueryEndTs : 0;
    const pairKey = `${reqSym}:${reqRes}`;
    if (!replayActive || reqEndTs <= 0 || candles.length < 30 || loadedPairKeyRef.current !== pairKey) return;
    replaySignalsAbortRef.current?.abort();
    const ctrl = new AbortController();
    replaySignalsAbortRef.current = ctrl;
    const bgModsParam = serializeBradGohQuery(bradGohSuite);
    fetchWithTimeout(
      `/api/signals/${reqSym}?resolution=${reqRes}&strategy=${reqStrat}&end_ts=${reqEndTs}&entry_mode=${entryMode}&brad_goh_modules=${encodeURIComponent(bgModsParam)}&qhs_slope_mode=${encodeURIComponent(qhsSlopeMode)}`,
      { signal: ctrl.signal },
      5000
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: SignalsResponse | null) => {
        if (!json || ctrl.signal.aborted || reqSym !== activeSymbolRef.current || reqRes !== activeResolutionRef.current) return;
        setReplaySignalsResp(json);
        setReplaySignalsEndTs(reqEndTs);
      })
      .catch(() => {
        /* keep causally filtered signalsResp fallback offline */
      });
    return () => ctrl.abort();
  }, [symbol, resolution, activeStrategy, qhsSlopeMode, bradGohSuite, entryMode, replayActive, replayQueryEndTs, candles.length]);

  useEffect(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    const pairKey = `${reqSym}:${reqRes}`;
    if (activeIndicators.length === 0) {
      setIndData({});
      setIndTimestamps([]);
      setIndKey('');
      return;
    }
    if (candles.length < 30 || loadedPairKeyRef.current !== pairKey) return;
    if (replayActive && replayQueryEndTs <= 0) return;
    const reqEndTs = replayActive && replayQueryEndTs > 0 ? replayQueryEndTs : 0;
    indicatorsAbortRef.current?.abort();
    const ctrl = new AbortController();
    indicatorsAbortRef.current = ctrl;
    const runCount = Math.min(2500, Math.max(250, candles.length));
    fetchWithTimeout(
      '/api/indicators/compute',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: ctrl.signal,
        body: JSON.stringify({
          symbol: reqSym,
          resolution: reqRes,
          count: runCount,
          indicators: activeIndicators.map((a) => ({ id: a.id, params: a.params })),
          ...(reqEndTs > 0 ? { end_ts: reqEndTs } : {}),
        }),
      },
      4500
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: IndicatorComputeResponse | null) => {
        if (!json || ctrl.signal.aborted || reqSym !== activeSymbolRef.current || reqRes !== activeResolutionRef.current) return;
        if (Array.isArray(json.catalog) && json.catalog.length > 0) {
          setIndCatalog(json.catalog);
        }
        setIndTimestamps(Array.isArray(json.timestamps) ? json.timestamps : []);
        setIndData(json.indicators || {});
        setIndKey(`${reqSym}:${reqRes}`);
        setIndReplayEndTs(reqEndTs);
      })
      .catch(() => {
        /* ignore offline/aborted indicator fetch */
      });
    return () => ctrl.abort();
    // Memoized against closed bars (bars[0..n-2]) + new bar open so intra-bar ticks do not refetch
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, resolution, closedBars.length, lastClosedBarTs, lastCandleTs, activeIndicators, replayActive, replayQueryEndTs]);

  useEffect(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    const pairKey = `${reqSym}:${reqRes}`;
    if (candles.length < 30 || loadedPairKeyRef.current !== pairKey) return;
    if (!patternsEnabled) {
      setPatternsData(null);
      patternsByTimeRef.current.clear();
      setHoveredPattern(null);
      return;
    }
    if (replayActive && replayQueryEndTs <= 0) return;
    const reqEndTs = replayActive && replayQueryEndTs > 0 ? replayQueryEndTs : 0;
    patternsAbortRef.current?.abort();
    const ctrl = new AbortController();
    patternsAbortRef.current = ctrl;
    const runCount = Math.min(2500, Math.max(250, candles.length));
    const patQuery = patternsSelected.length > 0 ? `&patterns=${encodeURIComponent(patternsSelected.join(','))}` : '';
    const endTsQuery = reqEndTs > 0 ? `&end_ts=${reqEndTs}` : '';
    fetchWithTimeout(
      `/api/patterns/${reqSym}?resolution=${reqRes}&count=${runCount}&high_confluence=${patternsHighConfluence}&confluence_zone_only=${patternsZoneOnly}&min_rel_volume=${patternsMinVol}${patQuery}${endTsQuery}`,
      { signal: ctrl.signal },
      4500
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: CandlestickPatternsResponse | null) => {
        if (!json || ctrl.signal.aborted || reqSym !== activeSymbolRef.current || reqRes !== activeResolutionRef.current) return;
        setPatternsData(json);
        const m = new Map<number, CandlestickPatternEvent>();
        (json.events || []).forEach((ev) => m.set(ev.time, ev));
        patternsByTimeRef.current = m;
      })
      .catch(() => {
        /* ignore offline/aborted pattern fetch */
      });
    return () => ctrl.abort();
  }, [symbol, resolution, candles.length, lastCandleTs, patternsEnabled, patternsHighConfluence, patternsZoneOnly, patternsMinVol, patternsSelected, replayActive, replayQueryEndTs]);

  // ── Forex Factory Red Folder News Calendar (60s client poll over 60m server cache) ──
  useEffect(() => {
    let active = true;
    const ctrl = new AbortController();
    const loadNews = () => {
      fetchWithTimeout(`/api/news/red-folder?currencies=USD&include_major=${newsIncludeMajor}`, { signal: ctrl.signal }, 5000)
        .then((res) => (res.ok ? res.json() : null))
        .then((json: RedFolderCalendarResponse | null) => {
          if (json && active && !ctrl.signal.aborted) setNewsData(json);
        })
        .catch(() => {
          /* keep previous news cache on blip */
        });
    };
    loadNews();
    const id = setInterval(loadNews, 60000);
    return () => {
      active = false;
      clearInterval(id);
      ctrl.abort();
    };
  }, [newsIncludeMajor]);

  // ── Unified Multi-Signal Confluence & Probability Radar Fetcher ────────────
  useEffect(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    if (candles.length < 30 || loadedPairKeyRef.current !== `${reqSym}:${reqRes}`) return;
    if (replayActive && replayQueryEndTs <= 0) return;
    const reqEndTs = replayActive && replayQueryEndTs > 0 ? replayQueryEndTs : 0;
    confluenceAbortRef.current?.abort();
    const ctrl = new AbortController();
    confluenceAbortRef.current = ctrl;
    const runCount = Math.min(2500, Math.max(250, candles.length));
    const endTsQuery = reqEndTs > 0 ? `&end_ts=${reqEndTs}` : '';
    fetchWithTimeout(
      `/api/confluence/${reqSym}?resolution=${reqRes}&strategy=${activeStrategy}&count=${runCount}&currencies=USD&include_major=${newsIncludeMajor}${endTsQuery}`,
      { signal: ctrl.signal },
      5000
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: ConfluenceRadarResponse | null) => {
        if (json && !ctrl.signal.aborted && reqSym === activeSymbolRef.current && reqRes === activeResolutionRef.current) {
          setConfluenceRadar(json);
          setConfluenceEndTs(reqEndTs);
        }
      })
      .catch(() => {
        /* keep previous confluence radar offline */
      });
    return () => ctrl.abort();
  }, [symbol, resolution, activeStrategy, candles.length, lastCandleTs, newsIncludeMajor, replayActive, replayQueryEndTs]);

  // ── Research Lab Overview & Multi-Mode Radar Fetcher ─────────────────────
  const fetchResearchLabOverview = useCallback(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    if (candles.length < 35 || loadedPairKeyRef.current !== `${reqSym}:${reqRes}`) return;
    if (replayActive && replayQueryEndTs <= 0) return;
    const reqEndTs = replayActive && replayQueryEndTs > 0 ? replayQueryEndTs : 0;
    researchAbortRef.current?.abort();
    const ctrl = new AbortController();
    researchAbortRef.current = ctrl;
    setResearchLoading(true);
    const endTsQuery = reqEndTs > 0 ? `&end_ts=${reqEndTs}` : '';
    fetchWithTimeout(
      `/api/research-lab/overview/${reqSym}?resolution=${reqRes}&count=420${endTsQuery}`,
      { signal: ctrl.signal },
      7000
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: ResearchLabOverviewResponse | null) => {
        if (json && !ctrl.signal.aborted && reqSym === activeSymbolRef.current && reqRes === activeResolutionRef.current) {
          setResearchOverview(json);
        }
      })
      .catch(() => {
        /* retain previous research lab snapshot on transient blip */
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setResearchLoading(false);
      });
  }, [symbol, resolution, candles.length, replayActive, replayQueryEndTs]);

  useEffect(() => {
    fetchResearchLabOverview();
    return () => researchAbortRef.current?.abort();
  }, [fetchResearchLabOverview, lastCandleTs]);

  // ── TimesFM 2.5 Range Forecast Cone Fetcher (12-bar P10-P90 envelope) ──────
  useEffect(() => {
    const reqSym = symbol;
    const reqRes = resolution;
    if (candles.length < 40 || loadedPairKeyRef.current !== `${reqSym}:${reqRes}`) return;
    if (replayActive && replayQueryEndTs <= 0) return;
    const reqEndTs = replayActive && replayQueryEndTs > 0 ? replayQueryEndTs : 0;
    coneAbortRef.current?.abort();
    const ctrl = new AbortController();
    coneAbortRef.current = ctrl;
    const endTsQuery = reqEndTs > 0 ? `&end_ts=${reqEndTs}` : '';
    fetchWithTimeout(
      `/api/forecast/cone/${reqSym}?resolution=${reqRes}&horizon=12${endTsQuery}`,
      { signal: ctrl.signal },
      5000
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((json: TimesFMConeResponse | null) => {
        if (json && !ctrl.signal.aborted && reqSym === activeSymbolRef.current && reqRes === activeResolutionRef.current) {
          setTimesfmCone(json);
        }
      })
      .catch(() => {
        /* fallback to signalsResp.timesfm_cone if available */
      });
    return () => ctrl.abort();
  }, [symbol, resolution, candles.length, lastCandleTs, replayActive, replayQueryEndTs]);

  // ── TradeGuard Real-Time Discipline Status Poller ──────────────────────────
  useEffect(() => {
    let active = true;
    const ctrl = new AbortController();
    const loadGuard = () => {
      fetchWithTimeout(`/api/tradeguard/status?symbol=${symbol}`, { signal: ctrl.signal }, 4000)
        .then((res) => (res.ok ? res.json() : null))
        .then((json: TradeGuardStatusResponse | null) => {
          if (json && active && !ctrl.signal.aborted) setTradeGuard(json);
        })
        .catch(() => {
          /* keep previous TradeGuard snapshot on transient blip */
        });
    };
    loadGuard();
    const id = setInterval(loadGuard, 8000);
    return () => {
      active = false;
      clearInterval(id);
      ctrl.abort();
    };
  }, [symbol]);

  const handleAddIndicator = useCallback((item: IndicatorCatalogItem) => {
    setActiveIndicators((prev) => {
      if (prev.some((p) => p.id === item.id)) {
        return prev.map((p) => (p.id === item.id ? { ...p, visible: true } : p));
      }
      return [
        ...prev,
        {
          uid: item.id,
          id: item.id,
          name: item.name,
          pane: item.pane,
          visible: true,
          color: item.color || '#2962FF',
          params: { ...item.default_params },
        },
      ];
    });
  }, []);

  const handleToggleIndicatorVisible = useCallback((uid: string) => {
    setActiveIndicators((prev) => prev.map((a) => (a.uid === uid ? { ...a, visible: !a.visible } : a)));
  }, []);

  const handleRemoveIndicator = useCallback((uid: string) => {
    setActiveIndicators((prev) => prev.filter((a) => a.uid !== uid));
    setIndSettingsId((cur) => (cur === uid ? null : cur));
  }, []);

  const handleUpdateIndicatorParam = useCallback((uid: string, key: string, value: number | boolean | string) => {
    setActiveIndicators((prev) =>
      prev.map((a) => (a.uid === uid ? { ...a, params: { ...a.params, [key]: value } } : a))
    );
  }, []);

  const handleUpdateIndicatorColor = useCallback((uid: string, color: string) => {
    setActiveIndicators((prev) => prev.map((a) => (a.uid === uid ? { ...a, color } : a)));
  }, []);

  const zoomChartBy = useCallback((scaleFactor: number) => {
    if (!chartRef.current) return;
    try {
      const ts = chartRef.current.timeScale();
      const rng = ts.getVisibleLogicalRange();
      if (!rng) return;
      const mid = (rng.from + rng.to) / 2;
      const half = Math.max(8, ((rng.to - rng.from) / 2) * scaleFactor);
      ts.setVisibleLogicalRange({ from: mid - half, to: mid + half });
    } catch {
      /* ignore */
    }
  }, []);

  // Automatic non-overlapping recovery check so connection never lingers in OFFLINE, CONNECTING, or CACHED
  useEffect(() => {
    const needsRecovery =
      connStatus === 'OFFLINE' ||
      connStatus === 'CONNECTING' ||
      connStatus === 'CACHED' ||
      candles.length === 0 ||
      Boolean(error);
    if (!needsRecovery) return;
    const retryId = setInterval(() => {
      if (connStatus === 'OFFLINE' || Boolean(error)) {
        void handleRetryConnection();
      } else if (connStatus === 'CACHED') {
        wsReconnectTriggerRef.current?.();
      } else if (!snapshotInFlightRef.current) {
        void fetchSnapshot();
      }
    }, 2000);
    return () => clearInterval(retryId);
  }, [connStatus, candles.length, error, handleRetryConnection, fetchSnapshot]);

  // ── Web Audio Bell Chime Synthesizer ───────────────────────────────────────
  const playAlertChime = useCallback(() => {
    if (typeof window === 'undefined') return;
    try {
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const now = ctx.currentTime;
      [880, 1318.5].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + idx * 0.11);
        gain.gain.setValueAtTime(0.001, now + idx * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.14, now + idx * 0.11 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.38);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.11);
        osc.stop(now + idx * 0.11 + 0.4);
      });
      setTimeout(() => {
        ctx.close().catch(() => {});
      }, 650);
    } catch {
      /* ignore autoplay restriction */
    }
  }, []);

  // ── Persistent SQLite Price & Indicator Alert System ──────────────────────
  const refreshAlerts = useCallback(async () => {
    try {
      const res = await fetchWithTimeout('/api/alerts', {}, 4000);
      if (res.ok) {
        const json = await res.json();
        if (Array.isArray(json?.alerts)) setAlerts(json.alerts);
      }
    } catch {
      /* keep local alert list offline */
    }
  }, []);

  useEffect(() => {
    refreshAlerts();
  }, [refreshAlerts]);

  const notifyAlertTriggered = useCallback(
    (al: PriceAlert, detailTxt?: string) => {
      if (firedAlertIdsRef.current.has(al.id)) return;
      firedAlertIdsRef.current.add(al.id);
      playAlertChime();
      const msgTxt = detailTxt || al.trigger_detail || al.label || `${al.symbol} Alert Triggered`;
      showToast(`🔔 ALERT TRIGGERED: ${msgTxt}`);
      setAlerts((prev) =>
        prev.map((x) =>
          String(x.id) === String(al.id) ? { ...x, triggered: true, active: false, trigger_detail: msgTxt } : x
        )
      );
    },
    [playAlertChime, showToast]
  );

  const openAlertModalAt = useCallback(
    (price?: number | null, cond: AlertConditionCode = 'CROSSING') => {
      const livePx = ticker.mark_price ?? candles[candles.length - 1]?.close ?? 0;
      const pVal = price && Number.isFinite(price) && price > 0 ? price : livePx;
      setAlertDraftCondition(cond);
      setAlertDraftPrice(pVal > 0 ? formatSymbolPrice(symbol, pVal, false) : '');
      setAlertDraftColor(cond === 'RP_SWEEP' || cond === 'CONFLUENCE_75' ? '#2962FF' : '#FF9800');
      setAlertDraftMessage('');
      setAlertModalOpen(true);
    },
    [ticker.mark_price, candles, symbol]
  );

  const createAlertOnServer = useCallback(
    async (opts: {
      condition: AlertConditionCode;
      targetPrice?: number | null;
      message?: string;
      color?: string;
    }) => {
      const livePx = ticker.mark_price ?? candles[candles.length - 1]?.close ?? null;
      const isInd = opts.condition === 'RP_SWEEP' || opts.condition === 'CONFLUENCE_75';
      const tp = isInd ? null : Number(opts.targetPrice ?? livePx ?? 0);
      if (!isInd && (!tp || !Number.isFinite(tp) || tp <= 0)) {
        showToast('Enter a valid positive target price.');
        return;
      }
      const chosenColor = opts.color || (isInd ? '#2962FF' : '#FF9800');
      try {
        const res = await fetchWithTimeout(
          '/api/alerts',
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              symbol,
              resolution,
              condition: opts.condition,
              target_price: tp,
              current_price: livePx,
              message: opts.message || '',
              color: chosenColor,
            }),
          },
          4500
        );
        if (res.ok) {
          const json = await res.json();
          if (json?.alert) {
            setAlerts((prev) => [json.alert, ...prev]);
            showToast(`🔔 Alert armed: ${json.alert.label}`);
            return;
          }
        }
      } catch {
        /* fallback local alert when backend offline */
      }
      const dir = tp && livePx ? (tp >= livePx ? 'above' : 'below') : 'above';
      const fallback: PriceAlert = {
        id: `al_${Date.now()}`,
        symbol,
        resolution,
        condition: opts.condition,
        condition_label: opts.condition,
        price: tp ?? 0,
        target_price: tp,
        direction: dir,
        triggered: false,
        active: true,
        label: opts.message || `${symbol} ${opts.condition}${tp ? ` $${formatSymbolPrice(symbol, tp)}` : ''}`,
        color: chosenColor,
      };
      setAlerts((prev) => [fallback, ...prev]);
      showToast(`🔔 Alert armed locally: ${fallback.label}`);
    },
    [ticker.mark_price, candles, symbol, resolution, showToast]
  );

  const handleCreateAlert = (price: number, label: string) => {
    void createAlertOnServer({ condition: 'CROSSING', targetPrice: price, message: label, color: '#FF9800' });
  };

  const handleRearmAlert = useCallback(
    async (id: string | number) => {
      firedAlertIdsRef.current.delete(id);
      const livePx = ticker.mark_price ?? candles[candles.length - 1]?.close ?? null;
      try {
        const res = await fetchWithTimeout(
          `/api/alerts/${id}/rearm`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ current_price: livePx }),
          },
          4000
        );
        if (res.ok) {
          const json = await res.json();
          if (json?.alert) {
            setAlerts((prev) => prev.map((x) => (String(x.id) === String(id) ? json.alert : x)));
            showToast(`Re-armed alert: ${json.alert.label}`);
            return;
          }
        }
      } catch {
        /* local fallback */
      }
      setAlerts((prev) => prev.map((x) => (String(x.id) === String(id) ? { ...x, triggered: false, active: true } : x)));
    },
    [ticker.mark_price, candles, showToast]
  );

  const handleDeleteAlert = useCallback(
    async (id: string | number) => {
      try {
        await fetchWithTimeout(`/api/alerts/${id}`, { method: 'DELETE' }, 4000);
      } catch {
        /* ignore offline */
      }
      firedAlertIdsRef.current.delete(id);
      setAlerts((prev) => prev.filter((x) => String(x.id) !== String(id)));
    },
    []
  );

  // Fallback client evaluation for indicator alerts (RP Sweep / Confluence >= 75%) and offline ticks
  useEffect(() => {
    const livePx = ticker.mark_price;
    if (alerts.length === 0) return;
    const fLatest = signalsResp?.latest_features;
    const rpActive = Boolean(fLatest?.bull_sweep || fLatest?.bear_sweep || (fLatest?.london_sweep_state && fLatest.london_sweep_state !== 'NONE'));
    const confMax = confluenceRadar ? Math.max(confluenceRadar.bullish_prob || 0, confluenceRadar.bearish_prob || 0) : 0;

    alerts.forEach((al) => {
      if (al.triggered || al.active === false || al.symbol !== symbol) return;
      const cond = al.condition || (al.direction === 'below' ? 'CROSSING_DOWN' : 'CROSSING_UP');
      const tp = al.target_price ?? al.price;
      let fired = false;
      let detail = '';

      if (cond === 'RP_SWEEP' && rpActive) {
        fired = true;
        detail = `RP Liquidity Sweep detected on ${symbol} (${resolution})`;
      } else if (cond === 'CONFLUENCE_75' && confMax >= 75.0) {
        fired = true;
        detail = `Confluence ${confMax.toFixed(1)}% >= 75% on ${symbol}`;
      } else if (typeof livePx === 'number' && livePx > 0 && tp > 0) {
        if (cond === 'CROSSING_UP' && livePx >= tp && (al.last_price == null || al.last_price < tp)) {
          fired = true;
        } else if (cond === 'CROSSING_DOWN' && livePx <= tp && (al.last_price == null || al.last_price > tp)) {
          fired = true;
        } else if (cond === 'CROSSING' && al.last_price != null && ((al.last_price < tp && livePx >= tp) || (al.last_price > tp && livePx <= tp))) {
          fired = true;
        }
        if (fired) detail = `${symbol} crossed $${formatSymbolPrice(symbol, tp)} (live $${formatSymbolPrice(symbol, livePx)})`;
      }

      if (fired) {
        notifyAlertTriggered(al, detail);
        fetchWithTimeout('/api/alerts/trigger', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ symbol: al.symbol, price: tp || livePx || 0, message: detail || al.label }),
        }).catch(() => {});
      }
    });
  }, [ticker.mark_price, alerts, symbol, resolution, signalsResp, confluenceRadar, notifyAlertTriggered]);

  // ── Draw Horizontal Dashed Orange / Blue Alert Lines with Right-Axis Tags ─
  useEffect(() => {
    const series = mainSeriesRef.current;
    if (!series) return;
    alertPriceLinesRef.current.forEach((pl) => {
      try {
        series.removePriceLine(pl);
      } catch {
        /* removed on series reset */
      }
    });
    alertPriceLinesRef.current = [];
    if (hideAllOverlays) return;

    alerts
      .filter((al) => !al.triggered && al.active !== false && al.symbol === symbol && (al.target_price ?? al.price) > 0)
      .forEach((al) => {
        const px = Number(al.target_price ?? al.price);
        if (!Number.isFinite(px) || px <= 0) return;
        const col = al.color || (al.condition === 'RP_SWEEP' || al.condition === 'CONFLUENCE_75' ? '#2962FF' : '#FF9800');
        try {
          const line = series.createPriceLine({
            price: px,
            color: col,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `🔔 ${al.condition_label || al.condition || 'Alert'}`,
          });
          alertPriceLinesRef.current.push(line);
        } catch {
          /* ignore if unmounted */
        }
      });

    return () => {
      alertPriceLinesRef.current.forEach((pl) => {
        try {
          series.removePriceLine(pl);
        } catch {
          /* ignore */
        }
      });
      alertPriceLinesRef.current = [];
    };
  }, [alerts, symbol, chartVersion, chartStyle, hideAllOverlays]);

  // ── Real-Time WebSocket Stream (Zero-Delay Sub-Second Ticks + 1.5s Throttled SMC + 2s Watchdog) ──
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const reqSym = symbol;
    const reqRes = resolution;
    const pairKey = `${reqSym}:${reqRes}`;
    const wsUrl = `${getWsBase()}/ws/live/${reqSym}/${reqRes}`;

    const WS_PING_INTERVAL_MS = 15_000;
    const WS_WATCHDOG_TIMEOUT_MS = 5_000;
    const WS_RECONNECT_BACKOFF_MS = [300, 800, 1500, 3000];

    let ws: WebSocket | null = null;
    let closed = false;
    let reconnectAttempt = 0;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;
    let watchdogTimer: ReturnType<typeof setInterval> | null = null;
    let smcThrottleTimer: ReturnType<typeof setTimeout> | null = null;
    let tickRafId = 0;
    let wsOpenCount = 0;
    let hadWsDisconnect = false;
    let lastRxWallMs = Date.now();
    let awaitingPongSinceMs = 0;
    let lastLatencyUiMs = 0;
    let lastSmcSyncMs = 0;
    let smcAbortCtrl: AbortController | null = null;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let latestTickMsg: any = null;

    const teardownSocket = (reason?: string) => {
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      awaitingPongSinceMs = 0;
      if (ws) {
        try {
          ws.onopen = null;
          ws.onmessage = null;
          ws.onclose = null;
          ws.onerror = null;
          if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
            ws.close();
          }
        } catch {
          /* ignore close error */
        }
        ws = null;
      }
      if (reason) {
        setWsConnected(false);
        setWsDisconnectReason(reason);
      }
    };

    const scheduleReconnect = (immediate = false) => {
      if (closed) return;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (immediate) {
        reconnectAttempt = 0;
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          connect();
        }, 0);
        return;
      }
      const idx = Math.min(reconnectAttempt, WS_RECONNECT_BACKOFF_MS.length - 1);
      const delayMs = WS_RECONNECT_BACKOFF_MS[idx];
      reconnectAttempt += 1;
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delayMs);
    };

    const syncSmcAndCandlesSnapshot = async () => {
      if (closed || replayActive) return;
      if (reqSym !== activeSymbolRef.current || reqRes !== activeResolutionRef.current) return;
      const stepSecsSync = TIMEFRAMES.find((t) => t.value === reqRes)?.secs ?? 900;
      const { currentActiveBucketSec: activeBucketSync } = getSyncedClockBucketSec(
        serverClockOffsetMsRef.current,
        stepSecsSync
      );
      const rawFormed = formingCandleRef.current?.pairKey === pairKey ? formingCandleRef.current.bar : null;
      if (rawFormed && rawFormed.time < activeBucketSync) {
        recordRecentClosedCandle(pairKey, rawFormed, activeBucketSync);
      }
      const formed = rawFormed && rawFormed.time <= activeBucketSync ? rawFormed : null;
      const applyMergedSnapshotBars = (incomingRestBars: Candle[] = []) => {
        const prev = candlesCacheRef.current.get(pairKey) || candlesRef.current || [];
        if (prev.length === 0 && incomingRestBars.length === 0 && !formed) return;
        const liveActive = formed && formed.time === activeBucketSync ? formed : null;
        const baseBars = formed && formed.time < activeBucketSync
          ? [...prev, ...incomingRestBars, formed]
          : [...prev, ...incomingRestBars];
        const merged = mergeCandlesWithRecentClosed(pairKey, baseBars, liveActive, activeBucketSync);
        const continuous = enforceCandleContinuity(merged, stepSecsSync, activeBucketSync, pairKey);
        const { bars: nextBars, strippedTail } = stripTrailingFlatBars(continuous, activeBucketSync);
        if (nextBars.length === 0) return;

        const prevTail = prev[prev.length - 1];
        const nextTail = nextBars[nextBars.length - 1];
        const hasChanged =
          nextBars.length !== prev.length ||
          !prevTail ||
          prevTail.time !== nextTail.time ||
          prevTail.close !== nextTail.close ||
          prevTail.high !== nextTail.high ||
          prevTail.low !== nextTail.low ||
          prevTail.volume !== nextTail.volume;
        if (!hasChanged) return;

        candlesCacheRef.current.set(pairKey, nextBars);
        const barMap = new Map<number, Candle>();
        for (let i = 0; i < nextBars.length; i++) barMap.set(nextBars[i].time, nextBars[i]);
        if (strippedTail) barMap.set(strippedTail.time, strippedTail);
        barsByTimeRef.current = barMap;
        applySeriesDataWithPreservedRange(nextBars, pairKey, activeBucketSync);
        setCandles(nextBars);
        if (nextBars.length !== prev.length || (prevTail && nextTail && prevTail.time !== nextTail.time)) {
          setSnapshotRev((r) => r + 1);
        }
      };

      applyMergedSnapshotBars();
      smcAbortCtrl?.abort();
      const ctrl = new AbortController();
      smcAbortCtrl = ctrl;
      try {
        const bgModsParam = serializeBradGohQuery(bradGohSuiteRef.current);
        const sigRes = await fetchWithTimeout(
          `/api/signals/${reqSym}?resolution=${reqRes}&strategy=${activeStrategyRef.current}&account_equity=${accountEquityRef.current}&strict_trend_only=${strictTrendOnlyRef.current}&entry_mode=${entryModeRef.current}&brad_goh_modules=${encodeURIComponent(bgModsParam)}&qhs_slope_mode=${encodeURIComponent(qhsSlopeModeRef.current)}&sync=false`,
          { signal: ctrl.signal },
          4000
        );
        if (sigRes.ok && !ctrl.signal.aborted && reqSym === activeSymbolRef.current && reqRes === activeResolutionRef.current) {
          const sJson = await sigRes.json();
          if (sJson && typeof sJson === 'object') {
            setSignalsResp(sJson);
            if (Array.isArray(sJson.candles) && sJson.candles.length > 0) {
              const mappedRest = (sJson.candles as Candle[])
                .map((c) => ({ ...c, time: floorBucketSec(c.time, stepSecsSync) }))
                .filter((c) => Number.isFinite(c.time) && c.time > 0 && c.time <= activeBucketSync);
              applyMergedSnapshotBars(mappedRest);
            }
          }
        }
      } catch {
        /* non-blocking throttled SMC refresh */
      }
    };

    const scheduleSmcSync = (immediateOnClose: boolean) => {
      const now = Date.now();
      if (immediateOnClose || now - lastSmcSyncMs >= 1500) {
        lastSmcSyncMs = now;
        if (smcThrottleTimer) {
          clearTimeout(smcThrottleTimer);
          smcThrottleTimer = null;
        }
        void syncSmcAndCandlesSnapshot();
      } else if (!smcThrottleTimer) {
        const delay = Math.max(100, 1500 - (now - lastSmcSyncMs));
        smcThrottleTimer = setTimeout(() => {
          smcThrottleTimer = null;
          lastSmcSyncMs = Date.now();
          void syncSmcAndCandlesSnapshot();
        }, delay);
      }
    };

    const flushWsTick = () => {
      tickRafId = 0;
      if (closed || !latestTickMsg) return;
      const msg = latestTickMsg;
      latestTickMsg = null;

      const wsUp = Boolean(msg.ws_connected);
      const bridgeUp = Boolean(msg.rest_bridge_active);
      setWsConnected(wsUp);
      setRestBridgeActive(bridgeUp);
      if (msg.disconnect_reason) {
        setWsDisconnectReason(String(msg.disconnect_reason));
      } else if (wsUp) {
        setWsDisconnectReason(null);
      }
      setConnStatus(wsUp ? 'LIVE' : 'CACHED');
      if (wsUp) setError(null);
      if (msg.ticker) setTicker((prev) => ({ ...prev, ...msg.ticker }));

      const exTsMs = Number(msg.exchange_ts_ms || msg.tick_time_ms || msg.server_ts_ms || 0);
      if (Number.isFinite(exTsMs) && exTsMs > 1_000_000_000_000) {
        // Strictly clamp clock offset to ±5000ms so corrupted timestamps cannot advance the chart bucket
        const sampleOffset = clampClockOffsetMs(exTsMs - Date.now());
        if (!hasServerOffsetRef.current || Math.abs(sampleOffset - serverClockOffsetMsRef.current) > 2500) {
          serverClockOffsetMsRef.current = sampleOffset;
          hasServerOffsetRef.current = true;
        } else {
          serverClockOffsetMsRef.current = clampClockOffsetMs(
            serverClockOffsetMsRef.current * 0.8 + sampleOffset * 0.2
          );
        }
        if (Date.now() - lastLatencyUiMs >= 400) {
          lastLatencyUiMs = Date.now();
          setTickLatencyMs(Math.max(0, Math.min(9999, Math.round(Date.now() - exTsMs))));
        }
      }

      if (Array.isArray(msg.triggered_alerts) && msg.triggered_alerts.length > 0) {
        msg.triggered_alerts.forEach((firedAl: PriceAlert) => {
          notifyAlertTriggered(firedAl);
        });
      }

      if ((msg.candle || typeof msg.tick_price === 'number') && !replayActive) {
        if (loadedPairKeyRef.current !== pairKey) return;
        const stepSecs = TIMEFRAMES.find((t) => t.value === reqRes)?.secs ?? 900;
        const curBarsList = candlesCacheRef.current.get(pairKey) || candlesRef.current;
        const knownTail = curBarsList.length > 0 ? curBarsList[curBarsList.length - 1] : null;
        const seedTail =
          formingCandleRef.current && formingCandleRef.current.pairKey === pairKey
            ? formingCandleRef.current.bar
            : knownTail;

        const msgCandle: Candle | null = msg.candle && Number.isFinite(msg.candle.time) ? msg.candle : null;
        const rawTickPx = Number(msg.tick_price || msgCandle?.close || msg.ticker?.close || msg.ticker?.mark_price || 0);
        const eventType = String(msg.event_type || '');
        const rawEventExMs = Number(msg.exchange_ts_ms || msg.tick_time_ms || 0);
        const { syncedNowSec, currentActiveBucketSec } = getSyncedClockBucketSec(
          serverClockOffsetMsRef.current,
          stepSecs
        );
        const exBucketTime =
          Number.isFinite(rawEventExMs) && rawEventExMs > 0
            ? floorBucketSec(rawEventExMs, stepSecs)
            : 0;
        const msgBarBucket =
          msgCandle && msgCandle.time > 0
            ? floorBucketSec(msgCandle.time, stepSecs)
            : 0;

        // Hard Future-Bucket Gate: reject/drop any WS tick or candle beyond currentActiveBucketSec
        if (exBucketTime > currentActiveBucketSec || msgBarBucket > currentActiveBucketSec) {
          return;
        }

        // Strict floor-only bucket resolution anchored to valid exchange timestamp
        const bucketTime =
          msgBarBucket > 0 && exBucketTime > 0
            ? Math.max(msgBarBucket, eventType === 'trade' ? exBucketTime : msgBarBucket)
            : msgBarBucket || exBucketTime;

        if (
          !Number.isFinite(bucketTime) ||
          bucketTime <= 0 ||
          bucketTime > currentActiveBucketSec ||
          !Number.isFinite(rawTickPx) ||
          rawTickPx <= 0
        ) {
          return;
        }

        // Monotonic guard: drop out-of-order ticks older than active candle bucket
        const knownLastTs = seedTail ? seedTail.time : lastChartBarTimeRef.current;
        if (knownLastTs > 0 && bucketTime < knownLastTs) {
          return;
        }

        // Persist any just-closed live candle into the 5-bar ring buffer as soon as the active bucket rolls over
        if (formingCandleRef.current?.pairKey === pairKey && formingCandleRef.current.bar.time < currentActiveBucketSec) {
          recordRecentClosedCandle(pairKey, formingCandleRef.current.bar, currentActiveBucketSec);
        }
        if (knownTail && knownTail.time < currentActiveBucketSec && knownTail.time < bucketTime) {
          recordRecentClosedCandle(pairKey, knownTail, currentActiveBucketSec);
        }

        const tickVolDelta = Math.max(0, Number(msg.tick_size || 0));
        const msgTradeId = String(msg.trade_id || '').trim();
        const isNewTradeId = Boolean(msgTradeId) && msgTradeId !== lastTradeIdRef.current;
        if (msgTradeId) {
          lastTradeIdRef.current = msgTradeId;
        }
        // Only open a new candle once synced clock enters bucketTime AND an actual executed trade arrives
        if (knownLastTs > 0 && bucketTime > knownLastTs) {
          const hasExecutedCandleVol =
            eventType === 'candle' && msgCandle !== null && msgBarBucket === bucketTime && msgCandle.volume > 0;
          const hasExecutedTrade = tickVolDelta > 0 || isNewTradeId || hasExecutedCandleVol;
          if (eventType === 'heartbeat' || syncedNowSec < bucketTime || !hasExecutedTrade) {
            return;
          }
        }

        let liveC: Candle;
        if (seedTail && seedTail.time === bucketTime) {
          liveC = {
            time: bucketTime,
            open: seedTail.open,
            high: Math.max(seedTail.high, rawTickPx, Number.isFinite(msgCandle?.high) ? (msgCandle as Candle).high : rawTickPx),
            low: Math.min(seedTail.low, rawTickPx, Number.isFinite(msgCandle?.low) ? (msgCandle as Candle).low : rawTickPx),
            close: rawTickPx,
            volume: Math.max(seedTail.volume + tickVolDelta, Number(msgCandle?.volume ?? 0)),
          };
        } else {
          const openPx =
            msgCandle && msgBarBucket === bucketTime && Number.isFinite(msgCandle.open) && msgCandle.open > 0
              ? msgCandle.open
              : rawTickPx;
          liveC = {
            time: bucketTime,
            open: openPx,
            high: Math.max(openPx, rawTickPx, Number.isFinite(msgCandle?.high) ? (msgCandle as Candle).high : rawTickPx),
            low: Math.min(openPx, rawTickPx, Number.isFinite(msgCandle?.low) ? (msgCandle as Candle).low : rawTickPx),
            close: rawTickPx,
            volume: Math.max(tickVolDelta, Number(msgCandle?.volume ?? 0)),
          };
        }

        formingCandleRef.current = { pairKey, bar: liveC };
        barsByTimeRef.current.set(liveC.time, liveC);
        setLiveBarHeader(liveC);
        latestCloseRef.current = liveC.close;
        syncLivePriceLine(liveC.close, liveC.close >= liveC.open);

        const prevBarTime = lastChartBarTimeRef.current;
        if (liveC.time < prevBarTime) return;
        const isCandlestickMode = chartStyle !== 'line' && chartStyle !== 'area';
        const isNewSeriesBar = liveC.time > prevBarTime;
        const hasIntrabarRange = liveC.high > liveC.low;
        const isBucketRollover = knownLastTs > 0 && liveC.time > knownLastTs;

        // When a new bucket opens (e.g. 21:00), merge recentClosedCandlesRef + existing bars,
        // enforce candle continuity across any closed gap, apply setData(), and strictly preserve visible range.
        if (isBucketRollover) {
          const mergedRollover = mergeCandlesWithRecentClosed(
            pairKey,
            curBarsList,
            liveC,
            currentActiveBucketSec
          );
          const continuousRollover = enforceCandleContinuity(
            mergedRollover,
            stepSecs,
            currentActiveBucketSec,
            pairKey
          );
          const { bars: committedBars } = isCandlestickMode
            ? stripTrailingFlatBars(continuousRollover, currentActiveBucketSec)
            : { bars: continuousRollover };

          if (committedBars.length > 0) {
            candlesCacheRef.current.set(pairKey, committedBars);
            const barMap = new Map<number, Candle>();
            for (let i = 0; i < committedBars.length; i++) barMap.set(committedBars[i].time, committedBars[i]);
            barMap.set(liveC.time, liveC);
            barsByTimeRef.current = barMap;
            applySeriesDataWithPreservedRange(committedBars, pairKey, currentActiveBucketSec);
            setCandles(committedBars);
            setSnapshotRev((r) => r + 1);
          }
          if (isCandlestickMode && !hasIntrabarRange) {
            syncPriceBadgePosition();
            scheduleSmcSync(true);
            return;
          }
          try {
            activeVolumeUpdaterRef.current?.(liveC);
            const updaters = activeOverlayUpdatersRef.current;
            for (let i = 0; i < updaters.length; i++) updaters[i](liveC);
            latestCloseRef.current = liveC.close;
            syncLivePriceLine(liveC.close, liveC.close >= liveC.open);
            syncPriceBadgePosition();
          } catch {
            // chart unmounted
          }
          scheduleSmcSync(true);
          return;
        }

        // Never push a zero-range bar (high === low) to candlestickSeries on a newly opened timestamp;
        // update only the horizontal dotted priceLine until real price movement creates high > low.
        if (isCandlestickMode && isNewSeriesBar && !hasIntrabarRange) {
          syncPriceBadgePosition();
          scheduleSmcSync(false);
          return;
        }

        // Mutate cached array tail in-place for zero-GC intra-bar speed; only commit React candles on bar rollover
        if (curBarsList.length > 0) {
          const tail = curBarsList[curBarsList.length - 1];
          if (liveC.time === tail.time) {
            curBarsList[curBarsList.length - 1] = liveC;
          } else if (liveC.time > tail.time) {
            const appended = enforceCandleContinuity(
              mergeCandlesWithRecentClosed(pairKey, curBarsList, liveC, currentActiveBucketSec),
              stepSecs,
              currentActiveBucketSec,
              pairKey
            );
            candlesCacheRef.current.set(pairKey, appended);
            setCandles(appended);
          }
        }

        if (!chartRef.current || !mainSeriesRef.current) return;
        const isNewBar = liveC.time > prevBarTime;
        lastChartBarTimeRef.current = liveC.time;

        try {
          const ts = chartRef.current.timeScale();
          const scrollPos = ts.scrollPosition();
          scrollPositionRef.current = scrollPos;
          const pannedLeft = isUserScrolledLeftRef.current || scrollPos < -1.5;
          isUserScrolledLeftRef.current = pannedLeft;
          const preservedRange = pannedLeft && isNewBar ? ts.getVisibleLogicalRange() : null;
          ts.applyOptions({ shiftVisibleRangeOnNewBar: !pannedLeft });

          if (chartStyle === 'line' || chartStyle === 'area') {
            mainSeriesRef.current.update({ time: liveC.time as UTCTimestamp, value: liveC.close });
          } else {
            mainSeriesRef.current.update({
              time: liveC.time as UTCTimestamp,
              open: liveC.open,
              high: liveC.high,
              low: liveC.low,
              close: liveC.close,
            });
          }

          // Update volume histogram bar & active overlay bar incrementally without setData()
          activeVolumeUpdaterRef.current?.(liveC);
          const updaters = activeOverlayUpdatersRef.current;
          for (let i = 0; i < updaters.length; i++) {
            updaters[i](liveC);
          }
          if (pannedLeft && isNewBar && preservedRange) {
            ts.applyOptions({ shiftVisibleRangeOnNewBar: false });
            ts.setVisibleLogicalRange(preservedRange);
          }
          latestCloseRef.current = liveC.close;
          syncLivePriceLine(liveC.close, liveC.close >= liveC.open);
          syncPriceBadgePosition();
        } catch {
          // chart unmounted or older candle race
        }

        // Decouple heavy SMC/signal computation: execute immediately on bar close OR throttle every 1.5s
        scheduleSmcSync(isNewBar);
      }
    };

    const connect = () => {
      if (closed) return;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      teardownSocket();
      const sock = new WebSocket(wsUrl);
      ws = sock;

      const sendPing = () => {
        if (closed || ws !== sock || sock.readyState !== WebSocket.OPEN) return;
        const nowMs = Date.now();
        if (awaitingPongSinceMs === 0) {
          awaitingPongSinceMs = nowMs;
        }
        try {
          sock.send(JSON.stringify({ type: 'ping', ts: nowMs }));
        } catch {
          hadWsDisconnect = true;
          teardownSocket('WS ping send failed');
          setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
          scheduleReconnect(false);
        }
      };

      sock.onopen = () => {
        if (closed || ws !== sock) return;
        wsOpenCount += 1;
        reconnectAttempt = 0;
        awaitingPongSinceMs = 0;
        lastRxWallMs = Date.now();
        setWsConnected(true);
        setConnStatus('LIVE');
        setWsDisconnectReason(null);
        setError(null);
        // Immediately ping so RTT latency and heartbeat state synchronize without waiting on trades
        sendPing();
        if (pingTimer) clearInterval(pingTimer);
        pingTimer = setInterval(sendPing, WS_PING_INTERVAL_MS);
        if (hadWsDisconnect || wsOpenCount > 1) {
          hadWsDisconnect = false;
          void backfillMissingCandles();
        }
      };

      sock.onmessage = (evt) => {
        if (closed || ws !== sock) return;
        const nowWallMs = Date.now();
        lastRxWallMs = nowWallMs;
        awaitingPongSinceMs = 0;
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === 'pong') {
            const upOk = msg.ws_connected === undefined ? true : Boolean(msg.ws_connected);
            const bridgeOk = Boolean(msg.rest_bridge_active);
            setWsConnected(upOk);
            setRestBridgeActive(bridgeOk);
            setWsDisconnectReason(msg.disconnect_reason ? String(msg.disconnect_reason) : null);
            if (msg.last_tick_ts_ms) setLastTickTsMs(Number(msg.last_tick_ts_ms));
            if (typeof msg.ts === 'number' && msg.ts > 0) {
              setTickLatencyMs(Math.max(0, Math.min(9999, Math.round(nowWallMs - msg.ts))));
            }
            if (upOk) {
              setConnStatus('LIVE');
              setError(null);
            } else {
              setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
            }
            return;
          }
          if (msg.type !== 'tick') return;
          const msgSym = msg.symbol ? String(msg.symbol).toUpperCase() : reqSym;
          const msgRes = msg.resolution ? String(msg.resolution) : reqRes;
          if (msgSym !== activeSymbolRef.current || msgRes !== activeResolutionRef.current) return;

          // Recover LIVE pill immediately on first heartbeat/tick without waiting for rAF or new trades
          const wsUp = Boolean(msg.ws_connected);
          const bridgeOk = Boolean(msg.rest_bridge_active);
          setWsConnected(wsUp);
          setRestBridgeActive(bridgeOk);
          if (msg.last_tick_ts_ms) {
            setLastTickTsMs(Number(msg.last_tick_ts_ms));
          } else {
            setLastTickTsMs(nowWallMs);
          }
          if (msg.disconnect_reason) {
            setWsDisconnectReason(String(msg.disconnect_reason));
          } else if (wsUp) {
            setWsDisconnectReason(null);
          }
          if (wsUp) {
            setConnStatus('LIVE');
            setError(null);
            const exMs = Number(msg.exchange_ts_ms || msg.tick_time_ms || msg.server_ts_ms || 0);
            if (Number.isFinite(exMs) && exMs > 1_000_000_000_000 && nowWallMs - lastLatencyUiMs >= 400) {
              lastLatencyUiMs = nowWallMs;
              setTickLatencyMs(Math.max(0, Math.min(9999, Math.round(nowWallMs - exMs))));
            }
          } else {
            setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
          }

          latestTickMsg = msg;
          if (!tickRafId) {
            tickRafId = window.requestAnimationFrame(flushWsTick);
          }
        } catch {
          // ignore malformed JSON
        }
      };

      sock.onclose = (ev) => {
        if (closed || ws !== sock) return;
        hadWsDisconnect = true;
        const reason = ev?.reason ? String(ev.reason) : ev?.code ? `WS closed (${ev.code})` : 'WS closed';
        teardownSocket(reason);
        setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
        scheduleReconnect(false);
      };

      sock.onerror = () => {
        if (closed || ws !== sock) return;
        hadWsDisconnect = true;
        teardownSocket('WS socket error');
        setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
        scheduleReconnect(false);
      };
    };

    // 5s Pong/Data Watchdog: tear down dead socket & fast-reconnect immediately on heartbeat stall
    watchdogTimer = setInterval(() => {
      if (closed || replayActive) return;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      const now = Date.now();
      const pongTimedOut = awaitingPongSinceMs > 0 && now - awaitingPongSinceMs > WS_WATCHDOG_TIMEOUT_MS;
      const dataTimedOut = now - lastRxWallMs > WS_WATCHDOG_TIMEOUT_MS;
      if (pongTimedOut || dataTimedOut) {
        const reason = pongTimedOut
          ? 'Heartbeat pong timeout (5s)'
          : 'Data stream watchdog timeout (5s)';
        lastRxWallMs = now;
        hadWsDisconnect = true;
        setTickLatencyMs(null);
        teardownSocket(reason);
        setConnStatus((prev) => (prev === 'OFFLINE' ? 'OFFLINE' : 'CACHED'));
        scheduleReconnect(true);
        void backfillMissingCandles();
      }
    }, 500);

    wsReconnectTriggerRef.current = () => {
      if (closed) return;
      const stale = Date.now() - lastRxWallMs > 3000;
      if (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING || stale) {
        teardownSocket(stale ? 'Manual/Visibility watchdog refresh' : undefined);
        scheduleReconnect(true);
      }
    };

    wsForceResetRef.current = () => {
      if (closed) return;
      hadWsDisconnect = true;
      lastRxWallMs = Date.now();
      teardownSocket('Manual click-to-reconnect');
      scheduleReconnect(true);
    };

    connect();
    return () => {
      closed = true;
      wsReconnectTriggerRef.current = null;
      wsForceResetRef.current = null;
      latestTickMsg = null;
      if (tickRafId) {
        window.cancelAnimationFrame(tickRafId);
        tickRafId = 0;
      }
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pingTimer) clearInterval(pingTimer);
      if (watchdogTimer) clearInterval(watchdogTimer);
      if (smcThrottleTimer) clearTimeout(smcThrottleTimer);
      smcAbortCtrl?.abort();
      teardownSocket();
    };
  }, [
    symbol,
    resolution,
    chartStyle,
    replayActive,
    notifyAlertTriggered,
    syncPriceBadgePosition,
    backfillMissingCandles,
    recordRecentClosedCandle,
    mergeCandlesWithRecentClosed,
    enforceCandleContinuity,
    applySeriesDataWithPreservedRange,
    syncLivePriceLine,
  ]);

  // ── Bar Replay Playback Timer ─────────────────────────────────────────────
  useEffect(() => {
    if (!replayActive || !replayPlaying) return;
    const intervalMs = Math.round(700 / replaySpeed);
    const id = setInterval(() => {
      setReplayIndex((idx) => {
        if (idx >= candles.length - 1) {
          setReplayPlaying(false);
          return idx;
        }
        return idx + 1;
      });
    }, intervalMs);
    return () => clearInterval(id);
  }, [replayActive, replayPlaying, replaySpeed, candles.length]);

  const displayedCandles = useMemo(() => {
    if (!replayActive) return candles;
    return candles.slice(0, Math.max(1, replayIndex + 1));
  }, [candles, replayActive, replayIndex]);

  const replayIndSlice = useMemo<{
    timestamps: number[];
    data: Record<string, Record<string, unknown>>;
  }>(() => {
    if (!replayActive || displayedCandles.length === 0) {
      return { timestamps: indTimestamps, data: indData };
    }
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    const syncedWithBackend = indReplayEndTs === maxTs && indTimestamps.every((t) => t <= maxTs);
    if (syncedWithBackend) {
      return { timestamps: indTimestamps, data: indData };
    }
    let cutoffLen = 0;
    while (cutoffLen < indTimestamps.length && indTimestamps[cutoffLen] <= maxTs) {
      cutoffLen += 1;
    }
    const slicedTs = indTimestamps.slice(0, cutoffLen);
    const fullTsLen = indTimestamps.length;
    const nextData: Record<string, Record<string, unknown>> = {};

    for (const [indId, rawPayload] of Object.entries(indData)) {
      if (!rawPayload || typeof rawPayload !== 'object') continue;
      // Aggregate statistics computed over full history (hide until causal end_ts response arrives)
      if (indId === 'vpvr' || indId === 'pivots' || indId === 'orderflow_sr' || indId === 'orb_hit_map' || indId === 'knn_grader') {
        continue;
      }
      const nextPayload: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(rawPayload)) {
        if (Array.isArray(v) && fullTsLen > 0 && v.length === fullTsLen) {
          nextPayload[k] = v.slice(0, cutoffLen);
        } else if ((k === 'buy_signals' || k === 'sell_signals' || k === 'breaks' || k === 'trap_markers') && Array.isArray(v)) {
          nextPayload[k] = v.filter((item) => {
            if (!item || typeof item !== 'object') return false;
            const rec = item as Record<string, unknown>;
            const t = Number(rec.time ?? rec.timestamp ?? 0);
            return Number.isFinite(t) && t <= maxTs;
          });
        } else if (indId === 'lux_trendlines' && k === 'segments' && Array.isArray(v)) {
          nextPayload[k] = v
            .filter((seg) => {
              if (!seg || typeof seg !== 'object') return false;
              const rec = seg as Record<string, unknown>;
              const p1 = rec.p1 as { time?: number } | undefined;
              const tStart = Number(p1?.time ?? rec.t1 ?? rec.start_time ?? rec.time ?? 0);
              return Number.isFinite(tStart) && tStart <= maxTs;
            })
            .map((seg) => {
              const rec = seg as Record<string, unknown>;
              const p2 = rec.p2 as { time?: number; price?: number } | undefined;
              if (p2 && typeof p2.time === 'number' && p2.time > maxTs) {
                return { ...rec, p2: { ...p2, time: maxTs } };
              }
              if (typeof rec.t2 === 'number' && rec.t2 > maxTs) {
                return { ...rec, t2: maxTs };
              }
              return rec;
            });
        } else if (indId === 'lux_sessions' && k === 'sessions' && Array.isArray(v)) {
          nextPayload[k] = v
            .filter((sess) => {
              if (!sess || typeof sess !== 'object') return false;
              return Number((sess as { t_start?: number }).t_start ?? 0) <= maxTs;
            })
            .map((sess) => {
              const sb = sess as LuxSessionBox;
              if (sb.t_end <= maxTs) return sb;
              const inWin = displayedCandles.filter((c) => c.time >= sb.t_start && c.time <= maxTs);
              if (inWin.length === 0) return { ...sb, t_end: maxTs, active: true };
              let hi = -Infinity;
              let lo = Infinity;
              for (const c of inWin) {
                if (c.high > hi) hi = c.high;
                if (c.low < lo) lo = c.low;
              }
              return {
                ...sb,
                t_end: maxTs,
                high: Number.isFinite(hi) ? hi : sb.high,
                low: Number.isFinite(lo) ? lo : sb.low,
                mid: Number.isFinite(hi) && Number.isFinite(lo) ? (hi + lo) / 2 : sb.mid,
                close_price: inWin[inWin.length - 1].close,
                active: true,
              };
            });
        } else if (indId === 'order_blocks' && k === 'order_blocks' && Array.isArray(v)) {
          nextPayload[k] = v
            .filter((ob) => Number((ob as { t1?: number }).t1 ?? 0) <= maxTs)
            .map((ob) => {
              const item = ob as OrderBlockItem;
              const wasMitigatedAfter = typeof item.mitigated_time === 'number' ? item.mitigated_time > maxTs : item.mitigated;
              const nextEnd = Math.min(Number(item.end_time ?? item.t2 ?? maxTs), maxTs);
              return {
                ...item,
                t2: Math.min(item.t2, maxTs),
                end_time: nextEnd,
                mitigated: typeof item.mitigated_time === 'number' ? item.mitigated_time <= maxTs : !wasMitigatedAfter && item.mitigated,
                status:
                  typeof item.mitigated_time === 'number' && item.mitigated_time <= maxTs
                    ? 'MITIGATED'
                    : 'UNMITIGATED',
              };
            });
        } else if (indId === 'whale_liquidity' && k === 'liquidity_lines' && Array.isArray(v)) {
          nextPayload[k] = v
            .filter((ln) => Number((ln as { t1?: number }).t1 ?? 0) <= maxTs)
            .map((ln) => {
              const rec = ln as Record<string, unknown>;
              const t2 = Number(rec.t2 ?? maxTs);
              return t2 > maxTs ? { ...rec, t2: maxTs } : rec;
            });
        } else {
          nextPayload[k] = v;
        }
      }
      nextData[indId] = nextPayload;
    }
    return { timestamps: slicedTs, data: nextData };
  }, [replayActive, displayedCandles, indTimestamps, indData, indReplayEndTs]);

  const replayIndTimestamps = replayIndSlice.timestamps;
  const replayIndData = replayIndSlice.data;

  const replayActiveSignalsResp = useMemo<SignalsResponse | null>(() => {
    if (!replayActive || displayedCandles.length === 0) return signalsResp;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    if (replaySignalsResp && replaySignalsEndTs === maxTs) return replaySignalsResp;
    if (!signalsResp) return null;
    const rawOv = signalsResp.strategy_overlays;
    const slicedStrategyOverlays: StrategyOverlays | undefined = rawOv
      ? {
          markers: (rawOv.markers || []).filter((m) => m.time <= maxTs),
          lines: (rawOv.lines || [])
            .filter((l) => l.p1.time <= maxTs)
            .map((l) => (l.p2.time > maxTs ? { ...l, p2: { ...l.p2, time: maxTs } } : l)),
          zones: (rawOv.zones || [])
            .filter((z) => z.t1 <= maxTs)
            .map((z) => (z.t2 > maxTs ? { ...z, t2: maxTs } : z)),
        }
      : undefined;
    const rawWp = signalsResp.whale_psychology;
    const slicedWp = rawWp
      ? {
          ...rawWp,
          liquidity_lines: (rawWp.liquidity_lines || [])
            .filter((l) => l.t1 <= maxTs)
            .map((l) => (l.t2 > maxTs ? { ...l, t2: maxTs } : l)),
          trap_markers: (rawWp.trap_markers || []).filter((m) => m.time <= maxTs),
        }
      : undefined;
    const rawObs = signalsResp.order_blocks;
    const slicedObs = rawObs
      ? {
          ...rawObs,
          order_blocks: (rawObs.order_blocks || [])
            .filter((ob) => ob.t1 <= maxTs)
            .map((ob) => ({
              ...ob,
              t2: Math.min(ob.t2, maxTs),
              end_time: Math.min(ob.end_time ?? ob.t2, maxTs),
              mitigated: typeof ob.mitigated_time === 'number' ? ob.mitigated_time <= maxTs : false,
              status: typeof ob.mitigated_time === 'number' && ob.mitigated_time <= maxTs ? 'MITIGATED' : 'UNMITIGATED',
            })),
        }
      : undefined;
    return {
      ...signalsResp,
      signals: (signalsResp.signals || []).filter((s) => s.timestamp <= maxTs),
      overlays: (signalsResp.overlays || []).filter((o) => o.time <= maxTs),
      strategy_overlays: slicedStrategyOverlays,
      whale_psychology: slicedWp,
      order_blocks: slicedObs,
      timesfm_cone: undefined,
    };
  }, [replayActive, displayedCandles, signalsResp, replaySignalsResp, replaySignalsEndTs]);

  const displayedOverlays: OverlayPoint[] = useMemo(() => {
    const raw = replayActiveSignalsResp?.overlays || [];
    if (!replayActive || displayedCandles.length === 0) return raw;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    return raw.filter((o) => o.time <= maxTs);
  }, [replayActiveSignalsResp, replayActive, displayedCandles]);

  const replayPatternEvents = useMemo<CandlestickPatternEvent[]>(() => {
    const evs = patternsData?.events || [];
    if (!replayActive || displayedCandles.length === 0) return evs;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    return evs.filter((ev) => ev.time <= maxTs);
  }, [patternsData, replayActive, displayedCandles]);

  const replayNewsEvents = useMemo<RedFolderEvent[]>(() => {
    const evs = newsData?.week_events || [];
    if (!replayActive || displayedCandles.length === 0) return evs;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    return evs.filter((ev) => ev.timestamp <= maxTs);
  }, [newsData, replayActive, displayedCandles]);

  const replayTimesfmCone = useMemo<TimesFMConeResponse | null>(() => {
    if (!replayActive) {
      return timesfmCone || signalsResp?.timesfm_cone || null;
    }
    if (displayedCandles.length === 0) return null;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    if (timesfmCone && timesfmCone.last_ts === maxTs) {
      return timesfmCone;
    }
    return buildCausalAtrCone(displayedCandles, barSeconds);
  }, [replayActive, timesfmCone, signalsResp, displayedCandles, barSeconds]);

  const replayConfluenceRadar = useMemo<ConfluenceRadarResponse | null>(() => {
    if (!replayActive) return confluenceRadar;
    if (displayedCandles.length === 0) return null;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    return confluenceEndTs === maxTs ? confluenceRadar : null;
  }, [replayActive, displayedCandles, confluenceRadar, confluenceEndTs]);

  const replayWhalePsychology = useMemo<WhalePsychologyPayload | null>(() => {
    const indWhale = replayIndData.whale_liquidity as unknown as WhalePsychologyPayload | undefined;
    if (!replayActive) {
      return indWhale || confluenceRadar?.whale_psychology || signalsResp?.whale_psychology || null;
    }
    if (displayedCandles.length === 0) return null;
    const maxTs = displayedCandles[displayedCandles.length - 1].time;
    const raw = indWhale || (confluenceEndTs === maxTs ? confluenceRadar?.whale_psychology : undefined) || replayActiveSignalsResp?.whale_psychology || null;
    if (!raw) return null;
    return {
      ...raw,
      liquidity_lines: (raw.liquidity_lines || [])
        .filter((l) => l.t1 <= maxTs)
        .map((l) => (l.t2 > maxTs ? { ...l, t2: maxTs } : l)),
      trap_markers: (raw.trap_markers || []).filter((m) => m.time <= maxTs),
    };
  }, [replayActive, replayIndData, confluenceRadar, confluenceEndTs, signalsResp, replayActiveSignalsResp, displayedCandles]);

  const displayedCandlesLength = displayedCandles.length;
  const displayedFirstTime = displayedCandles[0]?.time ?? 0;
  const displayedLastTime = displayedCandles[displayedCandlesLength - 1]?.time ?? 0;
  const displayedCandleTimes = useMemo(
    () => displayedCandles.map((c) => c.time),
    // Rebuild timestamp index only when bar count or endpoints change (never on intra-bar price ticks)
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [displayedCandlesLength, displayedFirstTime, displayedLastTime]
  );

  const canvasMarkers = useMemo<CanvasBadgeMarker[]>(() => {
    if (hideAllOverlays || displayedCandles.length === 0) return [];
    const maxDisplayedTs = displayedCandles[displayedCandles.length - 1].time;
    const candleTimes = new Set(displayedCandleTimes);
    const out: CanvasBadgeMarker[] = [];

    if (activeStrategy !== 'none' && stratVisible) {
      (replayActiveSignalsResp?.signals || []).forEach((s) => {
        if (!Number.isFinite(s.timestamp) || s.timestamp > maxDisplayedTs || !candleTimes.has(s.timestamp)) return;
        const tp1Val = s.tp1_price ?? s.take_profit;
        const tp1 = typeof tp1Val === 'number' && Number.isFinite(tp1Val) ? ` · TP1 $${fmtPrice(tp1Val, symbol)}` : '';
        out.push({
          id: `sig_${s.timestamp}_${s.side}`,
          time: s.timestamp,
          position: s.side === 'LONG' ? 'belowBar' : 'aboveBar',
          color: s.side === 'LONG' ? '#26A69A' : '#EF5350',
          text: `${s.side}${s.alpha_score ? ` (${s.alpha_score})` : ''}`,
          price: s.entry_price,
          detail: `${s.human_summary || s.reason} · Entry $${fmtPrice(s.entry_price, symbol)} · SL $${fmtPrice(s.stop_loss, symbol)}${tp1} · RR ${s.risk_reward} · Score ${s.alpha_score ?? '—'}`,
          priority: 1,
        });
      });

      (replayActiveSignalsResp?.strategy_overlays?.markers || []).forEach((m, idx) => {
        if (!Number.isFinite(m.time) || m.time > maxDisplayedTs || !candleTimes.has(m.time)) return;
        out.push({
          id: `stov_${m.time}_${idx}`,
          time: m.time,
          position: m.position,
          color: m.color,
          text: m.text,
          price: m.price ?? undefined,
          confirmTime: m.confirm_time,
          detail: m.detail,
          priority: 0,
        });
      });
    }

    const indMatchesCurrent = indKey === `${symbol}:${resolution}`;
    if (indMatchesCurrent) {
      activeIndicators
        .filter((a) => a.pane === 'overlay' && a.visible && (a.id === 'supertrend' || a.id === 'kalman_supertrend'))
        .forEach((a) => {
          const d = replayIndData[a.id];
          if (!d) return;
          const isKf = a.id === 'kalman_supertrend';
          const buys = (d.buy_signals as { time: number }[] | undefined) || [];
          const sells = (d.sell_signals as { time: number }[] | undefined) || [];
          buys.forEach((b) => {
            if (b.time <= maxDisplayedTs && candleTimes.has(b.time)) {
              out.push({
                id: `${a.id}_buy_${b.time}`,
                time: b.time,
                position: 'belowBar',
                color: isKf ? '#00E676' : '#26A69A',
                text: isKf ? 'KF Buy' : 'ST Buy',
                priority: 2,
              });
            }
          });
          sells.forEach((s) => {
            if (s.time <= maxDisplayedTs && candleTimes.has(s.time)) {
              out.push({
                id: `${a.id}_sell_${s.time}`,
                time: s.time,
                position: 'aboveBar',
                color: isKf ? '#FF5252' : '#EF5350',
                text: isKf ? 'KF Sell' : 'ST Sell',
                priority: 2,
              });
            }
          });
        });
    }

    return out;
  }, [
    hideAllOverlays,
    displayedCandles,
    displayedCandleTimes,
    activeStrategy,
    stratVisible,
    replayActiveSignalsResp,
    indKey,
    symbol,
    resolution,
    activeIndicators,
    replayIndData,
  ]);

  const whaleInd = activeIndicators.find((a) => a.id === 'whale_liquidity');
  const showWhaleOverlays =
    !hideAllOverlays &&
    (Boolean(whaleInd && whaleInd.visible) ||
      (activeStrategy === 'whale-bank-liquidity' && stratVisible));

  useLayoutEffect(() => {
    const map = new Map<number, Candle>();
    const arr = candlesRef.current;
    const src = replayActive ? displayedCandles : arr;
    for (let i = 0; i < src.length; i++) {
      const c = src[i];
      if (Number.isFinite(c.time) && c.time > 0) map.set(c.time, c);
    }
    barsByTimeRef.current = map;
    const last = src[src.length - 1];
    latestCloseRef.current = last && Number.isFinite(last.close) ? last.close : null;
    syncPriceBadgePosition();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [displayedCandleTimes, replayActive, snapshotRev, syncPriceBadgePosition]);

  // ── Init Chart Instance (TradingView #131722 Dark Theme) ──────────────────
  useEffect(() => {
    if (activeTab !== 'workbench' || !chartContainerRef.current) return;

    const bgColor = dark ? '#131722' : '#FFFFFF';
    const textColor = dark ? '#D1D4DC' : '#0A0A0A';
    const gridColor = dark ? '#1E222D' : '#F3F4F6';
    const borderColor = dark ? '#2A2E39' : '#E5E7EB';
    const containerEl = chartContainerRef.current;
    const initialHeight = containerEl.clientHeight > 0 ? containerEl.clientHeight : 540;

    const chart = createChart(containerEl, {
      layout: { background: { type: ColorType.Solid, color: 'rgba(0, 0, 0, 0)' }, textColor, fontFamily: "'JetBrains Mono', monospace", fontSize: 11 },
      grid: { vertLines: { color: gridColor, style: LineStyle.Dotted }, horzLines: { color: gridColor, style: LineStyle.Dotted } },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          visible: true,
          labelVisible: true,
          labelBackgroundColor: dark ? '#2a2e39' : '#1E222D',
          color: dark ? '#787B86' : '#0A0A0A',
          style: LineStyle.Dashed,
          width: 1,
        },
        horzLine: {
          visible: true,
          labelVisible: true,
          labelBackgroundColor: dark ? '#2a2e39' : '#1E222D',
          color: dark ? '#787B86' : '#0A0A0A',
          style: LineStyle.Dashed,
          width: 1,
        },
      },
      rightPriceScale: { borderColor, minimumWidth: 70, scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: {
        borderColor,
        visible: true,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 12,
        fixRightEdge: false,
        minBarSpacing: 3,
        shiftVisibleRangeOnNewBar: true,
        tickMarkFormatter: (t: UTCTimestamp, tt: TickMarkType) => fmtISTAxis(Number(t), tt),
      },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: true },
      handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true, axisDoubleClickReset: { time: true, price: true } },
      kineticScroll: { mouse: true, touch: true },
      localization: {
        timeFormatter: (t: UTCTimestamp) => formatISTDateTime(Number(t)),
        priceFormatter: (p: number) => formatSymbolPrice(activeSymbolRef.current, p, false),
      },
      width: containerEl.clientWidth,
      height: initialHeight,
    });

    const initPriceFormat = {
      type: 'price' as const,
      precision: getSymbolDecimals(activeSymbolRef.current),
      minMove: getSymbolMinMove(activeSymbolRef.current),
    };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const cAny = chart as any;
    let mainSeries;
    if (chartStyle === 'hollow') {
      mainSeries = cAny.addCandlestickSeries({ upColor: 'transparent', downColor: '#EF5350', borderUpColor: '#26A69A', borderDownColor: '#EF5350', wickUpColor: '#26A69A', wickDownColor: '#EF5350', lastValueVisible: false, priceLineVisible: false, priceFormat: initPriceFormat });
    } else if (chartStyle === 'line') {
      mainSeries = cAny.addLineSeries({ color: dark ? '#2962FF' : '#0A0A0A', lineWidth: 2, lastValueVisible: false, priceLineVisible: false, priceFormat: initPriceFormat });
    } else if (chartStyle === 'area') {
      mainSeries = cAny.addAreaSeries({ lineColor: '#2962FF', topColor: 'rgba(41,98,255,0.28)', bottomColor: 'rgba(41,98,255,0.02)', lineWidth: 2, lastValueVisible: false, priceLineVisible: false, priceFormat: initPriceFormat });
    } else {
      mainSeries = cAny.addCandlestickSeries({ upColor: '#26A69A', downColor: '#EF5350', borderUpColor: '#26A69A', borderDownColor: '#EF5350', wickUpColor: '#26A69A', wickDownColor: '#EF5350', lastValueVisible: false, priceLineVisible: false, priceFormat: initPriceFormat });
    }

    chartRef.current = chart;
    mainSeriesRef.current = mainSeries;
    livePriceLineRef.current = null;
    overlaySeriesMapRef.current.clear();
    activeOverlayUpdatersRef.current = [];
    setChartVersion((v) => v + 1);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const onCrosshairMove = (param: any) => {
      if (param.time === undefined || param.time === null) {
        setHoveredCandle(null);
        setHoveredPattern(null);
        return;
      }
      const tsNum = Number(param.time);
      const pat = patternsByTimeRef.current.get(tsNum);
      const replayCap = visibleLastTsRef.current;
      setHoveredPattern(pat && (replayCap <= 0 || tsNum <= replayCap) ? pat : null);
      const exactBar = barsByTimeRef.current.get(tsNum);
      if (exactBar) {
        setHoveredCandle(exactBar);
        return;
      }
      const d = param.seriesData.get(mainSeries) as Partial<Candle> & { value?: number } | undefined;
      if (d && typeof d.close === 'number') {
        setHoveredCandle({ time: tsNum, open: d.open ?? d.close, high: d.high ?? d.close, low: d.low ?? d.close, close: d.close, volume: 0 });
      } else if (d && typeof d.value === 'number') {
        setHoveredCandle({ time: tsNum, open: d.value, high: d.value, low: d.value, close: d.value, volume: 0 });
      } else {
        setHoveredCandle(null);
      }
    };
    chart.subscribeCrosshairMove(onCrosshairMove);

    let scrollRafId = 0;
    const onScrollRangeChange = () => {
      syncPriceBadgePosition();
      try {
        const tsNow = chartRef.current?.timeScale();
        if (tsNow) {
          const scrollNow = tsNow.scrollPosition();
          scrollPositionRef.current = scrollNow;
          const pannedNow = scrollNow < -1.5;
          isUserScrolledLeftRef.current = pannedNow;
          tsNow.applyOptions({ shiftVisibleRangeOnNewBar: !pannedNow });
        }
      } catch {
        /* ignore */
      }
      if (scrollRafId) return;
      scrollRafId = requestAnimationFrame(() => {
        scrollRafId = 0;
        if (!chartRef.current) return;
        try {
          const ts = chartRef.current.timeScale();
          const scrollPosition = ts.scrollPosition();
          scrollPositionRef.current = scrollPosition;
          const pannedLeft = scrollPosition < -1.5;
          isUserScrolledLeftRef.current = pannedLeft;
          ts.applyOptions({ shiftVisibleRangeOnNewBar: !pannedLeft, timeVisible: true, secondsVisible: false });
          setIsScrolledAway((prev) => (prev === pannedLeft ? prev : pannedLeft));
        } catch {
          /* ignore */
        }
      });
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onScrollRangeChange);

    let rafId = 0;
    const handleResize = () => {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        if (!chartRef.current || !chartContainerRef.current) return;
        const w = chartContainerRef.current.clientWidth;
        const h = chartContainerRef.current.clientHeight;
        if (w <= 0 || h <= 0) return;
        try {
          chartRef.current.resize(w, h);
          const ts = chartRef.current.timeScale();
          const scrollPos = ts.scrollPosition();
          scrollPositionRef.current = scrollPos;
          const pannedLeft = isUserScrolledLeftRef.current || scrollPos < -1.5;
          isUserScrolledLeftRef.current = pannedLeft;
          ts.applyOptions({ rightOffset: 12, fixRightEdge: false, shiftVisibleRangeOnNewBar: !pannedLeft, timeVisible: true, secondsVisible: false });
          const n = mainSeriesRef.current?.data().length ?? 0;
          const lr = ts.getVisibleLogicalRange();
          if (!pannedLeft && n > 0 && lr && (lr.to > n + 14 || lr.from < -12)) {
            const plotW = Math.max(200, w - 80);
            ts.scrollToPosition(12, false);
            if (n * 5 <= plotW) {
              ts.setVisibleLogicalRange({ from: 0, to: n - 1 + 12 });
            } else {
              const targetBars = Math.min(n, Math.max(90, Math.floor(plotW / 7)));
              ts.setVisibleLogicalRange({ from: Math.max(0, n - targetBars), to: n - 1 + 12 });
            }
            isUserScrolledLeftRef.current = false;
            scrollPositionRef.current = 0;
            setIsScrolledAway(false);
          }
          syncPriceBadgePosition();
        } catch {
          /* ignore resize on unmounted chart */
        }
      });
    };
    const observer = new ResizeObserver(handleResize);
    observer.observe(containerEl);

    const onScaleInteract = () => syncPriceBadgePosition();
    containerEl.addEventListener('wheel', onScaleInteract, { passive: true });
    containerEl.addEventListener('pointermove', onScaleInteract, { passive: true });
    containerEl.addEventListener('pointerup', onScaleInteract, { passive: true });

    syncPriceBadgePosition();

    return () => {
      cancelAnimationFrame(rafId);
      cancelAnimationFrame(scrollRafId);
      cancelAnimationFrame(badgeRafRef.current);
      observer.disconnect();
      containerEl.removeEventListener('wheel', onScaleInteract);
      containerEl.removeEventListener('pointermove', onScaleInteract);
      containerEl.removeEventListener('pointerup', onScaleInteract);
      try { chart.timeScale().unsubscribeVisibleLogicalRangeChange(onScrollRangeChange); } catch { /* ignore */ }
      try { chart.unsubscribeCrosshairMove(onCrosshairMove); } catch { /* ignore */ }
      activeOverlayUpdatersRef.current = [];
      overlaySeriesMapRef.current.clear();
      livePriceLineRef.current = null;
      mainSeriesRef.current = null;
      chartRef.current = null;
      try { chart.remove(); } catch { /* chart already removed */ }
    };
  }, [activeTab, dark, chartStyle, syncPriceBadgePosition]);

  // Synchronize exact Delta Exchange tick precision whenever symbol or chart instance changes
  useEffect(() => {
    if (!chartRef.current || !mainSeriesRef.current) return;
    const dec = getSymbolDecimals(symbol);
    const minMove = getSymbolMinMove(symbol);
    try {
      chartRef.current.applyOptions({
        localization: {
          timeFormatter: (t: UTCTimestamp) => formatISTDateTime(Number(t)),
          priceFormatter: (p: number) => formatSymbolPrice(symbol, p, false),
        },
      });
      mainSeriesRef.current.applyOptions({
        priceFormat: { type: 'price', precision: dec, minMove },
      });
    } catch {
      /* chart unmounted */
    }
  }, [symbol, chartVersion]);

  // ── Fullscreen Body Scroll Lock & Escape Exit ──────────────────────────────
  useEffect(() => {
    if (!isFullscreen) {
      document.body.style.overflow = '';
      return;
    }
    document.body.style.overflow = 'hidden';
    const onFsEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setIsFullscreen(false);
      }
    };
    window.addEventListener('keydown', onFsEsc);
    return () => {
      document.body.style.overflow = '';
      window.removeEventListener('keydown', onFsEsc);
    };
  }, [isFullscreen]);

  useEffect(() => {
    if (!chartRef.current) return;
    const modeEnum = priceScaleMode === 'log' ? PriceScaleMode.Logarithmic : priceScaleMode === 'percent' ? PriceScaleMode.Percentage : PriceScaleMode.Normal;
    try { chartRef.current.priceScale('right').applyOptions({ mode: modeEnum, autoScale }); } catch { /* unmounted */ }
  }, [priceScaleMode, autoScale, chartVersion]);

  // ── Populate Main Series, Dynamic Overlays, SuperTrend Tags & Candlestick Patterns ──
  const lastMainSeriesSigRef = useRef<string>('');
  useLayoutEffect(() => {
    if (!chartRef.current || !mainSeriesRef.current) return;
    const chart = chartRef.current;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const cAny = chart as any;
    const pairKey = `${symbol}:${resolution}`;
    const symbolChanged = lastRenderedChartSymbolRef.current !== symbol;

    if (displayedCandles.length === 0) {
      if (symbolChanged) {
        try {
          overlaySeriesMapRef.current.forEach((arr) => {
            arr.forEach((s) => {
              try { chart.removeSeries(s); } catch { /* disposed */ }
            });
          });
          overlaySeriesMapRef.current.clear();
          mainSeriesRef.current.setMarkers([]);
          mainSeriesRef.current.setData([]);
          chart.priceScale('right').applyOptions({ autoScale: true });
          lastMainSeriesSigRef.current = '';
          lastChartBarTimeRef.current = 0;
        } catch {
          /* ignore */
        }
      }
      return;
    }

    if (loadedPairKeyRef.current !== pairKey && loadedPairKeyRef.current !== '') {
      // Prevent painting mismatched cached series when pair mismatch is transiently in flight
      return;
    }

    try {
      const valid = dedupeAscByTime(
        displayedCandles.filter(
          (c) =>
            Number.isFinite(c.time) &&
            c.time > 0 &&
            Number.isFinite(c.open) &&
            Number.isFinite(c.high) &&
            Number.isFinite(c.low) &&
            Number.isFinite(c.close)
        )
      );
      if (valid.length === 0) return;
      const isCandleStyle = chartStyle !== 'line' && chartStyle !== 'area';
      const stepLayout = TIMEFRAMES.find((t) => t.value === resolution)?.secs ?? 900;
      const { currentActiveBucketSec: activeBucketLayout } = getSyncedClockBucketSec(
        serverClockOffsetMsRef.current,
        stepLayout
      );
      const { bars: seriesBars } = isCandleStyle
        ? stripTrailingFlatBars(valid, replayActive ? Infinity : activeBucketLayout)
        : { bars: valid };
      if (seriesBars.length === 0) return;
      lastChartBarTimeRef.current = seriesBars[seriesBars.length - 1].time;

      const mainSig = `${pairKey}:${chartVersion}:${chartStyle}:${snapshotRev}:${seriesBars.length > 0 ? 1 : 0}:${replayActive ? `r${replayIndex}` : 'live'}`;
      const mainNeedsSetData = lastMainSeriesSigRef.current !== mainSig;
      const overlayInputsChanged =
        mainNeedsSetData ||
        lastRenderedIndDataRef.current !== replayIndData ||
        lastRenderedSignalsRef.current !== replayActiveSignalsResp ||
        lastRenderedIndicatorsRef.current !== activeIndicators ||
        lastRenderedHideOverlaysRef.current !== hideAllOverlays ||
        lastRenderedStratVisibleRef.current !== stratVisible ||
        lastRenderedStrategyRef.current !== activeStrategy;

      if (!mainNeedsSetData && !overlayInputsChanged) {
        return;
      }

      // Clear previously mounted overlay line series BEFORE setData so Lightweight Charts
      // resets _pointDataByTimePoint cleanly instead of merging timestamps across timeframes.
      activeOverlayUpdatersRef.current = [];
      overlaySeriesMapRef.current.forEach((arr) => {
        arr.forEach((s) => {
          try { chart.removeSeries(s); } catch { /* disposed */ }
        });
      });
      overlaySeriesMapRef.current.clear();

      if (mainNeedsSetData) {
        const pairChanged = lastRenderedPairForSeriesRef.current !== pairKey;
        const tsLive = chart.timeScale();
        const curScrollNow = pairChanged ? 0 : tsLive.scrollPosition();
        const backfillRange = !pairChanged ? preserveLogicalRangeNextRenderRef.current : null;
        preserveLogicalRangeNextRenderRef.current = null;
        const pannedLeft = !pairChanged && (isUserScrolledLeftRef.current || curScrollNow < -1.5 || scrollPositionRef.current < -1.5);
        const preservedLogicalRange = backfillRange || (pannedLeft ? tsLive.getVisibleLogicalRange() : null);
        try {
          tsLive.applyOptions({ shiftVisibleRangeOnNewBar: !pannedLeft });
        } catch {
          /* ignore */
        }
        if (chartStyle === 'line' || chartStyle === 'area') {
          mainSeriesRef.current.setData(seriesBars.map((c) => ({ time: c.time as UTCTimestamp, value: c.close })));
        } else {
          mainSeriesRef.current.setData(seriesBars.map((c) => ({ time: c.time as UTCTimestamp, open: c.open, high: c.high, low: c.low, close: c.close })));
        }
        const rawEnd = valid[valid.length - 1];
        const linePx = latestCloseRef.current ?? rawEnd.close;
        syncLivePriceLine(linePx, linePx >= rawEnd.open);
        lastMainSeriesSigRef.current = mainSig;
        lastRenderedPairForSeriesRef.current = pairKey;

        if (symbolChanged) {
          lastRenderedChartSymbolRef.current = symbol;
          try {
            chart.priceScale('right').applyOptions({ autoScale: true });
          } catch {
            /* ignore */
          }
        }
        if (pairChanged) {
          isUserScrolledLeftRef.current = false;
          scrollPositionRef.current = 0;
          setIsScrolledAway(false);
        }
        if ((backfillRange || pannedLeft) && preservedLogicalRange) {
          try {
            tsLive.applyOptions({ shiftVisibleRangeOnNewBar: !pannedLeft });
            tsLive.setVisibleLogicalRange(preservedLogicalRange);
          } catch {
            /* ignore */
          }
        } else if (!pannedLeft && !replayActive) {
          try {
            tsLive.scrollToRealTime();
            tsLive.applyOptions({ shiftVisibleRangeOnNewBar: true });
          } catch {
            /* ignore */
          }
        }
        syncPriceBadgePosition();
      }

      lastRenderedIndDataRef.current = replayIndData;
      lastRenderedSignalsRef.current = replayActiveSignalsResp;
      lastRenderedIndicatorsRef.current = activeIndicators;
      lastRenderedHideOverlaysRef.current = hideAllOverlays;
      lastRenderedStratVisibleRef.current = stratVisible;
      lastRenderedStrategyRef.current = activeStrategy;

      const minDisplayedTs = valid[0].time;
      const maxDisplayedTs = valid[valid.length - 1].time;
      const indMatchesCurrent = indKey === `${symbol}:${resolution}`;
      const toSeriesPts = (vals: unknown) => {
        if (!Array.isArray(vals) || replayIndTimestamps.length === 0 || !indMatchesCurrent) return [];
        const out: { time: UTCTimestamp; value: number }[] = [];
        const lim = Math.min(replayIndTimestamps.length, vals.length);
        for (let i = 0; i < lim; i++) {
          const tsVal = replayIndTimestamps[i];
          const v = vals[i];
          if (tsVal >= minDisplayedTs && tsVal <= maxDisplayedTs && typeof v === 'number' && Number.isFinite(v)) {
            out.push({ time: tsVal as UTCTimestamp, value: v });
          }
        }
        return out;
      };

      const seriesPrecision = {
        type: 'price' as const,
        precision: getSymbolDecimals(symbol),
        minMove: getSymbolMinMove(symbol),
      };

      if (!hideAllOverlays) {
        activeIndicators
          .filter((a) => a.pane === 'overlay' && a.visible)
          .forEach((a) => {
            const d = replayIndData[a.id];
            if (!d) return;
            const created: unknown[] = [];
            // eslint-disable-next-line @typescript-eslint/no-explicit-any
            const addLine = (vals: unknown, color: string, lineWidth = 1.5, lineStyle = LineStyle.Solid): any => {
              const pts = toSeriesPts(vals);
              if (pts.length === 0) return null;
              const s = cAny.addLineSeries({
                color,
                lineWidth,
                lineStyle,
                priceLineVisible: false,
                lastValueVisible: false,
                priceFormat: seriesPrecision,
              });
              s.setData(pts);
              created.push(s);
              return s;
            };

            if (a.id.startsWith('ema')) {
              const lineS = addLine(d.values, a.color, 1.6);
              if (lineS && Array.isArray(d.values)) {
                const vals = d.values as (number | null)[];
                const period = Math.max(2, Number(a.params?.period) || (a.id === 'ema_9' ? 9 : a.id === 'ema_50' ? 50 : a.id === 'ema_200' ? 200 : 20));
                const alpha = 2 / (period + 1);
                const prevIdx = Math.max(0, vals.length - 2);
                const prevEma = typeof vals[prevIdx] === 'number' && Number.isFinite(vals[prevIdx]) ? (vals[prevIdx] as number) : null;
                if (prevEma !== null) {
                  activeOverlayUpdatersRef.current.push((liveBar: Candle) => {
                    const nextVal = prevEma + alpha * (liveBar.close - prevEma);
                    if (Number.isFinite(nextVal)) {
                      try { lineS.update({ time: liveBar.time as UTCTimestamp, value: nextVal }); } catch { /* ignore */ }
                    }
                  });
                }
              }
            } else if (a.id.startsWith('sma')) {
              const lineS = addLine(d.values, a.color, 1.6);
              if (lineS) {
                const period = Math.max(2, Number(a.params?.period) || 20);
                const closedSlice = valid.length > 1 ? valid.slice(Math.max(0, valid.length - period), valid.length - 1) : [];
                if (closedSlice.length === period - 1) {
                  let sumClosed = 0;
                  for (let k = 0; k < closedSlice.length; k++) sumClosed += closedSlice[k].close;
                  activeOverlayUpdatersRef.current.push((liveBar: Candle) => {
                    const nextVal = (sumClosed + liveBar.close) / period;
                    if (Number.isFinite(nextVal)) {
                      try { lineS.update({ time: liveBar.time as UTCTimestamp, value: nextVal }); } catch { /* ignore */ }
                    }
                  });
                }
              }
            } else if (a.id === 'bb') {
              addLine(d.upper, a.color || '#2962FF', 1.2);
              const midS = addLine(d.middle, '#FF9800', 1.1, LineStyle.Dashed);
              addLine(d.lower, a.color || '#2962FF', 1.2);
              if (midS) {
                const period = Math.max(2, Number(a.params?.period) || 20);
                const closedSlice = valid.length > 1 ? valid.slice(Math.max(0, valid.length - period), valid.length - 1) : [];
                if (closedSlice.length === period - 1) {
                  let sumClosed = 0;
                  for (let k = 0; k < closedSlice.length; k++) sumClosed += closedSlice[k].close;
                  activeOverlayUpdatersRef.current.push((liveBar: Candle) => {
                    const nextVal = (sumClosed + liveBar.close) / period;
                    if (Number.isFinite(nextVal)) {
                      try { midS.update({ time: liveBar.time as UTCTimestamp, value: nextVal }); } catch { /* ignore */ }
                    }
                  });
                }
              }
            } else if (a.id === 'kc') {
              addLine(d.upper, a.color || '#26C6DA', 1.2);
              addLine(d.middle, '#FF9800', 1.0, LineStyle.Dashed);
              addLine(d.lower, a.color || '#26C6DA', 1.2);
            } else if (a.id === 'supertrend') {
              addLine(d.line, a.color || '#26A69A', 2.0);
            } else if (a.id === 'kalman_supertrend') {
              addLine(d.line, a.color || '#00E676', 2.0);
              addLine(d.kalman, 'rgba(148, 163, 184, 0.65)', 1.2);
            } else if (a.id === 'ichimoku') {
              addLine(d.tenkan, '#2962FF', 1.2);
              addLine(d.kijun, '#EF5350', 1.2);
              addLine(d.senkou_a, '#26A69A', 1.0);
              addLine(d.senkou_b, '#EF5350', 1.0);
            } else if (a.id === 'psar') {
              addLine(d.values, a.color || '#2962FF', 1.5, LineStyle.Dotted);
            } else if (a.id === 'vwap') {
              addLine(d.vwap, a.color || '#FFEB3B', 1.8);
              addLine(d.upper_1s, 'rgba(38,166,154,0.65)', 1.0, LineStyle.Dashed);
              addLine(d.lower_1s, 'rgba(239,83,80,0.65)', 1.0, LineStyle.Dashed);
              addLine(d.upper_2s, 'rgba(38,166,154,0.38)', 1.0, LineStyle.Dotted);
              addLine(d.lower_2s, 'rgba(239,83,80,0.38)', 1.0, LineStyle.Dotted);
            }
            if (created.length > 0) overlaySeriesMapRef.current.set(a.uid, created);
          });
      }

      // All structure, signal, whale, SuperTrend & pattern badges are rendered via the 60fps
      // HTML5 CollisionGrid in VPVRCanvasOverlay so zero labels ever overlap candles or pills.
      mainSeriesRef.current.setMarkers([]);
    } catch (err) {
      console.warn('[Dashboard] Chart series update skipped:', err);
    }
  }, [
    displayedCandles,
    replayActiveSignalsResp,
    chartStyle,
    hideAllOverlays,
    activeIndicators,
    replayIndTimestamps,
    replayIndData,
    activeStrategy,
    stratVisible,
    chartVersion,
    symbol,
    resolution,
    indKey,
    snapshotRev,
    replayActive,
    replayIndex,
  ]);

  // ── Align TimeScale on Symbol/Timeframe Load & Reflow on Fullscreen/Resize ─
  const lastFitKeyRef = useRef<string>('');
  const syncChartScale = useCallback((resetRange: boolean) => {
    const chart = chartRef.current;
    const el = chartContainerRef.current;
    if (!chart || !el) return;
    const w = el.clientWidth;
    const h = el.clientHeight;
    if (w > 0 && h > 0) {
      chart.resize(w, h);
    }
    const ts = chart.timeScale();
    const pairKey = `${symbol}:${resolution}`;
    const pairChanged = lastFitPairRef.current !== pairKey;
    const curScrollPos = ts.scrollPosition();
    scrollPositionRef.current = curScrollPos;
    const pannedLeft = !pairChanged && (isUserScrolledLeftRef.current || curScrollPos < -1.5);
    if (!pairChanged && curScrollPos < -1.5) {
      isUserScrolledLeftRef.current = true;
    }
    ts.applyOptions({ rightOffset: 12, fixRightEdge: false, shiftVisibleRangeOnNewBar: !pannedLeft });
    const n = mainSeriesRef.current?.data().length ?? candles.length;
    if (n <= 0) return;
    if (pannedLeft) return;
    const lr = ts.getVisibleLogicalRange();
    const plotW = Math.max(200, (w || 800) - 80);
    if (resetRange || !lr || lr.to > n + 14 || lr.from < -12) {
      ts.scrollToPosition(12, false);
      if (n * 5 <= plotW) {
        ts.setVisibleLogicalRange({ from: 0, to: n - 1 + 12 });
      } else {
        const targetBars = Math.min(n, Math.max(90, Math.floor(plotW / 7)));
        ts.setVisibleLogicalRange({ from: Math.max(0, n - targetBars), to: n - 1 + 12 });
      }
      lastFitPairRef.current = pairKey;
      isUserScrolledLeftRef.current = false;
      scrollPositionRef.current = 0;
      setIsScrolledAway(false);
    }
  }, [candles.length, symbol, resolution]);

  const candlesCount = candles.length;
  const firstCandleTs = candlesCount > 0 ? candles[0].time : 0;

  useEffect(() => {
    if (candlesCount <= 0 || !chartRef.current) return;
    const fitKey = `${symbol}:${resolution}:${chartVersion}:${firstCandleTs > 0 ? 1 : 0}`;
    if (lastFitKeyRef.current === fitKey) return;
    let r1 = 0;
    let r2 = 0;
    r1 = requestAnimationFrame(() => {
      r2 = requestAnimationFrame(() => {
        try {
          syncChartScale(true);
          lastFitKeyRef.current = fitKey;
        } catch {
          /* unmounted */
        }
      });
    });
    return () => {
      cancelAnimationFrame(r1);
      cancelAnimationFrame(r2);
    };
  }, [symbol, resolution, chartVersion, candlesCount, firstCandleTs, syncChartScale]);

  useEffect(() => {
    if (activeTab !== 'workbench' || !chartRef.current || !chartContainerRef.current) return;
    let r1 = 0;
    let r2 = 0;
    r1 = requestAnimationFrame(() => {
      r2 = requestAnimationFrame(() => {
        try {
          syncChartScale(false);
        } catch {
          /* ignore */
        }
      });
    });
    return () => {
      cancelAnimationFrame(r1);
      cancelAnimationFrame(r2);
    };
  }, [isFullscreen, activeTab, activeIndicators.length, hideAllOverlays, syncChartScale]);

  // ── Composite PNG Export (Chart Canvas + SVG Drawing/Indicator Overlays) ──
  const buildCompositeCanvas = async (): Promise<HTMLCanvasElement | null> => {
    if (!chartRef.current) return null;
    const baseCanvas = chartRef.current.takeScreenshot();
    const out = document.createElement('canvas');
    out.width = baseCanvas.width;
    out.height = baseCanvas.height;
    const ctx = out.getContext('2d');
    if (!ctx) return baseCanvas;

    ctx.drawImage(baseCanvas, 0, 0);

    const svgEl = chartWrapperRef.current?.querySelector('svg[data-qh-overlay="true"]') as SVGSVGElement | null;
    if (svgEl) {
      try {
        const xml = new XMLSerializer().serializeToString(svgEl);
        const blob = new Blob([xml], { type: 'image/svg+xml;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const img = new Image();
        await new Promise<void>((resolve) => {
          img.onload = () => {
            ctx.drawImage(img, 0, 0, out.width, out.height);
            URL.revokeObjectURL(url);
            resolve();
          };
          img.onerror = () => {
            URL.revokeObjectURL(url);
            resolve();
          };
          img.src = url;
        });
      } catch {
        // fallback to base canvas only
      }
    }
    return out;
  };

  const downloadSnapshot = async () => {
    setSnapMenuOpen(false);
    const canvas = await buildCompositeCanvas();
    if (!canvas) return;
    const url = canvas.toDataURL('image/png');
    const a = document.createElement('a');
    a.href = url;
    a.download = `QuantHydra_${symbol}_${resolution}_${Math.floor(Date.now() / 1000)}.png`;
    a.click();
    showToast(`Downloaded ${a.download}`);
  };

  const copySnapshotToClipboard = async () => {
    setSnapMenuOpen(false);
    const canvas = await buildCompositeCanvas();
    if (!canvas) return;
    canvas.toBlob(async (blob) => {
      if (!blob) return;
      try {
        if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
          await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
          showToast('Chart image copied to clipboard');
        } else {
          showToast('Clipboard image copy unavailable in this browser context');
        }
      } catch {
        showToast('Clipboard permission denied — use Download (.png)');
      }
    }, 'image/png');
  };

  const applyZoom = (preset: '1D' | '5D' | '1M' | 'ALL') => {
    if (!chartRef.current || displayedCandles.length === 0) return;
    if (preset === 'ALL') { chartRef.current.timeScale().fitContent(); return; }
    const lastTs = displayedCandles[displayedCandles.length - 1].time;
    const spanSecs = preset === '1D' ? 86400 : preset === '5D' ? 5 * 86400 : 30 * 86400;
    const fromTs = Math.max(displayedCandles[0].time, lastTs - spanSecs);
    chartRef.current.timeScale().setVisibleRange({ from: fromTs as UTCTimestamp, to: lastTs as UTCTimestamp });
  };

  const toggleReplay = () => {
    if (replayActive) {
      setReplayActive(false);
      setReplayPlaying(false);
    } else if (candles.length > 60) {
      setReplayIndex(Math.max(50, candles.length - 80));
      setReplayActive(true);
      setReplayPlaying(false);
    }
  };

  const openManualBacktestWindow = () => {
    window.open('/manual-backtest', '_blank', 'noopener,noreferrer');
  };

  const handleSendDailyReport = useCallback(async () => {
    if (sendingDailyReport) return;
    setSendingDailyReport(true);
    try {
      const res = await fetchWithTimeout('/api/reports/daily-24h/send', { method: 'POST' }, 8000);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      const ov = json?.report?.overall || {};
      const up = json?.report?.ai_lab?.upgrades_count ?? 0;
      const tpHits = ov.tp_hits ?? 0;
      const slHits = ov.sl_hits ?? 0;
      if (json?.telegram?.sent) {
        showToast(`📨 24h Report sent to Telegram (${tpHits} TP ✅ · ${slHits} SL ❌ · ${up} upgrades)`);
      } else {
        showToast(`📨 24h Report prepared & logged locally (${tpHits} TP · ${slHits} SL). Set Telegram keys in .env to push.`);
      }
      setNavDrawerOpen(false);
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to send 24h report');
    } finally {
      setSendingDailyReport(false);
    }
  }, [sendingDailyReport, showToast]);

  const scrollToLatestBar = () => {
    if (!chartRef.current) return;
    try {
      const ts = chartRef.current.timeScale();
      isUserScrolledLeftRef.current = false;
      scrollPositionRef.current = 0;
      ts.applyOptions({ shiftVisibleRangeOnNewBar: true });
      ts.scrollToRealTime();
      setIsScrolledAway(false);
    } catch {
      // ignore unmounted
    }
  };

  const border = dark ? '#2A2E39' : '#E5E7EB';
  const bgCanvas = dark ? '#131722' : '#FFFFFF';
  const bgPanel = dark ? '#1E222D' : '#FFFFFF';
  const bgSurface = dark ? '#2A2E39' : '#F9FAFB';
  const ink = dark ? '#D1D4DC' : '#0A0A0A';
  const muted = dark ? '#787B86' : '#6B7280';

  const latestBar =
    !replayActive &&
    liveBarHeader &&
    (displayedCandles.length === 0 || liveBarHeader.time >= displayedCandles[displayedCandles.length - 1].time)
      ? liveBarHeader
      : (displayedCandles[displayedCandles.length - 1] ?? null);
  const legendBar = hoveredCandle ?? latestBar;
  const legendChange = legendBar ? legendBar.close - legendBar.open : 0;
  const legendChangePct = legendBar && legendBar.open !== 0 ? (legendChange / legendBar.open) * 100 : 0;
  const spread = (ticker.best_ask ?? 0) - (ticker.best_bid ?? 0);

  const feat: LatestFeatures | undefined = replayActiveSignalsResp?.latest_features;
  const summary = replayActiveSignalsResp?.summary;
  const recentSignals = replayActiveSignalsResp?.signals ? [...replayActiveSignalsResp.signals].reverse().slice(0, 30) : [];

  const activeDetectors: { label: string; color: string; bg: string; border: string }[] = [];
  if (feat?.bull_sweep) activeDetectors.push({ label: 'BULL SWEEP', color: '#26A69A', bg: 'rgba(38,166,154,0.12)', border: 'rgba(38,166,154,0.4)' });
  if (feat?.bear_sweep) activeDetectors.push({ label: 'BEAR SWEEP', color: '#EF5350', bg: 'rgba(239,83,80,0.12)', border: 'rgba(239,83,80,0.4)' });
  if (feat?.bull_fvg) activeDetectors.push({ label: 'BULL FVG', color: '#26A69A', bg: 'rgba(38,166,154,0.12)', border: 'rgba(38,166,154,0.4)' });
  if (feat?.bear_fvg) activeDetectors.push({ label: 'BEAR FVG', color: '#EF5350', bg: 'rgba(239,83,80,0.12)', border: 'rgba(239,83,80,0.4)' });

  const formatIndicatorVal = (ind: ActiveIndicator): string => {
    const d = replayIndData[ind.id];
    if (!d) return '—';
    if (ind.id === 'whale_liquidity') {
      return String((d.status_label as string | undefined) || 'Balanced');
    }
    if (ind.id === 'bb') return `${fmt(lastFiniteVal(d.upper), 1)} / ${fmt(lastFiniteVal(d.lower), 1)}`;
    if (ind.id === 'kc') return `${fmt(lastFiniteVal(d.upper), 1)} / ${fmt(lastFiniteVal(d.lower), 1)}`;
    if (ind.id === 'supertrend') return `${fmt(lastFiniteVal(d.line), 2)}`;
    if (ind.id === 'ichimoku') return `${fmt(lastFiniteVal(d.tenkan), 1)} / ${fmt(lastFiniteVal(d.kijun), 1)}`;
    if (ind.id === 'vwap') return `${fmt(lastFiniteVal(d.vwap), 2)}`;
    if (ind.id === 'pivots') return `P ${fmt((d.latest as Record<string, number | null> | undefined)?.p, 2)}`;
    if (ind.id === 'vpvr') return `POC ${fmt(d.poc as number | null | undefined, 2)}`;
    if (ind.id === 'lux_trendlines') {
      const tl = d as unknown as LuxTrendlinesData;
      const u = tl.latest?.upper;
      const l = tl.latest?.lower;
      const brk = tl.latest?.last_break_side === 'BULL_BREAK' ? '· Bull B' : tl.latest?.last_break_side === 'BEAR_BREAK' ? '· Bear B' : '';
      return `${u ? fmt(u, 1) : '—'} / ${l ? fmt(l, 1) : '—'} ${brk}`.trim();
    }
    if (ind.id === 'lux_sessions') {
      const sd = d as unknown as LuxSessionsData;
      const activeNames = Object.values(sd.latest_sessions || {})
        .filter((s) => s.active)
        .map((s) => s.name);
      return activeNames.length > 0 ? activeNames.join(' + ') : 'IST Active';
    }
    if (ind.id === 'volume') return fmt(lastFiniteVal(d.volume), 0);
    if (ind.id === 'rsi') return fmt(lastFiniteVal(d.rsi), 1);
    if (ind.id === 'macd') return fmt(lastFiniteVal(d.macd), 2);
    if (ind.id === 'atr') return fmt(lastFiniteVal(d.atr), 2);
    if (ind.id === 'stoch_rsi') return fmt(lastFiniteVal(d.k), 1);
    if (ind.id === 'adx_dmi') return fmt(lastFiniteVal(d.adx), 1);
    if (ind.id === 'obv') return fmt(lastFiniteVal(d.obv), 0);
    if (ind.id === 'mfi') return fmt(lastFiniteVal(d.mfi), 1);
    if (ind.id === 'kalman_supertrend') return fmt(lastFiniteVal(d.line), 2);
    if (ind.id === 'wavetrend') return fmt(lastFiniteVal(d.wt1), 1);
    if (ind.id === 'squeeze_momentum') {
      const sqArr = Array.isArray(d.histogram)
        ? d.histogram
        : Array.isArray(d.momentum)
          ? d.momentum
          : Array.isArray(d.val)
            ? d.val
            : Array.isArray(d.hist)
              ? d.hist
              : d.values;
      const sqLatest = d.latest as { sqz_on?: boolean; squeeze_on?: boolean } | undefined;
      const sqOn = Boolean(sqLatest?.sqz_on ?? sqLatest?.squeeze_on);
      return `${fmt(lastFiniteVal(sqArr as (number | null)[] | undefined), 2)}${sqOn ? ' SQZ' : ''}`;
    }
    if (ind.id === 'orderflow_sr') {
      const absCnt = (d.latest as { absorption_count?: number } | undefined)?.absorption_count;
      return `${absCnt ?? 0} abs`;
    }
    if (ind.id === 'orb_hit_map') {
      const capped = (d.capped_targets as string[] | undefined) || [];
      return capped.length ? `Cap:${capped.join(',')}` : 'Valid';
    }
    if (ind.id === 'knn_grader') {
      const lat = d.latest as { grade?: number; win_pct?: number } | undefined;
      return lat?.grade != null ? `G${lat.grade} (${fmt(lat.win_pct, 0)}%)` : '—';
    }
    return fmt(lastFiniteVal(d.values), 2);
  };

  const toggleFullScreen = useCallback(() => {
    setIsFullscreen((prev) => {
      const next = !prev;
      if (typeof document !== 'undefined') {
        try {
          if (next && document.documentElement.requestFullscreen && !document.fullscreenElement) {
            document.documentElement.requestFullscreen().catch(() => {});
          } else if (!next && document.fullscreenElement && document.exitFullscreen) {
            document.exitFullscreen().catch(() => {});
          }
        } catch {
          /* ignore fullscreen API restriction */
        }
      }
      return next;
    });
  }, []);

  return (
    <div
      className={activeTab === 'workbench' ? 'h-screen w-screen overflow-hidden flex flex-col' : 'min-h-screen flex flex-col'}
      style={{ background: bgCanvas, color: ink }}
    >
      {/* ── NON-WORKBENCH COMPACT TOP HEADER (Secondary Lab Pages) ───────── */}
      {activeTab !== 'workbench' && (
        <header
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 16px',
            height: 46,
            borderBottom: `1px solid ${border}`,
            background: bgPanel,
            position: 'sticky',
            top: 0,
            zIndex: 100,
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, position: 'relative' }}>
            <button
              type="button"
              onClick={() => setNavDrawerOpen((o) => !o)}
              aria-label="Open Quant Hydra Workspace Menu"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 8,
                background: bgSurface,
                color: ink,
                border: `1px solid ${border}`,
                borderRadius: 6,
                padding: '4px 10px',
                cursor: 'pointer',
                fontWeight: 700,
                fontSize: 12,
              }}
            >
              <Menu size={15} />
              <HydraLogo size={20} dark={dark} />
              <span>Quant Hydra</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('workbench')}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                background: '#2962FF',
                color: '#FFFFFF',
                border: 'none',
                borderRadius: 6,
                padding: '5px 10px',
                fontSize: 11,
                fontWeight: 700,
                cursor: 'pointer',
              }}
            >
              <BarChart2 size={13} /> Back to Chart Workbench
            </button>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: muted }}>{symbol} · {resolution}</span>
            <button
              type="button"
              onClick={() => setTheme(dark ? 'light' : 'dark')}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 9px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}
            >
              {dark ? <Sun size={13} /> : <Moon size={13} />}
              {dark ? 'Light' : 'Dark'}
            </button>
          </div>
        </header>
      )}

      {/* ── MAIN BODY (Full-Viewport 100vw x 100vh in Workbench; Scrollable in Labs) ─ */}
      <main
        className={activeTab === 'workbench' ? 'flex-1 min-h-0 flex flex-col overflow-hidden' : undefined}
        style={activeTab === 'workbench' ? { width: '100%', padding: 0, margin: 0 } : { maxWidth: 1540, width: '100%', margin: '0 auto', padding: '16px 24px' }}
      >
        {/* Non-intrusive Floating Toast / Status Notification */}
        {(toastMsg || error) && (
          <div
            style={{
              position: 'fixed',
              top: 52,
              left: '50%',
              transform: 'translateX(-50%)',
              zIndex: 140,
              maxWidth: '90vw',
              background: error ? 'rgba(220,38,38,0.94)' : dark ? 'rgba(19,23,34,0.96)' : 'rgba(255,255,255,0.96)',
              color: error ? '#FFFFFF' : '#10B981',
              border: `1px solid ${error ? '#EF4444' : 'rgba(16,185,129,0.5)'}`,
              borderRadius: 8,
              padding: '7px 14px',
              fontSize: 11.5,
              fontFamily: 'JetBrains Mono, monospace',
              fontWeight: 700,
              boxShadow: '0 10px 30px rgba(0,0,0,0.35)',
              display: 'flex',
              alignItems: 'center',
              gap: 10,
            }}
          >
            <span>{error || toastMsg}</span>
            {error && (
              <button
                type="button"
                data-testid="api-retry-btn"
                onClick={() => void handleRetryConnection()}
                style={{ background: '#FFFFFF', color: '#DC2626', border: 'none', borderRadius: 4, padding: '2px 7px', fontSize: 10, fontWeight: 800, cursor: 'pointer' }}
              >
                Retry
              </button>
            )}
          </div>
        )}

        {/* ── TAB 1: PURE TRADINGVIEW FULL-VIEWPORT CHART WORKBENCH ─────────── */}
        {activeTab === 'workbench' && (
          <div
            className={
              isFullscreen
                ? `fixed inset-0 z-50 flex flex-col w-screen h-screen overflow-hidden ${dark ? 'bg-[#131722]' : 'bg-white'}`
                : 'flex-1 min-h-0 flex flex-col w-full h-full overflow-hidden relative'
            }
            style={{ background: bgPanel }}
          >
            {/* CoinGlass-Style Multi-Workspace Tab Bar Strip */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '0 8px',
                height: 32,
                flexShrink: 0,
                borderBottom: `1px solid ${border}`,
                background: dark ? '#0F131D' : '#F3F4F6',
                gap: 6,
                zIndex: 62,
                position: 'relative',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flex: '1 1 auto', minWidth: 0 }}>
                {/* 1. [≡] Quant Hydra Workspace Drawer Trigger */}
                <button
                  type="button"
                  onClick={() => setNavDrawerOpen((o) => !o)}
                  title="Quant Hydra Navigation & Workspace Menu"
                  aria-label="Workspace Menu"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    background: navDrawerOpen ? '#2962FF' : 'transparent',
                    color: navDrawerOpen ? '#FFFFFF' : ink,
                    border: `1px solid ${navDrawerOpen ? '#2962FF' : 'transparent'}`,
                    borderRadius: 5,
                    padding: '2px 7px',
                    fontSize: 11.5,
                    fontWeight: 700,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    flexShrink: 0,
                  }}
                >
                  <Menu size={14} />
                  <HydraLogo size={16} dark={dark} />
                  <span style={{ letterSpacing: '-0.02em' }}>Quant Hydra</span>
                </button>

                <div style={{ width: 1, height: 16, background: border, flexShrink: 0 }} />

                {/* Workspace Tabs Row */}
                <div
                  role="tablist"
                  aria-label="Chart Workspaces"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 3,
                    overflowX: 'auto',
                    minWidth: 0,
                    scrollbarWidth: 'none',
                  }}
                >
                  {multiWorkspaces.workspaces.map((ws) => {
                    const isActiveWs = ws.id === multiWorkspaces.activeWorkspaceId;
                    const isEditing = renamingWsId === ws.id;
                    return (
                      <div
                        key={ws.id}
                        role="tab"
                        aria-selected={isActiveWs}
                        onClick={() => {
                          if (!isEditing) handleSelectWorkspace(ws.id);
                        }}
                        onDoubleClick={(e) => {
                          e.stopPropagation();
                          setRenamingWsId(ws.id);
                          setRenameWsDraft(ws.name);
                        }}
                        title={`${ws.name} (${ws.symbol} · ${ws.resolution}) — Double-click to rename`}
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 6,
                          height: 26,
                          padding: '0 8px',
                          borderRadius: '5px 5px 0 0',
                          background: isActiveWs ? bgPanel : 'transparent',
                          color: isActiveWs ? ink : muted,
                          borderTop: isActiveWs ? '2px solid #2962FF' : '2px solid transparent',
                          borderLeft: isActiveWs ? `1px solid ${border}` : '1px solid transparent',
                          borderRight: isActiveWs ? `1px solid ${border}` : '1px solid transparent',
                          fontSize: 11,
                          fontWeight: isActiveWs ? 700 : 500,
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                          flexShrink: 0,
                          userSelect: 'none',
                        }}
                      >
                        {isEditing ? (
                          <input
                            aria-label="Rename Workspace"
                            autoFocus
                            value={renameWsDraft}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => setRenameWsDraft(e.target.value)}
                            onBlur={() => handleRenameWorkspace(ws.id, renameWsDraft)}
                            onKeyDown={(e) => {
                              e.stopPropagation();
                              if (e.key === 'Enter') handleRenameWorkspace(ws.id, renameWsDraft);
                              if (e.key === 'Escape') setRenamingWsId(null);
                            }}
                            style={{
                              width: 96,
                              background: bgSurface,
                              color: ink,
                              border: '1px solid #2962FF',
                              borderRadius: 4,
                              padding: '1px 5px',
                              fontSize: 11,
                              outline: 'none',
                            }}
                          />
                        ) : (
                          <span>{ws.name}</span>
                        )}
                        {multiWorkspaces.workspaces.length > 1 && !isEditing && (
                          <button
                            type="button"
                            aria-label={`Close ${ws.name}`}
                            title={`Close ${ws.name}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              handleCloseWorkspace(ws.id);
                            }}
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              background: 'transparent',
                              border: 'none',
                              color: muted,
                              padding: 1,
                              borderRadius: 3,
                              cursor: 'pointer',
                            }}
                          >
                            <X size={11} />
                          </button>
                        )}
                      </div>
                    );
                  })}

                  <button
                    type="button"
                    aria-label="Add Workspace"
                    title="Add Pure Price-Action Workspace"
                    onClick={handleAddWorkspace}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      width: 22,
                      height: 22,
                      borderRadius: 5,
                      border: `1px solid ${border}`,
                      background: bgSurface,
                      color: ink,
                      cursor: 'pointer',
                      flexShrink: 0,
                      marginLeft: 2,
                    }}
                  >
                    <Plus size={12} strokeWidth={2.2} />
                  </button>
                </div>
              </div>

              {/* Research Lab Quick Drawer Toggle + Stream Health Indicator */}
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                <button
                  type="button"
                  data-testid="open-research-lab-drawer"
                  onClick={() => setResearchDrawerOpen((o) => !o)}
                  title="Open Research Lab Rankings & Strategy Radar Drawer"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    padding: '2px 8px',
                    height: 22,
                    borderRadius: 5,
                    border: `1px solid ${researchDrawerOpen ? '#2962FF' : border}`,
                    background: researchDrawerOpen ? '#2962FF' : bgSurface,
                    color: researchDrawerOpen ? '#FFFFFF' : ink,
                    fontSize: 10.5,
                    fontWeight: 700,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <FlaskConical size={11.5} />
                  <span>Research Lab</span>
                </button>
              <button
                type="button"
                data-testid="live-feed-pill"
                disabled={manualReconnecting}
                onClick={() => void handleForceWsReconnectAndSync()}
                title={[
                  `Status: ${connStatus}${restBridgeActive ? ' (1s REST bridge active)' : ''}`,
                  `Last tick: ${lastTickTsMs ? fmtISTTimeWithSec(lastTickTsMs) : 'Awaiting tick'}${tickLatencyMs !== null ? ` · ${tickLatencyMs}ms` : ''}`,
                  wsDisconnectReason ? `Disconnect reason: ${wsDisconnectReason}` : null,
                  'Click to reset WebSocket & sync live candles',
                ]
                  .filter(Boolean)
                  .join('\n')}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                  fontSize: 10,
                  fontWeight: 700,
                  fontFamily: 'JetBrains Mono, monospace',
                  color: connStatus === 'LIVE' ? '#26A69A' : connStatus === 'OFFLINE' ? '#EF5350' : '#F59E0B',
                  background: 'transparent',
                  border: `1px solid ${connStatus === 'LIVE' ? 'rgba(38,166,154,0.28)' : connStatus === 'OFFLINE' ? 'rgba(239,83,80,0.35)' : 'rgba(245,158,11,0.38)'}`,
                  borderRadius: 5,
                  padding: '2px 6px',
                  height: 22,
                  cursor: manualReconnecting ? 'wait' : 'pointer',
                  flexShrink: 0,
                }}
              >
                <span
                  style={{
                    width: 6,
                    height: 6,
                    borderRadius: 99,
                    background: connStatus === 'LIVE' ? '#26A69A' : connStatus === 'OFFLINE' ? '#EF5350' : '#F59E0B',
                  }}
                />
                <span data-testid="live-feed-badge">
                  {manualReconnecting ? 'SYNC…' : connStatus}
                  {!manualReconnecting && connStatus === 'LIVE' && tickLatencyMs !== null ? ` · ${tickLatencyMs}ms` : ''}
                </span>
              </button>
              <button
                type="button"
                data-testid="system-shutdown-btn"
                title={shutdownArmed ? 'Click again to stop Quant Hydra background servers' : 'Stop Quant Hydra background servers'}
                onClick={() => {
                  if (!shutdownArmed) {
                    setShutdownArmed(true);
                    window.setTimeout(() => setShutdownArmed(false), 3500);
                    return;
                  }
                  setShutdownArmed(false);
                  fetchWithTimeout('/api/system/shutdown', { method: 'POST' }, 3000)
                    .then(() => {
                      setConnStatus('OFFLINE');
                      setWsConnected(false);
                      showToast('Quant Hydra background servers stopped cleanly.');
                    })
                    .catch(() => {
                      showToast('Shutdown signal sent to Quant Hydra servers.');
                    });
                }}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: shutdownArmed ? '2px 7px' : '2px 6px',
                  height: 22,
                  borderRadius: 5,
                  border: `1px solid ${shutdownArmed ? '#EF5350' : border}`,
                  background: shutdownArmed ? 'rgba(239, 83, 80, 0.22)' : bgSurface,
                  color: shutdownArmed ? '#EF5350' : muted,
                  fontSize: 10,
                  fontWeight: 700,
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                }}
              >
                <Power size={11} />
                {shutdownArmed && <span>Stop?</span>}
              </button>
              </div>
            </div>

            {/* Unified Minimalist TradingView Top Bar */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                padding: '4px 8px',
                minHeight: 38,
                flexShrink: 0,
                borderBottom: `1px solid ${border}`,
                background: bgPanel,
                gap: '4px 8px',
                zIndex: 60,
                position: 'relative',
              }}
            >
              {/* Left Minimalist Pills: Symbol Search, +, Timeframes, Candle Style, fx Indicators, Patterns, Hide All, Strategy, Brad Goh, Alert, Replay, Undo/Redo */}
              <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 4, flex: '1 1 auto', minWidth: 0 }}>
                {/* 2. Symbol Search Pill */}
                <button
                  type="button"
                  onClick={() => {
                    setSymbolQuery('');
                    setSymbolSearchOpen((o) => !o);
                  }}
                  title="Symbol Search (Switch Market)"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    background: symbolSearchOpen ? '#2962FF' : bgSurface,
                    color: symbolSearchOpen ? '#FFFFFF' : ink,
                    border: `1px solid ${symbolSearchOpen ? '#2962FF' : border}`,
                    borderRadius: 6,
                    padding: '4px 9px',
                    fontSize: 11.5,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <Search size={12} strokeWidth={2} />
                  <span>{symbol}</span>
                </button>

                {/* 3. '+' Quick Add & Collapsible Market Info Popover */}
                <div style={{ position: 'relative' }}>
                  <button
                    type="button"
                    onClick={() => setPlusMenuOpen((o) => !o)}
                    title="Market Info & Quick Overlays"
                    aria-label="Market Info and Quick Add"
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      width: 26,
                      height: 26,
                      borderRadius: 6,
                      background: plusMenuOpen ? '#2962FF' : bgSurface,
                      color: plusMenuOpen ? '#FFFFFF' : ink,
                      border: `1px solid ${plusMenuOpen ? '#2962FF' : border}`,
                      cursor: 'pointer',
                    }}
                  >
                    <Plus size={14} strokeWidth={2.2} />
                  </button>

                  {plusMenuOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        top: '115%',
                        width: 340,
                        maxWidth: 'calc(100vw - 24px)',
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 10,
                        boxShadow: '0 16px 40px rgba(0,0,0,0.42)',
                        zIndex: 95,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <button
                          type="button"
                          onClick={() => setMarketInfoExpanded((e) => !e)}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 6, background: 'transparent', border: 'none', color: ink, fontSize: 11.5, fontWeight: 800, cursor: 'pointer', padding: 0 }}
                        >
                          <Info size={13} style={{ color: '#2962FF' }} />
                          <span>Market Info ({symbol})</span>
                          <ChevronDown size={12} style={{ transform: marketInfoExpanded ? 'none' : 'rotate(-90deg)' }} />
                        </button>
                        <button type="button" onClick={() => setPlusMenuOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                          <X size={13} />
                        </button>
                      </div>

                      {marketInfoExpanded && (
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 6 }}>
                          {[
                            { label: 'Mark Price', val: loading ? '…' : `$${fmtPrice(ticker.mark_price, symbol)}`, sub: `Spot $${fmtPrice(ticker.spot_price, symbol)}` },
                            { label: 'Bid / Ask', val: loading ? '…' : `${fmtPrice(ticker.best_bid, symbol)} / ${fmtPrice(ticker.best_ask, symbol)}`, sub: `Spread ${fmt(spread, getSymbolDecimals(symbol))}` },
                            { label: 'Open Interest', val: loading ? '…' : fmt(ticker.open_interest, 0), sub: 'Contracts' },
                            { label: 'Funding (8h)', val: loading ? '…' : fmtPct(ticker.funding_rate), color: (ticker.funding_rate ?? 0) >= 0 ? '#26A69A' : '#EF5350', sub: 'Perpetual' },
                            { label: '24h Volume', val: loading ? '…' : fmt(ticker.volume_24h ?? ticker.volume, 0), sub: 'USD Turnover' },
                            { label: 'Regime', val: loading ? '…' : regime, color: regime === 'Uptrend' ? '#26A69A' : regime === 'Downtrend' ? '#EF5350' : muted, sub: regimeAdx !== null ? `ADX ${fmt(regimeAdx, 1)}` : 'Trend' },
                          ].map((c) => (
                            <div key={c.label} style={{ background: bgSurface, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px' }}>
                              <div style={{ fontSize: 9.5, fontWeight: 700, textTransform: 'uppercase', color: muted }}>{c.label}</div>
                              <div style={{ fontSize: 12, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: c.color || ink, marginTop: 2 }}>{c.val}</div>
                              <div style={{ fontSize: 9.5, color: muted }}>{c.sub}</div>
                            </div>
                          ))}
                        </div>
                      )}

                      <div style={{ borderTop: `1px solid ${border}`, paddingTop: 7, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11 }}>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                          <span>TimesFM 2.5 Range Cone (P10-P90)</span>
                          <input type="checkbox" checked={showTimesfmCone} onChange={(e) => setShowTimesfmCone(e.target.checked)} />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                          <span>Fair Value Gaps (FVG)</span>
                          <input type="checkbox" checked={fvgVisible} onChange={(e) => { setFvgAdded(true); setFvgVisible(e.target.checked); }} />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                          <span>Strategy Overlays ({activeStrategy})</span>
                          <input type="checkbox" checked={stratVisible} onChange={(e) => setStratVisible(e.target.checked)} />
                        </label>
                      </div>
                    </div>
                  )}
                </div>

                <div style={{ width: 1, height: 18, background: border, margin: '0 2px' }} />

                {/* 4. Timeframes */}
                <div style={{ display: 'flex', gap: 1 }}>
                  {TIMEFRAMES.map((tf) => {
                    const active = resolution === tf.value;
                    return (
                      <button
                        key={tf.value}
                        onClick={() => setResolution(tf.value)}
                        style={{
                          padding: '4px 6px',
                          borderRadius: 5,
                          border: 'none',
                          fontSize: 11,
                          fontWeight: 600,
                          fontFamily: 'JetBrains Mono, monospace',
                          cursor: 'pointer',
                          background: active ? '#2962FF' : 'transparent',
                          color: active ? '#FFFFFF' : muted,
                        }}
                      >
                        {tf.label}
                      </button>
                    );
                  })}
                </div>

                <div style={{ width: 1, height: 18, background: border, margin: '0 2px' }} />

                {/* 5. Candle Style Dropdown Pill */}
                <div style={{ position: 'relative' }}>
                  <button
                    type="button"
                    onClick={() => setCandleStyleOpen((o) => !o)}
                    title={`Candle Style: ${chartStyle}`}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      background: candleStyleOpen ? '#2962FF' : bgSurface,
                      color: candleStyleOpen ? '#FFFFFF' : ink,
                      border: `1px solid ${candleStyleOpen ? '#2962FF' : border}`,
                      borderRadius: 6,
                      padding: '4px 7px',
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: 'pointer',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    <BarChart2 size={13} strokeWidth={1.75} />
                    <ChevronDown size={10} />
                  </button>
                  {candleStyleOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        top: '115%',
                        width: 145,
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 5,
                        boxShadow: '0 12px 28px rgba(0,0,0,0.35)',
                        zIndex: 90,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 2,
                      }}
                    >
                      {([
                        { id: 'candles', label: 'Candles' },
                        { id: 'hollow', label: 'Hollow Candles' },
                        { id: 'line', label: 'Line' },
                        { id: 'area', label: 'Area' },
                      ] as const).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => {
                            setChartStyle(opt.id);
                            setCandleStyleOpen(false);
                          }}
                          style={{
                            padding: '6px 8px',
                            borderRadius: 5,
                            border: 'none',
                            textAlign: 'left',
                            fontSize: 11,
                            fontWeight: chartStyle === opt.id ? 700 : 500,
                            background: chartStyle === opt.id ? 'rgba(41,98,255,0.16)' : 'transparent',
                            color: chartStyle === opt.id ? '#2962FF' : ink,
                            cursor: 'pointer',
                          }}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* 6. fx Indicators Modal Button */}
                <button
                  type="button"
                  onClick={() => setIndModalOpen(true)}
                  title="Indicators & Strategies (fx)"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    background: indModalOpen ? '#2962FF' : bgSurface,
                    color: indModalOpen ? '#FFFFFF' : ink,
                    border: `1px solid ${indModalOpen ? '#2962FF' : border}`,
                    borderRadius: 6,
                    padding: '4px 8px',
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <IndicatorsFxIcon size={14} /> Indicators
                </button>

                {/* 7. Patterns Dropdown */}
                <div style={{ position: 'relative' }}>
                  <button
                    type="button"
                    onClick={() => setPatternsOpen((o) => !o)}
                    title="Candlestick Patterns"
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      background: patternsEnabled ? 'rgba(41,98,255,0.16)' : bgSurface,
                      color: patternsEnabled ? '#2962FF' : ink,
                      border: `1px solid ${patternsEnabled ? 'rgba(41,98,255,0.45)' : border}`,
                      borderRadius: 6,
                      padding: '4px 8px',
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: 'pointer',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    <CandlePatternsIcon size={14} /> Patterns
                    <ChevronDown size={10} />
                  </button>
                  {patternsOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        top: '112%',
                        left: 0,
                        width: 315,
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 12,
                        boxShadow: '0 14px 36px rgba(0,0,0,0.4)',
                        zIndex: 80,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                        fontSize: 12,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 700, cursor: 'pointer' }}>
                          <input type="checkbox" checked={patternsEnabled} onChange={(e) => setPatternsEnabled(e.target.checked)} />
                          Show Candlestick Patterns
                        </label>
                        <button type="button" onClick={() => setPatternsOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                          <X size={14} />
                        </button>
                      </div>

                      <div style={{ padding: '7px 9px', borderRadius: 6, background: bgSurface, border: `1px solid ${border}`, display: 'flex', flexDirection: 'column', gap: 5 }}>
                        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', cursor: 'pointer', fontSize: 11, fontWeight: 700 }}>
                          <span>Confluence-Zone Only (Decluttered)</span>
                          <input type="checkbox" checked={patternsZoneOnly} onChange={(e) => setPatternsZoneOnly(e.target.checked)} />
                        </label>
                        <div style={{ fontSize: 9.5, color: muted }}>
                          Hides raw tags outside ≥3 Confluence, FVG, S/D, or RP zones
                        </div>
                        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', cursor: 'pointer', fontSize: 11, fontWeight: 700, marginTop: 2 }}>
                          <span>High-Confluence Filter (Level / EMA200 + Vol)</span>
                          <input type="checkbox" checked={patternsHighConfluence} onChange={(e) => setPatternsHighConfluence(e.target.checked)} />
                        </label>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 10, color: muted }}>
                          <span>Min Relative Volume:</span>
                          <select
                            value={patternsMinVol}
                            onChange={(e) => setPatternsMinVol(Number(e.target.value))}
                            style={{ background: bgPanel, color: ink, border: `1px solid ${border}`, borderRadius: 4, padding: '2px 5px', fontSize: 10 }}
                          >
                            <option value={1.0}>1.0x</option>
                            <option value={1.2}>1.2x (Default)</option>
                            <option value={1.5}>1.5x (Strict)</option>
                          </select>
                        </div>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 10, color: muted }}>
                        <span>Select patterns ({patternsSelected.length === 0 ? 'All Active' : `${patternsSelected.length} selected`}):</span>
                        {patternsSelected.length > 0 && (
                          <button type="button" onClick={() => setPatternsSelected([])} style={{ background: 'transparent', border: 'none', color: '#2962FF', fontSize: 10, fontWeight: 700, cursor: 'pointer' }}>
                            Reset All
                          </button>
                        )}
                      </div>

                      <div style={{ maxHeight: 210, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
                        {(patternsData?.catalog || []).map((pat) => {
                          const stat = patternsData?.pattern_stats?.[pat.id];
                          const checked = patternsSelected.length === 0 || patternsSelected.includes(pat.id);
                          return (
                            <label
                              key={pat.id}
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'space-between',
                                padding: '3px 6px',
                                borderRadius: 4,
                                background: checked ? 'rgba(41,98,255,0.08)' : 'transparent',
                                cursor: 'pointer',
                                fontSize: 11,
                              }}
                            >
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => {
                                    const allIds = (patternsData?.catalog || []).map((c) => c.id);
                                    setPatternsSelected((prev) => {
                                      const base = prev.length === 0 ? allIds : prev;
                                      const next = base.includes(pat.id) ? base.filter((x) => x !== pat.id) : [...base, pat.id];
                                      return next.length === allIds.length ? [] : next;
                                    });
                                  }}
                                />
                                <span style={{ fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: pat.bias === 'BULLISH' ? '#26A69A' : pat.bias === 'BEARISH' ? '#EF5350' : '#FF9800' }}>
                                  {pat.code}
                                </span>
                                <span>{pat.name}</span>
                              </span>
                              <span style={{ fontSize: 10, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                                {stat ? `${patternsHighConfluence ? stat.high_confluence_count : stat.raw_count}x · ${stat.win_rate_5bar_pct !== null ? `${stat.win_rate_5bar_pct}%` : '—'}` : ''}
                              </span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>

                {/* 7a. Prominent Hide All Overlays Toggle Button (Alt+H) */}
                <button
                  type="button"
                  aria-label="Hide All Overlays"
                  aria-pressed={hideAllOverlays}
                  onClick={() => setHideAllOverlays((h) => !h)}
                  title={hideAllOverlays ? 'Show All Chart Overlays (Alt+H)' : 'Hide All Chart Overlays — Clean Candlesticks Only (Alt+H)'}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    background: hideAllOverlays ? '#EF5350' : bgSurface,
                    color: hideAllOverlays ? '#FFFFFF' : ink,
                    border: `1px solid ${hideAllOverlays ? '#EF5350' : border}`,
                    borderRadius: 6,
                    padding: '4px 8px',
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    flexShrink: 0,
                  }}
                >
                  {hideAllOverlays ? <EyeOff size={13} strokeWidth={2} /> : <Eye size={13} strokeWidth={1.85} />}
                  <span>Hide All</span>
                </button>

                {/* 7b. Active Strategy Selector Pill (Top Header Bar) */}
                {(() => {
                  const adaptiveInfo = replayActiveSignalsResp?.adaptive_concept || replayConfluenceRadar?.adaptive_concept;
                  const adaptivePct = adaptiveInfo?.available ? Math.round(Number(adaptiveInfo.best_score_pct || 0)) : null;
                  const adaptiveReady = Boolean(adaptiveInfo?.adaptive_ready);
                  const stratActive = activeStrategy !== 'none' && stratVisible && !hideAllOverlays;
                  return (
                    <div
                      title={
                        adaptivePct !== null
                          ? `Active Strategy · Adaptive Concept Alignment: ${adaptivePct}% (${adaptiveReady ? 'Execution Ready >=72%' : 'Watch <72%'})`
                          : 'Switch active chart trading strategy'
                      }
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 5,
                        background: bgSurface,
                        border: `1px solid ${stratActive ? 'rgba(38,166,154,0.55)' : border}`,
                        borderRadius: 6,
                        padding: '2px 7px',
                        flexShrink: 0,
                      }}
                    >
                      <span
                        style={{
                          width: 6,
                          height: 6,
                          borderRadius: 99,
                          background: stratActive ? '#26A69A' : muted,
                          flexShrink: 0,
                        }}
                      />
                      <select
                        aria-label="Top Bar Strategy Selector"
                        value={activeStrategy}
                        onChange={(e) => setActiveStrategy(e.target.value as StrategyId)}
                        style={{
                          background: 'transparent',
                          color: ink,
                          border: 'none',
                          outline: 'none',
                          fontSize: 11,
                          fontWeight: 700,
                          fontFamily: 'JetBrains Mono, monospace',
                          cursor: 'pointer',
                          paddingRight: 2,
                          maxWidth: 165,
                        }}
                      >
                        <option style={{ background: bgPanel, color: ink }} value="rp-strategy">RP &amp; ORB Sweep</option>
                        <option style={{ background: bgPanel, color: ink }} value="qhs-strategy">QHS Strategy (TL + FVG)</option>
                        <option style={{ background: bgPanel, color: ink }} value="brad-goh-market-structure">Brad Goh Structure</option>
                        <option style={{ background: bgPanel, color: ink }} value="crt-strategy">Candle Range Theory (CRT)</option>
                        <option style={{ background: bgPanel, color: ink }} value="session-orb">Session ORB (15m)</option>
                        <option style={{ background: bgPanel, color: ink }} value="retracement_finder">Retracement Finder</option>
                        <option style={{ background: bgPanel, color: ink }} value="whale-bank-liquidity">Whale &amp; Bank Liquidity</option>
                        <option style={{ background: bgPanel, color: ink }} value="all">All Surviving</option>
                        <option style={{ background: bgPanel, color: ink }} value="none">Strategy Off</option>
                      </select>
                      {activeStrategy === 'qhs-strategy' && (
                        <select
                          data-testid="qhs-slope-select"
                          aria-label="QHS Slope Mode"
                          value={qhsSlopeMode}
                          onChange={(e) => setQhsSlopeMode(e.target.value as QhsSlopeMode)}
                          title="QHS LuxAlgo Trendline slope calculation mode"
                          style={{
                            background: 'transparent',
                            color: '#22D3EE',
                            border: 'none',
                            borderLeft: `1px solid ${border}`,
                            paddingLeft: 5,
                            outline: 'none',
                            fontSize: 10,
                            fontWeight: 700,
                            fontFamily: 'JetBrains Mono, monospace',
                            cursor: 'pointer',
                          }}
                        >
                          <option style={{ background: bgPanel, color: ink }} value="ATR">ATR</option>
                          <option style={{ background: bgPanel, color: ink }} value="Stdev">Stdev</option>
                          <option style={{ background: bgPanel, color: ink }} value="Linreg">Linreg</option>
                        </select>
                      )}
                      {adaptivePct !== null && (
                        <span
                          style={{
                            fontSize: 9.5,
                            fontWeight: 800,
                            fontFamily: 'JetBrains Mono, monospace',
                            color: adaptiveReady ? '#26A69A' : '#F59E0B',
                            borderLeft: `1px solid ${border}`,
                            paddingLeft: 5,
                          }}
                        >
                          {adaptivePct}%
                        </span>
                      )}
                    </div>
                  );
                })()}

                {/* 7c. Dedicated Brad Goh Multi-Module Suite Toggle Menu */}
                {(() => {
                  const enabledCount = (Object.keys(bradGohSuite) as BradGohSuiteKey[]).filter((k) => Boolean(bradGohSuite[k])).length;
                  return (
                    <div style={{ position: 'relative', flexShrink: 0 }}>
                      <button
                        type="button"
                        aria-label="Brad Goh Suite Menu"
                        onClick={() => {
                          setBradGohMenuOpen((o) => !o);
                          setPatternsOpen(false);
                          setNewsOpen(false);
                          setSettingsOpen(false);
                        }}
                        title="Toggle individual Brad Goh Suite concepts (CRT, External/Internal MS, M5 Shift, Liquidity Cascade, DLC, 3-Rule OBs)"
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 5,
                          background: bradGohMenuOpen || enabledCount > 0 ? 'rgba(41,98,255,0.14)' : bgSurface,
                          color: bradGohMenuOpen || enabledCount > 0 ? '#60A5FA' : ink,
                          border: `1px solid ${bradGohMenuOpen || enabledCount > 0 ? '#2962FF' : border}`,
                          borderRadius: 6,
                          padding: '4px 8px',
                          fontSize: 11,
                          fontWeight: 700,
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        <Layers size={13} />
                        <span>Brad Goh</span>
                        <span
                          style={{
                            fontFamily: 'JetBrains Mono, monospace',
                            fontSize: 9.5,
                            padding: '0 4px',
                            borderRadius: 4,
                            background: enabledCount > 0 ? 'rgba(41,98,255,0.22)' : 'rgba(120,123,134,0.2)',
                          }}
                        >
                          {enabledCount}/6
                        </span>
                        <ChevronDown size={11} />
                      </button>

                      {bradGohMenuOpen && (
                        <div
                          style={{
                            position: 'absolute',
                            top: 34,
                            left: 0,
                            zIndex: 96,
                            width: 340,
                            background: bgPanel,
                            border: `1px solid ${border}`,
                            borderRadius: 8,
                            boxShadow: '0 14px 36px rgba(0,0,0,0.45)',
                            padding: 12,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 8,
                            fontSize: 11,
                          }}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span style={{ fontWeight: 800, color: '#60A5FA', letterSpacing: '0.03em' }}>
                              BRAD GOH SUITE ({enabledCount}/6)
                            </span>
                            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                              <button
                                type="button"
                                onClick={() =>
                                  setBradGohSuite({
                                    crt: true,
                                    market_structure: true,
                                    market_shift_scalper: true,
                                    liquidity_targeting: true,
                                    dlc_mechanical: true,
                                    order_blocks_pd: true,
                                  })
                                }
                                style={{
                                  background: 'rgba(38,166,154,0.16)',
                                  color: '#26A69A',
                                  border: '1px solid rgba(38,166,154,0.45)',
                                  borderRadius: 4,
                                  padding: '2px 6px',
                                  fontSize: 9.5,
                                  fontWeight: 700,
                                  cursor: 'pointer',
                                }}
                              >
                                Select All
                              </button>
                              <button
                                type="button"
                                onClick={() =>
                                  setBradGohSuite({
                                    crt: false,
                                    market_structure: false,
                                    market_shift_scalper: false,
                                    liquidity_targeting: false,
                                    dlc_mechanical: false,
                                    order_blocks_pd: false,
                                  })
                                }
                                style={{
                                  background: 'rgba(239,83,80,0.14)',
                                  color: '#EF5350',
                                  border: '1px solid rgba(239,83,80,0.4)',
                                  borderRadius: 4,
                                  padding: '2px 6px',
                                  fontSize: 9.5,
                                  fontWeight: 700,
                                  cursor: 'pointer',
                                }}
                              >
                                Deselect All
                              </button>
                              <button
                                type="button"
                                onClick={() => setBradGohMenuOpen(false)}
                                style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', paddingLeft: 2 }}
                              >
                                <X size={13} />
                              </button>
                            </div>
                          </div>

                          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                            {BRAD_GOH_SUITE_OPTIONS.map((opt) => {
                              const checked = Boolean(bradGohSuite[opt.key]);
                              return (
                                <label
                                  key={opt.key}
                                  style={{
                                    display: 'flex',
                                    justifyContent: 'space-between',
                                    alignItems: 'center',
                                    gap: 8,
                                    padding: '6px 8px',
                                    borderRadius: 6,
                                    background: checked ? 'rgba(41,98,255,0.10)' : bgSurface,
                                    border: `1px solid ${checked ? 'rgba(41,98,255,0.4)' : border}`,
                                    cursor: 'pointer',
                                  }}
                                >
                                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 11, fontWeight: checked ? 700 : 500, color: ink }}>
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={(e) => {
                                        const val = e.target.checked;
                                        setBradGohSuite((prev) => ({ ...prev, [opt.key]: val }));
                                      }}
                                    />
                                    <span>{opt.label}</span>
                                  </span>
                                  <span
                                    style={{
                                      fontFamily: 'JetBrains Mono, monospace',
                                      fontSize: 9,
                                      fontWeight: 700,
                                      padding: '1px 5px',
                                      borderRadius: 4,
                                      background: checked ? 'rgba(41,98,255,0.22)' : 'rgba(120,123,134,0.16)',
                                      color: checked ? '#60A5FA' : muted,
                                      flexShrink: 0,
                                    }}
                                  >
                                    {opt.badge}
                                  </span>
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })()}

                {/* 8. Alert (Clock-With-Plus Icon) Button */}
                <button
                  type="button"
                  onClick={() => openAlertModalAt(ticker.mark_price ?? candles[candles.length - 1]?.close ?? null, 'CROSSING')}
                  title="Create Price or Indicator Alert"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    background: alertModalOpen ? '#FF9800' : bgSurface,
                    color: alertModalOpen ? '#FFFFFF' : ink,
                    border: `1px solid ${alertModalOpen ? '#FF9800' : border}`,
                    borderRadius: 6,
                    padding: '4px 8px',
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <AlarmClockPlus size={14} strokeWidth={1.85} />
                  <span>Alert</span>
                  {alerts.filter((a) => !a.triggered && a.active !== false && a.symbol === symbol).length > 0 && (
                    <span style={{ fontSize: 9.5, fontWeight: 800, padding: '0 4px', borderRadius: 99, background: '#FF9800', color: '#FFFFFF' }}>
                      {alerts.filter((a) => !a.triggered && a.active !== false && a.symbol === symbol).length}
                    </span>
                  )}
                </button>

                {/* 9. Bar Replay Toggle */}
                <button
                  onClick={toggleReplay}
                  title="Bar Replay"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    background: replayActive ? '#2563EB' : bgSurface,
                    color: replayActive ? '#FFFFFF' : ink,
                    border: `1px solid ${replayActive ? '#2563EB' : border}`,
                    borderRadius: 6,
                    padding: '4px 8px',
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <Play size={12} strokeWidth={1.75} /> Replay
                </button>

                {/* 10. Undo / Redo */}
                <button onClick={undoDrawing} disabled={drawings.length === 0} title="Undo Drawing (Ctrl+Z)" style={{ display: 'inline-flex', alignItems: 'center', background: bgSurface, color: drawings.length ? ink : muted, border: `1px solid ${border}`, borderRadius: 5, padding: '4px 7px', cursor: drawings.length ? 'pointer' : 'not-allowed' }}>
                  <RotateCcw size={13} strokeWidth={1.75} />
                </button>
                <button onClick={redoDrawing} disabled={redoStack.length === 0} title="Redo Drawing (Ctrl+Y)" style={{ display: 'inline-flex', alignItems: 'center', background: bgSurface, color: redoStack.length ? ink : muted, border: `1px solid ${border}`, borderRadius: 5, padding: '4px 7px', cursor: redoStack.length ? 'pointer' : 'not-allowed' }}>
                  <RotateCw size={13} strokeWidth={1.75} />
                </button>
              </div>

              {/* Right Minimalist Pills: News Pill, Snapshot, Settings, Fullscreen */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexShrink: 0, marginLeft: 'auto' }}>
                {/* 11. Forex Factory Red Folder News Alert Pill */}
                <div style={{ position: 'relative' }}>
                  {(() => {
                    const nextEv = newsData?.active_danger_event || newsData?.next_event || null;
                    const mins = nextEv ? Number(nextEv.minutes_until) : null;
                    const isUrgent = Boolean(newsData?.is_danger_window || (mins !== null && mins >= -15 && mins < 30));
                    const isSoon = Boolean(!isUrgent && mins !== null && mins >= 0 && mins <= 120);
                    let pillText = 'No Red News < 2h';
                    if (newsData?.is_danger_window && nextEv) {
                      pillText = `🔴 RED FOLDER NOW: ${nextEv.currency} ${nextEv.title.slice(0, 16)}`;
                    } else if (isUrgent && nextEv && mins !== null) {
                      pillText = `🔴 RED FOLDER in ${Math.max(0, Math.round(mins))}m: ${nextEv.currency} ${nextEv.title.slice(0, 16)}`;
                    } else if (isSoon && nextEv && mins !== null) {
                      pillText = `🔴 ${nextEv.currency} ${nextEv.title.slice(0, 14)} in ${Math.round(mins)}m`;
                    }
                    const pillBg = isUrgent
                      ? 'rgba(220, 38, 38, 0.20)'
                      : isSoon
                      ? 'rgba(245, 158, 11, 0.16)'
                      : dark
                      ? 'rgba(38, 166, 154, 0.14)'
                      : 'rgba(5, 150, 105, 0.10)';
                    const pillBorder = isUrgent
                      ? 'rgba(239, 83, 80, 0.7)'
                      : isSoon
                      ? 'rgba(245, 158, 11, 0.5)'
                      : 'rgba(38, 166, 154, 0.42)';
                    const pillColor = isUrgent
                      ? '#EF5350'
                      : isSoon
                      ? '#F59E0B'
                      : dark
                      ? '#26A69A'
                      : '#059669';

                    return (
                      <button
                        type="button"
                        onClick={(e) => {
                          const rect = e.currentTarget.getBoundingClientRect();
                          setNewsAlignLeft(rect.left < window.innerWidth / 2);
                          setNewsOpen((o) => !o);
                        }}
                        className={isUrgent ? 'qh-news-pulse' : undefined}
                        title="Forex Factory High-Impact ('Red Folder') Calendar (IST)"
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 5,
                          background: pillBg,
                          color: pillColor,
                          border: `1px solid ${pillBorder}`,
                          borderRadius: 6,
                          padding: '5px 9px',
                          fontSize: 10.5,
                          fontWeight: 700,
                          fontFamily: 'JetBrains Mono, monospace',
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        <span>{pillText}</span>
                        <ChevronDown size={11} />
                      </button>
                    );
                  })()}

                  {newsOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        ...(newsAlignLeft ? { left: 0 } : { right: 0 }),
                        top: '115%',
                        width: 345,
                        maxWidth: 'calc(100vw - 24px)',
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 10,
                        boxShadow: '0 14px 36px rgba(0,0,0,0.38)',
                        zIndex: 85,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                        fontSize: 11,
                        fontFamily: 'JetBrains Mono, monospace',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ fontWeight: 800, color: '#EF5350' }}>
                          🔴 RED FOLDER CALENDAR (IST)
                        </span>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <span style={{ fontSize: 9, color: muted }}>{newsData?.source_status || 'LOADING'}</span>
                          <button type="button" onClick={() => setNewsOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                            <X size={13} />
                          </button>
                        </div>
                      </div>

                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, padding: '6px 8px', borderRadius: 6, background: bgSurface, border: `1px solid ${border}` }}>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 10, cursor: 'pointer' }}>
                          <span>Show Red News Lines on Chart</span>
                          <input type="checkbox" checked={showNewsMarkers} onChange={(e) => setShowNewsMarkers(e.target.checked)} />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 10, cursor: 'pointer' }}>
                          <span>Include EUR / GBP / JPY alongside USD</span>
                          <input type="checkbox" checked={newsIncludeMajor} onChange={(e) => setNewsIncludeMajor(e.target.checked)} />
                        </label>
                      </div>

                      <div style={{ maxHeight: 230, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 5 }}>
                        {(newsData?.week_events || []).length === 0 ? (
                          <div style={{ fontSize: 10.5, color: muted, padding: '8px 4px', textAlign: 'center' }}>
                            No high-impact events loaded for selected currencies this week.
                          </div>
                        ) : (
                          (newsData?.week_events || []).map((ev) => {
                            const mins = Number(ev.minutes_until);
                            const relText = ev.is_danger_window
                              ? '±15m DANGER'
                              : mins > 0
                              ? mins >= 60
                                ? `in ${Math.floor(mins / 60)}h ${Math.round(mins % 60)}m`
                                : `in ${Math.round(mins)}m`
                              : `${Math.abs(Math.round(mins))}m ago`;
                            return (
                              <div
                                key={ev.id}
                                style={{
                                  padding: '6px 8px',
                                  borderRadius: 6,
                                  background: ev.is_danger_window ? 'rgba(239,83,80,0.14)' : bgSurface,
                                  border: `1px solid ${ev.is_danger_window ? '#EF5350' : border}`,
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 2,
                                }}
                              >
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                                  <span style={{ fontWeight: 700, color: ink }}>
                                    <span style={{ color: '#EF5350', marginRight: 5 }}>[{ev.currency}]</span>
                                    {ev.title}
                                  </span>
                                  <span style={{ fontSize: 9, fontWeight: 700, color: ev.is_danger_window ? '#EF5350' : mins > 0 ? '#26A69A' : muted, flexShrink: 0 }}>
                                    {relText}
                                  </span>
                                </div>
                                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9.5, color: muted }}>
                                  <span>{ev.ist_day} · {ev.ist_time_label}</span>
                                  <span>
                                    {ev.forecast ? `Fcst ${ev.forecast}` : ''}
                                    {ev.forecast && ev.previous ? ' · ' : ''}
                                    {ev.previous ? `Prev ${ev.previous}` : ''}
                                  </span>
                                </div>
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* 12. PNG Snapshot Split-Menu */}
                <div style={{ position: 'relative' }}>
                  <button
                    onClick={() => setSnapMenuOpen((o) => !o)}
                    title="Snapshot Image Menu"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '4px 8px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}
                  >
                    <Camera size={13} strokeWidth={1.75} />
                    <ChevronDown size={10} strokeWidth={1.75} />
                  </button>
                  {snapMenuOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        right: 0,
                        top: '115%',
                        width: 215,
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 6,
                        boxShadow: '0 12px 28px rgba(0,0,0,0.2)',
                        zIndex: 75,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      <button
                        onClick={downloadSnapshot}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '7px 10px', borderRadius: 5, border: 'none', background: 'transparent', color: ink, fontSize: 12, fontWeight: 500, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <Download size={14} strokeWidth={1.75} /> Download Image (.png)
                      </button>
                      <button
                        onClick={copySnapshotToClipboard}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '7px 10px', borderRadius: 5, border: 'none', background: 'transparent', color: ink, fontSize: 12, fontWeight: 500, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <Clipboard size={14} strokeWidth={1.75} /> Copy Image to Clipboard
                      </button>
                    </div>
                  )}
                </div>

                {/* 13. Chart & Strategy Settings Popover */}
                <div style={{ position: 'relative' }}>
                  <button
                    type="button"
                    onClick={() => setSettingsOpen((o) => !o)}
                    title="Chart & Strategy Settings"
                    aria-label="Chart Settings"
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      background: settingsOpen ? '#2962FF' : bgSurface,
                      color: settingsOpen ? '#FFFFFF' : ink,
                      border: `1px solid ${settingsOpen ? '#2962FF' : border}`,
                      borderRadius: 6,
                      padding: '4px 8px',
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: 'pointer',
                    }}
                  >
                    <Settings size={13} strokeWidth={1.85} />
                  </button>

                  {settingsOpen && (
                    <div
                      style={{
                        position: 'absolute',
                        right: 0,
                        top: '115%',
                        width: 280,
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 12,
                        boxShadow: '0 16px 40px rgba(0,0,0,0.42)',
                        zIndex: 95,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 9,
                        fontSize: 11.5,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ fontWeight: 800 }}>Chart Settings</span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 10, fontFamily: 'JetBrains Mono, monospace', color: connStatus === 'LIVE' || wsConnected ? '#059669' : connStatus === 'OFFLINE' ? '#DC2626' : '#D97706', fontWeight: 700 }}>
                          {connStatus === 'LIVE' || wsConnected ? 'LIVE · WS' : connStatus}
                          {connStatus === 'OFFLINE' && (
                            <button
                              type="button"
                              onClick={() => void handleRetryConnection()}
                              style={{ display: 'inline-flex', alignItems: 'center', gap: 3, padding: '1px 6px', borderRadius: 99, border: '1px solid rgba(220,38,38,0.45)', background: 'transparent', color: '#DC2626', fontSize: 9.5, cursor: 'pointer' }}
                            >
                              <RefreshCw size={9} /> Retry
                            </button>
                          )}
                        </span>
                      </div>

                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <span style={{ fontSize: 10, color: muted, fontWeight: 700 }}>STRATEGY OVERLAY</span>
                        <select
                          value={activeStrategy}
                          onChange={(e) => setActiveStrategy(e.target.value as StrategyId)}
                          style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}
                        >
                          <option value="rp-strategy">RP &amp; ORB Sweep</option>
                          <option value="qhs-strategy">QHS Strategy (TL + FVG)</option>
                          <option value="brad-goh-market-structure">Brad Goh Structure</option>
                          <option value="crt-strategy">Candle Range Theory (CRT)</option>
                          <option value="session-orb">Session ORB (15m)</option>
                          <option value="retracement_finder">Retracement Finder</option>
                          <option value="whale-bank-liquidity">Whale &amp; Bank Liquidity</option>
                          <option value="all">All Surviving</option>
                          <option value="none">Off</option>
                        </select>
                      </div>

                      {activeStrategy === 'qhs-strategy' && (
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontSize: 10, color: muted, fontWeight: 700 }}>QHS SLOPE</span>
                          <select
                            aria-label="Settings QHS Slope Mode"
                            value={qhsSlopeMode}
                            onChange={(e) => setQhsSlopeMode(e.target.value as QhsSlopeMode)}
                            style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '4px 8px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}
                          >
                            <option value="ATR">ATR</option>
                            <option value="Stdev">Stdev</option>
                            <option value="Linreg">Linreg</option>
                          </select>
                        </div>
                      )}

                      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                        <span>Hide All Overlays</span>
                        <input type="checkbox" checked={hideAllOverlays} onChange={(e) => setHideAllOverlays(e.target.checked)} />
                      </label>

                      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                        <span>TimesFM 2.5 Range Cone</span>
                        <input type="checkbox" checked={showTimesfmCone} onChange={(e) => setShowTimesfmCone(e.target.checked)} />
                      </label>

                      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                        <span>Show Mitigated Zones</span>
                        <input type="checkbox" checked={showMitigatedZones} onChange={(e) => setShowMitigatedZones(e.target.checked)} />
                      </label>

                      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }}>
                        <span>Bar Close Countdown</span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, fontSize: 11, fontVariantNumeric: 'tabular-nums' }}>{fmtCountdown(secondsRemaining, barSeconds)}</span>
                          <input type="checkbox" checked={barCloseCountdownEnabled} onChange={(e) => setBarCloseCountdownEnabled(e.target.checked)} />
                        </span>
                      </label>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, borderTop: `1px solid ${border}`, paddingTop: 8 }}>
                        <button
                          type="button"
                          onClick={() => setTheme(dark ? 'light' : 'dark')}
                          style={{ flex: 1, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}
                        >
                          {dark ? <Sun size={12} /> : <Moon size={12} />} {dark ? 'Light Mode' : 'Dark Mode'}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setAlertsDrawerOpen((a) => !a);
                            setSettingsOpen(false);
                          }}
                          style={{ flex: 1, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 5, background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 8px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}
                        >
                          <Bell size={12} /> Alerts ({alerts.length})
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                {/* 14. Fullscreen Toggle */}
                <button onClick={toggleFullScreen} title="Fullscreen" aria-label="Fullscreen" style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', background: isFullscreen ? '#2962FF' : bgSurface, color: isFullscreen ? '#FFFFFF' : ink, border: `1px solid ${isFullscreen ? '#2962FF' : border}`, borderRadius: 6, padding: '4px 8px', cursor: 'pointer' }}>
                  {isFullscreen ? <Minimize2 size={13} strokeWidth={1.75} /> : <Maximize2 size={13} strokeWidth={1.75} />}
                </button>
              </div>
            </div>

            {/* Bar Replay Strip */}
            {replayActive && candles.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '6px 14px', borderBottom: `1px solid ${border}`, background: bgSurface, fontSize: 12, fontFamily: 'JetBrains Mono, monospace' }}>
                <span style={{ fontWeight: 700, color: '#2563EB' }}>BAR REPLAY</span>
                <button onClick={() => setReplayPlaying((p) => !p)} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: '#2563EB', color: '#FFFFFF', border: 'none', borderRadius: 4, padding: '4px 10px', cursor: 'pointer', fontWeight: 600 }}>
                  {replayPlaying ? <Pause size={12} strokeWidth={1.75} /> : <Play size={12} strokeWidth={1.75} />}
                  {replayPlaying ? 'Pause' : 'Play'}
                </button>
                <button onClick={() => setReplayIndex((i) => Math.min(candles.length - 1, i + 1))} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: bgPanel, color: ink, border: `1px solid ${border}`, borderRadius: 4, padding: '4px 8px', cursor: 'pointer' }}>
                  <SkipForward size={12} strokeWidth={1.75} /> +1 Bar
                </button>
                {([1, 3, 5] as const).map((sp) => (
                  <button key={sp} onClick={() => setReplaySpeed(sp)} style={{ background: replaySpeed === sp ? (dark ? '#F3F4F6' : '#0A0A0A') : bgPanel, color: replaySpeed === sp ? (dark ? '#0B0E14' : '#FFFFFF') : muted, border: `1px solid ${border}`, borderRadius: 4, padding: '3px 7px', cursor: 'pointer' }}>{sp}x</button>
                ))}
                <input type="range" min={20} max={Math.max(20, candles.length - 1)} value={replayIndex} onChange={(e) => setReplayIndex(Number(e.target.value))} style={{ flex: 1 }} />
                <span style={{ fontSize: 11, color: muted }}>Bar {replayIndex + 1}/{candles.length} ({latestBar ? fmtISTFull(latestBar.time) : '—'})</span>
              </div>
            )}

            {/* Main Workspace: Left Toolbar + Right Chart Column */}
            <div className={`flex flex-1 min-h-0 relative ${isFullscreen ? 'overflow-hidden' : ''}`}>
              {/* TradingView-Style Left Drawing Toolbar */}
              <div style={{ width: 48, borderRight: `1px solid ${border}`, background: bgPanel, display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '8px 4px', gap: 5, position: 'relative', zIndex: 30 }}>
                {TOOL_GROUPS.map((grp) => {
                  const groupHasActive = grp.items.some((it) => it.id === activeTool);
                  const flyOpen = openFlyout === grp.id;
                  const repId = groupLastTool[grp.id];
                  const repItem = grp.items.find((it) => it.id === repId) || grp.items[0];
                  return (
                    <div key={grp.id} style={{ position: 'relative' }}>
                      <button
                        title={`${grp.label} — ${repItem.label}`}
                        onClick={() => {
                          setActiveTool(repItem.id);
                          setOpenFlyout(flyOpen ? null : grp.id);
                        }}
                        style={{
                          width: 36,
                          height: 32,
                          borderRadius: 6,
                          display: 'inline-flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          border: `1px solid ${groupHasActive ? '#2962FF' : 'transparent'}`,
                          background: groupHasActive ? 'rgba(41,98,255,0.16)' : flyOpen ? bgSurface : 'transparent',
                          color: groupHasActive ? '#2962FF' : muted,
                          cursor: 'pointer',
                          position: 'relative',
                        }}
                      >
                        {repItem.icon(17)}
                        <span
                          onClick={(e) => {
                            e.stopPropagation();
                            setOpenFlyout(flyOpen ? null : grp.id);
                          }}
                          style={{ position: 'absolute', right: 2, bottom: 1, fontSize: 7, opacity: 0.75 }}
                        >
                          ▸
                        </span>
                      </button>

                      {flyOpen && (
                        <div style={{ position: 'absolute', left: 42, top: 0, width: 252, maxHeight: 400, overflowY: 'auto', background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, padding: 6, boxShadow: '0 14px 36px rgba(0,0,0,0.45)', zIndex: 75, display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', color: muted, padding: '4px 8px' }}>{grp.label}</div>
                          {grp.items.map((it) => {
                            const sel = activeTool === it.id;
                            return (
                              <button
                                key={it.id}
                                onClick={() => {
                                  setActiveTool(it.id);
                                  setGroupLastTool((prev) => ({ ...prev, [grp.id]: it.id }));
                                  setOpenFlyout(null);
                                }}
                                style={{
                                  display: 'flex',
                                  justifyContent: 'space-between',
                                  alignItems: 'center',
                                  padding: '6px 8px',
                                  borderRadius: 5,
                                  border: 'none',
                                  background: sel ? 'rgba(41,98,255,0.18)' : 'transparent',
                                  color: sel ? '#2962FF' : ink,
                                  fontSize: 12,
                                  fontWeight: sel ? 700 : 500,
                                  cursor: 'pointer',
                                  textAlign: 'left',
                                }}
                              >
                                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                                  {it.icon(15)}
                                  {it.label}
                                </span>
                                {it.shortcut && <span style={{ fontSize: 10, fontFamily: 'JetBrains Mono, monospace', opacity: 0.7 }}>{it.shortcut}</span>}
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}

                <div style={{ width: 24, height: 1, background: border, margin: '2px 0' }} />

                {/* Measure */}
                <button
                  title="Measure (Shift + Click)"
                  onClick={() => { setActiveTool('measure'); setOpenFlyout(null); }}
                  style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: `1px solid ${activeTool === 'measure' ? '#2962FF' : 'transparent'}`, background: activeTool === 'measure' ? 'rgba(41,98,255,0.16)' : 'transparent', color: activeTool === 'measure' ? '#2962FF' : muted, cursor: 'pointer' }}
                >
                  <MeasureIcon size={17} />
                </button>

                {/* Zoom In / Zoom Out */}
                <button title="Zoom In" onClick={() => zoomChartBy(0.75)} style={{ width: 36, height: 28, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: 'none', background: 'transparent', color: muted, cursor: 'pointer' }}>
                  <ZoomInIcon size={17} />
                </button>
                <button title="Zoom Out" onClick={() => zoomChartBy(1.33)} style={{ width: 36, height: 28, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: 'none', background: 'transparent', color: muted, cursor: 'pointer' }}>
                  <ZoomOutIcon size={17} />
                </button>

                <div style={{ width: 24, height: 1, background: border, margin: '2px 0' }} />

                {/* Weak / Strong Magnet */}
                <div style={{ position: 'relative' }}>
                  <button
                    title={`Magnet: ${magnetStrength.toUpperCase()} (Click to cycle / arrow for Strong vs Weak)`}
                    onClick={() => setMagnetStrength((m) => (m === 'off' ? 'weak' : m === 'weak' ? 'strong' : 'off'))}
                    style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: `1px solid ${magnetStrength !== 'off' ? '#2962FF' : 'transparent'}`, background: magnetStrength !== 'off' ? 'rgba(41,98,255,0.16)' : 'transparent', color: magnetStrength !== 'off' ? '#2962FF' : muted, cursor: 'pointer', position: 'relative' }}
                  >
                    <MagnetIcon size={17} />
                    <span
                      onClick={(e) => { e.stopPropagation(); setOpenFlyout(openFlyout === 'magnet' ? null : 'magnet'); }}
                      style={{ position: 'absolute', right: 2, bottom: 1, fontSize: 7, opacity: 0.75 }}
                    >
                      ▸
                    </span>
                  </button>
                  {openFlyout === 'magnet' && (
                    <div style={{ position: 'absolute', left: 42, top: 0, width: 175, background: bgPanel, border: `1px solid ${border}`, borderRadius: 8, padding: 6, boxShadow: '0 14px 36px rgba(0,0,0,0.45)', zIndex: 75, display: 'flex', flexDirection: 'column', gap: 3 }}>
                      {([
                        { id: 'off', label: 'Magnet Off' },
                        { id: 'weak', label: 'Weak Magnet (Proximity)' },
                        { id: 'strong', label: 'Strong Magnet (OHLC)' },
                      ] as const).map((opt) => (
                        <button
                          key={opt.id}
                          onClick={() => { setMagnetStrength(opt.id); setOpenFlyout(null); }}
                          style={{ padding: '6px 8px', borderRadius: 5, border: 'none', textAlign: 'left', fontSize: 11, fontWeight: magnetStrength === opt.id ? 700 : 500, background: magnetStrength === opt.id ? 'rgba(41,98,255,0.18)' : 'transparent', color: magnetStrength === opt.id ? '#2962FF' : ink, cursor: 'pointer' }}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* Stay in Drawing Mode */}
                <button
                  title={stayInDrawingMode ? 'Stay in Drawing Mode: ON' : 'Stay in Drawing Mode: OFF'}
                  onClick={() => setStayInDrawingMode((s) => !s)}
                  style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: `1px solid ${stayInDrawingMode ? '#2962FF' : 'transparent'}`, background: stayInDrawingMode ? 'rgba(41,98,255,0.16)' : 'transparent', color: stayInDrawingMode ? '#2962FF' : muted, cursor: 'pointer' }}
                >
                  <StayInDrawingIcon size={17} />
                </button>

                {/* Lock All / Hide All / Remove All */}
                <button title={drawLocked ? 'Unlock All Drawings' : 'Lock All Drawings'} onClick={() => setDrawLocked((l) => !l)} style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: 'none', background: drawLocked ? 'rgba(255,152,0,0.16)' : 'transparent', color: drawLocked ? '#FF9800' : muted, cursor: 'pointer' }}>
                  {drawLocked ? <Lock size={15} strokeWidth={1.6} /> : <Unlock size={15} strokeWidth={1.6} />}
                </button>
                <button title={drawHidden ? 'Show All Drawings' : 'Hide All Drawings'} onClick={() => setDrawHidden((h) => !h)} style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: 'none', background: drawHidden ? 'rgba(239,83,80,0.14)' : 'transparent', color: drawHidden ? '#EF5350' : muted, cursor: 'pointer' }}>
                  {drawHidden ? <EyeOff size={15} strokeWidth={1.6} /> : <Eye size={15} strokeWidth={1.6} />}
                </button>
                <button title="Remove All Drawings" onClick={() => { setDrawings([]); setRedoStack([]); setSelectedId(null); }} style={{ width: 36, height: 30, borderRadius: 6, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', border: 'none', background: 'transparent', color: '#EF5350', cursor: 'pointer' }}>
                  <Trash2 size={15} strokeWidth={1.6} />
                </button>
              </div>

              {/* Right Chart Column: Main Price Chart + Synchronized Sub-Chart Panes */}
              <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
                {/* Chart Container + Right-Click Context Menu + OHLCV Legend + Active Indicator Legend + Pattern Tooltip + Canvas/SVG Overlays */}
                <div
                  ref={chartWrapperRef}
                  className="flex-1 min-h-0 relative w-full overflow-hidden"
                  style={{ minHeight: 200, background: bgCanvas }}
                  onClick={() => {
                    if (chartContextMenu) setChartContextMenu(null);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    const rect = chartWrapperRef.current?.getBoundingClientRect();
                    let pxAtCursor: number | null = null;
                    if (rect && mainSeriesRef.current) {
                      try {
                        const val = mainSeriesRef.current.coordinateToPrice(e.clientY - rect.top);
                        if (val !== null && Number.isFinite(Number(val))) {
                          pxAtCursor = Number(val);
                        }
                      } catch {
                        /* ignore */
                      }
                    }
                    const mx = rect ? Math.min(rect.width - 230, Math.max(8, e.clientX - rect.left)) : e.clientX;
                    const my = rect ? Math.min(rect.height - 190, Math.max(8, e.clientY - rect.top)) : e.clientY;
                    setChartContextMenu({ x: mx, y: my, price: pxAtCursor });
                  }}
                >
                  {chartContextMenu && (
                    <div
                      onClick={(ev) => ev.stopPropagation()}
                      style={{
                        position: 'absolute',
                        left: chartContextMenu.x,
                        top: chartContextMenu.y,
                        width: 235,
                        background: bgPanel,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 6,
                        boxShadow: '0 16px 38px rgba(0,0,0,0.45)',
                        zIndex: 95,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 3,
                        fontSize: 11.5,
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          const p = chartContextMenu.price;
                          setChartContextMenu(null);
                          openAlertModalAt(p, 'CROSSING');
                        }}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: '#FF9800', fontWeight: 700, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <AlarmClockPlus size={14} />
                        <span>Add Alert{chartContextMenu.price !== null ? ` at $${fmtPrice(chartContextMenu.price, symbol)}` : ''}…</span>
                      </button>
                      {chartContextMenu.price !== null && (
                        <button
                          type="button"
                          onClick={() => {
                            const p = chartContextMenu.price!;
                            const livePx = ticker.mark_price ?? latestBar?.close ?? p;
                            const cond: AlertConditionCode = p >= livePx ? 'CROSSING_UP' : 'CROSSING_DOWN';
                            setChartContextMenu(null);
                            void createAlertOnServer({ condition: cond, targetPrice: p, color: '#FF9800' });
                          }}
                          style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: ink, fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}
                        >
                          <Bell size={13} />
                          <span>
                            Quick Alert ({chartContextMenu.price >= (ticker.mark_price ?? latestBar?.close ?? chartContextMenu.price) ? 'Crossing Up' : 'Crossing Down'})
                          </span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          setChartContextMenu(null);
                          void createAlertOnServer({ condition: 'RP_SWEEP', color: '#2962FF' });
                        }}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: '#3B82F6', fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <Activity size={13} />
                        <span>Add Alert: RP Sweep</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setChartContextMenu(null);
                          void createAlertOnServer({ condition: 'CONFLUENCE_75', color: '#2962FF' });
                        }}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: '#3B82F6', fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <Activity size={13} />
                        <span>Add Alert: Confluence &gt;= 75%</span>
                      </button>
                      <div style={{ height: 1, background: border, margin: '2px 0' }} />
                      <button
                        type="button"
                        onClick={() => {
                          setChartContextMenu(null);
                          setAlertsDrawerOpen((a) => !a);
                        }}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: muted, fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <span>{alertsDrawerOpen ? 'Hide' : 'Open'} Alerts Drawer</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setChartContextMenu(null);
                          syncChartScale(true);
                          try { chartRef.current?.priceScale('right').applyOptions({ autoScale: true }); } catch { /* ignore */ }
                        }}
                        style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px', borderRadius: 5, border: 'none', background: 'transparent', color: muted, fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}
                      >
                        <span>Reset Chart View</span>
                      </button>
                    </div>
                  )}
                <div style={{ position: 'absolute', top: 10, left: 14, zIndex: 22, display: 'flex', flexDirection: 'column', gap: 6, maxWidth: 'calc(100% - 340px)', pointerEvents: 'none' }}>
                  {legendBar && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10, background: dark ? 'rgba(19,23,34,0.88)' : 'rgba(255,255,255,0.88)', backdropFilter: 'blur(4px)', border: `1px solid ${border}`, borderRadius: 6, padding: '5px 10px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                      <span style={{ fontWeight: 700 }}>{symbol} • {resolution}</span>
                      <span style={{ color: muted, fontWeight: 600 }}>{formatISTCompact(legendBar.time)}</span>
                      <span>O <strong style={{ color: legendChange >= 0 ? '#26A69A' : '#EF5350' }}>{fmtPrice(legendBar.open, symbol)}</strong></span>
                      <span>H <strong style={{ color: legendChange >= 0 ? '#26A69A' : '#EF5350' }}>{fmtPrice(legendBar.high, symbol)}</strong></span>
                      <span>L <strong style={{ color: legendChange >= 0 ? '#26A69A' : '#EF5350' }}>{fmtPrice(legendBar.low, symbol)}</strong></span>
                      <span>C <strong style={{ color: legendChange >= 0 ? '#26A69A' : '#EF5350' }}>{fmtPrice(legendBar.close, symbol)}</strong></span>
                      <span style={{ color: legendChange >= 0 ? '#26A69A' : '#EF5350', fontWeight: 600 }}>
                        {legendChange >= 0 ? '+' : ''}{fmt(legendChange, getSymbolDecimals(symbol))} ({legendChangePct >= 0 ? '+' : ''}{legendChangePct.toFixed(2)}%)
                      </span>
                      <span style={{ color: muted }}>Vol {fmt(legendBar.volume ?? 0, 0)}</span>
                    </div>
                  )}

                  {/* Top-Left Signal Status Legend Readout (Visible only when hovering candle, pill, or nearby horizontal level) */}
                  {!hideAllOverlays && hoveredSignalState && hoveredSignalState.signals.length > 0 && (
                    <div
                      data-testid="hovered-signal-legend"
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        alignItems: 'center',
                        gap: 8,
                        background: dark ? 'rgba(19,23,34,0.92)' : 'rgba(255,255,255,0.94)',
                        backdropFilter: 'blur(4px)',
                        border: `1px solid ${border}`,
                        borderRadius: 6,
                        padding: '4px 9px',
                        fontSize: 10.5,
                        fontFamily: 'JetBrains Mono, monospace',
                      }}
                    >
                      {(hoveredSignalState.lockedPill ? [hoveredSignalState.lockedPill] : hoveredSignalState.signals.slice(0, 4)).map((sig) => {
                        const titleParts = formatSignalHeaderTitle(sig.code, sig.fullName);
                        const originTs = sig.originTime ?? sig.time;
                        return (
                          <div key={`leg_${sig.id}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                            <span style={{ fontWeight: 700, color: sig.color }}>{titleParts.code}</span>
                            {titleParts.subtitle && (
                              <span style={{ color: ink, fontWeight: 600 }}>{titleParts.subtitle}</span>
                            )}
                            {sig.priceRange ? (
                              <span style={{ color: muted }}>
                                ${fmtPrice(sig.priceRange[0], symbol)}–${fmtPrice(sig.priceRange[1], symbol)}
                              </span>
                            ) : (
                              typeof sig.price === 'number' && Number.isFinite(sig.price) && (
                                <span style={{ color: muted }}>${fmtPrice(sig.price, symbol)}</span>
                              )
                            )}
                            {originTs ? (
                              <span style={{ color: muted }}>· Formed {formatISTCompact(originTs)}</span>
                            ) : null}
                            {sig.confluenceNotes && sig.confluenceNotes.length > 0 && (
                              <span style={{ color: '#38BDF8' }}>({sig.confluenceNotes.join(', ')})</span>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* Hovered Candlestick Pattern Tooltip */}
                  {hoveredPattern && patternsEnabled && !hideAllOverlays && !(hoveredSignalState && hoveredSignalState.signals.some((s) => s.code === hoveredPattern.code)) && (
                    <div style={{ background: dark ? 'rgba(30,34,45,0.95)' : 'rgba(255,255,255,0.96)', border: `1px solid ${hoveredPattern.color}`, borderRadius: 6, padding: '7px 11px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace', boxShadow: '0 8px 22px rgba(0,0,0,0.35)' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span style={{ fontWeight: 700, color: hoveredPattern.color }}>{hoveredPattern.name} [{hoveredPattern.code}]</span>
                        <span style={{ fontSize: 9.5, fontWeight: 700, padding: '1px 5px', borderRadius: 3, background: hoveredPattern.bias === 'BULLISH' ? 'rgba(38,166,154,0.18)' : hoveredPattern.bias === 'BEARISH' ? 'rgba(239,83,80,0.18)' : 'rgba(255,152,0,0.18)', color: hoveredPattern.color }}>
                          {hoveredPattern.bias}
                        </span>
                      </div>
                      <div style={{ fontSize: 10, color: muted, marginTop: 3 }}>
                        ATR Body: {hoveredPattern.atr_body_ratio}x · Rel Vol: {hoveredPattern.volume_ratio}x · 5-Bar Win Rate:{' '}
                        <strong style={{ color: ink }}>
                          {hoveredPattern.hist_win_rate_5bar_pct !== null ? `${hoveredPattern.hist_win_rate_5bar_pct}% (${hoveredPattern.hist_sample_count})` : 'Warming up'}
                        </strong>
                      </div>
                      {hoveredPattern.confluence_reasons.length > 0 && (
                        <div style={{ fontSize: 10, color: '#2962FF', marginTop: 2 }}>
                          Confluence: {hoveredPattern.confluence_reasons.join(' · ')}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Collapsible Active Indicators Legend (Live Value, Eye, Settings Gear, Delete) */}
                  {(activeIndicators.length > 0 || fvgAdded || activeStrategy !== 'none') && (
                    <div style={{ pointerEvents: 'auto', alignSelf: 'flex-start', background: dark ? 'rgba(19,23,34,0.88)' : 'rgba(255,255,255,0.9)', backdropFilter: 'blur(4px)', border: `1px solid ${border}`, borderRadius: 6, padding: '4px 8px', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                        <button
                          onClick={() => setStackCollapsed((c) => !c)}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'transparent', border: 'none', color: muted, fontSize: 10, fontWeight: 700, cursor: 'pointer', padding: 0 }}
                        >
                          <ChevronDown size={11} style={{ transform: stackCollapsed ? 'rotate(-90deg)' : 'none', transition: 'transform 0.15s' }} />
                          INDICATORS ({activeIndicators.length})
                          {(fvgAdded || activeStrategy !== 'none') && (
                            <span style={{ opacity: 0.7, fontWeight: 500 }}>
                              · {[fvgAdded ? 'FVG' : '', activeStrategy !== 'none' ? 'Strategy' : ''].filter(Boolean).join(' + ')}
                            </span>
                          )}
                        </button>
                      </div>

                      {!stackCollapsed && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, marginTop: 4 }}>
                          {activeIndicators.map((ind) => (
                            <div key={ind.uid}>
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, opacity: ind.visible && !hideAllOverlays ? 1 : 0.45 }}>
                                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11, color: ink }}>
                                  <span style={{ width: 7, height: 7, borderRadius: '50%', background: ind.color }} />
                                  <span>{ind.name}</span>
                                  <span style={{ color: ind.color, fontWeight: 600 }}>{formatIndicatorVal(ind)}</span>
                                </span>
                                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                                  <button onClick={() => handleToggleIndicatorVisible(ind.uid)} title={ind.visible ? 'Hide' : 'Show'} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                    {ind.visible && !hideAllOverlays ? <Eye size={12} /> : <EyeOff size={12} />}
                                  </button>
                                  <button onClick={() => setIndSettingsId(indSettingsId === ind.uid ? null : ind.uid)} title="Parameters & Style" style={{ background: 'transparent', border: 'none', color: indSettingsId === ind.uid ? '#2962FF' : muted, cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                    <Settings size={12} />
                                  </button>
                                  <button onClick={() => handleRemoveIndicator(ind.uid)} title="Remove" style={{ background: 'transparent', border: 'none', color: '#EF5350', cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                    <X size={12} />
                                  </button>
                                </div>
                              </div>

                              {indSettingsId === ind.uid && (
                                <div style={{ marginTop: 4, marginBottom: 4, padding: '6px 8px', borderRadius: 5, background: bgSurface, border: `1px solid ${border}`, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                                  {Object.entries(ind.params).map(([k, v]) => (
                                    typeof v === 'boolean' ? (
                                      <label key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10, color: ink }}>
                                        <input type="checkbox" checked={v} onChange={(e) => handleUpdateIndicatorParam(ind.uid, k, e.target.checked)} />
                                        {k}
                                      </label>
                                    ) : typeof v === 'string' ? (
                                      <label key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10, color: muted }}>
                                        <span>{k}:</span>
                                        <select
                                          value={v}
                                          onChange={(e) => handleUpdateIndicatorParam(ind.uid, k, e.target.value)}
                                          style={{ padding: '2px 5px', borderRadius: 4, border: `1px solid ${border}`, background: bgPanel, color: ink, fontSize: 10 }}
                                        >
                                          <option value="ATR">ATR</option>
                                          <option value="Stdev">Stdev</option>
                                          <option value="Linreg">Linreg</option>
                                        </select>
                                      </label>
                                    ) : (
                                      <label key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10, color: muted }}>
                                        <span>{k}:</span>
                                        <input
                                          type="number"
                                          step="any"
                                          value={Number(v)}
                                          onChange={(e) => {
                                            const num = Number(e.target.value);
                                            if (Number.isFinite(num) && num > 0) handleUpdateIndicatorParam(ind.uid, k, num);
                                          }}
                                          style={{ width: 52, padding: '2px 4px', borderRadius: 4, border: `1px solid ${border}`, background: bgPanel, color: ink, fontSize: 10 }}
                                        />
                                      </label>
                                    )
                                  ))}
                                  <input type="color" value={ind.color} onChange={(e) => handleUpdateIndicatorColor(ind.uid, e.target.value)} style={{ width: 22, height: 18, border: 'none', background: 'transparent', cursor: 'pointer' }} />
                                </div>
                              )}
                            </div>
                          ))}

                          {fvgAdded && (
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, opacity: fvgVisible && !hideAllOverlays ? 1 : 0.45 }}>
                              <span style={{ fontSize: 11, color: ink }}>Fair Value Gaps (FVG)</span>
                              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                                <button onClick={() => setFvgVisible((v) => !v)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                  {fvgVisible && !hideAllOverlays ? <Eye size={12} /> : <EyeOff size={12} />}
                                </button>
                                <button onClick={() => setFvgAdded(false)} style={{ background: 'transparent', border: 'none', color: '#EF5350', cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                  <X size={12} />
                                </button>
                              </div>
                            </div>
                          )}

                          {activeStrategy !== 'none' && (
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, opacity: stratVisible && !hideAllOverlays ? 1 : 0.45 }}>
                              <span style={{ fontSize: 11, color: '#2962FF' }}>
                                Strategy: {activeStrategy === 'qhs-strategy' ? `QHS Strategy (${qhsSlopeMode})` : activeStrategy}
                              </span>
                              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                                <button onClick={() => setStratVisible((v) => !v)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                  {stratVisible && !hideAllOverlays ? <Eye size={12} /> : <EyeOff size={12} />}
                                </button>
                                <button onClick={() => setActiveStrategy('none')} style={{ background: 'transparent', border: 'none', color: '#EF5350', cursor: 'pointer', padding: 2, display: 'inline-flex' }}>
                                  <X size={12} />
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <div ref={chartContainerRef} style={{ width: '100%', height: '100%', position: 'relative', zIndex: 4 }} />

                {/* Two-Line Right Price-Axis Countdown Badge (Price + Bar-Close Countdown) */}
                {latestBar && !replayActive && (
                  <div
                    ref={priceBadgeRef}
                    className="pointer-events-none z-30"
                    style={{
                      position: 'absolute',
                      right: 0,
                      top: 0,
                      transform: 'translateY(-50%)',
                      minWidth: 70,
                      padding: '3px 6px',
                      background: latestBar.close >= latestBar.open ? '#089981' : '#F23645',
                      color: '#FFFFFF',
                      borderRadius: '3px 0 0 3px',
                      fontFamily: "'JetBrains Mono', monospace",
                      textAlign: 'center',
                      lineHeight: 1.2,
                      boxShadow: '0 2px 8px rgba(0,0,0,0.35)',
                      opacity: 0,
                    }}
                  >
                    <div style={{ fontSize: 11, fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                      {fmtPrice(latestBar.close, symbol)}
                    </div>
                    {barCloseCountdownEnabled && (
                      <div
                        data-testid="price-axis-countdown"
                        style={{ fontSize: 10, fontWeight: 600, opacity: 0.94, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}
                      >
                        {fmtCountdown(secondsRemaining, barSeconds)}
                      </div>
                    )}
                  </div>
                )}

                {/* Top-Right Unified Confluence & Probability Radar HUD */}
                <ConfluenceRadarCard
                  radar={replayConfluenceRadar}
                  researchRadar={researchOverview?.radar || null}
                  radarMode={radarMode}
                  onChangeRadarMode={setRadarMode}
                  dark={dark}
                  isFullscreen={isFullscreen}
                  collapsed={radarCollapsed}
                  onToggleCollapsed={() => setRadarCollapsed((c) => !c)}
                  votesOpen={radarVotesOpen}
                  onToggleVotesOpen={() => setRadarVotesOpen((v) => !v)}
                />

                {/* RP Strategy 15m Sweep Marked -> Awaiting 1H Candle Close Status Pill */}
                {(() => {
                  const rpSt =
                    replayActiveSignalsResp?.strategy_overlays?.status ??
                    (!replayActive ? replayActiveSignalsResp?.rp_status : null);
                  const showRpAwait =
                    !hideAllOverlays &&
                    stratVisible &&
                    (activeStrategy === 'rp-strategy' || activeStrategy === 'all') &&
                    Boolean(rpSt?.awaiting_1h_close);
                  if (!showRpAwait || !rpSt) return null;
                  const secs1h =
                    replayActive && typeof rpSt.seconds_to_1h_close === 'number'
                      ? rpSt.seconds_to_1h_close
                      : secondsTo1hClose;
                  const sweepTxt = rpSt.sweep_label ? `15m ${rpSt.sweep_label} Marked` : '15m Sweep Marked';
                  const timerTxt = fmtCountdown(Math.min(3599, secs1h), 900);
                  return (
                    <div
                      data-testid="rp-await-1h-pill"
                      style={{
                        position: 'absolute',
                        top: 38,
                        left: '50%',
                        transform: 'translateX(-50%)',
                        zIndex: 28,
                        pointerEvents: 'none',
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 6,
                        padding: '4px 11px',
                        borderRadius: 999,
                        background: dark ? 'rgba(20, 24, 34, 0.92)' : 'rgba(255, 255, 255, 0.95)',
                        border: '1px solid rgba(245, 158, 11, 0.65)',
                        color: '#F59E0B',
                        fontFamily: "'JetBrains Mono', monospace",
                        fontSize: 11,
                        fontWeight: 700,
                        fontVariantNumeric: 'tabular-nums',
                        boxShadow: '0 4px 14px rgba(0,0,0,0.32)',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      <span style={{ width: 7, height: 7, borderRadius: 99, background: '#F59E0B' }} />
                      <span>{sweepTxt} · Awaiting 1H Close ({timerTxt})</span>
                    </div>
                  );
                })()}

                {/* Floating Scroll to Most Recent Bar Button (shown ONLY when scrollPosition < -2) */}
                {displayedCandles.length > 0 && isScrolledAway && (
                  <div
                    className="qh-scroll-btn-wrap"
                    style={{
                      position: 'absolute',
                      bottom: 34,
                      right: 78,
                      zIndex: 25,
                      pointerEvents: 'auto',
                    }}
                  >
                    <button
                      type="button"
                      className="qh-scroll-btn"
                      onClick={scrollToLatestBar}
                      aria-label="Scroll to the most recent bar"
                      style={{
                        width: 32,
                        height: 32,
                        borderRadius: '50%',
                        display: 'inline-flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        cursor: 'pointer',
                        background: '#2563EB',
                        color: '#FFFFFF',
                        border: '1px solid #2563EB',
                        boxShadow: '0 4px 14px rgba(37,99,235,0.45)',
                        transition: 'transform 0.15s ease, box-shadow 0.15s ease',
                      }}
                    >
                      <ChevronsRight size={15} strokeWidth={2.2} />
                    </button>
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
                  </div>
                )}

                <VPVRCanvasOverlay
                  symbol={symbol}
                  chart={chartRef.current}
                  series={mainSeriesRef.current}
                  timestamps={replayIndTimestamps}
                  candleTimes={displayedCandleTimes}
                  candles={displayedCandles}
                  barSeconds={barSeconds}
                  dark={dark}
                  vpvrData={(replayIndData.vpvr as { poc?: number | null; vah?: number | null; val?: number | null; bins?: never[] } | undefined) || null}
                  ichimokuData={(replayIndData.ichimoku as { senkou_a?: (number | null)[]; senkou_b?: (number | null)[]; future_cloud?: { time: number; senkou_a: number | null; senkou_b: number | null }[] } | undefined) || null}
                  pivotsData={(replayIndData.pivots as { latest?: Record<string, number | null> } | undefined) || null}
                  luxTrendlinesData={(replayIndData.lux_trendlines as unknown as LuxTrendlinesData | undefined) || null}
                  luxSessionsData={(replayIndData.lux_sessions as unknown as LuxSessionsData | undefined) || null}
                  newsEvents={replayNewsEvents}
                  overlays={displayedOverlays}
                  strategyOverlays={replayActiveSignalsResp?.strategy_overlays}
                  canvasMarkers={canvasMarkers}
                  patternEvents={replayPatternEvents}
                  showVpvr={!hideAllOverlays && activeIndicators.some((a) => a.id === 'vpvr' && a.visible)}
                  showIchimoku={!hideAllOverlays && activeIndicators.some((a) => a.id === 'ichimoku' && a.visible)}
                  showPivots={!hideAllOverlays && activeIndicators.some((a) => a.id === 'pivots' && a.visible)}
                  showLuxTrendlines={!hideAllOverlays && activeIndicators.some((a) => a.id === 'lux_trendlines' && a.visible)}
                  showLuxSessions={!hideAllOverlays && activeIndicators.some((a) => a.id === 'lux_sessions' && a.visible)}
                  showNewsMarkers={!hideAllOverlays && showNewsMarkers}
                  showFvg={!hideAllOverlays && fvgAdded && fvgVisible}
                  showStrategyOverlays={!hideAllOverlays && stratVisible && (activeStrategy !== 'none' || Object.values(bradGohSuite).some(Boolean))}
                  showPatterns={!hideAllOverlays && patternsEnabled}
                  showMitigatedZones={showMitigatedZones}
                  orderflowData={(replayIndData.orderflow_sr as React.ComponentProps<typeof VPVRCanvasOverlay>['orderflowData']) || null}
                  orbHitMapData={
                    (replayIndData.orb_hit_map as React.ComponentProps<typeof VPVRCanvasOverlay>['orbHitMapData']) ||
                    (replayConfluenceRadar?.orb_hit_map as React.ComponentProps<typeof VPVRCanvasOverlay>['orbHitMapData']) ||
                    null
                  }
                  timesfmCone={replayTimesfmCone}
                  whalePsychology={replayWhalePsychology}
                  orderBlocksData={(replayIndData.order_blocks as unknown as React.ComponentProps<typeof VPVRCanvasOverlay>['orderBlocksData']) || replayActiveSignalsResp?.order_blocks || null}
                  showOrderflow={!hideAllOverlays && activeIndicators.some((a) => a.id === 'orderflow_sr' && a.visible)}
                  showOrbHitMap={!hideAllOverlays && activeIndicators.some((a) => a.id === 'orb_hit_map' && a.visible)}
                  showTimesfmCone={!hideAllOverlays && showTimesfmCone}
                  showWhaleOverlays={showWhaleOverlays}
                  showOrderBlocks={!hideAllOverlays && activeIndicators.some((a) => a.id === 'order_blocks' && a.visible)}
                  onHoverSignals={setHoveredSignalState}
                />

                {/* Clean Floating Signal Hover Tooltip (Separated Sections A & B + Direct Pill Lock) */}
                {!hideAllOverlays && hoveredSignalState && hoveredSignalState.signals.length > 0 && (() => {
                  const wrapW = chartWrapperRef.current?.clientWidth || 1000;
                  const wrapH = chartWrapperRef.current?.clientHeight || 600;
                  const tipW = 326;
                  const lockedPill = hoveredSignalState.lockedPill || null;
                  const cSigs = hoveredSignalState.candleSignals || [];
                  const lSigs = hoveredSignalState.levelSignals || [];
                  const rowCnt = lockedPill
                    ? 1
                    : Math.max(1, Math.min(3, cSigs.length)) + Math.min(3, lSigs.length);
                  const estH = 54 + rowCnt * 46;
                  const tipLeft =
                    hoveredSignalState.x + tipW + 24 < wrapW - 72
                      ? hoveredSignalState.x + 18
                      : Math.max(12, hoveredSignalState.x - tipW - 18);
                  const tipTop =
                    hoveredSignalState.y - estH - 12 > 54
                      ? hoveredSignalState.y - estH - 12
                      : Math.min(wrapH - estH - 34, hoveredSignalState.y + 18);

                  const renderSigRow = (sig: typeof hoveredSignalState.signals[number], prefix: string) => {
                    const titleParts = formatSignalHeaderTitle(sig.code, sig.fullName);
                    const originTs = sig.originTime ?? sig.time;
                    return (
                      <div
                        key={`${prefix}_${sig.id}`}
                        style={{
                          borderLeft: `2px solid ${sig.color}`,
                          paddingLeft: 7,
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 2,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                            <span style={{ fontWeight: 700, color: sig.color }}>{titleParts.code}</span>
                            {titleParts.subtitle && (
                              <span style={{ fontWeight: 600, color: ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                {titleParts.subtitle}
                              </span>
                            )}
                          </div>
                          <span
                            style={{
                              fontSize: 9.5,
                              fontWeight: 700,
                              flexShrink: 0,
                              color: sig.swept ? muted : sig.side === 'BEARISH' ? '#EF5350' : sig.side === 'BULLISH' ? '#26A69A' : '#38BDF8',
                            }}
                          >
                            {sig.swept ? 'SWEPT' : sig.side}
                          </span>
                        </div>
                        <div style={{ fontSize: 10, color: muted, lineHeight: 1.35 }}>
                          {sig.priceRange
                            ? `$${fmtPrice(sig.priceRange[0], symbol)}–$${fmtPrice(sig.priceRange[1], symbol)} · `
                            : typeof sig.price === 'number' && Number.isFinite(sig.price)
                              ? `$${fmtPrice(sig.price, symbol)} · `
                              : ''}
                          {sig.detail}
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, fontSize: 9.5 }}>
                          {originTs ? (
                            <span style={{ color: '#94A3B8' }}>
                              Formed at {formatISTCompact(originTs)}
                            </span>
                          ) : null}
                          {sig.confluenceScore ? (
                            <span style={{ color: '#26A69A' }}>Confluence {sig.confluenceScore}</span>
                          ) : null}
                          {sig.confluenceNotes && sig.confluenceNotes.length > 0 && (
                            <span style={{ color: '#38BDF8' }}>{sig.confluenceNotes.join(' · ')}</span>
                          )}
                        </div>
                      </div>
                    );
                  };

                  return (
                    <div
                      data-testid="hovered-signal-tooltip"
                      style={{
                        position: 'absolute',
                        left: tipLeft,
                        top: Math.max(52, tipTop),
                        width: tipW,
                        zIndex: 25,
                        pointerEvents: 'none',
                        background: dark ? 'rgba(17, 21, 30, 0.96)' : 'rgba(255, 255, 255, 0.97)',
                        backdropFilter: 'blur(6px)',
                        border: `1px solid ${border}`,
                        borderRadius: 7,
                        padding: '8px 10px',
                        boxShadow: '0 10px 28px rgba(0,0,0,0.42)',
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 10.5,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                      }}
                    >
                      {lockedPill ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                          <div style={{ fontSize: 9, fontWeight: 800, letterSpacing: '0.06em', color: '#38BDF8' }}>
                            SIGNAL DETAIL · {lockedPill.originTime || lockedPill.time ? formatISTCompact(lockedPill.originTime ?? lockedPill.time ?? 0) : 'PINNED PILL'}
                          </div>
                          {renderSigRow(lockedPill, 'pill')}
                        </div>
                      ) : (
                        <>
                          {/* Section A: Strictly Vertical Candle Bar Signals */}
                          <div data-testid="tooltip-section-candle" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                            <div style={{ fontSize: 9, fontWeight: 800, letterSpacing: '0.06em', color: muted }}>
                              CANDLE SIGNALS · {hoveredSignalState.candleTime ? formatISTCompact(hoveredSignalState.candleTime) : 'ACTIVE BAR'}
                            </div>
                            {cSigs.length > 0 ? (
                              cSigs.slice(0, 4).map((sig) => renderSigRow(sig, 'c'))
                            ) : (
                              <div style={{ fontSize: 10, color: muted, fontStyle: 'italic' }}>
                                No pattern on this candle
                              </div>
                            )}
                          </div>

                          {/* Section B: Proximity-Triggered Horizontal Levels / Zones */}
                          {lSigs.length > 0 && (
                            <div
                              data-testid="tooltip-section-levels"
                              style={{
                                borderTop: `1px solid ${border}`,
                                paddingTop: 6,
                                display: 'flex',
                                flexDirection: 'column',
                                gap: 5,
                              }}
                            >
                              <div style={{ fontSize: 9, fontWeight: 800, letterSpacing: '0.06em', color: '#F59E0B' }}>
                                HORIZONTAL LEVEL / ZONE
                              </div>
                              {lSigs.slice(0, 4).map((sig) => renderSigRow(sig, 'lvl'))}
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  );
                })()}

                <DrawingOverlay
                  symbol={symbol}
                  chart={chartRef.current}
                  series={mainSeriesRef.current}
                  candles={displayedCandles}
                  overlays={displayedOverlays}
                  strategyOverlays={!hideAllOverlays && stratVisible && (activeStrategy !== 'none' || Object.values(bradGohSuite).some(Boolean)) ? replayActiveSignalsResp?.strategy_overlays : undefined}
                  currentAtr={feat?.atr_14 ?? null}
                  showFvg={!hideAllOverlays && fvgAdded && fvgVisible}
                  activeTool={activeTool}
                  magnetMode={magnetStrength !== 'off'}
                  magnetStrength={magnetStrength}
                  locked={drawLocked}
                  hidden={drawHidden || hideAllOverlays}
                  dark={dark}
                  drawings={drawings}
                  selectedId={selectedId}
                  onSelectDrawing={setSelectedId}
                  onAddDrawing={handleAddDrawing}
                  onUpdateDrawing={handleUpdateDrawing}
                  onDeleteDrawing={handleDeleteDrawing}
                  onCloneDrawing={handleCloneDrawing}
                  onCreateAlert={handleCreateAlert}
                  onToolDone={() => { if (!stayInDrawingMode) setActiveTool('crosshair'); }}
                  barSeconds={barSeconds}
                />
                </div>

                {/* Synchronized Oscillator Sub-Chart Panes */}
                <OscillatorSubPanes
                  oscillators={activeIndicators.filter((a) => a.pane === 'oscillator')}
                  timestamps={replayIndTimestamps}
                  indData={replayIndData}
                  mainChart={chartRef.current}
                  dark={dark}
                  isFullscreen={isFullscreen}
                  hideAllOverlays={hideAllOverlays}
                  savedHeights={subPaneHeights}
                  volumeUpdaterRef={activeVolumeUpdaterRef}
                  onHeightChange={(uid, h) =>
                    setSubPaneHeights((prev) => ({ ...prev, [uid]: h }))
                  }
                  onToggleVisible={handleToggleIndicatorVisible}
                  onOpenSettings={(uid) => {
                    setStackCollapsed(false);
                    setIndSettingsId((cur) => (cur === uid ? null : uid));
                  }}
                  onRemoveIndicator={handleRemoveIndicator}
                />
              </div>

              {/* Right-Side Collapsible Alerts Drawer */}
              {alertsDrawerOpen ? (
                <aside
                  style={{
                    width: 276,
                    flexShrink: 0,
                    borderLeft: `1px solid ${border}`,
                    background: bgPanel,
                    display: 'flex',
                    flexDirection: 'column',
                    overflow: 'hidden',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 10px', borderBottom: `1px solid ${border}` }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 800 }}>
                      <Bell size={13} style={{ color: '#FF9800' }} />
                      <span>Alerts ({alerts.length})</span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <button
                        type="button"
                        onClick={() => openAlertModalAt(ticker.mark_price ?? latestBar?.close ?? null, 'CROSSING')}
                        title="New Alert"
                        style={{ background: '#FF9800', color: '#FFFFFF', border: 'none', borderRadius: 4, padding: '3px 7px', fontSize: 10.5, fontWeight: 700, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 3 }}
                      >
                        <Plus size={11} /> Add
                      </button>
                      <button
                        type="button"
                        onClick={() => setAlertsDrawerOpen(false)}
                        title="Collapse Alerts Drawer"
                        style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', padding: 2 }}
                      >
                        <X size={13} />
                      </button>
                    </div>
                  </div>
                  <div style={{ flex: 1, overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {alerts.length === 0 ? (
                      <div style={{ padding: 14, textAlign: 'center', fontSize: 11, color: muted }}>
                        No active or triggered alerts yet. Right-click the chart or click Alert in the top bar.
                      </div>
                    ) : (
                      alerts.map((al) => {
                        const isTrig = Boolean(al.triggered || al.active === false);
                        const col = al.color || (al.condition === 'RP_SWEEP' || al.condition === 'CONFLUENCE_75' ? '#2962FF' : '#FF9800');
                        return (
                          <div
                            key={String(al.id)}
                            style={{
                              padding: '7px 9px',
                              borderRadius: 6,
                              background: bgSurface,
                              border: `1px solid ${isTrig ? 'rgba(16,185,129,0.45)' : border}`,
                              fontSize: 11,
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 4,
                            }}
                          >
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>
                                <span style={{ width: 7, height: 7, borderRadius: 99, background: isTrig ? '#10B981' : col }} />
                                {al.symbol}
                              </span>
                              <span style={{ fontSize: 9.5, fontWeight: 700, padding: '1px 6px', borderRadius: 99, background: isTrig ? 'rgba(16,185,129,0.16)' : 'rgba(255,152,0,0.16)', color: isTrig ? '#10B981' : col }}>
                                {isTrig ? 'TRIGGERED' : 'ACTIVE'}
                              </span>
                            </div>
                            <div style={{ fontWeight: 600, color: ink }}>
                              {al.condition_label || al.condition || 'Crossing'}
                              {(al.target_price ?? al.price) > 0 ? ` · $${fmtPrice(al.target_price ?? al.price, al.symbol)}` : ''}
                            </div>
                            {(al.trigger_detail || al.label) && (
                              <div style={{ fontSize: 10, color: muted }}>{al.trigger_detail || al.label}</div>
                            )}
                            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6, marginTop: 2 }}>
                              {isTrig && (
                                <button
                                  type="button"
                                  onClick={() => handleRearmAlert(al.id)}
                                  style={{ background: 'transparent', border: `1px solid ${border}`, borderRadius: 4, color: '#2962FF', fontSize: 10, fontWeight: 700, padding: '2px 6px', cursor: 'pointer' }}
                                >
                                  Re-Arm
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => handleDeleteAlert(al.id)}
                                style={{ background: 'transparent', border: 'none', color: '#EF5350', fontSize: 10, fontWeight: 700, padding: '2px 4px', cursor: 'pointer' }}
                              >
                                Delete
                              </button>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </aside>
              ) : (
                <div
                  style={{
                    width: 28,
                    flexShrink: 0,
                    borderLeft: `1px solid ${border}`,
                    background: bgPanel,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    paddingTop: 10,
                    gap: 10,
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setAlertsDrawerOpen(true)}
                    title="Open Right-Side Alerts Drawer"
                    aria-label="Open Alerts Drawer"
                    style={{
                      background: 'transparent',
                      border: 'none',
                      color: alerts.some((a) => !a.triggered && a.active !== false) ? '#FF9800' : muted,
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: 4,
                      padding: 4,
                    }}
                  >
                    <Bell size={14} />
                    {alerts.length > 0 && (
                      <span style={{ fontSize: 9, fontWeight: 800, fontFamily: 'JetBrains Mono, monospace' }}>
                        {alerts.length}
                      </span>
                    )}
                  </button>
                </div>
              )}
            </div>

            {/* Bottom Bar */}
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', padding: '6px 14px', borderTop: `1px solid ${border}`, fontSize: 11, fontFamily: 'JetBrains Mono, monospace', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <span style={{ color: muted, marginRight: 4 }}>Range:</span>
                {(['1D', '5D', '1M', 'ALL'] as const).map((p) => (
                  <button key={p} onClick={() => applyZoom(p)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 4, padding: '3px 8px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}>{p}</button>
                ))}
                <span style={{ color: muted, marginLeft: 10 }}>Drawings: {drawings.length} (Saved)</span>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span style={{ color: muted }}>{istClock}</span>
                <div style={{ display: 'flex', gap: 4 }}>
                  <button onClick={() => setPriceScaleMode((m) => (m === 'percent' ? 'normal' : 'percent'))} style={{ background: priceScaleMode === 'percent' ? '#2563EB' : bgSurface, color: priceScaleMode === 'percent' ? '#FFFFFF' : ink, border: `1px solid ${border}`, borderRadius: 4, padding: '3px 7px', fontSize: 11, cursor: 'pointer' }}>%</button>
                  <button onClick={() => setPriceScaleMode((m) => (m === 'log' ? 'normal' : 'log'))} style={{ background: priceScaleMode === 'log' ? '#2563EB' : bgSurface, color: priceScaleMode === 'log' ? '#FFFFFF' : ink, border: `1px solid ${border}`, borderRadius: 4, padding: '3px 7px', fontSize: 11, cursor: 'pointer' }}>log</button>
                  <button onClick={() => setAutoScale((a) => !a)} style={{ background: autoScale ? (dark ? '#F3F4F6' : '#0A0A0A') : bgSurface, color: autoScale ? (dark ? '#0B0E14' : '#FFFFFF') : ink, border: `1px solid ${border}`, borderRadius: 4, padding: '3px 7px', fontSize: 11, cursor: 'pointer' }}>auto</button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ── TAB 2: FEATURE & SIGNAL LAB ─────────────────────────────────── */}
        {activeTab === 'features' && (
          <section style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700 }}>Feature &amp; Signal Lab ({symbol} · {resolution} · {activeStrategy})</h2>
                <div style={{ fontSize: 12, color: muted, marginTop: 2 }}>Composite Alpha Score (0–100), MTF alignment &amp; Z-score telemetry</div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <select value={activeStrategy} onChange={(e) => setActiveStrategy(e.target.value as StrategyId)} style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '5px 10px', fontSize: 12, fontFamily: 'JetBrains Mono, monospace' }}>
                  <option value="rp-strategy">rp-strategy</option>
                  <option value="qhs-strategy">qhs-strategy (TL + FVG)</option>
                  <option value="brad-goh-market-structure">brad-goh-market-structure</option>
                  <option value="crt-strategy">crt-strategy (CRT)</option>
                  <option value="session-orb">session-orb</option>
                  <option value="retracement_finder">retracement_finder</option>
                  <option value="whale-bank-liquidity">whale-bank-liquidity</option>
                  <option value="all">all (surviving strategies)</option>
                </select>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    fontSize: 11,
                    color: muted,
                    fontWeight: 600,
                    background: bgSurface,
                    border: `1px solid ${border}`,
                    borderRadius: 6,
                    padding: '4px 8px',
                  }}
                  title="Account equity (USD) used to calculate BIG LOT vs SMALL LOT position sizes"
                >
                  <span>Equity $</span>
                  <input
                    type="number"
                    min={1}
                    step="any"
                    value={accountEquity}
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      if (Number.isFinite(val) && val >= 1) {
                        setAccountEquity(val);
                        try {
                          window.localStorage.setItem('qh_account_equity', String(val));
                        } catch {
                          // ignore
                        }
                      }
                    }}
                    className="font-mono"
                    style={{
                      width: 66,
                      background: bgPanel,
                      color: ink,
                      border: `1px solid ${border}`,
                      borderRadius: 4,
                      padding: '2px 5px',
                      fontSize: 11,
                      fontWeight: 700,
                    }}
                  />
                </label>
                <button
                  type="button"
                  onClick={() => {
                    const next = !strictTrendOnly;
                    setStrictTrendOnly(next);
                    try {
                      window.localStorage.setItem('qh_strict_trend_only', next ? 'true' : 'false');
                    } catch {
                      // ignore
                    }
                  }}
                  title="Veto counter-trend setups opposing 1D/1H trend direction"
                  style={{
                    padding: '5px 9px',
                    borderRadius: 6,
                    border: `1px solid ${strictTrendOnly ? '#26A69A' : border}`,
                    background: strictTrendOnly ? 'rgba(38,166,154,0.14)' : bgSurface,
                    color: strictTrendOnly ? '#26A69A' : muted,
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                  }}
                >
                  Strict Trend: {strictTrendOnly ? 'ON' : 'OFF'}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const next: 'aggressive' | 'conservative' = entryMode === 'aggressive' ? 'conservative' : 'aggressive';
                    setEntryMode(next);
                    try {
                      window.localStorage.setItem('qh_entry_mode', next);
                    } catch {
                      // ignore
                    }
                  }}
                  title="Entry confirmation mode: Aggressive (Liquidation Close) vs Conservative (LTF Shift + Retest)"
                  style={{
                    padding: '5px 9px',
                    borderRadius: 6,
                    border: `1px solid ${entryMode === 'conservative' ? '#38BDF8' : border}`,
                    background: entryMode === 'conservative' ? 'rgba(56,189,248,0.14)' : bgSurface,
                    color: entryMode === 'conservative' ? '#38BDF8' : muted,
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                  }}
                >
                  Entry: {entryMode === 'conservative' ? 'Conservative (LTF Shift+Retest)' : 'Aggressive (Liq Close)'}
                </button>
                {summary && (
                  <div style={{ display: 'flex', gap: 6, fontFamily: 'JetBrains Mono, monospace', fontSize: 12 }}>
                    <span style={{ padding: '4px 10px', border: `1px solid ${border}`, borderRadius: 6, background: bgSurface }}>Signals: {summary.total_signals}</span>
                    <span style={{ padding: '4px 10px', border: '1px solid rgba(38,166,154,0.4)', borderRadius: 6, color: '#26A69A' }}>L: {summary.long_count}</span>
                    <span style={{ padding: '4px 10px', border: '1px solid rgba(239,83,80,0.4)', borderRadius: 6, color: '#EF5350' }}>S: {summary.short_count}</span>
                  </div>
                )}
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 14 }}>
              <div className="stat-card">
                <div style={{ fontSize: 11, color: muted, fontWeight: 600 }}>TREND DIRECTION &amp; ALIGNMENT</div>
                <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: (feat?.ema_spread ?? 0) >= 0 ? '#26A69A' : '#EF5350', marginTop: 6 }}>
                  {(feat?.ema_spread ?? 0) >= 0 ? 'Bullish Bias' : 'Bearish Bias'}
                  {feat?.ema_spread !== null && feat?.ema_spread !== undefined
                    ? ` (${feat.ema_spread >= 0 ? '+' : ''}${fmt(feat.ema_spread)})`
                    : ''}
                </div>
                <div style={{ fontSize: 12, color: muted, marginTop: 4 }}>
                  1H MTF: {feat?.mtf_trend_aligned ? 'Aligned' : 'Divergent'} · EMA21 ${fmt(feat?.ema_21)} · ADX {fmt(feat?.adx_14, 1)}
                </div>
              </div>

              <div className="stat-card">
                <div style={{ fontSize: 11, color: muted, fontWeight: 600 }}>VOLATILITY STATE</div>
                <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 6 }}>
                  {feat?.volatility_regime || 'Normal'}
                  {feat?.atr_pct ? ` (${(feat.atr_pct * 100).toFixed(2)}%)` : ''}
                </div>
                <div style={{ fontSize: 12, color: muted, marginTop: 4 }}>
                  Vol Z: {fmt(feat?.volume_zscore_20, 2)}σ · Ret Z: {fmt(feat?.return_zscore_20, 2)}σ
                </div>
              </div>

              <div className="stat-card">
                <div style={{ fontSize: 11, color: muted, fontWeight: 600 }}>ACTIVE SESSION</div>
                <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 6 }}>{feat?.session ?? '—'}</div>
                <div style={{ fontSize: 12, color: muted, marginTop: 4 }}>{feat ? sessionSubtitle(feat.session) : 'IST Session'}</div>
              </div>

              <div className="stat-card">
                <div style={{ fontSize: 11, color: muted, fontWeight: 600, marginBottom: 6 }}>SWEEP / FVG DETECTOR</div>
                {activeDetectors.length > 0 ? (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {activeDetectors.map((d) => (
                      <span key={d.label} style={{ fontSize: 11, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: d.color, background: d.bg, border: `1px solid ${d.border}`, padding: '4px 8px', borderRadius: 6 }}>{d.label}</span>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: muted }}>Scanning</div>
                )}
                <div style={{ fontSize: 12, color: muted, marginTop: 8 }}>{feat ? `20-bar H/L: $${fmt(feat.swing_high_20)} / $${fmt(feat.swing_low_20)}` : '—'}</div>
              </div>

              <div className="stat-card">
                <div style={{ fontSize: 11, color: muted, fontWeight: 600 }}>LIQUIDATION &amp; PA REGIME</div>
                <div style={{ fontSize: 16, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 6 }}>
                  {feat?.market_regime || 'RANGING_CHOP'}
                </div>
                <div style={{ fontSize: 11, color: muted, marginTop: 4, fontFamily: 'JetBrains Mono, monospace' }}>
                  Liq Spike Z: {fmt(feat?.liq_spike_z, 2)}σ · S/L Dist: {fmt(feat?.dist_to_short_liq_atr, 1)} / {fmt(feat?.dist_to_long_liq_atr, 1)} ATR
                </div>
                <div style={{ fontSize: 11, color: muted, marginTop: 3 }}>
                  1D {feat?.daily_bias || 'NEUTRAL'} · 1H {feat?.h1_bias || 'NEUTRAL'} · London {feat?.london_sweep_state || 'UNSWEPT'}
                </div>
              </div>
            </div>

            <QuantumConsensusPanel
              consensus={consensusResp}
              loading={consensusLoading}
              symbol={symbol}
              dark={dark}
              onRefresh={fetchConsensus}
            />

            <div className="chart-container">
              <div style={{ padding: '14px 20px', borderBottom: `1px solid ${border}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <span style={{ fontSize: 13, fontWeight: 600 }}>
                  Recent Signals Log (7-Gate Trust Proof &amp; Trend Lot Allocation)
                </span>
                <span style={{ fontSize: 12, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>Showing {recentSignals.length} of {summary?.total_signals ?? 0}</span>
              </div>
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12, textAlign: 'left' }}>
                  <thead>
                    <tr style={{ borderBottom: `1px solid ${border}`, background: bgSurface, color: muted, fontSize: 11 }}>
                      <th style={{ padding: '10px 12px' }}>Time (IST)</th>
                      <th style={{ padding: '10px 12px' }}>Trust Proof &amp; Lot Size</th>
                      <th style={{ padding: '10px 12px' }}>Strategy</th>
                      <th style={{ padding: '10px 12px' }}>Side</th>
                      <th style={{ padding: '10px 12px' }}>Entry / SL / TP</th>
                      <th style={{ padding: '10px 12px' }}>Plain-English Thesis</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentSignals.map((sig, i) => {
                      const score = sig.alpha_score ?? 50;
                      const scoreCol = score >= 75 ? '#059669' : score >= 55 ? '#D97706' : muted;
                      return (
                        <tr
                          key={`${sig.timestamp}-${i}`}
                          className="qh-row-clickable"
                          onClick={() => setInspectedSignal(sig)}
                          style={{ borderBottom: `1px solid ${border}` }}
                        >
                          <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', color: muted, whiteSpace: 'nowrap' }}>{fmtISTFull(sig.timestamp)}</td>
                          <td style={{ padding: '10px 12px' }}>
                            <SignalTrustAndLotBadges
                              compact
                              dark={dark}
                              trustScore={sig.trust_score}
                              trustGrade={sig.trust_grade}
                              trustGates={sig.trust_gates}
                              lotScaleLabel={sig.lot_scale_label}
                              trendTier={sig.trend_tier}
                              riskPct={sig.risk_pct}
                              riskUsd={sig.risk_usd}
                              riskInr={sig.risk_inr}
                              recommendedLots={sig.recommended_lots}
                              recommendedQty={sig.recommended_qty}
                            />
                            <div style={{ fontSize: 10, color: scoreCol, fontFamily: 'JetBrains Mono, monospace', marginTop: 3 }}>
                              Alpha {score}/100
                            </div>
                          </td>
                          <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>{sig.strategy || activeStrategy}</td>
                          <td style={{ padding: '10px 12px' }}>
                            <span style={{ fontSize: 10, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', padding: '3px 8px', borderRadius: 4, color: sig.side === 'LONG' ? '#059669' : '#DC2626', background: sig.side === 'LONG' ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)' }}>{sig.side}</span>
                          </td>
                          <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>
                            ${fmt(sig.entry_price)} · <span style={{ color: '#DC2626' }}>${fmt(sig.stop_loss)}</span> · <span style={{ color: '#059669' }}>${fmt(sig.take_profit)}</span>
                          </td>
                          <td style={{ padding: '10px 12px' }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
                              <span>{sig.human_summary || sig.reason}</span>
                              <span
                                style={{ fontSize: 10, fontWeight: 700, color: '#2563EB', whiteSpace: 'nowrap', fontFamily: 'JetBrains Mono, monospace' }}
                              >
                                Inspect Trade ↗
                              </span>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        )}

        {/* ── TAB 3: BACKTEST & QUANT LAB ─────────────────────────────────── */}
        {activeTab === 'backtest' && <BacktestLab symbol={symbol} resolution={resolution} dark={dark} />}

        {/* ── TAB 4: AI STRATEGY LAB & ADAPTIVE AUTOPSY ────────────────────── */}
        {activeTab === 'ai-lab' && (
          <AIStrategyLab
            defaultSymbol={symbol}
            defaultResolution={resolution}
            dark={dark}
            onUpgradeApplied={(_sym, stratId, ver) => {
              showToast(`Agent upgrade v${ver} applied to ${stratId}`);
              fetchSnapshot();
            }}
          />
        )}

        {/* ── TAB 5: RESEARCH LAB & LIVE RANKED LEADERBOARD ────────────────── */}
        {activeTab === 'research-lab' && (
          <ResearchLabPanel
            symbol={symbol}
            resolution={resolution}
            overview={researchOverview}
            loading={researchLoading}
            dark={dark}
            radarMode={radarMode}
            onChangeRadarMode={setRadarMode}
            onRefresh={fetchResearchLabOverview}
            replayActive={replayActive}
          />
        )}

        {/* ── NON-BLOATING RESEARCH LAB SLIDE-OVER DRAWER ─────────────────── */}
        {researchDrawerOpen && activeTab === 'workbench' && (
          <div
            onClick={() => setResearchDrawerOpen(false)}
            style={{
              position: 'fixed',
              inset: 0,
              background: 'rgba(0,0,0,0.48)',
              zIndex: 125,
              display: 'flex',
              justifyContent: 'flex-end',
            }}
          >
            <aside
              onClick={(e) => e.stopPropagation()}
              style={{
                width: 'min(920px, 94vw)',
                height: '100%',
                overflowY: 'auto',
                background: bgPanel,
                borderLeft: `1px solid ${border}`,
                boxShadow: '-12px 0 36px rgba(0,0,0,0.45)',
              }}
            >
              <ResearchLabPanel
                symbol={symbol}
                resolution={resolution}
                overview={researchOverview}
                loading={researchLoading}
                dark={dark}
                radarMode={radarMode}
                onChangeRadarMode={setRadarMode}
                onRefresh={fetchResearchLabOverview}
                replayActive={replayActive}
                isDrawer
                onClose={() => setResearchDrawerOpen(false)}
              />
            </aside>
          </div>
        )}

        {/* ── Hamburger [≡] Quant Hydra Workspace Drawer ───────────────────── */}
        {navDrawerOpen && (
          <div
            onClick={() => setNavDrawerOpen(false)}
            style={{
              position: 'fixed',
              inset: 0,
              background: 'rgba(0,0,0,0.45)',
              zIndex: 130,
              display: 'flex',
            }}
          >
            <aside
              onClick={(e) => e.stopPropagation()}
              style={{
                width: 280,
                height: '100%',
                background: bgPanel,
                borderRight: `1px solid ${border}`,
                padding: 16,
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
                boxShadow: '12px 0 32px rgba(0,0,0,0.4)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingBottom: 10, borderBottom: `1px solid ${border}` }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                  <HydraLogo size={26} dark={dark} />
                  <div>
                    <div style={{ fontSize: 14, fontWeight: 800 }}>Quant Hydra</div>
                    <div style={{ fontSize: 10, color: muted }}>Delta Exchange India</div>
                  </div>
                </div>
                <button type="button" onClick={() => setNavDrawerOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                  <X size={16} />
                </button>
              </div>

              <div style={{ fontSize: 10, fontWeight: 800, color: muted, letterSpacing: '0.08em' }}>WORKSPACES</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {[
                  { id: 'workbench', label: 'Chart Workbench', icon: <BarChart2 size={14} /> },
                  { id: 'research-lab', label: 'Research Lab & Rankings', icon: <Layers size={14} /> },
                  { id: 'features', label: 'Feature & Signal Lab', icon: <Activity size={14} /> },
                  { id: 'backtest', label: 'Backtest & Quant Lab', icon: <FlaskConical size={14} /> },
                  { id: 'ai-lab', label: 'AI Strategy Lab', icon: <Cpu size={14} /> },
                ].map((tab) => {
                  const active = activeTab === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => {
                        setActiveTab(tab.id as typeof activeTab);
                        setNavDrawerOpen(false);
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 9,
                        padding: '8px 10px',
                        borderRadius: 6,
                        border: 'none',
                        background: active ? '#2962FF' : bgSurface,
                        color: active ? '#FFFFFF' : ink,
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: 'pointer',
                        textAlign: 'left',
                      }}
                    >
                      {tab.icon}
                      <span>{tab.label}</span>
                    </button>
                  );
                })}
              </div>

              <div style={{ borderTop: `1px solid ${border}`, paddingTop: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
                <button
                  type="button"
                  onClick={() => {
                    setNavDrawerOpen(false);
                    openManualBacktestWindow();
                  }}
                  style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '7px 10px', borderRadius: 6, background: bgSurface, border: `1px solid ${border}`, color: '#3B82F6', fontSize: 11.5, fontWeight: 700, cursor: 'pointer' }}
                >
                  <span>Manual Backtest Window</span>
                  <ExternalLink size={12} />
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setNavDrawerOpen(false);
                    setGuideOpen(true);
                  }}
                  style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '7px 10px', borderRadius: 6, background: bgSurface, border: `1px solid ${border}`, color: ink, fontSize: 11.5, fontWeight: 600, cursor: 'pointer' }}
                >
                  <span>How It Works Guide</span>
                  <HelpCircle size={13} style={{ color: '#2563EB' }} />
                </button>
                <button
                  type="button"
                  onClick={handleSendDailyReport}
                  disabled={sendingDailyReport}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '8px 10px',
                    borderRadius: 6,
                    background: sendingDailyReport ? bgSurface : 'rgba(38,166,154,0.14)',
                    border: '1px solid rgba(38,166,154,0.45)',
                    color: '#26A69A',
                    fontSize: 11.5,
                    fontWeight: 700,
                    cursor: sendingDailyReport ? 'wait' : 'pointer',
                    opacity: sendingDailyReport ? 0.7 : 1,
                  }}
                >
                  <span>{sendingDailyReport ? '⏳ Sending 24h Report…' : '📨 Send 24h Report to Telegram'}</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setNavDrawerOpen(false);
                    setPlusMenuOpen(true);
                    setMarketInfoExpanded(true);
                  }}
                  style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '7px 10px', borderRadius: 6, background: bgSurface, border: `1px solid ${border}`, color: ink, fontSize: 11.5, fontWeight: 600, cursor: 'pointer' }}
                >
                  <span>Market Info &amp; Metrics</span>
                  <Info size={13} style={{ color: '#2962FF' }} />
                </button>
              </div>
            </aside>
          </div>
        )}

        {/* ── TradingView Symbol Search Modal ──────────────────────────────── */}
        {symbolSearchOpen && (
          <div
            onClick={() => setSymbolSearchOpen(false)}
            style={{
              position: 'fixed',
              inset: 0,
              background: 'rgba(0,0,0,0.52)',
              zIndex: 135,
              display: 'flex',
              alignItems: 'flex-start',
              justifyContent: 'center',
              paddingTop: 72,
            }}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={{
                width: 440,
                maxWidth: 'calc(100vw - 24px)',
                background: bgPanel,
                border: `1px solid ${border}`,
                borderRadius: 10,
                overflow: 'hidden',
                boxShadow: '0 20px 50px rgba(0,0,0,0.5)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', borderBottom: `1px solid ${border}` }}>
                <Search size={15} style={{ color: muted }} />
                <input
                  type="text"
                  autoFocus
                  placeholder="Search symbol (ETHUSD, BTCUSD, XAUTUSD, SOLUSD, ZECUSD, XRPUSD)…"
                  value={symbolQuery}
                  onChange={(e) => setSymbolQuery(e.target.value)}
                  style={{ flex: 1, background: 'transparent', border: 'none', outline: 'none', color: ink, fontSize: 13, fontFamily: 'JetBrains Mono, monospace' }}
                />
                <button type="button" onClick={() => setSymbolSearchOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                  <X size={15} />
                </button>
              </div>
              <div style={{ maxHeight: 300, overflowY: 'auto', padding: 6, display: 'flex', flexDirection: 'column', gap: 3 }}>
                {SYMBOLS.filter((s) => s.toLowerCase().includes(symbolQuery.trim().toLowerCase())).map((s) => {
                  const active = s === symbol;
                  return (
                    <button
                      key={s}
                      type="button"
                      onClick={() => {
                        setSymbolSearchOpen(false);
                        setSymbol(s);
                      }}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        padding: '9px 12px',
                        borderRadius: 6,
                        border: 'none',
                        background: active ? 'rgba(41,98,255,0.16)' : 'transparent',
                        color: active ? '#2962FF' : ink,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 12.5,
                        fontWeight: 700,
                        cursor: 'pointer',
                      }}
                    >
                      <span>{s}</span>
                      <span style={{ fontSize: 10, color: muted }}>DELTA PERPETUAL</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

        {/* ── Create Price / Indicator Alert Modal ─────────────────────────── */}
        {alertModalOpen && (
          <div
            onClick={() => setAlertModalOpen(false)}
            style={{
              position: 'fixed',
              inset: 0,
              background: 'rgba(0,0,0,0.52)',
              zIndex: 138,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={{
                width: 390,
                maxWidth: 'calc(100vw - 24px)',
                background: bgPanel,
                border: `1px solid ${border}`,
                borderRadius: 10,
                padding: 16,
                boxShadow: '0 20px 50px rgba(0,0,0,0.5)',
                display: 'flex',
                flexDirection: 'column',
                gap: 11,
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontWeight: 800, fontSize: 13.5 }}>
                  <AlarmClockPlus size={16} style={{ color: '#FF9800' }} />
                  <span>Create Alert on {symbol}</span>
                </div>
                <button type="button" onClick={() => setAlertModalOpen(false)} style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}>
                  <X size={15} />
                </button>
              </div>

              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ fontSize: 10.5, fontWeight: 700, color: muted }}>CONDITION</span>
                <select
                  value={alertDraftCondition}
                  onChange={(e) => {
                    const nextC = e.target.value as AlertConditionCode;
                    setAlertDraftCondition(nextC);
                    setAlertDraftColor(nextC === 'RP_SWEEP' || nextC === 'CONFLUENCE_75' ? '#2962FF' : '#FF9800');
                  }}
                  style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '7px 9px', fontSize: 12, fontFamily: 'JetBrains Mono, monospace' }}
                >
                  <option value="CROSSING">Crossing</option>
                  <option value="CROSSING_UP">Crossing Up</option>
                  <option value="CROSSING_DOWN">Crossing Down</option>
                  <option value="RP_SWEEP">RP Sweep</option>
                  <option value="CONFLUENCE_75">Confluence &gt;= 75%</option>
                </select>
              </label>

              {alertDraftCondition !== 'RP_SWEEP' && alertDraftCondition !== 'CONFLUENCE_75' && (
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={{ fontSize: 10.5, fontWeight: 700, color: muted }}>TARGET PRICE ($)</span>
                  <input
                    type="number"
                    step="any"
                    value={alertDraftPrice}
                    onChange={(e) => setAlertDraftPrice(e.target.value)}
                    style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '7px 9px', fontSize: 12.5, fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}
                  />
                </label>
              )}

              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <span style={{ fontSize: 10.5, fontWeight: 700, color: muted }}>LINE COLOR</span>
                {[
                  { label: 'Orange', val: '#FF9800' },
                  { label: 'Blue', val: '#2962FF' },
                ].map((c) => (
                  <button
                    key={c.val}
                    type="button"
                    onClick={() => setAlertDraftColor(c.val)}
                    style={{
                      padding: '4px 10px',
                      borderRadius: 5,
                      border: `1.5px solid ${alertDraftColor === c.val ? c.val : border}`,
                      background: alertDraftColor === c.val ? `${c.val}24` : bgSurface,
                      color: c.val,
                      fontSize: 11,
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    {c.label}
                  </button>
                ))}
              </div>

              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ fontSize: 10.5, fontWeight: 700, color: muted }}>MESSAGE (OPTIONAL)</span>
                <input
                  type="text"
                  placeholder={`${symbol} alert notification note`}
                  value={alertDraftMessage}
                  onChange={(e) => setAlertDraftMessage(e.target.value)}
                  style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '7px 9px', fontSize: 12 }}
                />
              </label>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4, gap: 8 }}>
                <button
                  type="button"
                  onClick={() => {
                    setAlertModalOpen(false);
                    setAlertsDrawerOpen(true);
                  }}
                  style={{ background: bgSurface, color: muted, border: `1px solid ${border}`, borderRadius: 6, padding: '7px 10px', fontSize: 11, fontWeight: 600, cursor: 'pointer' }}
                >
                  View Alerts Drawer
                </button>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    onClick={() => setAlertModalOpen(false)}
                    style={{ background: bgSurface, color: ink, border: `1px solid ${border}`, borderRadius: 6, padding: '7px 12px', fontSize: 11.5, fontWeight: 600, cursor: 'pointer' }}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      void createAlertOnServer({
                        condition: alertDraftCondition,
                        targetPrice: Number(alertDraftPrice) || null,
                        message: alertDraftMessage,
                        color: alertDraftColor,
                      });
                      setAlertModalOpen(false);
                      setAlertsDrawerOpen(true);
                    }}
                    style={{ background: '#FF9800', color: '#FFFFFF', border: 'none', borderRadius: 6, padding: '7px 14px', fontSize: 11.5, fontWeight: 800, cursor: 'pointer' }}
                  >
                    Create Alert
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        <IndicatorsModal
          open={indModalOpen}
          dark={dark}
          catalog={indCatalog}
          activeIndicators={activeIndicators}
          onClose={() => setIndModalOpen(false)}
          onAddIndicator={handleAddIndicator}
          onToggleVisible={handleToggleIndicatorVisible}
          onRemoveIndicator={handleRemoveIndicator}
        />

        <SystemGuideModal
          open={guideOpen}
          dark={dark}
          symbol={symbol}
          resolution={resolution}
          candleCount={candles.length}
          signalCount={summary?.total_signals ?? 0}
          regime={regime}
          consensusVerdict={consensusResp?.committee?.committee_verdict}
          connStatus={connStatus}
          onClose={() => setGuideOpen(false)}
        />

        <SignalReplayModal
          isOpen={Boolean(inspectedSignal)}
          signal={inspectedSignal}
          symbol={symbol}
          resolution={resolution}
          candles={candles}
          dark={dark}
          onClose={handleCloseSignalReplay}
        />

        {activeTab !== 'workbench' && (
          <footer style={{ marginTop: 28, paddingTop: 16, borderTop: `1px solid ${border}`, display: 'flex', justifyContent: 'space-between', fontSize: 11, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
            <span>Quant Hydra v0.5.0 — Institutional Quant Research &amp; Signal Suite</span>
            <span>Delta Exchange India · Quantitative Analytics · IST (UTC+5:30)</span>
          </footer>
        )}
      </main>
    </div>
  );
}
