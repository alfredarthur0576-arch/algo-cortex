import React from 'react';
import { api, num, money } from '../api.js';
import { usePoll, useFetch } from '../hooks.jsx';
import {
  Panel, Stat, Badge, Empty, Loading, Gate, BiasBadge, Bar,
} from '../components/ui.jsx';

export default function Monitor() {
  const gov = usePoll(api.governor, 5000, []);
  const perf = usePoll(api.performance, 15000, []);
  const cat = useFetch(api.patterns, []);
  const learning = usePoll(api.learning, 20000, []);

  // Feed and data health. This page is called "Monitor"; without
  // these it showed risk and learning but nothing about whether the
  // data feeding them was alive.
  const health = usePoll(api.health, 10000, []);
// The out-of-process paper session. Its own endpoint, because it runs
// in a different process with its own broker and cannot appear in the
// in-process paper account above. Polled on the same cadence as the
// rest of this screen so it stays live during a session.
const session = usePoll(api.externalSession, 10000, []);

  const checks = gov.data?.checks || [];
  const paper = perf.data?.paper || {};
  const byPattern = perf.data?.by_pattern || [];
  const learned = learning.data || {};

  const ranked = learned.ranked || [];
  const weights = learned.weights || {};

  const feeds = health.data?.feeds || {};
  const providers = Object.entries(feeds.providers || {});
  const data = health.data?.data || {};
  const timeframes = Object.entries(data.timeframes || {});

  return (
    <div className="stack">
      <div className="stats">
        <Stat
          label="Halted"
          value={gov.data?.halted ? 'YES' : 'No'}
          tone={gov.data?.halted ? 'down' : 'up'}
        />
        <Stat label="Trades Today" value={gov.data?.state?.trades_taken ?? 0} />
        <Stat
          label="Consecutive Losses"
          value={gov.data?.state?.consecutive_losses ?? 0}
          tone={
            (gov.data?.state?.consecutive_losses ?? 0) >=
            gov.data?.limits?.max_consecutive_losses
              ? 'down'
              : ''
          }
        />
        <Stat
          label="Realised Today"
          value={money(gov.data?.state?.realised_pnl ?? 0, true)}
          tone={
            (gov.data?.state?.realised_pnl ?? 0) < 0 ? 'down' : 'up'
          }
        />
      </div>

      {gov.data?.halted && (
        <div className="notice err">
          <b>Trading is halted.</b> {gov.data?.state?.halt_reason}
        </div>
      )}

      {/* --- What the bot has learned from its own trades --- */}
      <Panel
        title="What the bot has learned"
        subtitle="Pattern weights derived from closed trades, not from the books."
      >
        {learning.error ? (
          <div className="notice warn">{learning.error}</div>
        ) : (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Trades observed"
                value={learned.built_from ?? 0}
                note={`evidence: ${learned.evidence ?? 'unknown'}`}
                tone={
                  learned.evidence === 'none yet' ? 'warnc' : ''
                }
              />
              <Stat
                label="Patterns tracked"
                value={learned.pattern_count ?? 0}
              />
              <Stat
                label="Suspended"
                value={(learned.suspended || []).length}
                tone={
                  (learned.suspended || []).length ? 'down' : ''
                }
                note={
                  (learned.suspended || []).length
                    ? (learned.suspended || []).slice(0, 3).join(', ')
                    : 'none'
                }
              />
              <Stat
                label="Evidence needed"
                value={learned.min_trades ?? '—'}
                note="closed trades before a weight moves"
              />
            </div>

            {ranked.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Pattern</th>
                      <th>Trades</th>
                      <th>Win rate</th>
                      <th>Avg R</th>
                      <th>Net</th>
                      <th>Weight</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ranked.map((r) => {
                      const w = weights[r.pattern] ?? 1.0;

                      return (
                        <tr key={r.pattern}>
                          <td className="text">{r.pattern}</td>
                          <td>{r.trades}</td>
                          <td className={r.win_rate >= 0.5 ? 'up' : 'down'}>
                            {(r.win_rate * 100).toFixed(0)}%
                          </td>
                          <td
                            className={r.avg_r >= 0 ? 'up' : 'down'}
                          >
                            {r.avg_r.toFixed(2)}
                          </td>
                          <td
                            className={r.net_profit >= 0 ? 'up' : 'down'}
                          >
                            {r.net_profit.toFixed(2)}
                          </td>
                          <td>
                            <Badge
                              kind={
                                w >= 1.15 ? 'pos'
                                  : w <= 0.85 ? 'neg'
                                  : 'neutral'
                              }
                            >
                              {w.toFixed(2)}x
                            </Badge>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>
                No closed trades yet, so there is nothing to learn from.
                Run the bot on paper, or use the Backtest screen to
                generate history.
              </Empty>
            )}

            {learned.note && (
              <div className="notice warn">{learned.note}</div>
            )}
          </>
        )}
      </Panel>

      <Panel
        title="System and Feed Health"
        subtitle="Derived from the live resolver and the stored candles, not asserted."
      >
        {health.error ? (
          <div className="notice err">{health.error}</div>
        ) : (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Status"
                value={(health.data?.status || 'unknown').toUpperCase()}
                tone={
                  health.data?.status === 'online'
                    ? 'up'
                    : health.data?.status === 'degraded'
                      ? 'warnc'
                      : 'down'
                }
              />
              <Stat
                label="Market"
                value={
                  data.market_open === null || data.market_open === undefined
                    ? 'unknown'
                    : data.market_open
                      ? 'Open'
                      : 'Closed'
                }
                tone={data.market_open ? 'up' : ''}
              />
              <Stat
                label="Gold data age"
                value={
                  data.age_hours != null ? `${Math.round(data.age_hours)}h` : '—'
                }
                tone={data.stale_while_open ? 'down' : ''}
                note={
                  data.stale_while_open
                    ? 'stale while open'
                    : data.market_open === false
                      ? 'closed, so expected'
                      : ''
                }
              />
              <Stat
                label="Providers up"
                value={`${providers.filter(([, p]) => p.available).length}/${providers.length}`}
                tone={
                  providers.some(([, p]) => !p.available) ? 'warnc' : ''
                }
              />
            </div>

            {(data.stale_reasons || []).length > 0 && (
              <div className="notice warn">
                {(data.stale_reasons || []).join(' · ')}
              </div>
            )}

            {providers.length ? (
              <div className="col">
                {providers.map(([name, p]) => (
                  <Gate
                    key={name}
                    name={p.label}
                    pass={p.available}
                    detail={
                      p.available
                        ? `${p.realtime ? 'realtime' : 'delayed'}` +
                          ` · ${p.instrument_count} instruments` +
                          (p.requires_auth ? ' · needs auth' : '')
                        : p.last_error || 'unavailable'
                    }
                  />
                ))}
              </div>
            ) : (
              <Empty>No provider status.</Empty>
            )}

            {timeframes.length ? (
              <>
                <h3 style={{ margin: '14px 0 8px' }}>Stored gold candles</h3>
                <div className="kv-grid">
                  {timeframes.map(([tf, v]) => (
                    <div className="kv" key={tf}>
                      <span className="k">{tf}</span>
                      <span className="v">
                        {num(v.candles, 0)} bars · last {v.last}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            ) : null}
          </>
        )}
      </Panel>

      <div className="two-col">
        <Panel title="Risk Governor" subtitle="Every gate, with its own verdict.">
          {checks.length ? (
            <div className="col">
              {checks.map((c, i) => (
                <Gate key={i} name={c.name} pass={c.pass} detail={c.detail} />
              ))}
            </div>
          ) : (
            <Empty>No governor data.</Empty>
          )}

          {gov.data?.limits && (
            <>
              <h3 style={{ margin: '14px 0 8px' }}>Limits</h3>
              <div className="kv-grid">
                <div className="kv">
                  <span className="k">Risk per trade</span>
                  <span className="v">
                    {gov.data.limits.risk_per_trade_percent}%
                  </span>
                </div>
                <div className="kv">
                  <span className="k">Daily loss limit</span>
                  <span className="v">
                    {gov.data.limits.max_daily_loss_percent}%
                  </span>
                </div>
                <div className="kv">
                  <span className="k">Consecutive limit</span>
                  <span className="v">
                    {gov.data.limits.max_consecutive_losses}
                  </span>
                </div>
                <div className="kv">
                  <span className="k">Max positions</span>
                  <span className="v">{gov.data.limits.max_open_positions}</span>
                </div>
              </div>
            </>
          )}
        </Panel>

        <Panel
          title="Pattern Performance"
          subtitle="Which patterns actually made money."
        >
          {byPattern.length ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Patterns</th>
                    <th>N</th>
                    <th>Win</th>
                    <th>Net</th>
                  </tr>
                </thead>
                <tbody>
                  {byPattern.map((r) => (
                    <tr key={r.patterns}>
                      <td className="text">{r.patterns}</td>
                      <td>{r.total}</td>
                      <td className={r.win_rate >= 50 ? 'up' : 'down'}>
                        {r.win_rate}%
                      </td>
                      <td className={r.net_profit > 0 ? 'up' : 'down'}>
                        {money(r.net_profit, true)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>
              No pattern has at least two closed trades yet. Keep the bot
              running on paper.
            </Empty>
          )}

          {paper?.total > 0 && (
            <>
              <h3 style={{ margin: '14px 0 8px' }}>Live paper account</h3>
              <div className="kv-grid">
                <div className="kv">
                  <span className="k">Trades</span>
                  <span className="v">{paper.total}</span>
                </div>
                <div className="kv">
                  <span className="k">Win rate</span>
                  <span className="v">{paper.win_rate}%</span>
                </div>
                <div className="kv">
                  <span className="k">Net</span>
                  <span className={`v ${paper.net_profit > 0 ? 'up' : 'down'}`}>
                    {money(paper.net_profit, true)}
                  </span>
                </div>
                <div className="kv">
                  <span className="k">Drawdown</span>
                  <span className="v down">{num(paper.max_drawdown)}</span>
                </div>
              </div>
            </>
          )}
        </Panel>
      </div>

      {/*
        The out-of-process paper session, kept in its own panel and
        labelled as simulated on every part of it.

        It is deliberately NOT merged into the live paper account
        above. That account is the bot's own trading record; this one
        is an observation run that happens to share the code path. If
        they were combined, a session's simulated fills would read as
        strategy results, which is the exact mistake this session is
        meant to inform rather than make.
      */}
      <Panel
        title="Paper Session (simulated - external process)"
        subtitle={
          session.data
            ? `${session.data.source} · not a broker account`
            : 'No external session data.'
        }
        action={
          <Badge kind={session.data?.running ? 'bull' : 'neutral'}>
            {session.data?.running ? 'RUNNING' : 'STOPPED'}
          </Badge>
        }
      >
        {session.loading ? (
          <Loading />
        ) : session.data?.counts ? (
          <div className="col">
            <div className="notice">
              Simulated only. No order has been sent to any broker, and
              nothing here appears in the live paper account or in any
              broker position list.
            </div>

            <div className="kv-grid">
              <div className="kv">
                <span className="k">Passes logged</span>
                <span className="v">{num(session.data.counts.passes_logged, 0)}</span>
              </div>
              <div className="kv">
                <span className="k">Signals</span>
                <span className="v">{num(session.data.counts.signals, 0)}</span>
              </div>
              <div className="kv">
                <span className="k">Entries</span>
                <span className="v">{num(session.data.counts.entries, 0)}</span>
              </div>
              <div className="kv">
                <span className="k">Exits</span>
                <span className="v">{num(session.data.counts.closed, 0)}</span>
              </div>
              <div className="kv">
                <span className="k">Open</span>
                <span className="v">{num(session.data.counts.open, 0)}</span>
              </div>
              <div className="kv">
                <span className="k">Halted</span>
                <span className={`v ${session.data.counts.halted_passes ? 'down' : ''}`}>
                  {num(session.data.counts.halted_passes, 0)}
                </span>
              </div>
              <div className="kv">
                <span className="k">Errors</span>
                <span className={`v ${session.data.counts.errors ? 'down' : ''}`}>
                  {num(session.data.counts.errors, 0)}
                </span>
              </div>
              <div className="kv">
                <span className="k">Balance</span>
                <span className="v">{money(session.data.balance)}</span>
              </div>
            </div>

            {session.data.last_pass && (
              <div className="small faint">
                Last pass {session.data.last_pass.at} ·{' '}
                {session.data.last_pass.bias} score{' '}
                {num(session.data.last_pass.score, 1)} · spread{' '}
                {session.data.last_pass.spread_points} pts ·{' '}
                {session.data.last_pass.reason || 'no reason recorded'}
              </div>
            )}

            {session.data.open_positions?.length > 0 ? (
              <div className="list">
                {session.data.open_positions.map((t) => (
                  <div className="item" key={t.ticket}>
                    <div className="item-main">
                      <span className="item-title">
                        {t.direction} {t.lots} lots
                        <Badge kind="warn">OPEN</Badge>
                      </span>
                      <span className="tiny faint">
                        entry {t.entry_price} · SL {t.stop_loss} · TP{' '}
                        {t.take_profit} · cost {t.cost_this_side}
                      </span>
                    </div>
                    <div className="item-side">
                      <span className="mono small">#{t.ticket}</span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <Empty>
                No open simulated positions. Nothing has qualified for
                entry.
              </Empty>
            )}

            {session.data.closed?.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Ticket</th>
                      <th>Dir</th>
                      <th>Entry</th>
                      <th>Exit</th>
                      <th>Reason</th>
                      <th>P&amp;L</th>
                      <th>R</th>
                    </tr>
                  </thead>
                  <tbody>
                    {session.data.closed.map(({ entry, exit }) => (
                      <tr key={entry.ticket}>
                        <td>{entry.ticket}</td>
                        <td>{entry.direction}</td>
                        <td>{entry.entry_price}</td>
                        <td>{exit.exit_price}</td>
                        <td>{exit.reason}</td>
                        <td
                          className={
                            (exit.profit || 0) >= 0 ? 'up' : 'down'
                          }
                        >
                          {money(exit.profit, true)}
                        </td>
                        <td>{num(exit.r_multiple, 2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="tiny faint">
              Logs: {session.data.events_path}
            </div>
          </div>
        ) : (
          <Empty>
            No external paper session is running. Start one with
            tools/paper_session.py.
          </Empty>
        )}
      </Panel>

      <Panel
        title="Pattern Catalogue"
        subtitle={`${Object.values(cat.data?.catalogue || {}).flat().length} patterns the engine knows, by bias.`}
      >
        {cat.loading ? (
          <Loading />
        ) : cat.data?.catalogue ? (
          <div className="two-col" style={{ gridTemplateColumns: '1fr 1fr 1fr' }}>
            {Object.entries(cat.data.catalogue).map(([family, list]) => (
              <div key={family}>
                <h3 style={{ marginBottom: 8 }}>
                  {family === 'single'
                    ? 'Single candle'
                    : family === 'double'
                    ? 'Two candle'
                    : 'Three candle'}
                </h3>
                <div className="list">
                  {list.map((p) => (
                    <div className="item" key={p.name}>
                      <span className="small">{p.name}</span>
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
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Empty>No catalogue.</Empty>
        )}
      </Panel>
    </div>
  );
}