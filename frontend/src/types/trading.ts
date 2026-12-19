export type SymbolCode = 'ETHUSD' | 'BTCUSD' | 'XAUTUSD' | 'SOLUSD' | 'ZECUSD' | 'XRPUSD';
export type TimeframeCode = '1m' | '3m' | '5m' | '15m' | '30m' | '1h' | '4h' | '1d';
export type ChartStyle = 'candles' | 'hollow' | 'line' | 'area';
export type ThemeMode = 'light' | 'dark';

export type StrategyId =
  | 'none'
  | 'rp-strategy'
  | 'qhs-strategy'
  | 'brad-goh-market-structure'
  | 'crt-strategy'
  | 'session-orb'
  | 'retracement_finder'
  | 'whale-bank-liquidity'
  | 'all'
  | 'trend_liquidity_sweep';

export type QhsSlopeMode = 'ATR' | 'Stdev' | 'Linreg';

export type BradGohSuiteKey =
  | 'crt'
  | 'market_structure'
  | 'market_shift_scalper'
  | 'liquidity_targeting'
  | 'dlc_mechanical'
  | 'order_blocks_pd';

export type BradGohSuiteState = Record<BradGohSuiteKey, boolean>;

export interface AdaptiveConceptPillarScore {
  side: 'LONG' | 'SHORT';
  concept_score_pct: number;
  threshold_pct: number;
  passes: boolean;
  atr_tolerance: number;
  atr_pct: number;
  pillars: {
    htf_structure: number;
    location_pd: number;
    liquidity_sweep: number;
    market_shift_disp: number;
    volume_regime: number;
  };
}

export interface AdaptiveConceptSnapshot {
  available: boolean;
  threshold_pct: number;
  dominant_side: 'LONG' | 'SHORT' | 'NEUTRAL' | string;
  best_score_pct: number;
  adaptive_ready: boolean;
  atr_tolerance?: number;
  atr_pct?: number;
  bullish?: AdaptiveConceptPillarScore;
  bearish?: AdaptiveConceptPillarScore;
}

export type DrawingTool =
  | 'crosshair'
  | 'dot_cursor'
  | 'arrow_cursor'
  | 'eraser'
  // Lines & Channels
  | 'trendline'
  | 'ray'
  | 'infoline'
  | 'extended_line'
  | 'trend_angle'
  | 'hline'
  | 'hray'
  | 'vline'
  | 'crossline'
  | 'parallel_channel'
  | 'regression_trend'
  | 'flat_channel'
  | 'disjoint_channel'
  // Gann & Fibonacci
  | 'fib'
  | 'fib_extension'
  | 'pitchfork'
  | 'schiff_pitchfork'
  // Brushes, Arrows & Geometric Shapes
  | 'brush'
  | 'highlighter'
  | 'arrow_marker'
  | 'arrow'
  | 'arrow_up'
  | 'arrow_down'
  | 'rect'
  | 'rotated_rect'
  | 'path'
  | 'circle'
  | 'ellipse'
  | 'polyline'
  | 'triangle'
  | 'arc'
  | 'curve'
  // Text & Annotations
  | 'text'
  | 'anchored_text'
  | 'note'
  | 'price_note'
  | 'pin'
  | 'callout'
  | 'comment'
  | 'price_label'
  | 'signpost'
  | 'flag'
  // Patterns & Waves
  | 'xabcd'
  | 'head_and_shoulders'
  | 'elliott_impulse'
  | 'elliott_correction'
  // Prediction & Measurement
  | 'long_pos'
  | 'short_pos'
  | 'forecast'
  | 'date_range'
  | 'price_range'
  | 'date_price_range'
  | 'measure';

export type MagnetStrength = 'off' | 'weak' | 'strong';

export type IndicatorCategory = 'Trend' | 'Momentum' | 'Volatility' | 'Volume';

export interface IndicatorCatalogItem {
  id: string;
  base: string;
  name: string;
  category: IndicatorCategory;
  pane: 'overlay' | 'oscillator';
  default_params: Record<string, number | boolean | string>;
  color: string;
}

export interface ActiveIndicator {
  uid: string;
  id: string;
  name: string;
  pane: 'overlay' | 'oscillator';
  visible: boolean;
  color: string;
  params: Record<string, number | boolean | string>;
}

export interface LuxTrendlineSegment {
  id: string;
  side: 'UPPER' | 'LOWER';
  t1: number;
  p1: number;
  t2: number;
  p2: number;
  slope: number;
  broken: boolean;
  break_time: number | null;
  color?: string;
}

export interface LuxTrendlineBreak {
  time: number;
  side: 'BULL_BREAK' | 'BEAR_BREAK';
  label: string;
  price: number;
  line_price: number;
  close: number;
  position: 'aboveBar' | 'belowBar';
  color: string;
}

export interface LuxTrendlinesData {
  length: number;
  slope_mult: number;
  calc_method: 'ATR' | 'Stdev' | 'Linreg' | string;
  backpaint: boolean;
  upper: (number | null)[];
  lower: (number | null)[];
  segments: LuxTrendlineSegment[];
  breaks: LuxTrendlineBreak[];
  latest?: {
    upper: number | null;
    lower: number | null;
    slope_ph: number;
    slope_pl: number;
    upos: number;
    dnos: number;
    last_break_side: string | null;
    last_break_time: number | null;
  };
}

export interface LuxSessionBox {
  id: string;
  name: 'Sydney' | 'Tokyo' | 'London' | 'New York' | string;
  ist_window: string;
  date_ist: string;
  t_start: number;
  t_end: number;
  high: number;
  low: number;
  mid: number;
  open_price: number;
  close_price: number;
  active: boolean;
  color: string;
  border_color: string;
}

export interface LuxSessionsData {
  show_midpoints: boolean;
  sessions: LuxSessionBox[];
  latest_sessions: Record<string, LuxSessionBox>;
}

export interface RedFolderEvent {
  id: string;
  title: string;
  currency: string;
  impact: 'High' | string;
  timestamp: number;
  ist_datetime: string;
  ist_day: string;
  ist_time_label: string;
  forecast: string;
  previous: string;
  actual?: string;
  minutes_until: number;
  is_danger_window: boolean;
}

export interface RedFolderCalendarResponse {
  currencies: string[];
  supported_currencies: string[];
  now_ts: number;
  now_ist: string;
  cache_ttl_sec: number;
  cache_age_sec: number;
  source_status: 'LIVE' | 'CACHED' | 'STALE_CACHE_FALLBACK' | 'OFFLINE_FALLBACK' | string;
  is_danger_window: boolean;
  active_danger_event: RedFolderEvent | null;
  next_event: RedFolderEvent | null;
  upcoming_events: RedFolderEvent[];
  week_events: RedFolderEvent[];
  count: number;
}

export interface ConfluenceVoteItem {
  name: string;
  weight: number;
  vote: number;
  signal_label: string;
  detail: string;
}

export interface ConfluenceZone {
  low: number;
  high: number;
  mid: number;
  signal_count: number;
  is_high_probability: boolean;
  direction: 'Rejection Resistance' | 'Bounce Support' | 'Pivot Battleground' | string;
  bias: 'BULLISH' | 'BEARISH' | 'NEUTRAL' | string;
  tags: string[];
  distance_pct: number;
  distance_atr: number;
}

export interface WhaleLiquidityLine {
  id: string;
  kind: 'EQH' | 'EQL' | string;
  label: string;
  side: 'BULLISH' | 'BEARISH' | string;
  price: number;
  t1: number;
  pivot2_time?: number;
  t2: number;
  confirmed_idx?: number;
  swept: boolean;
  swept_idx?: number | null;
  swept_time?: number | null;
  detail?: string;
}

export interface WhaleTrapMarker {
  idx?: number;
  time: number;
  kind: 'SWEPT' | 'ABSORB' | 'INDUCEMENT_TRAP' | 'FAKEOUT_SWEEP' | 'POST_NEWS_DRIFT' | string;
  side: 'BULLISH' | 'BEARISH' | 'LONG' | 'SHORT' | string;
  price: number;
  swept_level?: number;
  vol_ratio?: number;
  label: string;
  detail?: string;
  severity?: string;
}

export interface WhaleAntiTrapState {
  inducement_trap_active: boolean;
  inducement_trap_side?: 'LONG' | 'SHORT' | null;
  second_sweep_ready: boolean;
  second_sweep_side?: 'LONG' | 'SHORT' | null;
  fakeout_sweep_active: boolean;
  second_move_ready_side?: 'LONG' | 'SHORT' | null;
  news_suppressed: boolean;
  post_news_slow_drift_side?: 'LONG' | 'SHORT' | null;
  inducement_count: number;
  fakeout_count: number;
}

export interface WhaleSqueezeGuard {
  flag: 'BALANCED' | 'LONG_SQUEEZE_RISK' | 'SHORT_SQUEEZE_RISK' | string;
  bias_vote: number;
  funding_rate: number;
  open_interest: number;
  prev_open_interest?: number | null;
  oi_rising: boolean;
  at_resistance?: boolean;
  at_support?: boolean;
  detail: string;
}

export interface WhaleInducementLevel {
  id?: string;
  side: 'BULLISH' | 'BEARISH' | string;
  label: string;
  price: number;
  t1?: number;
  t2?: number;
  confirmed_idx?: number;
  swept?: boolean;
  swept_idx?: number | null;
  swept_time?: number | null;
  detail?: string;
}

export interface WhalePsychologyPayload {
  symbol: string;
  vote: number;
  signal_label: string;
  status_label: string;
  detail: string;
  squeeze_guard: WhaleSqueezeGuard;
  liquidity_lines: WhaleLiquidityLine[];
  trap_markers: WhaleTrapMarker[];
  inducement_levels?: WhaleInducementLevel[];
  round_numbers?: number[];
  opposing_target?: number | null;
  eqh_active?: number | null;
  eql_active?: number | null;
  anti_trap?: WhaleAntiTrapState;
}

export interface ConfluenceRadarResponse {
  symbol: string;
  resolution: string;
  strategy?: string;
  timestamp: number;
  close: number;
  atr_14: number;
  bullish_prob: number;
  bearish_prob: number;
  neutral_prob: number;
  dominant_bias: 'STRONG BUY' | 'BUY' | 'NEUTRAL / CHOP' | 'SELL' | 'STRONG SELL' | string;
  agree_count: number;
  total_votes: number;
  directional_votes?: number;
  agreeing_indicators: string[];
  disagreeing_indicators: string[];
  neutral_indicators: string[];
  votes: ConfluenceVoteItem[];
  cluster_tolerance: number;
  confluence_zones: ConfluenceZone[];
  high_probability_zones: ConfluenceZone[];
  top_upside_rejection: ConfluenceZone | null;
  top_downside_bounce: ConfluenceZone | null;
  timesfm_cone?: TimesFMConeResponse;
  knn_grader?: { grade?: number; win_pct?: number; bull_win_pct?: number; bear_win_pct?: number };
  orb_hit_map?: { capped_targets?: string[]; targets?: Record<string, { price?: number | null; hit_rate_pct: number; samples: number; capped: boolean }> };
  whale_psychology?: WhalePsychologyPayload;
  adaptive_concept?: AdaptiveConceptSnapshot;
  news_guard: {
    is_danger_window: boolean;
    penalty_pct: number;
    status_label?: string;
    active_danger_event: RedFolderEvent | null;
    next_event: RedFolderEvent | null;
    source_status: string;
  };
}

export interface IndicatorComputeResponse {
  symbol: string;
  resolution: string;
  count: number;
  timestamps: number[];
  catalog: IndicatorCatalogItem[];
  indicators: Record<string, Record<string, unknown>>;
}

export interface CandlestickPatternMeta {
  id: string;
  code: string;
  name: string;
  bias: 'BULLISH' | 'BEARISH' | 'NEUTRAL';
  group: string;
}

export interface CandlestickPatternStat extends CandlestickPatternMeta {
  raw_count: number;
  high_confluence_count: number;
  win_rate_5bar_pct: number | null;
  evaluated_bars: number;
}

export interface CandlestickPatternEvent {
  time: number;
  id: string;
  code: string;
  name: string;
  group: string;
  bias: 'BULLISH' | 'BEARISH' | 'NEUTRAL';
  price: number;
  close: number;
  atr_body_ratio: number;
  volume_ratio: number;
  is_high_confluence: boolean;
  confluence_reasons: string[];
  hist_win_rate_5bar_pct: number | null;
  hist_sample_count: number;
  position: 'aboveBar' | 'belowBar' | 'inBar';
  color: string;
  secondary_patterns?: string[];
}

export interface CandlestickPatternsResponse {
  symbol: string;
  resolution: string;
  count: number;
  total_detected: number;
  high_confluence_only: boolean;
  confluence_zone_only?: boolean;
  min_rel_volume: number;
  catalog: CandlestickPatternMeta[];
  pattern_stats: Record<string, CandlestickPatternStat>;
  events: CandlestickPatternEvent[];
}

export interface SurvivalGateResult {
  passed: boolean;
  reasons: string[];
  thresholds: {
    min_profit_factor: number;
    min_net_pnl_usd: number;
    min_trade_count: number;
    min_oos_is_sharpe_decay: number;
    max_mc_p95_dd_pct: number;
  };
  metrics: {
    profit_factor: number;
    net_pnl_usd: number;
    total_trades: number;
    oos_is_sharpe_decay: number | null;
    mc_p95_max_dd_pct: number | null;
  };
}

export interface ChartAnchor {
  time: number;
  price: number;
}

export interface PositionConfig {
  entryPrice: number;
  stopPrice: number;
  targetPrice: number;
  rightTime: number;
  accountSize: number;
  riskPct: number;
  fixedRiskUsd: number;
  useFixedRisk: boolean;
  contractMultiplier: number;
}

export interface DrawingItem {
  id: string;
  tool: Exclude<DrawingTool, 'crosshair' | 'dot_cursor' | 'arrow_cursor' | 'eraser'>;
  points: ChartAnchor[];
  color: string;
  fillColor: string;
  fillOpacity: number;
  lineWidth: 1 | 2 | 3 | 4;
  lineStyle: 'solid' | 'dashed' | 'dotted';
  locked?: boolean;
  text?: string;
  position?: PositionConfig;
}

export type AlertConditionCode =
  | 'CROSSING'
  | 'CROSSING_UP'
  | 'CROSSING_DOWN'
  | 'RP_SWEEP'
  | 'CONFLUENCE_75';

export interface PriceAlert {
  id: string | number;
  symbol: SymbolCode;
  resolution?: string;
  condition?: AlertConditionCode;
  condition_label?: string;
  target_price?: number | null;
  price: number;
  last_price?: number | null;
  direction: 'above' | 'below';
  triggered: boolean;
  active?: boolean;
  label: string;
  message?: string;
  color?: string;
  triggered_at?: number | null;
  trigger_detail?: string;
  created_at?: number;
}

export interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface Ticker {
  mark_price?: number;
  spot_price?: number;
  volume?: number;
  volume_24h?: number;
  open_interest?: number;
  funding_rate?: number;
  best_bid?: number;
  best_ask?: number;
  close?: number;
}

export interface LatestFeatures {
  ema_21: number | null;
  ema_50: number | null;
  ema_spread: number | null;
  ema_slope: number | null;
  adx_14: number | null;
  rsi_14: number | null;
  atr_14: number | null;
  atr_pct: number | null;
  swing_high_20: number | null;
  swing_low_20: number | null;
  bull_sweep: boolean;
  bear_sweep: boolean;
  bull_fvg: boolean;
  bear_fvg: boolean;
  session: string;
  return_zscore_20?: number;
  volume_zscore_20?: number;
  volatility_regime?: string;
  market_regime?: string;
  mtf_trend_aligned?: boolean;
  daily_bias?: string;
  h4_bias?: string;
  h1_bias?: string;
  m15_bias?: string;
  london_sweep_state?: string;
  liq_long_usd?: number;
  liq_short_usd?: number;
  liq_net_delta?: number;
  liq_spike_z?: number;
  nearest_short_liq_price?: number | null;
  nearest_long_liq_price?: number | null;
  dist_to_short_liq_atr?: number;
  dist_to_long_liq_atr?: number;
  post_liq_flush_bull?: boolean;
  post_liq_flush_bear?: boolean;
  close: number;
  timestamp: number;
}

export interface OverlayPoint {
  time: number;
  ema_21: number | null;
  ema_50: number | null;
  swing_high_20: number | null;
  swing_low_20: number | null;
  bull_fvg: boolean;
  bear_fvg: boolean;
  fvg_top: number | null;
  fvg_bottom: number | null;
}

export interface StrategyOverlayLine {
  id?: string;
  p1: ChartAnchor;
  p2: ChartAnchor;
  color: string;
  style: 'solid' | 'dashed';
  label: string;
  swept?: boolean;
  detail?: string;
}

export interface StrategyOverlayZone {
  id: string;
  t1: number;
  t2: number;
  top: number;
  bottom: number;
  color: string;
  label: string;
  mitigated?: boolean;
  tier?: 'EXTREME_ORIGIN' | 'DECISIONAL' | string;
}

export interface OrderBlockItem {
  id: string;
  dir: 'BULL' | 'BEAR';
  tier: 'EXTREME_ORIGIN' | 'DECISIONAL' | string;
  structure_event: 'BOS' | 'CHoCH' | string;
  fvg_confirmed: boolean;
  t1: number;
  t2: number;
  end_time?: number;
  top: number;
  bottom: number;
  mid: number;
  mitigated: boolean;
  mitigated_time?: number | null;
  status: 'UNMITIGATED' | 'MITIGATED' | string;
  color: string;
  label: string;
}

export interface OrderBlocksIndicatorPayload {
  times?: number[];
  line?: (number | null)[];
  equilibrium?: (number | null)[];
  upper?: (number | null)[];
  lower?: (number | null)[];
  pd_zone?: string[];
  order_blocks: OrderBlockItem[];
  unmitigated_count?: number;
  mitigated_count?: number;
  current_pd?: {
    swing_low: number;
    swing_high: number;
    equilibrium: number;
    zone: 'PREMIUM' | 'DISCOUNT' | 'EQUILIBRIUM' | string;
    pct: number;
    allow_long: boolean;
    allow_short: boolean;
  };
}

export interface StrategyOverlayMarker {
  time: number;
  position: 'aboveBar' | 'belowBar';
  color: string;
  shape: 'circle' | 'square' | 'arrowUp' | 'arrowDown';
  text: string;
  price?: number | null;
  confirm_time?: number;
  detail?: string;
}

export interface RpAwaitingStatus {
  awaiting_1h_close?: boolean;
  strategy?: string;
  side?: 'LONG' | 'SHORT' | 'BOTH' | string;
  sweep_label?: string;
  sweep_ts?: number;
  sweep_price?: number;
  target_h1_close_ts?: number;
  seconds_to_1h_close?: number;
  text?: string;
}

export interface StrategyOverlays {
  lines: StrategyOverlayLine[];
  zones: StrategyOverlayZone[];
  markers: StrategyOverlayMarker[];
  status?: RpAwaitingStatus | null;
}

export interface TrustGateItem {
  gate_number: number;
  id: string;
  name: string;
  passed: boolean;
  score: number;
  max_score: number;
  actual_value: string;
  requirement: string;
  explanation: string;
}

export interface TradeSignal {
  timestamp: number;
  datetime: string;
  side: 'LONG' | 'SHORT';
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  contracts: number;
  risk_reward: number;
  session: string;
  reason: string;
  strategy?: string;
  alpha_score?: number;
  human_summary?: string;
  trend_tier?: string;
  risk_pct?: number;
  risk_usd?: number;
  risk_inr?: number;
  recommended_lots?: number;
  recommended_qty?: number;
  lot_scale_label?: string;
  probability_multiplier?: number;
  trust_score?: number;
  trust_grade?: string;
  trust_gates?: TrustGateItem[];
  htf_bias_tag?: string | null;
  risk_multiplier?: number;
  risk_r_multiplier?: number;
  risk_mode_label?: string | null;
  confluence_pct?: number | null;
  tp1_price?: number | null;
  tp2_price?: number | null;
  tp3_price?: number | null;
  tp1_rr?: number | null;
  tp2_rr?: number | null;
  tp3_rr?: number | null;
  rp_invalid_sl?: number | null;
  entry_zone?: number[] | null;
  opposing_liquidity_tp?: number | null;
}

export interface SignalSummary {
  total_signals: number;
  long_count: number;
  short_count: number;
  by_session: Record<string, number>;
  by_strategy?: Record<string, number>;
}

export interface SignalsResponse {
  symbol: string;
  resolution: string;
  strategy: string;
  available_strategies?: string[];
  latest_features: LatestFeatures;
  signals: TradeSignal[];
  summary: SignalSummary;
  overlays?: OverlayPoint[];
  strategy_overlays?: StrategyOverlays;
  rp_status?: RpAwaitingStatus | null;
  qhs_adaptive?: {
    m1_underperforming?: boolean;
    base_fvg_atr_floor?: number;
    method1?: { wins: number; losses: number; trades: number; win_rate: number; profit_factor: number };
    method2?: { wins: number; losses: number; trades: number; win_rate: number; profit_factor: number };
  };
  qhs_slope_mode?: QhsSlopeMode | string;
  timesfm_cone?: TimesFMConeResponse;
  orb_hit_map?: { capped_targets?: string[]; targets?: Record<string, { price?: number | null; hit_rate_pct: number; samples: number; capped: boolean }> };
  whale_psychology?: WhalePsychologyPayload;
  adaptive_concept?: AdaptiveConceptSnapshot;
  order_blocks?: OrderBlocksIndicatorPayload;
  brad_goh_modules?: Record<string, boolean> | null;
  entry_mode?: 'aggressive' | 'conservative' | string;
  account_equity?: number;
  strict_trend_only?: boolean;
}

export interface BacktestMetrics {
  initial_capital: number;
  final_equity: number;
  net_pnl_usd: number;
  net_pnl_pct: number;
  gross_pnl_usd: number;
  total_fees_usd: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  profit_factor: number;
  expectancy_usd: number;
  expectancy_r: number;
  max_drawdown_pct: number;
  max_drawdown_usd: number;
  sharpe_ratio: number;
  sortino_ratio?: number;
  calmar_ratio?: number;
  gst_usd?: number;
  total_fees_with_gst_usd?: number;
  net_pnl_after_gst_usd?: number;
  interpretations?: Record<string, string>;
  avg_win_usd: number;
  avg_loss_usd: number;
  avg_mfe_r: number;
  avg_mae_r: number;
  closed_bars_count?: number;
  consensus_filter?: boolean;
  consensus_evaluated?: number;
  consensus_approved?: number;
  consensus_vetoed?: number;
  survival_gate?: SurvivalGateResult;
}

export interface KronosForecast {
  p10_path: number[];
  p50_median_path: number[];
  p90_path: number[];
  horizon_timestamps: number[];
  p10_end: number;
  p50_end: number;
  p90_end: number;
  expected_drift_pct: number;
  tp_before_sl_prob: number;
  forecast_regime: 'Bullish Expansion' | 'Bearish Expansion' | 'Mean-Reverting Range';
  current_price: number;
  stop_loss: number;
  take_profit: number;
  side: 'LONG' | 'SHORT';
  codebook_state: string;
  recent_tokens: number[];
  backend: string;
  latency_ms: number;
}

export interface MarketSwarmState {
  squeeze_score: number;
  dominant_cohort: string;
  nearest_liquidity_magnet: number;
  liquidity_pools: { label: string; price: number; bias: string }[];
  cohort_flows: Record<string, number>;
  swarm_thesis: string;
  steps_simulated: number;
  latency_ms: number;
}

export interface AdversarialCommitteeState {
  bull_score: number;
  bear_score: number;
  memory_adjustment: number;
  net_conviction: number;
  committee_verdict: 'APPROVED' | 'REDUCED_SIZE' | 'VETOED';
  bull_arguments: string[];
  bear_counter_arguments: string[];
  recommended_risk_pct: number;
  risk_tiers: { conservative: number; neutral: number; aggressive: number };
  lessons_considered: number;
  bull_analyst_approved?: boolean;
  bear_critic_approved?: boolean;
  two_r_unlocked?: boolean;
  two_r_gate_reason?: string;
}

export interface DecisionMemoryLesson {
  id?: number;
  symbol: string;
  strategy: string;
  session: string;
  regime: string;
  side?: string;
  outcome: string;
  r_multiple: number;
  net_pnl?: number;
  lesson_text: string;
  source?: string;
  ts: number;
}

export interface QuantConsensusResponse {
  symbol: string;
  resolution: string;
  strategy: string;
  evaluated_bar_ts: number;
  is_synthetic_probe: boolean;
  active_signal: Record<string, unknown>;
  kronos: KronosForecast;
  swarm: MarketSwarmState;
  committee: AdversarialCommitteeState;
  trend_tier?: string;
  allocated_risk_pct?: number;
  risk_pct?: number;
  risk_usd?: number;
  risk_inr?: number;
  recommended_lots?: number;
  recommended_qty?: number;
  lot_scale_label?: string;
  probability_multiplier?: number;
  trust_score?: number;
  trust_grade?: string;
  trust_gates?: TrustGateItem[];
  indicator_regime_mode?: string;
  bull_analyst_approved?: boolean;
  bear_critic_approved?: boolean;
  two_r_unlocked?: boolean;
  two_r_gate_reason?: string;
  decision_memory: DecisionMemoryLesson[];
}

export interface WalkForwardResult {
  available: boolean;
  train_bars?: number;
  test_bars?: number;
  in_sample?: BacktestMetrics;
  out_of_sample?: BacktestMetrics;
  passed?: boolean;
  verdict?: string;
  reason?: string;
}

export interface MonteCarloResult {
  n_runs: number;
  median_final_equity: number;
  p05_final_equity: number;
  p95_final_equity: number;
  p95_max_drawdown_pct: number;
  risk_of_ruin_pct: number;
  distribution: { range: string; midpoint: number; count: number }[];
  fan_paths: { p05: number[]; p50: number[]; p95: number[] };
  interpretation: string;
}

export interface BacktestTrade {
  trade_id: number;
  entry_time: number;
  exit_time: number;
  entry_datetime: string;
  exit_datetime: string;
  side: 'LONG' | 'SHORT';
  contracts: number;
  entry_price: number;
  exit_price: number;
  stop_loss: number;
  take_profit: number;
  gross_pnl: number;
  fees: number;
  net_pnl: number;
  r_multiple: number;
  mfe_r: number;
  mae_r: number;
  exit_reason: string;
  session: string;
  regime: string;
  reason: string;
  strategy?: string;
  leverage?: number;
  notional_usd?: number;
  margin_used_usd?: number;
  liquidation_price?: number;
  planned_rr?: number;
  gst_usd?: number;
  fees_with_gst_usd?: number;
  duration_seconds?: number;
}

export interface EquityPoint {
  time: number;
  equity: number;
  drawdown_pct: number;
}

export interface SLDiagnosticBucket {
  category: string;
  count: number;
  pct: number;
}

export interface SLDiagnosticsSummary {
  total_sl_losses: number;
  dominant_cause: string;
  counts: Record<string, number>;
  breakdown: SLDiagnosticBucket[];
}

export interface StrategyPromotionRow {
  symbol: string;
  strategy_id: string;
  available?: boolean;
  promoted_to_live: boolean;
  status?: 'LIVE_PROMOTED' | 'RESEARCH_ONLY';
  in_sample_pf: number;
  oos_walk_forward_pf: number;
  insample_mcpt_p: number;
  walk_forward_mcpt_p: number;
  in_sample_trades?: number;
  oos_trades?: number;
  sl_diagnostics?: SLDiagnosticsSummary;
  verdict?: string;
}

export interface ValidationSweepResponse {
  symbols: string[];
  strategies: string[];
  resolution: string;
  strict_trend_only: boolean;
  total_evaluated: number;
  promoted_count: number;
  research_only_count: number;
  sl_diagnostics_summary: SLDiagnosticsSummary;
  results: StrategyPromotionRow[];
}

export interface EvolutionRegimeStat {
  trades: number;
  tp_hits: number;
  tp_hit_rate: number;
  profit_factor: number;
}

export interface EvolutionLeaderboardRow {
  job_id?: string;
  symbol: string;
  strategy_id: string;
  canonical_strategy_id?: string;
  iterations: number;
  generations?: number;
  status: 'LIVE_PROMOTED' | 'DROPPED_UNPROFITABLE';
  promoted_to_live: boolean;
  before_params?: Record<string, unknown>;
  before_pf?: number;
  best_params?: Record<string, unknown>;
  overall_pf: number;
  worst_regime_pf: number;
  tp_hit_rate: number;
  total_trades: number;
  regime_stats?: Record<string, EvolutionRegimeStat>;
  sl_diagnosis?: {
    total_sl_losses: number;
    dominant_cause: string;
    counts: Record<string, number>;
  };
  dominant_sl_cause: string;
  in_sample_pf?: number;
  oos_walk_forward_pf?: number;
  insample_mcpt_p?: number;
  walk_forward_mcpt_p?: number;
  verdict: string;
}

export interface EvolutionSweepResult {
  job_id: string;
  symbols: string[];
  strategies: string[];
  resolution: string;
  iterations_per_pair: number;
  total_iterations: number;
  promoted_count: number;
  dropped_count: number;
  sl_diagnosis_summary: SLDiagnosticsSummary;
  leaderboard: EvolutionLeaderboardRow[];
}

export interface EvolutionJobStatus {
  job_id: string;
  status: 'RUNNING' | 'COMPLETED' | 'CANCELLED' | 'FAILED';
  completed_iterations: number;
  total_iterations: number;
  current_strategy: string;
  current_symbol: string;
  best_pf_so_far: number;
  sl_diagnosis_summary?: Record<string, unknown>;
  result?: EvolutionSweepResult | null;
  error?: string;
}

export interface BacktestResponse {
  symbol: string;
  resolution: string;
  strategy?: string;
  strict_trend_only?: boolean;
  sl_diagnostics?: SLDiagnosticsSummary;
  promotion_status?: StrategyPromotionRow;
  dataset_start_ist?: string;
  dataset_end_ist?: string;
  closed_bars_count?: number;
  dataset_end_ts?: number;
  config: Record<string, unknown>;
  metrics: BacktestMetrics;
  session_breakdown: Record<string, { trades: number; wins: number; win_rate_pct: number; net_pnl_usd: number }>;
  regime_breakdown: Record<string, { trades: number; wins: number; win_rate_pct: number; net_pnl_usd: number }>;
  equity_curve: EquityPoint[];
  trades: BacktestTrade[];
  walk_forward?: WalkForwardResult;
  monte_carlo?: MonteCarloResult;
}

export interface PruningVariant {
  variant_id: string;
  strategy?: string;
  label: string;
  sl_mode: 'candle_close' | 'intrabar';
  atr_sl_mult: number;
  rr_ratio: number;
  adx_min: number;
  status: 'KEEP' | 'WATCH' | 'DROP';
  survival_passed?: boolean;
  survival_reasons?: string[];
  mc_p95_max_dd_pct?: number | null;
  total_trades: number;
  win_rate_pct: number;
  profit_factor: number;
  net_pnl_usd: number;
  net_pnl_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  expectancy_usd: number;
  total_fees_usd: number;
}

export interface StrategyComparisonRow extends BacktestMetrics {
  strategy: string;
  status: 'KEEP' | 'WATCH' | 'DROP';
  survival_passed?: boolean;
  survival_reasons?: string[];
}

export interface PruningMatrixResponse {
  symbol: string;
  resolution: string;
  strategy?: string;
  dataset_start_ist?: string;
  dataset_end_ist?: string;
  closed_bars_count?: number;
  dataset_end_ts?: number;
  total_variants: number;
  counts: { KEEP: number; WATCH: number; DROP: number };
  best_variant: PruningVariant | null;
  strategy_comparison?: StrategyComparisonRow[];
  variants: PruningVariant[];
}

export interface SymbolSpec {
  symbol: string;
  contract_size: number;
  max_leverage: number;
  maint_margin_rate: number;
  maker_fee: number;
  taker_fee: number;
  gst_rate: number;
}

export interface RiskAuditRow {
  id: number;
  ts: number;
  symbol: string;
  strategy: string;
  side: string;
  status: 'APPROVED' | 'BLOCKED';
  contracts: number;
  risk_usd: number;
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  reason: string;
}

export type ActiveWorkspaceTab = 'workbench' | 'features' | 'backtest' | 'ai-lab' | 'research-lab';

export interface WorkspaceTabConfig {
  id: string;
  name: string;
  updated_at: number;
  symbol: SymbolCode;
  resolution: TimeframeCode;
  chartStyle: ChartStyle;
  activeStrategy: StrategyId;
  qhsSlopeMode?: QhsSlopeMode;
  bradGohSuite: BradGohSuiteState;
  entryMode?: 'aggressive' | 'conservative';
  strictTrendOnly?: boolean;
  activeIndicators: ActiveIndicator[];
  fvgAdded: boolean;
  fvgVisible: boolean;
  stratVisible: boolean;
  hideAllOverlays: boolean;
  showTimesfmCone: boolean;
  barCloseCountdownEnabled: boolean;
  showMitigatedZones: boolean;
  patternsEnabled: boolean;
  patternsHighConfluence: boolean;
  patternsZoneOnly: boolean;
  patternsMinVol: number;
  patternsSelected: string[];
  showNewsMarkers: boolean;
  newsIncludeMajor: boolean;
  drawingsBySymbol: Record<string, DrawingItem[]>;
  panels: {
    indicatorsCollapsed: boolean;
    radarCollapsed: boolean;
    votesOpen: boolean;
    patternsDrawerOpen: boolean;
    subPaneHeights: Record<string, number>;
  };
}

export interface MultiWorkspaceStore {
  version: number;
  activeWorkspaceId: string;
  workspaces: WorkspaceTabConfig[];
}

export interface WorkspaceState {
  version: number;
  updated_at: number;
  theme?: ThemeMode;
  symbol: SymbolCode;
  resolution: TimeframeCode;
  chartStyle: ChartStyle;
  activeStrategy: StrategyId;
  qhsSlopeMode?: QhsSlopeMode;
  selectedStrategy?: StrategyId;
  activeTab: ActiveWorkspaceTab;
  activeIndicators: ActiveIndicator[];
  indicatorVisibilityMap?: Record<string, boolean>;
  fvgAdded: boolean;
  fvgVisible: boolean;
  stratVisible: boolean;
  hideAllOverlays: boolean;
  timesFmRangeConeEnabled?: boolean;
  showTimesfmCone?: boolean;
  whalePsychologyVisible?: boolean;
  barCloseCountdownEnabled?: boolean;
  showMitigatedZones?: boolean;
  bradGohSuite?: BradGohSuiteState;
  patternsEnabled: boolean;
  patternsHighConfluence: boolean;
  patternsZoneOnly: boolean;
  patternsMinVol: number;
  patternsSelected: string[];
  selectedPatterns?: string[];
  showNewsMarkers: boolean;
  newsIncludeMajor: boolean;
  multiWorkspaces?: MultiWorkspaceStore;
  panels: {
    indicatorsCollapsed: boolean;
    radarCollapsed: boolean;
    votesOpen: boolean;
    patternsDrawerOpen: boolean;
    subPaneHeights: Record<string, number>;
  };
}

export interface AIRegimeStat {
  regime: string;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  net_pnl_usd: number;
  avg_r: number;
  profit_factor: number;
}

export interface AISessionStat {
  session: string;
  trades: number;
  wins: number;
  win_rate_pct: number;
  net_pnl_usd: number;
  avg_r: number;
}

export interface AIAutopsyTrade {
  trade_id: number;
  entry_time: number;
  exit_time: number;
  entry_datetime: string;
  exit_datetime: string;
  side: 'LONG' | 'SHORT';
  entry_price: number;
  exit_price: number;
  stop_loss: number;
  take_profit: number;
  tp1_price?: number;
  tp2_price?: number;
  tp3_price?: number;
  planned_rr: number;
  realized_r: number;
  mfe_r: number;
  mae_r: number;
  net_pnl_usd: number;
  exit_reason: string;
  session: string;
  ist_hour: number;
  regime: string;
  outcome: 'WIN' | 'LOSS';
  primary_tag: string;
  all_tags: string[];
  detail: string;
  risk_mode?: string;
}

export interface AIAgentReport {
  strategy_id: string;
  name: string;
  category: string;
  core_strategy_id?: string | null;
  symbol: string;
  resolution: string;
  bars_analyzed: number;
  version: number;
  has_upgrade: boolean;
  metrics: {
    total_trades: number;
    wins: number;
    losses: number;
    win_rate_pct: number;
    profit_factor: number;
    sharpe_ratio: number;
    net_pnl_usd: number;
    net_pnl_pct: number;
    max_drawdown_pct: number;
    avg_planned_rr: number;
    avg_realized_r: number;
    max_realized_r: number;
  };
  regime_breakdown: AIRegimeStat[];
  session_breakdown: AISessionStat[];
  sl_causes: Record<string, number>;
  tp_drivers: Record<string, number>;
  top_sl_cause: string;
  top_tp_driver: string;
  active_params: Record<string, number | boolean | string>;
  recommended_params: Record<string, number | boolean | string>;
  recommendations: {
    field: string;
    label: string;
    current: number | boolean | string;
    recommended: number | boolean | string;
    rationale: string;
  }[];
  oos_comparison?: {
    before: { pf: number; sharpe: number; win_rate_pct: number; trades: number; net_pnl_usd: number };
    after: { pf: number; sharpe: number; win_rate_pct: number; trades: number; net_pnl_usd: number };
    improved: boolean;
  };
  trades: AIAutopsyTrade[];
}

export interface TimesFMConePoint {
  step: number;
  time: number;
  p10: number;
  p25: number;
  p50: number;
  p75: number;
  p90: number;
}

export interface TimesFMConeResponse {
  available: boolean;
  model_source: string;
  resolution: string;
  horizon: number;
  last_ts: number;
  last_close: number;
  p10_terminal?: number | null;
  p50_terminal?: number | null;
  p90_terminal?: number | null;
  upper_envelope?: number;
  lower_envelope?: number;
  bands: TimesFMConePoint[];
}

export interface TradeGuardStatusResponse {
  allowed: boolean;
  can_place_orders: boolean;
  symbol: string;
  active_lock_reasons: string[];
  primary_reason: string | null;
  rules: {
    max_daily_loss_r: number;
    max_trades_per_day: number;
    loss_streak_limit: number;
    loss_streak_cooldown_mins: number;
    news_lockout_mins: number;
    require_htf_alignment: boolean;
    require_pre_session_checklist: boolean;
    guard_reset_at: number;
  };
  checklist: {
    day_key: string;
    htf_bias_confirmed: boolean;
    strategy_locked: boolean;
    max_daily_risk_set: boolean;
    red_news_checked: boolean;
    locked_strategy: string;
    htf_bias_note: string;
    completed: boolean;
  };
  stats_today: {
    day_key: string;
    trades_today: number;
    max_trades_per_day: number;
    daily_pnl_r: number;
    max_daily_loss_r: number;
    consec_sl: number;
    cooldown_remaining_sec: number;
    news_locked: boolean;
    active_news_title: string | null;
    htf_blocked: boolean;
    htf_bias: string;
  };
}

export interface EdgeScoreSummary {
  edge_score: number;
  grade: string;
  compliance_score: number;
  expectancy_score: number;
  drawdown_control_score: number;
  rule_compliant_pct: number;
  avg_expectancy_r: number;
  max_drawdown_pct: number;
  total_trades: number;
}

export interface TradeJournalEntry {
  id: number;
  paper_trade_id?: number | null;
  symbol: string;
  strategy: string;
  side: 'LONG' | 'SHORT';
  session: string;
  entry_price: number;
  exit_price?: number | null;
  rr_planned: number;
  realized_r: number;
  net_pnl: number;
  mfe_r: number;
  mae_r: number;
  rule_compliant: boolean;
  emotion_tag: string;
  notes: string;
  exit_reason: string;
  opened_at: number;
  closed_at: number;
}

export interface SessionReviewResponse {
  winning_pattern: string;
  costly_mistake: string;
  rule_for_next_session: string;
  sample_size: number;
  edge_score?: EdgeScoreSummary;
}

export interface AIAgentCatalogItem {
  strategy_id: string;
  name: string;
  category: string;
  description: string;
  core_strategy_id?: string | null;
  active_version: number;
  active_params: Record<string, number | boolean | string>;
  rules_config?: Record<string, number | boolean | string>;
  filter_guardrails?: Record<string, number | boolean | string>;
  sl_tp_policy?: Record<string, number | boolean | string>;
  oos_before?: Record<string, number>;
  oos_after?: Record<string, number>;
  updated_at?: number | null;
}

export interface AILabRunResponse {
  symbol: string;
  resolution: string;
  lookback_days: number;
  symbols_scanned: string[];
  resolutions_scanned: string[];
  reports: AIAgentReport[];
  generated_at: number;
  cached?: boolean;
  cache_age_sec?: number;
}

export interface AILabDiagnosticsJobStartResponse {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  total_agents: number;
  strategy_id: string;
  symbol: string;
  resolution: string;
  lookback_days: number;
}

export interface AILabDiagnosticsJobStatusResponse {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  symbol: string;
  resolution: string;
  lookback_days: number;
  strategy_id: string;
  completed_agents: number;
  total_agents: number;
  current_agent_name: string;
  percent: number;
  partial_reports: AIAgentReport[];
  reports: AIAgentReport[];
  result: AILabRunResponse | null;
  cached: boolean;
  error: string | null;
}

export interface AILabApplyUpgradeResponse {
  strategy_id: string;
  symbol: string;
  version: number;
  upgraded_params: Record<string, number | boolean | string>;
  before_params: Record<string, number | boolean | string>;
  oos_before: { pf: number; sharpe: number; win_rate_pct: number; trades: number; net_pnl_usd: number };
  oos_after: { pf: number; sharpe: number; win_rate_pct: number; trades: number; net_pnl_usd: number };
  improved: boolean;
  message: string;
}

export interface Harness2Response {
  strategy_id: string;
  symbol: string;
  resolution: string;
  lookback_days: number;
  mode: 'sequential' | 'parallel';
  k_branches: number;
  composed: boolean;
  version: number;
  min_pf_gain_required: number;
  max_mc_dd_pct: number;
  rejection_reason?: string | null;
  rules_config: Record<string, number | boolean | string>;
  filter_guardrails: Record<string, number | boolean | string>;
  sl_tp_policy: Record<string, number | boolean | string>;
  baseline_oos: { oos_pf: number; oos_sharpe: number; oos_win_rate_pct: number; oos_trades: number; mc_p95_max_dd_pct: number };
  winner: { label: string; oos_pf: number; oos_sharpe: number; delta_pf: number; mc_p95_max_dd_pct: number; passes_compose_gate: boolean };
  candidates: { label: string; oos_pf: number; oos_sharpe: number; delta_pf: number; oos_trades: number; mc_p95_max_dd_pct: number; passes_compose_gate: boolean }[];
}

export interface TournamentEntry {
  display_symbol: string;
  symbol: string;
  strategy_id: string;
  name: string;
  best_regime: string;
  oos_pf: number;
  oos_sharpe: number;
  oos_win_rate_pct: number;
  oos_net_pnl_usd: number;
  oos_trades: number;
  mc_p95_max_dd_pct: number;
  tournament_score: number;
  promoted: boolean;
}

export interface OvernightTournamentResponse {
  resolution: string;
  lookback_days: number;
  symbols: string[];
  promoted_top3: TournamentEntry[];
  leaderboard: TournamentEntry[];
  total_entries: number;
  created_at: number;
}

export interface MCPTHistogramBin {
  bin_start: number;
  bin_end: number;
  label: string;
  count: number;
  is_real_bucket: boolean;
}

export interface MCPTDistributionBlock {
  mode: 'IN_SAMPLE' | 'WALK_FORWARD' | string;
  n_permutations: number;
  bars?: number;
  train_window?: number;
  oos_bars?: number;
  real_pf: number;
  real_net_log_return: number;
  real_sharpe: number;
  active_bars: number;
  signal_bars: number;
  p_value: number;
  beats_count: number;
  badge: { status: 'PASS' | 'OVERFIT_WARNING' | 'MARGINAL' | string; label: string; severity: string };
  histogram: {
    bins: MCPTHistogramBin[];
    real_pf: number;
    perm_mean_pf: number;
    perm_std_pf: number;
    perm_p50_pf: number;
    perm_p95_pf: number;
    perm_p99_pf: number;
    perm_max_pf: number;
  };
}

export interface StabilityPlateauCell {
  atr_sl_mult: number;
  cooldown_bars: number;
  profit_factor: number;
  net_log_return: number;
  signal_bars: number;
  is_center: boolean;
}

export interface StabilityPlateauResult {
  verdict: 'PLATEAU_STABLE' | 'MODERATE_PLATEAU' | 'SHARP_PEAK_FRAGILE' | string;
  stability_score: number;
  profitable_pct: number;
  center_pf: number;
  neighbor_mean_pf: number;
  plateau_ratio: number;
  axes: { x: string; y: string };
  atr_values?: number[];
  cooldown_values?: number[];
  grid: StabilityPlateauCell[];
}

export interface MCPTValidationResponse {
  strategy_id: string;
  symbol: string;
  resolution: string;
  bars_analyzed: number;
  train_window: number;
  oos_bars: number;
  entry_mode: string;
  params: Record<string, number | boolean | string>;
  generated_at: string;
  overall_badge: { status: 'PASS' | 'OVERFIT_WARNING' | 'MARGINAL' | string; label: string; severity: string };
  in_sample: MCPTDistributionBlock;
  walk_forward: MCPTDistributionBlock;
  stability_plateau: StabilityPlateauResult;
}

export type RadarViewMode = 'indicators' | 'strategies' | 'combined';

export type ResearchTrustBadge = 'High Trust' | 'Testing' | 'Low Trust' | string;

export interface IndicatorExperimentRankItem {
  rank: number;
  indicator_id: string;
  indicator_name: string;
  active_signal: 'LONG' | 'SHORT' | 'WAIT' | string;
  raw_signal: 'LONG' | 'SHORT' | 'NEUTRAL' | string;
  conviction: number;
  live_win_rate: number;
  historical_win_rate: number;
  historical_profit_factor: number;
  historical_trades: number;
  avg_r_multiple: number;
  live_wins: number;
  live_losses: number;
  total_live_trades: number;
  open_trades: number;
  trust_badge: ResearchTrustBadge;
  weight: number;
  best_params: Record<string, string | number | boolean>;
  detail: string;
  signal_ts: number;
}

export interface StrategyRankItem {
  rank: number;
  strategy_id: string;
  strategy_name: string;
  short_label: string;
  active_signal: 'LONG' | 'SHORT' | 'NO SETUP' | string;
  conviction: number;
  live_win_rate: number;
  historical_win_rate: number;
  historical_profit_factor: number;
  historical_trades: number;
  avg_r_multiple: number;
  live_wins: number;
  live_losses: number;
  total_live_trades: number;
  open_trades: number;
  trust_badge: ResearchTrustBadge;
  weight: number;
  detail: string;
  entry_price?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  signal_ts: number;
}

export interface ResearchExperimentTradeItem {
  id: number;
  symbol: string;
  resolution: string;
  entity_id: string;
  entity_name: string;
  side: 'LONG' | 'SHORT' | string;
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  atr_at_entry: number;
  entry_ts: number;
  exit_ts?: number | null;
  exit_price?: number | null;
  exit_reason?: string;
  status: 'OPEN' | 'CLOSED' | string;
  outcome: 'OPEN' | 'WIN' | 'LOSS' | 'FLAT' | string;
  r_multiple: number;
  bars_held: number;
  detail: string;
}

export interface RadarSpokeItem {
  id: string;
  name: string;
  short_label: string;
  kind: 'indicator' | 'strategy' | string;
  rank: number;
  conviction: number;
  active_signal: string;
  weight: number;
  win_rate: number;
  trust_badge: ResearchTrustBadge;
  detail?: string;
}

export interface RadarConsensusEntry {
  id: string;
  name: string;
  short_label: string;
  kind: 'indicator' | 'strategy' | string;
  conviction: number;
  active_signal: string;
  weight: number;
  win_rate: number;
  trust_badge: ResearchTrustBadge;
}

export interface RadarModeConsensus {
  confluence_score_pct: number;
  bullish_pct: number;
  bearish_pct: number;
  neutral_pct: number;
  net_bias: 'STRONG LONG' | 'LONG' | 'NEUTRAL' | 'SHORT' | 'STRONG SHORT' | string;
  weighted_conviction: number;
  agreeing: RadarConsensusEntry[];
  conflicting: RadarConsensusEntry[];
  neutral: RadarConsensusEntry[];
  spokes: RadarSpokeItem[];
}

export interface ResearchLabRadarPayload {
  symbol: string;
  resolution: string;
  bar_ts: number;
  modes: {
    indicators: RadarModeConsensus;
    strategies: RadarModeConsensus;
    combined: RadarModeConsensus;
  };
}

export interface ResearchLabOverviewResponse {
  symbol: string;
  resolution: string;
  bar_ts: number;
  indicators: {
    symbol: string;
    resolution: string;
    bar_ts: number;
    close?: number;
    atr_14?: number;
    rankings: IndicatorExperimentRankItem[];
    recent_trades: ResearchExperimentTradeItem[];
    summary: {
      total_indicators: number;
      active_longs: number;
      active_shorts: number;
      high_trust_count?: number;
    };
  };
  strategies: {
    symbol: string;
    resolution: string;
    bar_ts: number;
    close?: number;
    atr_14?: number;
    rankings: StrategyRankItem[];
    recent_trades: ResearchExperimentTradeItem[];
    qhs_adaptive_tuning?: {
      m1_underperforming?: boolean;
      base_fvg_atr_floor?: number;
      method1?: { wins: number; losses: number; trades: number; win_rate: number; profit_factor: number };
      method2?: { wins: number; losses: number; trades: number; win_rate: number; profit_factor: number };
    };
    summary: {
      total_strategies: number;
      active_longs: number;
      active_shorts: number;
      high_trust_count?: number;
    };
  };
  radar: ResearchLabRadarPayload;
}
