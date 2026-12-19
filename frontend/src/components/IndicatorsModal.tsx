'use client';

import React, { useMemo, useState } from 'react';
import { Eye, EyeOff, Plus, Search, Trash2, X } from 'lucide-react';
import { ActiveIndicator, IndicatorCatalogItem, IndicatorCategory } from '../types/trading';

interface IndicatorsModalProps {
  open: boolean;
  dark: boolean;
  catalog: IndicatorCatalogItem[];
  activeIndicators: ActiveIndicator[];
  onClose: () => void;
  onAddIndicator: (item: IndicatorCatalogItem) => void;
  onToggleVisible: (uid: string) => void;
  onRemoveIndicator: (uid: string) => void;
}

const CATEGORIES: ('All' | IndicatorCategory)[] = ['All', 'Trend', 'Momentum', 'Volatility', 'Volume'];

export default function IndicatorsModal({
  open,
  dark,
  catalog,
  activeIndicators,
  onClose,
  onAddIndicator,
  onToggleVisible,
  onRemoveIndicator,
}: IndicatorsModalProps) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<'All' | IndicatorCategory>('All');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return catalog.filter((item) => {
      if (category !== 'All' && item.category !== category) return false;
      if (!q) return true;
      return (
        item.name.toLowerCase().includes(q) ||
        item.id.toLowerCase().includes(q) ||
        item.category.toLowerCase().includes(q) ||
        item.pane.toLowerCase().includes(q)
      );
    });
  }, [catalog, query, category]);

  if (!open) return null;

  const panelBg = dark ? '#1E222D' : '#FFFFFF';
  const surfaceBg = dark ? '#131722' : '#F9FAFB';
  const hoverBg = dark ? '#2A2E39' : '#F3F4F6';
  const border = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#D1D4DC' : '#0A0A0A';
  const muted = dark ? '#787B86' : '#6B7280';

  const activeById = new Map<string, ActiveIndicator>();
  activeIndicators.forEach((a) => {
    if (!activeById.has(a.id)) activeById.set(a.id, a);
  });

  const overlays = filtered.filter((c) => c.pane === 'overlay');
  const oscillators = filtered.filter((c) => c.pane === 'oscillator');

  const renderRow = (item: IndicatorCatalogItem) => {
    const active = activeById.get(item.id);
    return (
      <div
        key={item.id}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '8px 12px',
          borderRadius: 6,
          background: active ? (dark ? 'rgba(41, 98, 255, 0.12)' : 'rgba(41, 98, 255, 0.08)') : 'transparent',
          border: `1px solid ${active ? 'rgba(41, 98, 255, 0.35)' : 'transparent'}`,
          transition: 'background 0.12s ease',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: '50%',
              background: item.color || '#2962FF',
              flexShrink: 0,
            }}
          />
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, color: ink }}>{item.name}</div>
            <div style={{ fontSize: 10, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
              {item.category} · {item.pane === 'overlay' ? 'Price Overlay' : 'Sub-Pane Oscillator'}
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {active ? (
            <>
              <button
                type="button"
                onClick={() => onToggleVisible(active.uid)}
                title={active.visible ? 'Hide' : 'Show'}
                style={{
                  background: hoverBg,
                  border: `1px solid ${border}`,
                  color: active.visible ? '#2962FF' : muted,
                  borderRadius: 5,
                  padding: '4px 7px',
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                }}
              >
                {active.visible ? <Eye size={13} /> : <EyeOff size={13} />}
              </button>
              <button
                type="button"
                onClick={() => onRemoveIndicator(active.uid)}
                title="Remove from chart"
                style={{
                  background: hoverBg,
                  border: `1px solid ${border}`,
                  color: '#EF5350',
                  borderRadius: 5,
                  padding: '4px 7px',
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                }}
              >
                <Trash2 size={13} />
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => onAddIndicator(item)}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '5px 10px',
                borderRadius: 5,
                border: 'none',
                background: '#2962FF',
                color: '#FFFFFF',
                fontSize: 11,
                fontWeight: 700,
                cursor: 'pointer',
              }}
            >
              <Plus size={12} /> Add
            </button>
          )}
        </div>
      </div>
    );
  };

  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.58)',
        zIndex: 350,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: 680,
          maxHeight: '82vh',
          background: panelBg,
          border: `1px solid ${border}`,
          borderRadius: 10,
          boxShadow: '0 24px 64px rgba(0, 0, 0, 0.5)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          color: ink,
        }}
      >
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '14px 18px',
            borderBottom: `1px solid ${border}`,
          }}
        >
          <div style={{ fontSize: 15, fontWeight: 700 }}>Indicators, Metrics &amp; Overlays (fx)</div>
          <button
            type="button"
            onClick={onClose}
            style={{
              background: 'transparent',
              border: 'none',
              color: muted,
              cursor: 'pointer',
              display: 'inline-flex',
              padding: 4,
            }}
          >
            <X size={18} />
          </button>
        </div>

        {/* Search + Category Pills */}
        <div style={{ padding: '12px 18px', borderBottom: `1px solid ${border}`, display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              background: surfaceBg,
              border: `1px solid ${border}`,
              borderRadius: 7,
              padding: '7px 11px',
            }}
          >
            <Search size={15} style={{ color: muted }} />
            <input
              type="text"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search indicators (EMA, Bollinger, SuperTrend, Ichimoku, VWAP, VPVR, RSI, MACD, ADX...)"
              style={{
                flex: 1,
                background: 'transparent',
                border: 'none',
                outline: 'none',
                color: ink,
                fontSize: 13,
              }}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer' }}
              >
                <X size={14} />
              </button>
            )}
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {CATEGORIES.map((cat) => {
              const sel = category === cat;
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategory(cat)}
                  style={{
                    padding: '4px 11px',
                    borderRadius: 6,
                    border: `1px solid ${sel ? '#2962FF' : border}`,
                    background: sel ? '#2962FF' : surfaceBg,
                    color: sel ? '#FFFFFF' : muted,
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                  }}
                >
                  {cat}
                </button>
              );
            })}
          </div>
        </div>

        {/* Body List */}
        <div style={{ overflowY: 'auto', padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: 14 }}>
          {overlays.length > 0 && (
            <div>
              <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', color: muted, marginBottom: 6, paddingLeft: 4 }}>
                Chart Price Overlays ({overlays.length})
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                {overlays.map(renderRow)}
              </div>
            </div>
          )}

          {oscillators.length > 0 && (
            <div>
              <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', color: muted, marginBottom: 6, paddingLeft: 4 }}>
                Synchronized Oscillator Panes ({oscillators.length})
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                {oscillators.map(renderRow)}
              </div>
            </div>
          )}

          {filtered.length === 0 && (
            <div style={{ textAlign: 'center', padding: 30, color: muted, fontSize: 13 }}>
              No matching indicators found for &ldquo;{query}&rdquo;.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
