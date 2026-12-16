/**
 * Live trading chart.
 *
 * Built as a standalone canvas rather than a charting library, for
 * two reasons. First, the shape is known exactly: OHLC candles with
 * a moving average, support and resistance lines, and open-position
 * markers. Second, it has to run at high frequency against a
 * price that changes every tick, which means owning the render loop
 * rather than reconciling a declarative chart.
 *
 * What makes it feel live:
 *   - Prices update on a timer independent of the data poll, so
 *     the last candle breathes between fetches instead of jumping.
 *   - Zoom with the wheel, pan by dragging, both anchored on the
 *     cursor so the point under the pointer stays put.
 *   - Crosshair with an OHLC readout on the hover column.
 *   - Open positions drawn as entry and stop lines, so a trade is
 *     visible on the chart rather than only in a table.
 */

import React, {
  useState, useEffect, useRef, useCallback, useMemo,
} from 'react';
import { num } from '../api.js';
import { onThemeChange } from '../theme.js';

// ============================================================
// THEME READER
// ============================================================

/**
 * Pull colours from the CSS custom properties.
 *
 * Read once per draw rather than hardcoded, so the chart follows the
 * palette if it is ever changed in one place.
 *
 * The result is memoised against a counter that the theme module
 * bumps. It used to be a bare useMemo with no dependency array,
 * which meant the colours were read once when the component mounted
 * and never again: switching the theme left the candles, grid and
 * axis text drawn in the old palette on a page that had already
 * changed colour underneath them.
 */
function usePalette() {
  const [revision, setRevision] = useState(0);

  useEffect(() => onThemeChange(() => setRevision((n) => n + 1)), []);

  return useMemo(() => {
    if (typeof window === 'undefined') return {};

    const styles = getComputedStyle(document.documentElement);

    const get = (name, fallback) =>
      styles.getPropertyValue(name).trim() || fallback;

    return {
      bull: get('--bull-stroke', '#c25e00'),
      bear: get('--bear', '#800020'),
      grid: get('--grid-line', '#ece2e5'),
      text: get('--text', '#0a0a0a'),
      muted: get('--text-muted', '#6b5f62'),
      faint: get('--text-faint', '#9c8e91'),
      panel: get('--chart-panel', '#faf6f7'),
      crosshair: get('--text', '#0a0a0a'),
      ma: get('--accent', '#800020'),
      support: get('--bull-stroke', '#c25e00'),
      resistance: get('--bear', '#800020'),
      entry: get('--accent', '#800020'),
      stop: get('--negative', '#b00020'),
      target: get('--positive', '#1b7f3b'),
    };
  }, [revision]);
}

// ============================================================
// MATH
// ============================================================

const niceStep = (range, targetTicks) => {
  if (!(range > 0)) return 1;

  const rough = range / targetTicks;
  const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
  const normalised = rough / magnitude;

  const step =
    normalised <= 1 ? 1
    : normalised <= 2 ? 2
    : normalised <= 5 ? 5
    : 10;

  return step * magnitude;
};

// ============================================================
// COMPONENT
// ============================================================

export default function LiveChart({
  candles = [],
  forming = null,
  quote = null,
  levels = null,
  positions = [],
  overlays = null,
  closedTrades = [],
  height = 520,
  digits = 2,
  showMA = true,
  showLevels = true,
  maPeriod = 20,
  className = '',
}) {
  const wrapRef = useRef(null);
  const canvasRef = useRef(null);

  const palette = usePalette();

  // Viewport: how many bars are visible, and which index the left
  // edge sits on.
  const [view, setView] = useState({ count: 120, offset: 0 });
  const [cursor, setCursor] = useState(null);
  const [width, setWidth] = useState(0);
  const [hoverBar, setHoverBar] = useState(null);

  // The live bar, advanced on a timer between fetches. Without this
  // the chart looks frozen for most of the poll interval.
  const [live, setLive] = useState(null);

  const series = useMemo(() => {
    const bars = [...candles];

    if (forming) bars.push({ ...forming, forming: true });

    return bars;
  }, [candles, forming]);

  // ---- Live bar animation -------------------------------------
  //
  // Nudges the in-progress bar toward the current quote on a timer,
  // so price visibly moves between data fetches. Capped so it
  // interpolates rather than jumping, which keeps the animation
  // readable instead of twitchy.
  useEffect(() => {
    if (!quote || !forming || !series.length) {
      setLive(null);
      return undefined;
    }

    const mid =
      quote.mid ??
      (quote.bid != null && quote.ask != null
        ? (quote.bid + quote.ask) / 2
        : null);

    if (mid == null) {
      setLive(null);
      return undefined;
    }

    setLive({ ...forming, close: mid });

    const timer = setInterval(() => {
      setLive((previous) => {
        if (!previous) return previous;

        const gap = mid - previous.close;

        // Move a fraction of the way, so a large gap does not
        // teleport across the chart in one frame.
        return {
          ...previous,
          close: previous.close + gap * 0.35,
          high: Math.max(previous.high, previous.close + gap * 0.35),
          low: Math.min(previous.low, previous.close + gap * 0.35),
        };
      });
    }, 400);

    return () => clearInterval(timer);
  }, [quote, forming, series.length]);

  // ---- Merge the animated bar into the series ----------------
  const plotted = useMemo(() => {
    if (!live || !series.length) return series;

    return [...series.slice(0, -1), live];
  }, [series, live]);

  // ---- Container size ----------------------------------------
  useEffect(() => {
    const box = wrapRef.current;

    if (!box) return undefined;

    const measure = () => setWidth(box.clientWidth);

    measure();

    const observer = new ResizeObserver(measure);
    observer.observe(box);

    return () => observer.disconnect();
  }, []);

  // Keep the viewport pinned to the right edge as data arrives, so the
  // newest candle stays visible instead of drifting off-screen.
  //
  // Only when the viewport is already at the right edge. Forcing it
  // every time yanked the chart back whenever the user had panned or
  // zoomed somewhere deliberately, which made both feel broken.
  const pinned = useRef(true);

  useEffect(() => {
    setView((previous) => {
      const count = Math.min(previous.count, plotted.length);

      const atRightEdge =
        previous.offset >= plotted.length - previous.count - 2;

      if (!pinned.current && !atRightEdge) {
        return { ...previous, count };
      }

      pinned.current = atRightEdge || previous.count !== count;

      return {
        count,
        offset: Math.max(0, plotted.length - count),
      };
    });
  }, [plotted.length]);

  // ---- Moving average ----------------------------------------
  const ma = useMemo(() => {
    if (!showMA || plotted.length < maPeriod) return null;

    const values = new Array(plotted.length).fill(null);
    let sum = 0;

    for (let i = 0; i < plotted.length; i++) {
      sum += plotted[i].close;

      if (i >= maPeriod) sum -= plotted[i - maPeriod].close;

      if (i >= maPeriod - 1) values[i] = sum / maPeriod;
    }

    return values;
  }, [plotted, showMA, maPeriod]);

  // ---- Drawing ------------------------------------------------
  const draw = useCallback(() => {
    const canvas = canvasRef.current;

    if (!canvas || !width || plotted.length < 2) return;

    const dpr = window.devicePixelRatio || 1;
    const cssHeight = height;

    canvas.width = width * dpr;
    canvas.height = cssHeight * dpr;
    canvas.style.height = `${cssHeight}px`;

    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, cssHeight);

    const padRight = 68;   // price axis
    const padBottom = 22;  // time axis
    const padTop = 10;
    const padLeft = 8;

    const plotW = width - padRight - padLeft;
    const plotH = cssHeight - padBottom - padTop;

    // ---- Visible window
    const count = Math.min(view.count, plotted.length);
    const start = Math.max(
      0,
      Math.min(view.offset, plotted.length - count)
    );
    const visible = plotted.slice(start, start + count);

    if (visible.length < 2) return;

    // ---- Price range
    let min = Infinity;
    let max = -Infinity;

    for (const bar of visible) {
      if (bar.low < min) min = bar.low;
      if (bar.high > max) max = bar.high;
    }

    // Include position lines, so an open trade is never clipped off
    // the top or bottom of the visible range.
    for (const position of positions) {
      for (const price of [position.stop_loss, position.take_profit]) {
        if (price == null) continue;
        if (price < min) min = price;
        if (price > max) max = price;
      }
    }

    const span = max - min || 1;
    const pad = span * 0.06;

    min -= pad;
    max += pad;

    const range = max - min;

    const y = (price) =>
      padTop + ((max - price) / range) * plotH;

    const slot = plotW / count;
    const body = Math.max(1, Math.min(slot * 0.66, 16));
    const x = (i) => padLeft + slot * i + slot / 2;

    // ---- Grid and price axis
    const step = niceStep(range, 6);

    ctx.font = '10px ui-monospace, SFMono-Regular, Consolas, monospace';
    ctx.textBaseline = 'middle';

    for (let price = Math.ceil(min / step) * step; price <= max; price += step) {
      const gy = Math.round(y(price)) + 0.5;

      ctx.strokeStyle = palette.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padLeft, gy);
      ctx.lineTo(padLeft + plotW, gy);
      ctx.stroke();

      ctx.fillStyle = palette.faint;
      ctx.textAlign = 'left';
      ctx.fillText(num(price, digits), padLeft + plotW + 6, gy);
    }

    // Time axis.
    const maxLabels = Math.max(2, Math.floor(plotW / 110));

    for (let k = 0; k < maxLabels; k++) {
      const index = Math.round(
        (count / (maxLabels - 1)) * k
      );

      if (index < 0 || index >= visible.length) continue;

      const bar = visible[index];

      if (!bar.time) continue;

      const when = new Date(bar.time * 1000);
      const label = `${String(when.getHours()).padStart(2, '0')}:${String(
        when.getMinutes()
      ).padStart(2, '0')}`;

      ctx.fillStyle = palette.faint;
      ctx.textAlign = 'center';
      ctx.fillText(label, x(index), cssHeight - padBottom / 2);
    }

    // ---- Support and resistance
    if (showLevels && levels) {
      const drawLine = (price, colour, label) => {
        if (price == null) return;

        const ly = Math.round(y(price)) + 0.5;

        if (ly < padTop || ly > padTop + plotH) return;

        ctx.strokeStyle = colour;
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(padLeft, ly);
        ctx.lineTo(padLeft + plotW, ly);
        ctx.stroke();
        ctx.setLineDash([]);

        ctx.fillStyle = colour;
        ctx.textAlign = 'left';
        ctx.font = '9px ui-monospace, monospace';
        ctx.fillText(label, padLeft + 4, ly - 7);
        ctx.font = '10px ui-monospace, monospace';
      };

      drawLine(levels.support?.price, palette.support, 'S');
      drawLine(levels.resistance?.price, palette.resistance, 'R');
    }

    // ---- Moving average, drawn behind the candles
    if (ma) {
      ctx.strokeStyle = palette.ma;
      ctx.lineWidth = 1.4;
      ctx.beginPath();

      let started = false;

      for (let i = 0; i < count; i++) {
        const value = ma[start + i];

        if (value == null) {
          started = false;
          continue;
        }

        const px = x(i);
        const py = y(value);

        if (started) ctx.lineTo(px, py);
        else {
          ctx.moveTo(px, py);
          started = true;
        }
      }

      ctx.stroke();
    }

    // ---- Candles
    visible.forEach((bar, i) => {
      const rising = bar.close >= bar.open;
      const colour = rising ? palette.bull : palette.bear;
      const px = Math.round(x(i)) + 0.5;

      // Wick.
      ctx.strokeStyle = colour;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px, y(bar.high));
      ctx.lineTo(px, y(bar.low));
      ctx.stroke();

      const top = Math.min(y(bar.open), y(bar.close));
      const bodyH = Math.max(1, Math.abs(y(bar.close) - y(bar.open)));

      if (bar.forming) {
        // The live bar is hollow, which distinguishes it from the
        // confirmed candles beside it at a glance.
        ctx.fillStyle = palette.panel;
        ctx.fillRect(px - body / 2, top, body, bodyH);
        ctx.strokeStyle = colour;
        ctx.lineWidth = 1.2;
        ctx.strokeRect(px - body / 2, top, body, bodyH);
      } else {
        ctx.fillStyle = colour;
        ctx.fillRect(Math.round(px - body / 2), top, body, bodyH);
      }
    });

    // ---- Chart overlays (Item D/E display data, read-only) ----
    if (overlays) {
      const gIndex = (globalIndex) => globalIndex - start;

      // Level zones: shaded ATR band + scored label.
      if (showLevels) {
        let zoneLabels = 0;
        for (const lvl of overlays.levels || []) {
          if (lvl.price == null) continue;
          const band = lvl.band || 0;
          const topY = y(lvl.price + band);
          const botY = y(lvl.price - band);
          const colour = lvl.type === 'RESISTANCE'
            ? palette.resistance : palette.support;
          ctx.globalAlpha = Math.min(
            0.28, 0.06 + (Number(lvl.score) || 0) * 0.04);
          ctx.fillStyle = colour;
          ctx.fillRect(
            padLeft,
            Math.max(padTop, topY),
            plotW,
            Math.min(padTop + plotH, botY) - Math.max(padTop, topY));
          ctx.globalAlpha = 1;

          const ly = Math.round(y(lvl.price)) + 0.5;
          if (zoneLabels < 4 && ly >= padTop && ly <= padTop + plotH) {
            zoneLabels += 1;
            ctx.fillStyle = colour;
            ctx.textAlign = 'left';
            ctx.font = '9px ui-monospace, monospace';
            ctx.fillText(
              `${lvl.type === 'RESISTANCE' ? 'R' : 'S'} ${num(lvl.price, digits)} ·${lvl.score ?? '—'}`,
              padLeft + 4, ly - 7);
            ctx.font = '10px ui-monospace, monospace';
          }
        }
      }

      // Structure pivots with HH/HL/LH/LL labels.
      for (const pivot of overlays.pivots || []) {
        const vi = gIndex(pivot.index);
        if (vi < 0 || vi >= count) continue;
        const px = x(vi);
        const py = y(pivot.price);
        const isHigh = pivot.kind === 'HIGH';
        ctx.fillStyle = isHigh ? palette.bear : palette.bull;
        ctx.beginPath();
        if (isHigh) {
          ctx.moveTo(px, py - 5);
          ctx.lineTo(px - 4, py - 11);
          ctx.lineTo(px + 4, py - 11);
        } else {
          ctx.moveTo(px, py + 5);
          ctx.lineTo(px - 4, py + 11);
          ctx.lineTo(px + 4, py + 11);
        }
        ctx.closePath();
        ctx.fill();
        ctx.font = '8px ui-monospace, monospace';
        ctx.textAlign = 'center';
        ctx.fillText(
          pivot.label || (isHigh ? 'H' : 'L'),
          px, isHigh ? py - 14 : py + 18);
        ctx.font = '10px ui-monospace, monospace';
      }

      // BOS / CHoCH break markers: vertical dashed line + tag.
      for (const brk of overlays.breaks || []) {
        const vi = gIndex(brk.index);
        if (vi < 0 || vi >= count) continue;
        const px = Math.round(x(vi)) + 0.5;
        ctx.strokeStyle = palette.crosshair;
        ctx.globalAlpha = 0.55;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(px, padTop);
        ctx.lineTo(px, padTop + plotH);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        ctx.fillStyle = palette.text;
        ctx.font = 'bold 8px ui-monospace, monospace';
        ctx.textAlign = 'center';
        ctx.fillText(
          `${brk.kind} ${brk.direction === 'BULLISH' ? '↑' : '↓'}`,
          px, padTop + 8);
        ctx.font = '10px ui-monospace, monospace';
      }

      // Pattern tags on their bars.
      for (const tag of overlays.patterns || []) {
        const vi = gIndex(tag.index);
        if (vi < 0 || vi >= count) continue;
        const bar = visible[vi];
        if (!bar) continue;
        const above = tag.bias !== 'BEARISH';
        ctx.fillStyle = tag.bias === 'BEARISH'
          ? palette.bear : palette.bull;
        ctx.font = '8px ui-monospace, monospace';
        ctx.textAlign = 'center';
        ctx.fillText(
          tag.name,
          x(vi),
          above ? y(bar.high) - 8 : y(bar.low) + 14);
        ctx.font = '10px ui-monospace, monospace';
      }

      // Entry-model perception (Stage 1): FVG bands, PDH/PDL always,
      // nearest scored levels. All detector-derived, closed bars.
      if (showLevels && overlays.perception) {
        const perc = overlays.perception;
        for (const z of perc.fvgs || []) {
          const fi = gIndex(z.formed_index);
          if (fi >= count) continue;
          const topY = y(z.top);
          const botY = y(z.bottom);
          ctx.fillStyle = z.direction === 'BULLISH'
            ? palette.bull : palette.bear;
          ctx.globalAlpha = z.mitigated ? 0.05 : 0.12;
          ctx.fillRect(
            Math.max(padLeft, x(Math.max(fi, 0))),
            Math.min(topY, botY),
            padLeft + plotW - Math.max(padLeft, x(Math.max(fi, 0))),
            Math.abs(botY - topY));
          ctx.globalAlpha = 1;
        }
        const drawPercLine = (price, colour, label, dash) => {
          if (price == null) return;
          const ly = Math.round(y(price)) + 0.5;
          if (ly < padTop || ly > padTop + plotH) return;
          ctx.strokeStyle = colour;
          ctx.lineWidth = 1;
          ctx.setLineDash(dash || []);
          ctx.beginPath();
          ctx.moveTo(padLeft, ly);
          ctx.lineTo(padLeft + plotW, ly);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = colour;
          ctx.textAlign = 'right';
          ctx.font = '9px ui-monospace, monospace';
          ctx.fillText(
            label, padLeft + plotW - 4, ly - 4);
          ctx.font = '10px ui-monospace, monospace';
        };
        drawPercLine(perc.pdh, palette.resistance, 'PDH', [6, 3]);
        drawPercLine(perc.pdl, palette.support, 'PDL', [6, 3]);
        for (const side of ['above', 'below']) {
          for (const lv of (perc.nearest || {})[side] || []) {
            drawPercLine(
              lv.price,
              side === 'above' ? palette.resistance : palette.support,
              `${num(lv.price, digits)} ·${lv.score ?? '—'}`, []);
          }
        }
      }

      // Closed trades: entry -> exit segment with markers.
      for (const trade of closedTrades || []) {
        const ei = gIndex(trade.entry_index ?? -1);
        const xi = gIndex(trade.exit_index ?? -1);
        if (ei < 0 || xi < 0 || xi >= count) continue;
        const colour = (trade.profit ?? 0) >= 0
          ? palette.bull : palette.bear;
        ctx.strokeStyle = colour;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(x(ei), y(trade.entry));
        ctx.lineTo(x(xi), y(trade.exit ?? trade.entry));
        ctx.stroke();
        ctx.fillStyle = colour;
        ctx.beginPath();
        ctx.arc(x(ei), y(trade.entry), 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(x(xi), y(trade.exit ?? trade.entry), 3, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // ---- Open positions
    for (const position of positions) {
      const drawMarker = (price, colour, label) => {
        if (price == null) return;

        const ly = Math.round(y(price)) + 0.5;

        if (ly < padTop || ly > padTop + plotH) return;

        ctx.strokeStyle = colour;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([6, 3]);
        ctx.beginPath();
        ctx.moveTo(padLeft, ly);
        ctx.lineTo(padLeft + plotW, ly);
        ctx.stroke();
        ctx.setLineDash([]);

        // Label at the right edge, where it cannot be misread for a
        // price level.
        const labelWidth = ctx.measureText(label).width + 8;

        ctx.fillStyle = colour;
        ctx.fillRect(padLeft + plotW - labelWidth, ly - 8, labelWidth, 14);

        ctx.fillStyle = '#fff';
        ctx.font = '9px ui-monospace, monospace';
        ctx.textAlign = 'left';
        ctx.fillText(label, padLeft + plotW - labelWidth + 4, ly - 0.5);
        ctx.font = '10px ui-monospace, monospace';
      };

      drawMarker(position.entry, palette.entry, 'ENTRY');
      drawMarker(position.stop_loss, palette.stop, 'SL backstop');
      drawMarker(position.take_profit, palette.target, 'TP backstop');
    }

    // ---- Last price marker
    const last = visible[visible.length - 1];
    const lastY = Math.round(y(last.close)) + 0.5;

    ctx.strokeStyle = palette.faint;
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(padLeft, lastY);
    ctx.lineTo(padLeft + plotW, lastY);
    ctx.stroke();
    ctx.setLineDash([]);

    const rising = last.close >= last.open;
    const badgeColour = rising ? palette.bull : palette.bear;

    ctx.fillStyle = badgeColour;
    ctx.fillRect(padLeft + plotW + 2, lastY - 8, padRight - 6, 16);

    ctx.fillStyle = '#fff';
    ctx.font = 'bold 10px ui-monospace, monospace';
    ctx.textAlign = 'left';
    ctx.fillText(num(last.close, digits), padLeft + plotW + 6, lastY - 0.5);

    // ---- Crosshair
    if (cursor && cursor.inside && hoverBar != null) {
      ctx.strokeStyle = palette.crosshair;
      ctx.lineWidth = 1;
      ctx.globalAlpha = 0.35;
      ctx.beginPath();
      ctx.moveTo(Math.round(hoverBar.px) + 0.5, padTop);
      ctx.lineTo(Math.round(hoverBar.px) + 0.5, padTop + plotH);
      ctx.moveTo(padLeft, Math.round(cursor.y) + 0.5);
      ctx.lineTo(padLeft + plotW, Math.round(cursor.y) + 0.5);
      ctx.stroke();
      ctx.globalAlpha = 1;

      // Price on the axis.
      ctx.fillStyle = palette.text;
      ctx.fillRect(padLeft + plotW + 2, cursor.y - 8, padRight - 6, 16);

      ctx.fillStyle = '#fff';
      ctx.font = '10px ui-monospace, monospace';
      ctx.fillText(
        num(max - ((cursor.y - padTop) / plotH) * range, digits),
        padLeft + plotW + 6,
        cursor.y - 0.5
      );
    }
  }, [
    plotted, width, height, digits, view, ma, palette,
    levels, positions, cursor, hoverBar, showLevels, showMA,
    overlays, closedTrades,
  ]);

  useEffect(() => {
    draw();
  }, [draw]);

  // ---- Interaction --------------------------------------------

  const geometry = useCallback(() => {
    const padRight = 68;
    const padBottom = 22;
    const padTop = 10;
    const padLeft = 8;

    return {
      plotW: width - padRight - padLeft,
      plotH: height - padBottom - padTop,
      padLeft,
      padTop,
    };
  }, [width, height]);

  const handleMove = (event) => {
    const box = canvasRef.current.getBoundingClientRect();
    const px = event.clientX - box.left;
    const py = event.clientY - box.top;

    const { plotW, padLeft, plotTop } = geometry();
    const g = { plotW, padLeft, padTop };

    const count = Math.min(view.count, plotted.length);

    if (count < 2 || px < g.padLeft || px > g.padLeft + plotW) {
      setHoverBar(null);
      return;
    }

    const slot = plotW / count;
    const index = Math.floor((px - g.padLeft) / slot);

    setHoverBar({ index, px: g.padLeft + slot * index + slot / 2 });
    setCursor({ x: px, y: py, inside: true });
  };

  const handleWheel = (event) => {
    event.preventDefault();

    const { plotW, padLeft } = geometry();

    if (plotW <= 0) return;

    const box = canvasRef.current.getBoundingClientRect();
    const px = event.clientX - box.left;

    // Anchor on the cursor: the bar under the pointer must stay
    // under the pointer while zooming, which is what makes zooming
    // feel correct rather than disorienting.
    const count = Math.min(view.count, plotted.length);
    const slot = plotW / count;
    const anchorIndex = Math.floor((px - padLeft) / slot);

    const factor = event.deltaY > 0 ? 1.15 : 0.87;
    const nextCount = Math.max(
      20,
      Math.min(plotted.length || 500, Math.round(view.count * factor))
    );

    const anchorRatio = anchorIndex / count;
    const offset = Math.round(anchorIndex - anchorRatio * nextCount);

    // Manual interaction releases the right-edge pin.
    pinned.current = false;

    setView({
      count: nextCount,
      offset: Math.max(0, Math.min(offset, plotted.length - nextCount)),
    });
  };

  const drag = useRef(null);

  const handleDown = (event) => {
    drag.current = { x: event.clientX, offset: view.offset };
    pinned.current = false;
    canvasRef.current.style.cursor = 'grabbing';
  };

  const handleUp = () => {
    drag.current = null;
    canvasRef.current.style.cursor = 'crosshair';
  };

  const handleDrag = (event) => {
    if (!drag.current) return;

    const { plotW } = geometry();
    const count = Math.min(view.count, plotted.length);

    if (!plotW || !count) return;

    const slot = plotW / count;
    const shift = Math.round((drag.current.x - event.clientX) / slot);

    setView((previous) => ({
      ...previous,
      offset: Math.max(
        0,
        Math.min(drag.current.offset + shift, plotted.length - count)
      ),
    }));
  };

  const hover = hoverBar?.index != null ? plotted[
    Math.max(0, Math.min(plotted.length - 1, view.offset + hoverBar.index))
  ] : null;

  const zoomIn = () =>
    setView((p) => {
      const count = Math.max(20, Math.round(p.count * 0.75));

      return {
        count,
        offset: Math.max(
          0,
          Math.min(p.offset + (p.count - count), plotted.length - count)
        ),
      };
    });

  const zoomOut = () =>
    setView((p) => {
      const count = Math.min(
        plotted.length || 500,
        Math.round(p.count * 1.3)
      );

      return { count, offset: Math.max(0, Math.min(p.offset, plotted.length - count)) };
    });

  const resetView = () => {
    pinned.current = true;
    setView({ count: Math.min(120, plotted.length || 120), offset: 0 });
  };

  return (
    <div className={`live-chart ${className}`} ref={wrapRef}>
      <div className="chart-toolbar">
        <div className="chart-readout">
          {hover ? (
            <>
              <span className="ohlc o">O <b>{num(hover.open, digits)}</b></span>
              <span className="ohlc h">H <b>{num(hover.high, digits)}</b></span>
              <span className="ohlc l">L <b>{num(hover.low, digits)}</b></span>
              <span className={`ohlc c ${hover.close >= hover.open ? 'up' : 'down'}`}>
                C <b>{num(hover.close, digits)}</b>
              </span>
              {hover.forming && <span className="badge warn">live</span>}
            </>
          ) : quote ? (
            <>
              <span className="ohlc">
                BID <b>{num(quote.bid, digits)}</b>
              </span>
              <span className="ohlc">
                ASK <b>{num(quote.ask, digits)}</b>
              </span>
              <span className="ohlc dim">
                SPREAD <b>{quote.spread_points ?? '—'}p</b>
              </span>
              {quote.delayed && <span className="badge neutral">delayed</span>}
            </>
          ) : (
            <span className="dim small">hover a candle for detail</span>
          )}
        </div>

        <div className="chart-tools">
          <button className="btn sm" onClick={zoomOut} title="Zoom out">−</button>
          <button className="btn sm" onClick={zoomIn} title="Zoom in">+</button>
          <button className="btn sm" onClick={resetView} title="Fit recent">
            fit
          </button>
          <button
            className={`btn sm${showLevels ? ' on' : ''}`}
            onClick={() => window.dispatchEvent(
              new CustomEvent('toggle-levels')
            )}
          >
            levels
          </button>
        </div>
      </div>

      <canvas
        ref={canvasRef}
        style={{ cursor: 'crosshair', touchAction: 'none' }}
        onMouseMove={(e) => {
          handleMove(e);
          handleDrag(e);
        }}
        onMouseLeave={() => {
          setCursor(null);
          setHoverBar(null);
        }}
        onWheel={handleWheel}
        onMouseDown={handleDown}
        onMouseUp={handleUp}
        onMouseOut={handleUp}
      />

      <div className="chart-foot">
        <span>
          showing {view.count} of {plotted.length} bars
        </span>
        <span>scroll to zoom, drag to pan</span>
        {ma && <span>MA {maPeriod}</span>}
        {positions.length > 0 && (
          <span className="up">{positions.length} open position(s)</span>
        )}
      </div>
    </div>
  );
}