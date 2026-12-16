import React, { useState, useCallback, useEffect } from 'react';
import { api, num, money, ago } from '../api.js';
import { usePoll, useFetch } from '../hooks.jsx';
import LiveChart from '../components/LiveChart.jsx';
import {
  Panel, Badge, Bar, Empty, Loading, KV, Gate,
  CandleAnatomy, TimeframeTabs, BiasBadge, TimeframeBreakdown,
} from '../components/ui.jsx';

/**
 * Workspace.
 *
 * The main trading surface. The selected instrument's chart takes the
 * full width because that is what you look at, and the analysis sits
 * beneath it rather than beside it.
 *
 * Every instrument has its own space here: pick one from the row of
 * tabs and the chart, patterns, indicators, and plan all follow it.
 * The positions table below holds every open trade across every
 * instrument, not just the one on the chart.
 */
export default function Workspace({ selected, onSelect, toast, reload }) {
  const [timeframe, setTimeframe] = useState('M15');
  // Levels toggle: remembered per browser; ON by default for the
  // owner (Stage 1 preregistration B), stored once toggled.
  const [showLevels, setShowLevels] = useState(() => {
    try {
      const v = localStorage.getItem('mig-show-levels');
      return v === null ? true : v === '1';
    } catch {
      return true;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem('mig-show-levels', showLevels ? '1' : '0');
    } catch {}
  }, [showLevels]);
  useEffect(() => {
    const onToggle = () => setShowLevels((v) => !v);
    window.addEventListener('toggle-levels', onToggle);
    return () => window.removeEventListener('toggle-levels', onToggle);
  }, []);
  const [busy, setBusy] = useState(null);

  const list = useFetch(api.instruments, []);
  const instruments = list.data?.instruments || [];

  const canonical =
    selected ||
    instruments.find((i) => i.group === 'metals')?.canonical ||
    instruments[0]?.canonical ||
    null;

  const analysis = useFetch(
    () => (canonical ? api.analyze(canonical) : Promise.resolve(null)),
    [canonical]
  );

  // Polled faster than elsewhere: this is the screen people leave
  // open, and it has to feel like a live chart rather than a report.
  const candles = usePoll(
    () =>
      canonical
        ? api.candles(canonical, timeframe, 300)
        : Promise.resolve(null),
    4000,
    [canonical, timeframe]
  );

  const positions = usePoll(api.positions, 5000, []);

  // Read-only chart overlays (structure pivots/breaks, scored level
  // zones, pattern tags, MT5 + closed trade markers) and the live
  // analysis-event feed. Neither can place or change a trade.
  const overlay = usePoll(
    () =>
      canonical
        ? api.chartOverlay(canonical, timeframe)
        : Promise.resolve(null),
    15000,
    [canonical, timeframe]
  );

  const analysisEvents = usePoll(api.analysisEvents, 5000, []);

  const sync = usePoll(api.syncStatus, 5000, []);

  const entryTrace = usePoll(api.entryTrace, 10000, []);

  const closeOne = async (ticket) => {
    if (!window.confirm(`Close ticket ${ticket}?`)) return;

    setBusy(ticket);

    try {
      const result = await api.close(ticket);

      if (result.ok) {
        toast('Position closed.', 'ok');
        reload();
      } else {
        toast(result.reason || 'Close failed.', 'err');
      }
    } finally {
      setBusy(null);
    }
  };

  const closeAll = async () => {
    if (
      !window.confirm('Close every open position? This cannot be undone.')
    )
      return;

    setBusy('all');

    try {
      const result = await api.closeAll();

      toast(result.ok ? `Closed ${result.closed} position(s).` : result.reason,
        result.ok ? 'ok' : 'err');

      reload();
    } finally {
      setBusy(null);
    }
  };

  if (list.loading) return <Loading />;

  if (!instruments.length) {
    return (
      <Panel title="Workspace">
        <Empty>
              No instruments resolved. The provider list comes from the
              resolver, not from a page you can open here; check the
              Providers panel on the Bot Control screen.
            </Empty>
      </Panel>
    );
  }

  const data = analysis.data;
  const setup = data?.timeframes?.M15 || {};
  const indicators = setup.indicators || {};
  const signal = data?.signal || {};
  const open = positions.data?.open || [];

  const spec = config_spec(data);

  return (
    <div className="workspace">
      {/* --- Instrument picker: every instrument gets a space --- */}
      <Panel
        title="Instrument"
        action={
          <div className="row">
            <TimeframeTabs
              value={timeframe}
              onChange={setTimeframe}
              available={
                candles.data?.timeframe
                  ? undefined
                  : instruments.find((i) => i.canonical === canonical)
                      ?.timeframes
              }
            />
          </div>
        }
      >
        <div className="inst-tabs">
          {instruments.map((inst) => (
            <button
              key={inst.canonical}
              className={`inst${canonical === inst.canonical ? ' active' : ''}`}
              onClick={() => onSelect(inst.canonical)}
              title={`${inst.group} · ${inst.session.label}`}
            >
              {inst.label}
            </button>
          ))}
        </div>
      </Panel>

      {/* --- The chart, full width --- */}
      <div className="workspace-chart">
        {candles.loading && !candles.data ? (
          <Loading text="Loading candles" />
        ) : candles.data ? (
          <LiveChart
            candles={candles.data.candles}
            forming={candles.data.forming}
            quote={candles.data.quote}
            levels={data?.key_levels}
            overlays={overlay.data?.ok ? overlay.data : null}
            closedTrades={overlay.data?.trades?.closed || []}
            positions={[
              ...open.filter((p) => p.canonical === canonical),
              ...((overlay.data?.trades?.open || []).map((t) => ({
                ...t,
                lots: t.volume,
              }))),
            ]}
            digits={
              candles.data?.quote?.digits ??
              spec?.digits ??
              2
            }
            height={560}
            showLevels={showLevels}
          />
        ) : (
          <Empty>No candle data for this instrument.</Empty>
        )}

        <div className="chart-controls">
          <button
            className={`btn sm${showLevels ? ' on' : ''}`}
            onClick={() => setShowLevels((v) => !v)}
          >
            Support and resistance {showLevels ? 'on' : 'off'}
          </button>
          <span className="dim tiny">
            Hover a candle for its OHLC. Scroll to zoom, drag to pan.
          </span>
        </div>
      </div>

      {/* --- Analysis below the chart --- */}
      <div className="workspace-grid">
        <div className="stack">
          {/*
            The multi-timeframe breakdown sits first, above the setup
            timeframe's own details, because it answers the question
            everything below it depends on: which timeframe actually
            decided this, and how fresh is what it decided on.
          */}
          <Panel
            title="Trend & Alignment"
            subtitle="ATR structure per timeframe (D1/H4/H1) + confluence view. The selected chart timeframe is highlighted."
          >
            <div className="col">
              {['D1', 'H4', 'H1'].map((tf) => {
                const reading = data?.structure_multi?.[tf] || {};
                return (
                  <div className="row spread" key={tf}>
                    <KV
                      k={`${tf}${tf === timeframe ? ' (chart)' : ''}`}
                      v={reading.trend || '—'}
                      tone={
                        reading.trend === 'UPTREND'
                          ? 'up'
                          : reading.trend === 'DOWNTREND'
                            ? 'down'
                            : undefined
                      }
                    />
                  </div>
                );
              })}
              <KV
                k="Alignment (D1·2 + H4·2 + H1·1)/5"
                v={data?.structure_multi?._alignment ?? '—'}
              />
              <KV
                k="200-day regime"
                v={
                  data?.regime200
                    ? `${data.structure_multi?.D1?.trend || '—'} structure, but price is ${data.regime200.above ? 'above' : 'below'} the 200-day average: ${data.regime200.above ? 'bull' : 'bear'} regime (SMA200 ${data.regime200.sma200})`
                    : '—'
                }
                tone={
                  data?.regime200
                    ? data.regime200.above
                      ? 'up'
                      : 'down'
                    : undefined
                }
              />
              <KV k="Bias" v={data?.view?.bias || '—'} />
              <KV k="Grade" v={data?.view?.grade || '—'} />
              <KV
                k="Tradeable now"
                v={
                  data?.view
                    ? `${data.view.tradeable_now ? 'yes' : 'no'} — ${data.view.tradeable_reason}`
                    : '—'
                }
              />
              <KV
                k="Confluence"
                v={
                  data?.view
                    ? `${data.view.confluence?.score ?? '—'}/10`
                    : '—'
                }
              />
            </div>
          </Panel>

          <Panel
            title="Timeframe Breakdown"
            subtitle="Bias, freshness and contribution to the combined score."
          >
            <TimeframeBreakdown
              overall={data?.overall}
              timeframes={data?.timeframes}
              health={data?.timeframe_health}
            />
          </Panel>


          <Panel title="Live Candle">
            <CandleAnatomy
              candle={
                candles.data?.forming ||
                candles.data?.candles?.slice(-1)[0]
              }
            />

            {quote_strip(candles.data?.quote, spec)}
          </Panel>

          <Panel
            title="Trade Plan"
            subtitle={signal.decision === 'SIGNAL' ? 'Ready' : 'No trade'}
          >
            {signal.decision === 'SIGNAL' && signal.plan ? (
              <div className="col">
                <KV
                  k="Direction"
                  v={signal.direction}
                  tone={signal.direction === 'BUY' ? 'up' : 'down'}
                />
                <KV k="Entry" v={num(signal.entry, spec?.digits ?? 5)} />
                <KV
                  k="Stop loss"
                  v={num(signal.stop_loss, spec?.digits ?? 5)}
                  tone="down"
                />
                <KV
                  k="Take profit"
                  v={num(signal.take_profit, spec?.digits ?? 5)}
                  tone="up"
                />
                <KV k="R:R" v={signal.risk_reward} />
                <KV k="Size" v={`${signal.lots} lots`} />
                <KV
                  k="Risk"
                  v={num(signal.plan?.sizing?.actual_risk, 2)}
                />
              </div>
            ) : (
              <div className="col">
                <div className="row spread">
                  <span className="small muted">Decision</span>
                  <Badge kind="neutral">
                    {signal.decision || 'WAIT'}
                  </Badge>
                </div>
                <div className="row spread">
                  <span className="small muted">Score</span>
                  <span className="mono">
                    {num(signal.score, 0)}
                  </span>
                </div>
                {(signal.reasons || []).map((r, i) => (
                  <div className="notice" key={i}>
                    {r}
                  </div>
                ))}
              </div>
            )}
          </Panel>

          <Panel title="Filters">
            {(data?.filters?.checks || []).length ? (
              <div className="col">
                {data.filters.checks.map((c, i) => (
                  <Gate
                    key={i}
                    name={c.name}
                    pass={c.pass}
                    detail={c.reason}
                  />
                ))}
              </div>
            ) : (
              <Empty>No filter data.</Empty>
            )}
          </Panel>
        </div>

        <div className="stack">
          <Panel
            title="MT5 DEMO ACCOUNT"
            subtitle="Read-only broker book (never mixed with paper amounts below). Source: bot / manual (MT5 app) / sampler (cost probes)."
          >
            {sync.data?.mt5 ? (
              <div className="col">
                <KV
                  k="Account"
                  v={`${sync.data.mt5.login_masked || '—'} · ${sync.data.mt5.server || '—'} · ${sync.data.mt5.demo ? 'DEMO' : 'NOT DEMO'}`}
                />
                <KV k="MT5 balance" v={num(sync.data.mt5.balance)} />
                <KV k="MT5 equity" v={num(sync.data.mt5.equity)} />
                <KV k="MT5 margin" v={num(sync.data.mt5.margin)} />
                <KV k="MT5 free margin" v={num(sync.data.mt5.margin_free)} />
                {(sync.data.positions || []).length ? (
                  <div className="list">
                    {sync.data.positions.map((p) => (
                      <div className="item" key={p.ticket}>
                        <div className="item-main">
                          <span className="item-title">
                            #{p.ticket} {p.canonical || p.symbol}{' '}
                            <Badge
                              kind={
                                p.source === 'bot'
                                  ? 'bull'
                                  : p.source === 'sampler'
                                    ? 'info'
                                    : 'neutral'
                              }
                            >
                              {p.source}
                            </Badge>{' '}
                            <Badge
                              kind={
                                p.mode === 'trend' ? 'info' : 'neutral'
                              }
                              title="Strategy mode: trend positions exit via stops/targets only; fast_basket positions are also managed by the profit-exit rule"
                            >
                              {p.mode || 'fast_basket'}
                            </Badge>
                          </span>
                          <span className="item-sub text">
                            {p.type === 0 ? 'BUY' : 'SELL'} {p.volume} @{' '}
                            {num(p.price_open)} · now{' '}
                            {num(p.price_current)} · SL {num(p.sl)} (backstop) ·
                            TP {num(p.tp)} (backstop)
                          </span>
                          {p.exit_plan ? (
                            <span className="tiny faint">Exit plan: {p.exit_plan}</span>
                          ) : null}
                        </div>
                        <div className="item-side">
                          <span
                            className={
                              p.profit > 0
                                ? 'up mono small'
                                : p.profit < 0
                                  ? 'down mono small'
                                  : 'mono small'
                            }
                          >
                            {money(p.profit, true)} (
                            {sync.data.mt5.balance
                              ? num((p.profit / sync.data.mt5.balance) * 100, 3)
                              : '—'}
                            %)
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <Empty>No open MT5 positions.</Empty>
                )}
              </div>
            ) : (
              <Empty>
                {sync.data?.message || 'MT5 book unavailable.'}
              </Empty>
            )}
          </Panel>

          <Panel
            title="Why no trade?"
            subtitle="Every auto-route gate in order, per symbol — plus manual / chat / lab / practice readiness. Read-only trace."
          >
            {entryTrace.error ? (
              <div className="notice err">{entryTrace.error}</div>
            ) : (
              <>
              {entryTrace.data?.active_entry_source?.label ? (
                <div className="small" style={{ marginBottom: 10 }}>
                  <b>Active entry source: {entryTrace.data.active_entry_source.label}</b>
                  {entryTrace.data.active_entry_source.practice_enabled
                    ? ` (gold only, tag "${entryTrace.data.active_entry_source.practice_tag || 'practice'}", excluded from C3 evidence)${
                        entryTrace.data.active_entry_source.practice_params_confirmed
                          ? ''
                          : ' — waiting for owner confirmation of its parameters before the first automatic order'
                      }`
                    : entryTrace.data.active_entry_source.donchian_c3_enabled
                      ? ''
                      : ' — Donchian C3 disabled by config (stopped 2026-12-14 at 0 trades)'}
                </div>
              ) : null}
              {
              ['XAUUSD', 'BTCUSD'].map((sym) => {
                const t = entryTrace.data?.symbols?.[sym];
                const fb = t?.auto?.first_blocker;
                return (
                  <div className="col" key={sym} style={{ marginBottom: 12 }}>
                    <div className="row spread">
                      <span><b>{sym}</b></span>
                      <span className={fb ? 'down' : 'up'}>
                        {fb ? `blocked: ${fb.name}` : 'all gates pass'}
                      </span>
                    </div>
                    {fb && (
                      <div className="small">
                        Reason: {fb.reason}
                        {fb.hint ? ` Fix: ${fb.hint}` : ''}
                      </div>
                    )}
                    <div className="col">
                      {(t?.auto?.gates || []).map((g, i) => (
                        <div className="row spread" key={i} title={g.reason || ''}>
                          <span className="small">
                            {g.status === 'pass' ? '✓' : g.status === 'fail' ? '✗' : g.status === 'skip' ? '–' : g.status === 'not_reached' ? '…' : '?'}
                          </span>
                          <span className="small" style={{ flex: 1 }}>{g.name}</span>
                          <span className="small faint">{g.status}</span>
                        </div>
                      ))}
                    </div>
                    <div className="small faint">
                      Manual panel: {t?.paths?.manual_panel?.ready ? 'ready' : 'blocked'} — {t?.paths?.manual_panel?.reason}
                    </div>
                    <div className="small faint">Chat: {t?.paths?.chat?.reason}</div>
                    <div className="small faint">Lab: {t?.paths?.lab?.reason}</div>
                    {t?.paths?.practice ? (
                      <div className="small faint">
                        Practice: {t.paths.practice.ready ? 'ready' : 'blocked'} — {t.paths.practice.reason}
                      </div>
                    ) : null}
                  </div>
                );
              })
              }
              </>
            )}
          </Panel>

          <Panel
            title="Analysis Events"
            subtitle="Grade changes, structure breaks and patterns at levels - from the live analysis, read-only."
          >
            {(analysisEvents.data?.events || []).length ? (
              <div className="list">
                {analysisEvents.data.events.slice(0, 12).map((e, i) => (
                  <div className="item" key={`${e.ts}-${e.canonical}-${e.kind}-${i}`}>
                    <div className="item-main">
                      <span className="item-title">
                        {e.canonical} · {e.kind}
                      </span>
                      <span className="item-sub text">{e.detail}</span>
                      <span className="tiny faint">
                        {(e.ts_iso || '').slice(11, 19)} UTC
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <Empty>No analysis events yet. Pattern-at-level, structure-break and grade-change events appear here as scans produce them.</Empty>
            )}
          </Panel>

          <Panel
            title="Patterns"
            subtitle="With the context each was read in."
          >
            {(setup.patterns || []).length ? (
              <div className="list">
                {setup.patterns.map((p, i) => (
                  <div className="item" key={`${p.name}-${i}`}>
                    <div className="item-main">
                      <span className="item-title">
                        {p.name}
                        <Badge
                          kind={
                            p.bias === 'BULLISH'
                              ? 'bull'
                              : p.bias === 'BEARISH'
                              ? 'bear'
                              : 'neutral'
                          }
                        >
                          {p.bias}
                        </Badge>
                      </span>
                      <span className="item-sub text">
                        {p.description}
                      </span>
                      <span className="tiny faint">
                        {p.trend} · {p.position} · {p.age ?? 0} bars ago
                      </span>
                    </div>
                    <div className="item-side">
                      <span className="mono small">
                        {num(p.adjusted_confidence ?? p.confidence, 0)}
                      </span>
                      <Bar
                        score={p.adjusted_confidence ?? p.confidence}
                      />
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <Empty>No patterns on the setup timeframe.</Empty>
            )}
          </Panel>

          <Panel title="Indicators">
            <div className="ind-grid">
              <Ind k="Bias" v={setup.bias} />
              <Ind k="Score" v={num(setup.score, 0)} />
              <Ind
                k="RSI"
                v={
                  indicators.rsi
                    ? `${num(indicators.rsi.value, 1)} ${indicators.rsi.zone}`
                    : '—'
                }
              />
              <Ind k="MACD" v={indicators.macd?.cross || 'none'} />
              <Ind k="MA" v={indicators.sma?.trend || '—'} />
              <Ind
                k="ADX"
                v={
                  indicators.adx
                    ? `${num(indicators.adx.adx, 0)} ${indicators.adx.regime}`
                    : '—'
                }
              />
              <Ind
                k="ATR"
                v={indicators.atr ? num(indicators.atr.value, 5) : '—'}
              />
              <Ind k="Volume" v={indicators.volume?.assessment || '—'} />
              <Ind k="Structure" v={data?.structure?.trend || '—'} />
            </div>

            {(setup.confluence?.agreements?.length ||
              setup.confluence?.disagreements?.length) ? (
              <>
                <h3 style={{ margin: '14px 0 8px' }}>
                  Confluence
                </h3>
                <div className="col">
                  {(setup.confluence.agreements || []).map((a, i) => (
                    <div className="cf plus" key={`a${i}`}>
                      <span>+</span>
                      <span>{a}</span>
                    </div>
                  ))}
                  {(setup.confluence.disagreements || []).map((d, i) => (
                    <div className="cf minus" key={`d${i}`}>
                      <span>−</span>
                      <span>{d}</span>
                    </div>
                  ))}
                </div>
              </>
            ) : null}
          </Panel>

          <Panel title="Levels">
            {data?.key_levels?.support || data?.key_levels?.resistance ? (
              <div className="col">
                {data.key_levels.resistance && (
                  <KV
                    k="Resistance"
                    v={`${num(data.key_levels.resistance.price, spec?.digits ?? 5)} (${data.key_levels.resistance.distance_pips}p)`}
                    tone="down"
                  />
                )}
                {data.key_levels.support && (
                  <KV
                    k="Support"
                    v={`${num(data.key_levels.support.price, spec?.digits ?? 5)} (${data.key_levels.support.distance_pips}p)`}
                    tone="up"
                  />
                )}
              </div>
            ) : (
              <Empty>No levels computed.</Empty>
            )}
          </Panel>
        </div>
      </div>

      {/* --- Every open position, every instrument --- */}
      <Panel
        title={`Open Positions — PAPER BOOK (${open.length})`}
        subtitle="Paper simulator only. MT5 demo positions are in the MT5 DEMO ACCOUNT panel above; amounts are never mixed."
        action={
          open.length > 0 && (
            <button
              className="btn sm danger"
              onClick={closeAll}
              disabled={busy !== null}
            >
              {busy === 'all' ? 'Closing…' : 'Close all'}
            </button>
          )
        }
      >
        {open.length ? (
          <div className="positions-full">
            <table>
              <thead>
                <tr>
                  <th>Instrument</th>
                  <th>Dir</th>
                  <th>Lots</th>
                  <th>Entry</th>
                  <th>Now</th>
                  <th>Stop</th>
                  <th>Target</th>
                  <th>Pips</th>
                  <th>R</th>
                  <th>P/L</th>
                  <th>Age</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {open.map((p) => (
                  <tr key={p.ticket}>
                    <td className="text">{p.label || p.canonical}</td>
                    <td
                      className={
                        p.direction === 'BUY' ? 'up' : 'down'
                      }
                    >
                      {p.direction}
                    </td>
                    <td>{p.lots}</td>
                    <td>{num(p.entry, 2)}</td>
                    <td>{num(p.current, 2)}</td>
                    <td className="down">{num(p.stop_loss, 2)}</td>
                    <td className="up">{num(p.take_profit, 2)}</td>
                    <td>{num(p.profit_pips, 1)}</td>
                    <td>{p.r_multiple ?? '—'}</td>
                    <td
                      className={
                        p.profit > 0
                          ? 'up'
                          : p.profit < 0
                          ? 'down'
                          : ''
                      }
                    >
                      {money(p.profit, true)}{' '}
                      <span className="faint">
                        (
                        {positions.data?.account?.balance
                          ? num((p.profit / positions.data.account.balance) * 100, 3)
                          : '—'}
                        %)
                      </span>
                    </td>
                    <td className="faint">
                      {p.duration_seconds}s
                    </td>
                    <td>
                      <button
                        className="btn sm danger"
                        onClick={() => closeOne(p.ticket)}
                        disabled={busy !== null}
                      >
                        {busy === p.ticket ? '…' : 'Close'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>No open positions.</Empty>
        )}
      </Panel>
    </div>
  );
}

function Ind({ k, v }) {
  return (
    <div className="ind">
      <span className="k">{k}</span>
      <span className="v">{v || '—'}</span>
    </div>
  );
}

function config_spec(data) {
  return data?.spec || {};
}

function quote_strip(quote, spec) {
  if (!quote) return null;

  const d = quote.digits ?? spec?.digits ?? 2;

  return (
    <div className="kv-grid" style={{ marginTop: 12 }}>
      <KV k="Bid" v={num(quote.bid, d)} />
      <KV k="Ask" v={num(quote.ask, d)} />
      <KV k="Spread" v={`${quote.spread_points ?? '—'} pips`} />
      <KV k="Pip value" v={num(quote.pip_value_per_lot, 2)} />
      <KV k="Contract" v={quote.contract_size ?? '—'} />
    </div>
  );
}