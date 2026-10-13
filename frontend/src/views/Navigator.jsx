/**
 * Navigator
 * =========
 *
 * The instrument browser, and a plain statement of which data source
 * is actually feeding each one.
 *
 * Why the live/delayed marker is on every tile rather than in a
 * footnote: a delayed price presented identically to a live one is
 * how a fifteen minute old quote gets traded as though it were
 * current. The distinction belongs on the tile you click.
 *
 * Two endpoints, merged by canonical. /api/intelligence carries
 * price, bias and whether the feed is live; /api/instruments carries
 * the provider, timeframes and session for the same instrument.
 * Neither alone is enough, and duplicating either one would create a
 * second source of truth for prices.
 */

import React, { useState, useMemo } from 'react';
import { api, num } from '../api.js';
import { usePoll, useToast } from '../hooks.jsx';
import {
  Panel, Stat, Badge, Empty, Loading, BiasBadge,
} from '../components/ui.jsx';

export default function Navigator({ selected, onSelect, onTrade }) {
  const intel = usePoll(api.intelligence, 15000, []);
  const instruments = usePoll(api.instruments, 60000, []);
  const platforms = usePoll(api.platforms, 60000, []);
  const [search, setSearch] = useState('');
  const [group, setGroup] = useState('ALL');
  const [, showToast] = useToast();

  // The intelligence endpoint keys these as "instruments", not
  // "cards". Both names have existed at different points; reading
  // the wrong one silently yields an empty browser rather than an
  // error, so it is worth stating which is correct here.
  const cards = intel.data?.instruments || [];

  // Provider detail keyed off the same canonical, so a tile can show
  // which feed is behind its price.
  const detail = useMemo(() => {
    const map = {};

    for (const row of instruments.data?.instruments || []) {
      map[row.canonical] = row;
    }

    return map;
  }, [instruments.data]);

  const tiles = useMemo(
    () =>
      cards.map((card) => ({
        ...card,
        spec: card.spec || {},
        extra: detail[card.canonical] || {},
      })),
    [cards, detail],
  );

  // The group list is derived from config, not from the cards that
  // happen to have loaded. Deriving it from loaded cards means the
  // filter offers only the groups present right now, so selecting
  // "metals" is impossible until a metals instrument has finished
  // scanning. A filter that grows as data arrives is disorienting
  // and reads as broken.
  const groups = useMemo(() => {
    const found = new Set();

    for (const row of instruments.data?.instruments || []) {
      const g = (row.group || row.spec?.group);

      if (g) found.add(g);
    }

    for (const tile of tiles) {
      if (tile.spec.group) found.add(tile.spec.group);
    }

    return ['ALL', ...Array.from(found).sort()];
  }, [instruments.data, tiles]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();

    return tiles.filter((tile) => {
      // Falls back to the instruments endpoint when the card has not
      // carried a spec, so a tile is never dropped by the filter just
      // because its group is missing from that one payload.
      const tileGroup =
        tile.spec.group ||
        tile.extra.group ||
        tile.extra.spec?.group;

      if (group !== 'ALL' && tileGroup !== group) return false;

      if (!term) return true;

      return [tile.canonical, tile.label, tile.spec.group, tile.provider]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
        .includes(term);
    });
  }, [tiles, search, group]);

  const live = filtered.filter((t) => t.realtime).length;

  return (
    <div className="stack">
      <Panel
        title="Trading platforms and data sources"
        subtitle="Every source is free and keyless. Only one of them can place real orders."
      >
        {platforms.error ? (
          <div className="notice warn">{platforms.error}</div>
        ) : (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Sources available"
                value={platforms.data?.available?.length ?? 0}
                note="all keyless"
              />
              <Stat
                label="MT5 connected"
                value={platforms.data?.connected ? 'Yes' : 'No'}
                tone={platforms.data?.connected ? '' : 'warnc'}
                note={
                  platforms.data?.connected
                    ? 'live broker prices'
                    : 'needed before real money'
                }
              />
              <Stat
                label="Realtime now"
                value={live}
                note={`of ${filtered.length} shown`}
              />
              <Stat
                label="API keys needed"
                value={0}
                note="none, anywhere"
              />
            </div>

            {platforms.data?.recommendation && (
              <div
                className={`notice ${
                  platforms.data.connected ? 'ok' : 'warn'
                }`}
                style={{ marginBottom: 12 }}
              >
                {platforms.data.recommendation}
              </div>
            )}

            <div
              className="nav-grid"
              style={{
                gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
              }}
            >
              {(platforms.data?.available || []).map((p) => (
                <div key={p.key} className="plat-card">
                  <div className="plat-top">
                    <span
                      className={`dot ${p.realtime ? 'live' : 'delayed'}`}
                    />
                    <span className="plat-name">{p.name}</span>
                    <span style={{ marginLeft: 'auto' }}>
                      <Badge kind={p.realtime ? 'pos' : 'neutral'}>
                        {p.realtime ? 'realtime' : 'delayed'}
                      </Badge>
                    </span>
                  </div>

                  <div className="plat-meta">
                    {p.kind} &middot;{' '}
                    {p.key_required ? 'key required' : 'no key'}
                  </div>

                  <div className="plat-meta">Covers: {p.covers}</div>
                  <div className="plat-meta">Delay: {p.delay}</div>
                  <div className="plat-note">{p.note}</div>
                </div>
              ))}
            </div>
          </>
        )}
      </Panel>

      <Panel
        title="Instruments"
        subtitle="Click a tile to load it in the Workspace."
        action={
          <div className="row">
            <input
              type="search"
              placeholder="Search…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              value={group}
              onChange={(e) => setGroup(e.target.value)}
            >
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g === 'ALL' ? 'All groups' : g}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {!intel.data ? (
          <Loading text="Loading instruments" />
        ) : !filtered.length ? (
          <Empty>
            {tiles.length
              ? `Nothing matches “${search}”.`
              : 'No analysis yet. Run a scan from Bot Control.'}
          </Empty>
        ) : (
          <>
            {live < filtered.length && (
              <div className="notice warn" style={{ marginBottom: 10 }}>
                {filtered.length - live} of {filtered.length} shown are on a
                delayed feed. That is fine for analysis. It is not fine
                for live trading &mdash; connect MetaTrader 5 first.
              </div>
            )}

            <div className="nav-grid">
              {filtered.map((tile) => {
                const digits = tile.quote?.digits ?? tile.spec.digits ?? 2;
                const price = tile.quote?.mid;

                return (
                  <div
                    key={tile.canonical}
                    className={`nav-tile${
                      selected === tile.canonical ? ' active' : ''
                    }`}
                  >
                    <div className="nav-tile-top">
                      <span className="nav-tile-sym">{tile.label}</span>
                      {tile.bias && <BiasBadge bias={tile.bias} />}
                      <span className="nav-tile-price">
                        {num(price, digits)}
                      </span>
                    </div>

                    <div className="nav-tile-sub">
                      <span
                        className={`dot ${
                          tile.realtime ? 'live' : 'delayed'
                        }`}
                      />
                      <span>{tile.canonical}</span>
                      <span style={{ marginLeft: 'auto' }}>
                        {tile.spec.pip_value != null
                          ? `$${tile.spec.pip_value}/pip`
                          : ''}
                      </span>
                    </div>

                    {/* The broker's own name, when it differs from
                        ours. Exness calls gold XAUUSDz, and seeing
                        that is the difference between "the bot found
                        my instrument" and "the bot cannot see my
                        account". */}
                    {tile.broker_symbol &&
                      tile.broker_symbol.toUpperCase() !==
                        tile.canonical.toUpperCase() && (
                        <div className="nav-tile-sub">
                          <span className="mono">
                            {tile.broker_symbol}
                          </span>
                          <span style={{ marginLeft: 'auto' }}>
                            broker name
                          </span>
                        </div>
                      )}

                    <div className="nav-tile-sub">
                      <span>{tile.spec.group}</span>
                      <span>&middot; {tile.realtime ? 'live' : '~15min delay'}</span>
                      {tile.score != null && (
                        <span style={{ marginLeft: 'auto' }}>
                          score {Math.round(tile.score)}
                        </span>
                      )}
                    </div>

                    <div className="row" style={{ marginTop: 3, gap: 5 }}>
                      <button
                        className="btn sm"
                        onClick={() => {
                          onSelect?.(tile.canonical);
                          showToast?.(`${tile.label} loaded`);
                        }}
                      >
                        Chart
                      </button>
                      <button
                        className="btn sm"
                        onClick={() =>
                          onTrade?.(tile.canonical)
                        }
                      >
                        Trade
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </Panel>

      <Panel title="Keeping prices fresh">
        <div className="notice">
          This screen polls every 15&nbsp;seconds. The chart updates
          every 400&nbsp;ms. To force a full re-read of every
          instrument, use <b>Rescan</b> on Bot Control &mdash; that
          rebuilds the analysis these tiles and the Signals and Trade
          Ideas screens all read from.
        </div>
      </Panel>
    </div>
  );
}