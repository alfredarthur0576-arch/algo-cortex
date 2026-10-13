import React, { useEffect, useRef, useState } from 'react';
import { num, scoreColor, biasClass } from '../api.js';
import {
  currentTheme,
  onThemeChange,
  toggleTheme,
} from '../theme.js';

/* ============================================================
   Primitives
   ============================================================ */

export function Stat({ label, value, note, tone, accent }) {
  return (
    <div className={`stat${accent ? ' accent' : ''}`}>
      <span className="label">{label}</span>
      <strong className={tone || ''}>{value}</strong>
      {note && <span className="note">{note}</span>}
    </div>
  );
}

export function Badge({ kind = 'neutral', children }) {
  return <span className={`badge ${kind}`}>{children}</span>;
}

export function Bar({ score }) {
  const value = Math.max(0, Math.min(100, score || 0));
  return (
    <div className="bar" title={`Score ${value.toFixed(0)}`}>
      <span style={{ width: `${value}%`, background: scoreColor(value) }} />
    </div>
  );
}

export function Panel({ title, subtitle, action, children, style }) {
  return (
    <div className="panel" style={style}>
      {(title || action) && (
        <div className="panel-head">
          <div>
            {title && <h2>{title}</h2>}
            {subtitle && <p>{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </div>
  );
}

export function Empty({ children }) {
  return <div className="empty">{children}</div>;
}

export function Loading({ text = 'Loading' }) {
  return (
    <div className="loading">
      <div className="spinner" />
      {text}
    </div>
  );
}

export function Gate({ name, pass, detail }) {
  return (
    <div className={`gate ${pass ? 'pass' : 'block'}`}>
      <span className="gate-icon">{pass ? '✓' : '✕'}</span>
      <div>
        <div className="gate-name">{name}</div>
        <div className="gate-detail">{detail}</div>
      </div>
    </div>
  );
}

export function KV({ k, v, tone }) {
  return (
    <div className="kv">
      <span className="k">{k}</span>
      <span className={`v ${tone || ''}`}>{v}</span>
    </div>
  );
}

export function BiasBadge({ bias }) {
  return <Badge kind={biasClass(bias)}>{bias || '-'}</Badge>;
}

/* ============================================================
   Multi-timeframe breakdown

   Why this exists: the analysis produced one combined score and the
   chart let you change which timeframe you were looking at, but
   nothing showed how the number was reached. A reader could not see
   which timeframe actually decided the signal, whether the candles
   behind it were current, or that the timeframes disagreed at all.

   The contribution column is the point of the whole panel. It is the
   signed amount each timeframe put into the final score, so "why is
   this 24 and not 70" is answerable at a glance instead of requiring
   the reader to multiply score by weight themselves.

   Rows are ordered by the role hierarchy, not by score: context first,
   because context is what is allowed to veto everything below it.
   ============================================================ */

const MTF_ORDER = ['D1', 'H4', 'H1', 'M30', 'M15', 'M5', 'M1'];

const MTF_ROLE = {
  D1: 'major context',
  H4: 'major context',
  H1: 'trend',
  M30: 'trend',
  M15: 'setup',
  M5: 'entry timing',
  M1: 'entry timing',
};

function mtfRowClass(isContext) {
  return isContext ? 'item mtf-context' : 'item';
}

export function TimeframeBreakdown({ overall, timeframes, health }) {
  const biasMap = (overall && overall.timeframe_bias) || {};
  const names = MTF_ORDER.filter((tf) => tf in biasMap);

  const extras = Object.keys(biasMap).filter((tf) => !MTF_ORDER.includes(tf));

  const rows = [...names, ...extras];

  if (!rows.length) {
    return (
      <Empty>No per-timeframe breakdown in this response.</Empty>
    );
  }

  return (
    <div className="col">
      <div className="row spread">
        <span className="small muted">Combined</span>
        <span className="row" style={{ gap: 8 }}>
          <BiasBadge bias={overall?.bias} />
          <Badge kind={overall?.agreement === 'ALIGNED BULLISH'
            || overall?.agreement === 'ALIGNED BEARISH'
            ? 'neutral'
            : 'warn'}>
            {overall?.agreement || '-'}
          </Badge>
          <span className="mono">{num(overall?.score, 1)}</span>
        </span>
      </div>

      {overall?.agreement === 'NO CONTEXT' && overall?.reason && (
        <div className="notice">{overall.reason}</div>
      )}

      {overall?.conflict_factor != null && (
        <div className="tiny faint">
          Magnitude {num(overall.magnitude, 1)} before the conflict
          discount; x{num(overall.conflict_factor, 2)} because the
          timeframes disagree.
        </div>
      )}

      <div className="list">
        {rows.map((tf) => {
          const d = biasMap[tf] || {};
          const h = (health || {})[tf] || {};
          const tfData = (timeframes || {})[tf] || {};
          const support = tfData.support;
          const resistance = tfData.resistance;

          return (
            <div key={tf} className={mtfRowClass(d.is_context)}>
              <div className="item-main">
                <span className="item-title">
                  {tf}
                  <Badge kind={d.is_context ? 'bull' : 'neutral'}>
                    {MTF_ROLE[tf] || 'timeframe'}
                  </Badge>
                  {h.stale && (
                    <Badge kind="warn">stale</Badge>
                  )}
                </span>

                <span className="item-sub text">
                  <BiasBadge bias={d.bias} />
                  <span className="mono tiny">
                    score {num(d.score, 0)} x weight {num(d.weight, 2)}
                  </span>
                </span>

                <span className="tiny faint">
                  {h.bars != null
                    ? `${h.bars} candles, ${num(h.span_seconds / 60, 0)}m each, `
                    : ''}
                  {h.age_minutes != null
                    ? `newest closed ${num(h.age_minutes, 0)} min ago`
                    : 'no candles'}
                  {h.bars_behind != null
                    ? ` (${num(h.bars_behind, 2)} bar lengths behind)`
                    : ''}
                </span>

                {(support != null || resistance != null) && (
                  <span className="tiny faint">
                    levels{' '}
                    {support != null && `S ${num(support, 2)}`}
                    {support != null && resistance != null && ' / '}
                    {resistance != null && `R ${num(resistance, 2)}`}
                  </span>
                )}
              </div>

              <div className="item-side">
                <span
                  className="mono small"
                  style={{
                    color:
                      (d.contribution || 0) > 0
                        ? 'var(--positive)'
                        : (d.contribution || 0) < 0
                        ? 'var(--negative)'
                        : 'var(--text-faint)',
                  }}
                >
                  {num(d.contribution, 1)}
                </span>
                <span className="tiny faint">contribution</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ============================================================
   Candle chart

   Orange bullish, burgundy bearish, drawn on the warm off-white
   panel rather than pure white.

   The panel colour is deliberate. A 1px orange wick on white is
   about 2.3:1 contrast, which is genuinely hard to see. On this
   background, with a darker stroke, it sits near 3.5:1 and stays
   inside the palette.
   ============================================================ */

export function CandleChart({ data, height = 220, digits = 2 }) {
  const canvasRef = useRef(null);
  const [width, setWidth] = useState(0);
  const boxRef = useRef(null);

  // Measure the container rather than reading clientWidth inside the
  // draw effect. The effect runs after the first paint, when the
  // parent has no measured width yet on some layouts, and a zero
  // width silently produced a blank canvas with no error anywhere.
  useEffect(() => {
    const box = boxRef.current;

    if (!box) return;

    const measure = () => setWidth(box.clientWidth - 12);

    measure();

    const observer = new ResizeObserver(measure);
    observer.observe(box);

    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;

    if (!canvas || !width || !data) return;

    const cssWidth = width;
    const cssHeight = height;

    if (cssWidth < 40) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = cssWidth * dpr;
    canvas.height = cssHeight * dpr;
    canvas.style.height = `${cssHeight}px`;

    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssWidth, cssHeight);

    const bars = [...(data?.candles || [])];

    if (data?.forming) bars.push({ ...data.forming, estimated: true });

    if (bars.length < 2) return;

    const styles = getComputedStyle(document.documentElement);
    const bull = styles.getPropertyValue('--bull-stroke').trim() || '#c25e00';
    const bear = styles.getPropertyValue('--bear').trim() || '#800020';
    const grid = styles.getPropertyValue('--border').trim() || '#e8dcdf';
    const faint = styles.getPropertyValue('--text-faint').trim() || '#9c8e91';

    const highs = bars.map((b) => b.high);
    const lows = bars.map((b) => b.low);
    const max = Math.max(...highs);
    const min = Math.min(...lows);
    const range = max - min || 1;

    const pad = 6;
    const plotH = cssHeight - 16;
    const slot = cssWidth / bars.length;
    const body = Math.max(1, Math.min(slot * 0.62, 14));

    const y = (p) => pad + ((max - p) / range) * (plotH - pad * 2);

    // Grid and the last price line.
    ctx.strokeStyle = grid;
    ctx.lineWidth = 1;

    for (let i = 0; i <= 3; i++) {
      const gy = Math.round(pad + ((plotH - pad * 2) / 3) * i) + 0.5;
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(cssWidth, gy);
      ctx.stroke();
    }

    const last = bars[bars.length - 1];
    ctx.strokeStyle = faint;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(0, Math.round(y(last.close)) + 0.5);
    ctx.lineTo(cssWidth, Math.round(y(last.close)) + 0.5);
    ctx.stroke();
    ctx.setLineDash([]);

    // The last close price, right edge.
    ctx.fillStyle = faint;
    ctx.font = '9px ui-monospace, monospace';
    ctx.textAlign = 'left';
    ctx.fillText(
      num(last.close, digits),
      2,
      Math.max(9, y(last.close) - 3)
    );

    bars.forEach((bar, i) => {
      const x = slot * i + slot / 2;
      const rising = bar.close >= bar.open;
      const color = rising ? bull : bear;

      // Wick. The stroke colour is the darker member of the pair
      // because a hairline in the lighter tone disappears.
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(x) + 0.5, y(bar.high));
      ctx.lineTo(Math.round(x) + 0.5, y(bar.low));
      ctx.stroke();

      // Body.
      const top = Math.min(y(bar.open), y(bar.close));
      const bodyH = Math.max(1, Math.abs(y(bar.close) - y(bar.open)));

      ctx.fillStyle = color;

      if (bar.estimated) {
        // Hollow body marks the live, still-forming bar.
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.strokeRect(
          Math.round(x - body / 2) + 0.5,
          Math.round(top) + 0.5,
          body,
          bodyH
        );
      } else {
        ctx.fillRect(Math.round(x - body / 2), top, body, bodyH);
      }
    });
  }, [data, height, digits, width]);

  if (!data) return null;

  const bars = [...(data.candles || [])];
  const last = bars[bars.length - 1];

  if (!last) return <Empty>No candles</Empty>;

  const highs = bars.map((b) => b.high);
  const lows = bars.map((b) => b.low);

  return (
    <div className="chart-box" ref={boxRef}>
      <canvas ref={canvasRef} />
      <div className="chart-legend">
        <span>{data.timeframe}</span>
        <span>{bars.length} bars</span>
        <span className="bear">H {num(Math.max(...highs), digits)}</span>
        <span className="bull">L {num(Math.min(...lows), digits)}</span>
        {data.forming && <span className="warnc">forming (estimated)</span>}
      </div>
    </div>
  );
}

/* ============================================================
   Candle anatomy

   The wick-and-body breakdown of one candle: what share of the
   range went to the body, the upper wick, and the lower wick. This
   is the shape every pattern in the catalogue is defined against.
   ============================================================ */

export function CandleAnatomy({ candle }) {
  if (!candle) return <Empty>No candle</Empty>;

  const range = candle.high - candle.low;

  if (range <= 0) {
    return <p className="small muted">Flat candle, no range to measure.</p>;
  }

  const bodyTop = Math.max(candle.open, candle.close);
  const bodyBottom = Math.min(candle.open, candle.close);

  const upperPct = ((candle.high - bodyTop) / range) * 100;
  const lowerPct = ((bodyBottom - candle.low) / range) * 100;
  const bodyPct = (Math.abs(candle.close - candle.open) / range) * 100;
  const rising = candle.close >= candle.open;

  const d = 5;

  return (
    <div>
      <div className="anatomy-bar">
        <div
          className="anatomy-upper"
          style={{ height: `${upperPct}%` }}
          title={`Upper wick ${upperPct.toFixed(0)}%`}
        >
          {upperPct > 16 ? `${upperPct.toFixed(0)}%` : ''}
        </div>
        <div
          style={{
            height: `${bodyPct}%`,
            background: rising ? 'var(--bull-fill)' : 'var(--bear-fill)',
          }}
          title={`Body ${bodyPct.toFixed(0)}%`}
        >
          {bodyPct > 16 ? (rising ? 'BULL' : 'BEAR') : ''}
        </div>
        <div
          className="anatomy-lower"
          style={{ height: `${lowerPct}%` }}
          title={`Lower wick ${lowerPct.toFixed(0)}%`}
        >
          {lowerPct > 16 ? `${lowerPct.toFixed(0)}%` : ''}
        </div>
      </div>
      <div className="anatomy-legend">
        <span>H {num(candle.high, d)}</span>
        <span>O {num(candle.open, d)}</span>
        <span>C {num(candle.close, d)}</span>
        <span>L {num(candle.low, d)}</span>
      </div>
      <div className="anatomy-legend">
        <span>body {bodyPct.toFixed(0)}%</span>
        <span>upper {upperPct.toFixed(0)}%</span>
        <span>lower {lowerPct.toFixed(0)}%</span>
      </div>
    </div>
  );
}

/* ============================================================
   Timeframe tabs
   ============================================================ */

export function TimeframeTabs({ value, onChange, available }) {
  const list = available && available.length
    ? available
    : ['M5', 'M15', 'M30', 'H1', 'H4', 'D1'];

  return (
    <div className="tf-tabs">
      {list.map((tf) => (
        <button
          key={tf}
          className={`tf${value === tf ? ' active' : ''}`}
          onClick={() => onChange(tf)}
        >
          {tf}
        </button>
      ))}
    </div>
  );
}

/* ============================================================
   Signal row, shared by Overview and Signals
   ============================================================ */

export function SignalRow({ signal, onClick }) {
  const decision = signal.execution_decision || signal.decision;

  const kindMap = {
    OPENED: 'pos',
    DRY_RUN: 'warn',
    DISARMED: 'warn',
    AI_VETOED: 'warn',
    BLOCKED: 'warn',
    FAILED: 'neg',
    SIGNAL: 'menu',
    WAIT: 'neutral',
  };

  let note = signal.reasons?.join(' ') || '';

  if (signal.execution?.reason) note = signal.execution.reason;

  return (
    <div
      className={`item${onClick ? ' click' : ''}`}
      onClick={onClick}
    >
      <div className="item-main">
        <span className="item-title">
          {signal.label || signal.canonical}
          <Badge kind={kindMap[decision] || 'neutral'}>
            {decision || 'WAIT'}
          </Badge>
          {signal.direction && (
            <Badge kind={signal.direction === 'BUY' ? 'bull' : 'bear'}>
              {signal.direction}
            </Badge>
          )}
        </span>
        <span className="item-sub text">
          {(signal.patterns || []).join(', ') || 'no pattern'}
        </span>
        {note && <span className="tiny faint">{note}</span>}
      </div>
      <div className="item-side">
        <BiasBadge bias={signal.bias} />
        <span className="mono small">{num(signal.score, 0)}</span>
        <Bar score={signal.score} />
      </div>
    </div>
  );
}
/**
 * Dark / Light toggle.
 *
 * The theme lives on <html> as data-theme, so clicking only changes
 * an attribute - nothing re-renders and nothing refetches, which is
 * what makes the switch instant. This component keeps a local copy so
 * the accessible label can follow, and subscribes to changes made
 * elsewhere so the two can never disagree.
 */
export function ThemeToggle() {
  const [theme, setTheme] = useState(() => currentTheme());

  useEffect(() => onThemeChange(setTheme), []);

  const next = theme === 'dark' ? 'light' : 'dark';

  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={() => setTheme(toggleTheme())}
      title={`Switch to ${next} theme`}
      aria-label={`Switch to ${next} theme`}
    >
      <svg
        className="icon-sun"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="4.5" />
        <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.2 5.2l1.4 1.4M17.4 17.4l1.4 1.4M18.8 5.2l-1.4 1.4M6.6 17.4l-1.4 1.4" />
      </svg>
      <svg
        className="icon-moon"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a7 7 0 0 0 11 11z" />
      </svg>
    </button>
  );
}
