import { SymbolCode } from '../types/trading';

export const USD_TO_INR = 85.0;
export const DELTA_TAKER_FEE = 0.0005;
export const DELTA_MAKER_FEE = 0.0002;
export const DELTA_GST_RATE = 0.18;

export const API_BASE =
  (typeof process !== 'undefined' && process.env.NEXT_PUBLIC_API_URL
    ? process.env.NEXT_PUBLIC_API_URL.trim().replace(/\/+$/, '')
    : '') || '';

export function getWsBase(): string {
  if (API_BASE) {
    return API_BASE.replace(/^http/i, 'ws');
  }
  if (typeof window !== 'undefined' && window.location?.hostname) {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${window.location.hostname}:8000`;
  }
  return 'ws://127.0.0.1:8000';
}

export const WS_BASE = getWsBase();

/**
 * Fetch wrapper using same-origin `/api/...` URLs (proxied via Next.js rewrites)
 * with an AbortController timeout so slow requests never leave the UI hung.
 */
export async function fetchWithTimeout(
  path: string,
  init: RequestInit = {},
  timeoutMs = 5000
): Promise<Response> {
  const url = path.startsWith('http') ? path : `${API_BASE}${path}`;
  const ctrl = new AbortController();
  const outerSignal = init.signal;
  const onOuterAbort = () => ctrl.abort();
  if (outerSignal) {
    if (outerSignal.aborted) {
      ctrl.abort();
    } else {
      outerSignal.addEventListener('abort', onOuterAbort, { once: true });
    }
  }
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
    if (outerSignal) {
      outerSignal.removeEventListener('abort', onOuterAbort);
    }
  }
}

export const DELTA_SPECS: Record<
  SymbolCode,
  { lot: number; maxLev: number; mmr: number; unit: string }
> = {
  ETHUSD: { lot: 0.01, maxLev: 200, mmr: 0.0025, unit: 'ETH' },
  BTCUSD: { lot: 0.001, maxLev: 200, mmr: 0.0025, unit: 'BTC' },
  XAUTUSD: { lot: 0.001, maxLev: 100, mmr: 0.005, unit: 'XAUT' },
  SOLUSD: { lot: 1.0, maxLev: 100, mmr: 0.005, unit: 'SOL' },
  ZECUSD: { lot: 0.1, maxLev: 100, mmr: 0.005, unit: 'ZEC' },
  XRPUSD: { lot: 1.0, maxLev: 100, mmr: 0.005, unit: 'XRP' },
};

export const SYMBOL_PRICE_DECIMALS: Record<string, number> = {
  ETHUSD: 2,
  XAUUSD: 2,
  XAUTUSD: 2,
  BTCUSD: 1,
  SOLUSD: 3,
  ZECUSD: 3,
  XRPUSD: 4,
};

export function getSymbolDecimals(symbol?: string | null): number {
  if (!symbol) return 2;
  const key = symbol.trim().toUpperCase();
  if (key in SYMBOL_PRICE_DECIMALS) return SYMBOL_PRICE_DECIMALS[key];
  return 2;
}

export function getSymbolMinMove(symbol?: string | null): number {
  const d = getSymbolDecimals(symbol);
  return Number((10 ** -d).toFixed(d));
}

export function formatSymbolPrice(
  symbol: string | undefined | null,
  price: number | null | undefined,
  withCommas = true
): string {
  if (price === null || price === undefined || !Number.isFinite(price)) return '—';
  const d = getSymbolDecimals(symbol);
  if (!withCommas) return price.toFixed(d);
  return price.toLocaleString('en-US', {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}

export function calcIsolatedLiquidationPrice(
  side: 'LONG' | 'SHORT',
  entryPrice: number,
  leverage: number,
  symbol: SymbolCode
): number {
  const mmr = DELTA_SPECS[symbol]?.mmr ?? 0.005;
  const lev = Math.max(1, leverage);
  if (side === 'LONG') {
    return Math.max(0.01, entryPrice * (1 - 1 / lev + mmr));
  }
  return entryPrice * (1 + 1 / lev - mmr);
}

export function fmtUsdAndInr(usd: number, usdToInr = USD_TO_INR): string {
  const sign = usd >= 0 ? '+' : '-';
  const absUsd = Math.abs(usd);
  const absInr = Math.round(absUsd * usdToInr).toLocaleString('en-IN');
  return `${sign}$${absUsd.toFixed(2)} / ${sign}₹${absInr}`;
}

export function formatDurationSeconds(secs: number): string {
  const s = Math.max(0, Math.floor(secs));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}
