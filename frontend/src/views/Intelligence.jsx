import React, { useState } from 'react';
import { api, num, biasClass } from '../api.js';
import { usePoll } from '../hooks.jsx';
import {
  Panel, Badge, Bar, Empty, Loading, BiasBadge,
} from '../components/ui.jsx';

/**
 * Market Intelligence.

 * The flagship screen. Every instrument condensed onto one card:
 * price, spread, the three indicators that matter for a quick
 * read, the patterns found, and the levels price is sitting
 * between.
 *
 * Deliberately serves from the last scan rather than refetching.
 * Fourteen instruments across four timeframes is fifty-six network
 * round trips, which is far too slow for a screen people poll every
 * few seconds and would hammer the providers' rate limits.
 */
export default function Intelligence({ onSelect }) {
  const { data, loading, error } = usePoll(api.intelligence, 8000, []);
  const [search, setSearch] = useState('');
  const [group, setGroup] = useState('');

  const cards = (data?.instruments || []).filter((card) => {
    if (group && card.group !== group) return false;
    if (!search) return true;

    const hay = `${card.label} ${card.canonical} ${card.broker_symbol}`.toLowerCase();
    return hay.includes(search.toLowerCase());
  });

  const groups = [...new Set((data?.instruments || []).map((c) => c.group))];

  if (loading && !data) return <Loading text="Loading market data" />;

  return (
    <Panel
      title="Market Intelligence"
      subtitle="Candle readings, patterns, indicators, and levels across every instrument."
      action={
        <div className="row">
          <input
            type="search"
            placeholder="Filter…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ width: 140 }}
          />
          <select value={group} onChange={(e) => setGroup(e.target.value)}>
            <option value="">All</option>
            {groups.map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </select>
        </div>
      }
    >
      {error && <div className="notice err">{error}</div>}

      {data?.missing?.length > 0 && (
        <div className="notice warn">
          Not yet analysed: {data.missing.join(', ')}. The first scan takes a
          moment.
        </div>
      )}

      {cards.length === 0 ? (
        <Empty>
          No instruments to show.{' '}
          {data?.scanner?.running
            ? 'The first scan is running.'
            : 'Start the scanner from Bot Control.'}
        </Empty>
      ) : (
        <div className="mi-grid">
          {cards.map((card) => (
            <Card key={card.canonical} card={card} onSelect={onSelect} />
          ))}
        </div>
      )}
    </Panel>
  );
}

function Card({ card, onSelect }) {
  if (card.error) {
    return (
      <div className="mi-card" onClick={() => onSelect(card.canonical)}>
        <div className="mi-name">{card.label}</div>
        <p className="tiny faint" style={{ marginTop: 8 }}>
          {card.error}
        </p>
      </div>
    );
  }

  const q = card.quote || {};
  const spec = card.spec || {};
  const patterns = card.patterns || {};
  const digits = q.digits ?? spec.digits ?? 2;

  const tags = [
    ...(patterns.bullish || []).slice(0, 3).map((p) => (
      <Badge key={p} kind="bull">
        {p}
      </Badge>
    )),
    ...(patterns.bearish || []).slice(0, 3).map((p) => (
      <Badge key={p} kind="bear">
        {p}
      </Badge>
    )),
    ...(patterns.neutral || []).slice(0, 2).map((p) => (
      <Badge key={p} kind="neutral">
        {p}
      </Badge>
    )),
  ];

  return (
    <div className="mi-card" onClick={() => onSelect(card.canonical)}>
      <div className="mi-head">
        <div>
          <div className="mi-name">{card.label}</div>
          <div className="mi-sym">
            {card.broker_symbol} · {card.provider}
            {!card.realtime && ' · delayed'}
          </div>
        </div>
        <div style={{ textAlign: 'right' }}>
          <BiasBadge bias={card.bias} />
          <div className="tiny faint mono">score {num(card.score, 0)}</div>
        </div>
      </div>

      <div className="mi-cells">
        <div className="mi-cell">
          <span className="k">Bid</span>
          <span className="v">{num(q.bid, digits)}</span>
        </div>
        <div className="mi-cell">
          <span className="k">Ask</span>
          <span className="v">{num(q.ask, digits)}</span>
        </div>
        <div className="mi-cell">
          <span className="k">Spread</span>
          <span className="v">
            {q.spread_pips ?? q.spread_points ?? '—'}
            <span className="tiny faint">p</span>
          </span>
        </div>
        <div className="mi-cell">
          <span className="k">RSI</span>
          <span
            className={`v ${
              card.rsi >= 70 ? 'bear' : card.rsi <= 30 ? 'bull' : ''
            }`}
          >
            {num(card.rsi, 1)}
          </span>
        </div>
        <div className="mi-cell">
          <span className="k">ATR</span>
          <span className="v">{card.atr ? num(card.atr, digits) : '—'}</span>
        </div>
        <div className="mi-cell">
          <span className="k">ADX</span>
          <span className="v">{num(card.adx, 0)}</span>
        </div>
      </div>

      {/* Pip value, contract size and leverage. The pip value is the
          number that decides how large a position can safely be,
          and it differs by a factor of ten between gold and EUR/USD. */}
      <div className="small faint" style={{ marginBottom: 8 }}>
        pip value <span className="mono">{num(spec.pip_value, 2)}</span>
        <span className="faint"> · contract {spec.contract ?? '—'}</span>
        <span className="faint"> · pip {spec.pip ?? '—'}</span>
      </div>

      {tags.length ? (
        <div className="tags">{tags}</div>
      ) : (
        <p className="tiny faint">No patterns on the setup timeframe.</p>
      )}

      {(card.support || card.resistance) && (
        <div style={{ marginTop: 8 }}>
          {card.resistance && (
            <div className="level">
              <span className="bear">R</span>
              <span>
                {num(card.resistance.price, digits)} (
                {card.resistance.distance_pips}p)
              </span>
            </div>
          )}
          {card.support && (
            <div className="level">
              <span className="bull">S</span>
              <span>
                {num(card.support.price, digits)} (
                {card.support.distance_pips}p)
              </span>
            </div>
          )}
        </div>
      )}

      <div
        className="tiny faint row spread"
        style={{ marginTop: 8 }}
      >
        <span>
          {card.structure || '—'} · {card.session?.label || ''}
        </span>
        <span>
          {card.decision === 'SIGNAL' && <Badge kind="menu">SIGNAL</Badge>}
        </span>
      </div>
    </div>
  );
}