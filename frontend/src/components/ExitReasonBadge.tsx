'use client';

import React from 'react';

interface ExitReasonBadgeProps {
  reason: string;
  ink?: string;
}

const EOD_TOOLTIP =
  "Trade had not hit TP or SL by the final closed candle; marked-to-market at that candle's close.";

/**
 * Displays trade exit reason cleanly, highlighting `EOD_CLOSE` with an
 * explicit amber `OPEN (DATASET END)` badge and explanatory tooltip.
 */
export default function ExitReasonBadge({ reason, ink }: ExitReasonBadgeProps) {
  if (reason === 'EOD_CLOSE') {
    return (
      <span
        title={EOD_TOOLTIP}
        style={{
          display: 'inline-block',
          fontSize: 10,
          fontWeight: 700,
          fontFamily: 'JetBrains Mono, monospace',
          padding: '2px 7px',
          borderRadius: 5,
          color: '#D97706',
          background: 'rgba(217, 119, 6, 0.12)',
          border: '1px solid rgba(217, 119, 6, 0.35)',
          cursor: 'help',
          whiteSpace: 'nowrap',
        }}
      >
        OPEN (DATASET END)
      </span>
    );
  }

  if (reason === 'LIQUIDATED') {
    return (
      <span
        title="Position breached its isolated liquidation price during this bar and was closed."
        style={{
          display: 'inline-block',
          fontSize: 10,
          fontWeight: 700,
          fontFamily: 'JetBrains Mono, monospace',
          padding: '2px 7px',
          borderRadius: 5,
          color: '#DC2626',
          background: 'rgba(220, 38, 38, 0.12)',
          border: '1px solid rgba(220, 38, 38, 0.38)',
          cursor: 'help',
          whiteSpace: 'nowrap',
        }}
      >
        LIQUIDATED
      </span>
    );
  }

  return (
    <span
      style={{
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
        fontWeight: 600,
        color: ink,
      }}
    >
      {reason}
    </span>
  );
}
