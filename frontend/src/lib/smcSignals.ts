export type SmcCategory = 'level' | 'event' | 'structure' | 'zone' | 'pattern';
export type SmcShelf = 'inner' | 'outer';

export interface MappedSmcSignal {
  code: string;
  label: string;
  fullName: string;
  detail: string;
  category: SmcCategory;
  shelf: SmcShelf;
  suppressLabel?: boolean;
}

export interface HoveredSignalDetail {
  id: string;
  code: string;
  fullName: string;
  detail: string;
  category: SmcCategory;
  side: 'BULLISH' | 'BEARISH' | 'NEUTRAL';
  color: string;
  price?: number | null;
  priceRange?: [number, number];
  time?: number;
  originTime?: number;
  swept?: boolean;
  isZone?: boolean;
  confluenceScore?: string;
  confluenceNotes?: string[];
}

export interface HoveredSignalState {
  signals: HoveredSignalDetail[];
  candleTime?: number | null;
  candleSignals: HoveredSignalDetail[];
  levelSignals: HoveredSignalDetail[];
  lockedPill?: HoveredSignalDetail | null;
  x: number;
  y: number;
  source: 'tag' | 'ray' | 'zone' | 'candle' | 'pattern';
}

interface SmcRule {
  test: (upperText: string, upperKind: string) => boolean;
  build: (rawText: string, upperText: string, upperKind: string) => Omit<MappedSmcSignal, 'detail'>;
}

const SMC_RULES: SmcRule[] = [
  {
    test: (t, k) =>
      k === 'INDUCEMENT_TRAP' ||
      k === 'INDUCEMENT' ||
      t.startsWith('INDUCEMENT') ||
      t === 'IDM' ||
      t === 'TRAP',
    build: (r, t, k) => ({
      code: 'INDUCEMENT',
      label: 'INDUCEMENT',
      fullName: k === 'INDUCEMENT_TRAP' || t.startsWith('INDUCEMENT_TRAP') ? 'Inducement Trap' : 'Internal Inducement',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t, k) => k === 'FAKEOUT_SWEEP' || t.startsWith('FAKEOUT_SWEEP') || t === 'FAKEOUT SWEEP' || t === 'SWP',
    build: () => ({
      code: 'FAKEOUT SWEEP',
      label: 'FAKEOUT SWEEP',
      fullName: 'Fakeout Sweep',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t, k) => k === 'FAKEOUT' || t === 'FAKEOUT' || t === 'FKO',
    build: () => ({
      code: 'FAKEOUT',
      label: 'FAKEOUT',
      fullName: 'Liquidity Fakeout',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t, k) => k === 'SWEPT' || t === 'SWEPT',
    build: () => ({
      code: 'SWEPT',
      label: 'SWEPT',
      fullName: 'Liquidity Sweep',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t === 'PROTECTED HIGH' || t === 'PH',
    build: () => ({
      code: 'Protected High',
      label: 'Protected High',
      fullName: 'Protected High',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'PROTECTED LOW' || t === 'PL',
    build: () => ({
      code: 'Protected Low',
      label: 'Protected Low',
      fullName: 'Protected Low',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t, k) => k === 'EQH' || t.includes('EQH'),
    build: () => ({
      code: 'EQH',
      label: '$$$ EQH',
      fullName: 'Equal Highs Liquidity',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t, k) => k === 'EQL' || t.includes('EQL'),
    build: () => ({
      code: 'EQL',
      label: '$$$ EQL',
      fullName: 'Equal Lows Liquidity',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t, k) => k === 'ABSORB' || t === 'ABSORB' || t === 'ABS',
    build: () => ({
      code: 'ABSORB',
      label: 'ABSORB',
      fullName: 'Whale Absorption',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t, k) => k === 'POST_NEWS_DRIFT' || t.includes('NEWS DRIFT') || t === 'DRFT',
    build: () => ({
      code: 'NEWS DRIFT',
      label: 'NEWS DRIFT',
      fullName: 'Post-News Drift',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t.startsWith('CRT BULL'),
    build: () => ({
      code: 'CRT Bull Sweep',
      label: 'CRT Bull Sweep',
      fullName: 'CRT Bull Sweep',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t.startsWith('CRT BEAR'),
    build: () => ({
      code: 'CRT Bear Sweep',
      label: 'CRT Bear Sweep',
      fullName: 'CRT Bear Sweep',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t === 'CRT HIGH' || t === 'CRT LOW',
    build: (r) => ({
      code: r.trim(),
      label: r.trim(),
      fullName: r.trim(),
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('CRT (') || t === 'CRT',
    build: (r) => ({
      code: 'CRT Range',
      label: 'CRT Range',
      fullName: r || 'Candle Range Theory',
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'MS ENTRY' || t === 'MSE',
    build: () => ({
      code: 'MS Entry',
      label: 'MS Entry',
      fullName: 'Market Shift Entry',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t === 'STRONG SH' || t === 'WEAK SH' || t === 'STRONG SL' || t === 'WEAK SL',
    build: (r) => ({
      code: r.trim(),
      label: r.trim(),
      fullName: r.trim(),
      category: 'structure',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes('CHOCH') || t.includes('BOS'),
    build: (r) => ({
      code: r.replace(/\([^)]*\)/g, '').trim(),
      label: r.replace(/\([^)]*\)/g, '').trim(),
      fullName: r.trim(),
      category: 'structure',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('LONG'),
    build: () => ({
      code: 'LONG',
      label: 'LONG',
      fullName: 'Long Trade Signal',
      category: 'event',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('SHORT'),
    build: () => ({
      code: 'SHORT',
      label: 'SHORT',
      fullName: 'Short Trade Signal',
      category: 'event',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'RF OTE' || t === 'RF' || t === 'KF BUY' || t === 'KF SELL' || t === 'ST BUY' || t === 'ST SELL',
    build: (r) => ({
      code: r.trim(),
      label: r.trim(),
      fullName: r.trim(),
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t.includes('50% EQ'),
    build: () => ({
      code: '50% EQ',
      label: '50% EQ',
      fullName: '50% Equilibrium',
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes('0.50-0.705 FIB') || t.includes('FIB+FVG POI'),
    build: (r) => ({
      code: r.replace(/\([^)]*\)/g, '').trim(),
      label: r.replace(/\([^)]*\)/g, '').trim(),
      fullName: r.trim(),
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes(' OB') || t.endsWith('OB'),
    build: (r) => {
      const compact = r.replace(/\([^)]*\)/g, '').replace(/\s*\[Mitigated\]/i, '').trim();
      return {
        code: compact || 'Order Block',
        label: compact || 'Order Block',
        fullName: r.replace(/\s*\[Mitigated\]/i, '').trim() || 'Order Block',
        category: 'zone',
        shelf: 'outer',
      };
    },
  },
  {
    test: (t) => t === 'RP HIGH',
    build: () => ({
      code: 'RP High',
      label: 'RP High',
      fullName: '15m RP Buy-Side Sweep',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'RP LOW',
    build: () => ({
      code: 'RP Low',
      label: 'RP Low',
      fullName: '15m RP Sell-Side Sweep',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'RP 1H✓' || t === 'RP 1H',
    build: () => ({
      code: 'RP 1H✓',
      label: 'RP 1H✓',
      fullName: 'RP 1H Body Close Confirmed',
      category: 'event',
      shelf: 'inner',
    }),
  },
  {
    test: (t) => t === 'B' || t === 'S',
    build: (r) => {
      const code = r.trim().toUpperCase();
      return {
        code,
        label: code,
        fullName: code === 'B' ? 'QHS Bullish TL Break (B)' : 'QHS Bearish TL Break (S)',
        category: 'structure',
        shelf: 'inner',
      };
    },
  },
  {
    test: (t) => t.startsWith('QHS ') && (t.includes('FVG') || t.includes('FIB')),
    build: (r) => ({
      code: r.trim(),
      label: r.trim(),
      fullName: `QHS Entry Zone · ${r.trim()}`,
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('QHS UTL') || t.startsWith('QHS LTL'),
    build: (r, u) => ({
      code: r.trim(),
      label: r.trim(),
      fullName: u.includes('UTL') ? 'QHS Descending Upper Trendline' : 'QHS Ascending Lower Trendline',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('QHS SL'),
    build: () => ({
      code: 'QHS SL',
      label: 'QHS SL',
      fullName: 'QHS Structural Stop Loss',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.startsWith('RF SL') || t.startsWith('TP1') || t.startsWith('TP2') || t.startsWith('TP3'),
    build: (r) => {
      const clean = r.replace(/\([^)]*\)/g, '').replace(/\s*\$\S+/, '').trim();
      return {
        code: clean,
        label: clean,
        fullName: r.trim(),
        category: 'zone',
        shelf: 'outer',
      };
    },
  },
  {
    test: (t) => t === '$$$' || t === '$',
    build: () => ({
      code: '$$$',
      label: '',
      fullName: 'Liquidity Pool',
      category: 'level',
      shelf: 'outer',
      suppressLabel: true,
    }),
  },
  {
    test: (t) => t.includes('BEAR FVG') || t.includes('BEARISH FVG'),
    build: () => ({
      code: 'Bear FVG',
      label: 'Bear FVG',
      fullName: 'Bearish Fair Value Gap',
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes('BULL FVG') || t.includes('BULLISH FVG'),
    build: () => ({
      code: 'Bull FVG',
      label: 'Bull FVG',
      fullName: 'Bullish Fair Value Gap',
      category: 'zone',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'ORB H' || t === 'ORB HIGH',
    build: () => ({
      code: 'ORB H',
      label: 'ORB H',
      fullName: 'Opening Range High',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t === 'ORB L' || t === 'ORB LOW',
    build: () => ({
      code: 'ORB L',
      label: 'ORB L',
      fullName: 'Opening Range Low',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes('RP INVALID SL'),
    build: () => ({
      code: 'RP Invalid SL',
      label: 'RP Invalid SL',
      fullName: 'RP Invalidation Stop',
      category: 'level',
      shelf: 'outer',
    }),
  },
  {
    test: (t) => t.includes('RP LIQ TP'),
    build: () => ({
      code: 'RP Liq TP',
      label: 'RP Liq TP',
      fullName: 'RP Liquidity Target',
      category: 'level',
      shelf: 'outer',
    }),
  },
];

/** Collapse identical consecutive duplicate labels (e.g. "Bear FVG Bear FVG" -> "Bear FVG"). */
export function dedupeRepeatedPhrase(text: string): string {
  const s = String(text || '').trim().replace(/\s+/g, ' ');
  if (!s) return '';
  const words = s.split(' ');
  if (words.length >= 2 && words.length % 2 === 0) {
    const half = words.length / 2;
    const first = words.slice(0, half).join(' ');
    const second = words.slice(half).join(' ');
    if (first.toLowerCase() === second.toLowerCase()) return first;
  }
  return s;
}

/** Format title without repeating identical code & fullName (e.g. "Bear FVG Bear FVG"). */
export function formatSignalHeaderTitle(
  code: string,
  fullName?: string
): { code: string; subtitle: string | null } {
  const c = dedupeRepeatedPhrase(code);
  const f = dedupeRepeatedPhrase(fullName || '');
  if (!f || f.toLowerCase() === c.toLowerCase()) {
    return { code: c, subtitle: null };
  }
  return { code: c, subtitle: f };
}

/**
 * Normalize backend signal/overlay names for compact dark-bordered pill badges,
 * stripping parenthetical formulas into tooltip `detail` and assigning each signal
 * cleanly to its Inner (candle/event) or Outer (structural/liquidity) shelf.
 */
export function mapSmcSignal(rawText: string, rawKind?: string, rawDetail?: string): MappedSmcSignal {
  const cleanedRaw = dedupeRepeatedPhrase(String(rawText || '').trim());
  const cleanedKind = dedupeRepeatedPhrase(String(rawKind || '').trim());
  const upperText = cleanedRaw.toUpperCase();
  const upperKind = cleanedKind.toUpperCase();

  const parenMatch = cleanedRaw.match(/\(([^)]+)\)/);
  const detailOut = dedupeRepeatedPhrase(rawDetail?.trim() || (parenMatch ? cleanedRaw : cleanedRaw || cleanedKind));

  for (let i = 0; i < SMC_RULES.length; i++) {
    if (SMC_RULES[i].test(upperText, upperKind)) {
      const matched = SMC_RULES[i].build(cleanedRaw, upperText, upperKind);
      return { ...matched, detail: detailOut };
    }
  }

  const stripped = dedupeRepeatedPhrase(cleanedRaw.replace(/\([^)]*\)/g, '').trim());
  return {
    code: stripped || cleanedKind || 'SIG',
    label: stripped || cleanedKind || 'SIG',
    fullName: stripped || cleanedRaw || cleanedKind || 'Signal',
    detail: detailOut,
    category: 'event',
    shelf: 'inner',
  };
}
