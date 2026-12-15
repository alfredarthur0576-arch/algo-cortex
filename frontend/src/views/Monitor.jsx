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

  // Reliability layer: drawdown tier, exposure, reluctance meter,
  // live-vs-backtest, slippage, heartbeat and self-test. All
  // observe-only except the one-tap RED resume below.
  const rel = usePoll(api.reliability, 10000, []);
  const newsCtx = usePoll(api.newsContext, 30000, []);
  const [refreshingNews, setRefreshingNews] = React.useState(false);
  const [resuming, setResuming] = React.useState(false);
  const [testing, setTesting] = React.useState(false);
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

  const relGuard = rel.data?.drawdown_guard || {};
  const relExposure = rel.data?.exposure || {};
  const relMeter = rel.data?.reluctance || {};
  const relLive = rel.data?.live_vs_backtest || {};
  const relSlip = rel.data?.slippage_weekly || {};
  const relBeat = rel.data?.heartbeat || {};
  const relTelegram = rel.data?.telegram || {};
  const relVersions = rel.data?.versions || {};
  const relFlagged = new Set(
    (relMeter.flagged_over_threshold || []).map((f) => f.gate)
  );
  const agoText = (ts) =>
    !ts ? 'never' : `${Math.max(0, Math.round(Date.now() / 1000 - ts))}s ago`;
  const tierTone =
    relGuard.tier === 'red'
      ? 'down'
      : relGuard.tier === 'orange' || relGuard.tier === 'yellow'
        ? 'warnc'
        : 'up';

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

      {/* --- News context (Item 5, SHADOW ONLY: summaries are
          logged and alerted, never applied as a veto) --- */}
      <Panel
        title="News Context (shadow)"
        subtitle="LLM summary of official-source news for gold/BTC. Recorded with prices for forward scoring; would_veto is data, not a gate."
        action={
          <Badge
            kind={
              newsCtx.data?.latest?.risk_level === 'HIGH'
                ? 'neg'
                : newsCtx.data?.latest
                  ? 'bull'
                  : 'neutral'
            }
          >
            {newsCtx.data?.latest?.risk_level || 'NO SUMMARY'}
          </Badge>
        }
      >
        {newsCtx.data?.latest ? (
          <>
            <div className="notice">
              <b>Gold:</b> {newsCtx.data.latest.gold}
            </div>
            <div className="notice">
              <b>BTC:</b> {newsCtx.data.latest.btc}
            </div>
            <div className="small faint">
              {newsCtx.data.latest.would_veto
                ? 'Would veto (shadow only — not applied). '
                : ''}
              {agoText(newsCtx.data.latest.ts)} ·{' '}
              {newsCtx.data.latest.provider || 'provider?'}/
              {newsCtx.data.latest.model || '?'} ·{' '}
              {(newsCtx.data.latest.reasons || []).join('; ')}
            </div>
          </>
        ) : (
          <Empty>
            {newsCtx.data?.configured
              ? 'No summary yet — refresh to generate one (shadow).'
              : 'AI provider not configured (no OPENROUTER_API_KEY / GEMINI_API_KEY in .env) — summaries dormant.'}
          </Empty>
        )}
        <div style={{ marginTop: 8 }}>
          <button
            className="btn sm"
            disabled={refreshingNews}
            onClick={async () => {
              setRefreshingNews(true);
              await api.refreshNewsContext();
              setRefreshingNews(false);
              newsCtx.reload();
            }}
          >
            {refreshingNews ? 'Summarising…' : 'Refresh summary (shadow)'}
          </button>
        </div>
      </Panel>

      {/* --- Reliability layer (observe-first; only the RED
          resume touches anything, and only new entries) --- */}
      <Panel
        title="Reliability"
        subtitle="Alerts, heartbeat, exposure, reluctance meter and the tiered drawdown guard (docs/GATES.md). Monitoring never blocks; only RED pauses new entries."
        action={
          <Badge
            kind={
              relGuard.tier === 'red'
                ? 'neg'
                : relGuard.tier === 'orange'
                  ? 'warn'
                  : relGuard.tier === 'yellow'
                    ? 'warn'
                    : 'bull'
            }
          >
            DD TIER: {(relGuard.tier || 'green').toUpperCase()}
          </Badge>
        }
      >
        {rel.error ? (
          <div className="notice warn">{rel.error}</div>
        ) : (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Realised drawdown"
                value={`${num(relGuard.dd_pct, 2)}%`}
                tone={tierTone}
                note={`yellow ≥${relGuard.yellow_pct}% · orange ≥${relGuard.orange_pct}% · red >${relGuard.red_pct}%`}
              />
              <Stat
                label="Strategy version"
                value={relVersions.strategy_version || '—'}
                note={relVersions.paper_strategy_version
                  ? `paper logic ${relVersions.paper_strategy_version}`
                  : ''}
              />
              <Stat
                label="Live logic version"
                value={relVersions.live_logic_version || '—'}
                note="see docs/CHANGELOG.md"
              />
              <Stat
                label="Sync light"
                value={(rel.data?.sync_state || 'unknown').toUpperCase()}
                tone={rel.data?.sync_state === 'red' ? 'down' : ''}
              />
              <Stat
                label="Exit-manager modes"
                value={Object.entries(rel.data?.symbol_modes || {})
                  .filter(([k]) => !k.startsWith('_'))
                  .map(([k, v]) => `${k} ${v}`)
                  .join(' · ') || '—'}
                note="trend = stops/targets only, never basket-closed"
              />
            </div>

            {relGuard.red_paused && (
              <div className="notice err">
                <b>RED tier: new entries are paused.</b> Open
                positions, broker stops and the exit manager keep
                working. Resume entries when you are ready:
                {' '}
                <button
                  className="btn primary sm"
                  disabled={resuming}
                  onClick={async () => {
                    setResuming(true);
                    await api.resumeDrawdown();
                    setResuming(false);
                    rel.reload();
                  }}
                >
                  {resuming ? 'Resuming…' : 'Resume entries'}
                </button>
              </div>
            )}

            {relGuard.tier === 'orange' && (
              <div className="notice warn">
                <b>ORANGE tier:</b> new position sizes are halved
                (at the 0.01 minimum lot, alternate entries are
                withheld with the reason recorded).
              </div>
            )}

            <h3 style={{ margin: '14px 0 8px' }}>Total exposure (MT5 book, all positions)</h3>
            {relExposure.error ? (
              <div className="notice warn">{relExposure.error}</div>
            ) : (
              <>
                <div className="kv-grid">
                  <div className="kv">
                    <span className="k">Open risk (stop distance)</span>
                    {relExposure.no_stop_positions > 0 ? (
                      <span className="v down">undefined (no stop)</span>
                    ) : (
                      <span className="v">
                        {num(relExposure.total_risk_usd, 2)} USD ·{' '}
                        {num(relExposure.total_risk_pct, 3)}% of balance
                      </span>
                    )}
                  </div>
                  <div className="kv">
                    <span className="k">Gross notional</span>
                    <span className="v">
                      {num(relExposure.total_notional_usd, 2)} USD ·{' '}
                      {num(relExposure.total_notional_pct, 3)}%
                    </span>
                  </div>
                  <div className="kv">
                    <span className="k">Positions without broker SL</span>
                    <span className={`v ${relExposure.no_stop_positions ? 'down' : 'up'}`}>
                      {relExposure.no_stop_positions ?? 0}
                    </span>
                  </div>
                  <div className="kv">
                    <span className="k">Positions counted</span>
                    <span className="v">{relExposure.positions ?? 0}</span>
                  </div>
                </div>
                {Object.entries(relExposure.per_symbol || {}).map(([sym, b]) => (
                  <div className="small faint" key={sym}>
                    {sym}: {b.positions} position(s) · risk{' '}
                    {b.no_stop_positions > 0 ? (
                      <span className="down">undefined (no stop)</span>
                    ) : (
                      <>
                        {num(b.risk_usd, 2)} USD ({num(b.risk_pct, 3)}%)
                      </>
                    )}
                    {b.no_stop_positions
                      ? ` · ${b.no_stop_positions} without SL (notional ${num(b.notional_usd, 2)} USD)`
                      : ''}
                  </div>
                ))}
              </>
            )}

            <h3 style={{ margin: '14px 0 8px' }}>Reluctance meter (today, UTC)</h3>
            <div className="kv-grid">
              <div className="kv">
                <span className="k">Signals / H1 opportunities seen</span>
                <span className="v">{relMeter.signals ?? 0}</span>
              </div>
              <div className="kv">
                <span className="k">Trades opened</span>
                <span className="v">{relMeter.opened ?? 0}</span>
              </div>
              <div className="kv">
                <span className="k">Blocked (rule / infra)</span>
                <span className="v">
                  {relMeter.rule_blocked_total ?? 0} rule (
                  {num(relMeter.rule_blocked_pct_of_signals, 1)}%) /{' '}
                  {relMeter.infrastructure_blocked_total ?? 0} infra
                </span>
              </div>
              <div className="kv">
                <span className="k">Flagged &gt;5%</span>
                <span className={`v ${relFlagged.size ? 'down' : 'up'}`}>
                  {relFlagged.size
                    ? [...relFlagged].join(', ')
                    : 'none'}
                </span>
              </div>
            </div>
            {Object.entries(relMeter.per_gate || {}).length ? (
              <div className="col" style={{ marginTop: 8 }}>
                {Object.entries(relMeter.per_gate).map(([gate, row]) => (
                  <Gate
                    key={gate}
                    name={`${gate} [${row.class || 'rule'}]`}
                    pass={!relFlagged.has(gate)}
                    detail={`${row.count} blocked (${num(row.share_pct, 1)}%) — ${row.last_reason || 'no reason recorded'}`}
                  />
                ))}
              </div>
            ) : (
              <Empty>No blocks recorded today yet.</Empty>
            )}

            <h3 style={{ margin: '14px 0 8px' }}>Uptime (7 days, UTC)</h3>
            {(rel.data?.uptime || []).length ? (
              <div className="kv-grid">
                {(rel.data.uptime || []).map((d) => (
                  <div className="kv" key={d.date}>
                    <span className="k">{d.date}</span>
                    <span className={d.any_uptime_pct != null && d.any_uptime_pct < 99 ? 'v down' : 'v up'}>
                      {d.any_uptime_pct != null ? `${num(d.any_uptime_pct, 2)}% any-up` : '—'}
                      {' · '}MiG {d.mig_scanner?.uptime_pct != null ? `${num(d.mig_scanner.uptime_pct, 2)}%` : '—'}
                      {' · '}MT5 {d.mt5_sync?.uptime_pct != null ? `${num(d.mt5_sync.uptime_pct, 2)}%` : '—'}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <Empty>No outage log yet.</Empty>
            )}
            {(rel.data?.practice_missed_recent || []).length ? (
              <div className="notice err" style={{ marginTop: 8 }}>
                Missed H1 decision(s) — most recent:{' '}
                {(rel.data.practice_missed_recent || []).slice(-1)[0]?.reason}
              </div>
            ) : null}

            <h3 style={{ margin: '14px 0 8px' }}>Live vs backtest ({relLive.strategy_version || 'current version'})</h3>
            <div className="kv-grid">
              <div className="kv">
                <span className="k">Live closed trades</span>
                <span className="v">{relLive.trades ?? 0}</span>
              </div>
              <div className="kv">
                <span className="k">Live PF / win rate</span>
                <span className="v">
                  {relLive.profit_factor ?? '—'} /{' '}
                  {relLive.win_rate != null
                    ? `${num(relLive.win_rate * 100, 1)}%`
                    : '—'}
                </span>
              </div>
              <div className="kv">
                <span className="k">Live avg R</span>
                <span className="v">{relLive.avg_r ?? '—'}</span>
              </div>
              <div className="kv">
                <span className="k">Status</span>
                <span className="v">
                  <Badge
                    kind={
                      relLive.status === 'below_range'
                        ? 'neg'
                        : relLive.status === 'within_range'
                          ? 'bull'
                          : 'neutral'
                    }
                  >
                    {(relLive.status || 'no_data').replaceAll('_', ' ')}
                  </Badge>
                </span>
              </div>
            </div>
            {relLive.backtest_range && (
              <div className="small faint">
                Backtest range: PF {relLive.backtest_range.profit_factor?.join('–')} ·
                win {relLive.backtest_range.win_rate?.join('–')} ·
                avg R {relLive.backtest_range.avg_r?.join('–')}
              </div>
            )}

            <h3 style={{ margin: '14px 0 8px' }}>Slippage (7 days, fills vs modelled entry)</h3>
            <div className="kv-grid">
              <div className="kv">
                <span className="k">Orders tracked</span>
                <span className="v">{relSlip.orders ?? 0}</span>
              </div>
              <div className="kv">
                <span className="k">Avg adverse slippage</span>
                <span className="v">
                  {relSlip.avg_adverse_usd != null
                    ? `${num(relSlip.avg_adverse_usd, 3)} USD/order`
                    : '—'}
                </span>
              </div>
              <div className="kv">
                <span className="k">Avg modelled spread (assumption)</span>
                <span className="v">
                  {relSlip.avg_modelled_spread_usd != null
                    ? `${num(relSlip.avg_modelled_spread_usd, 3)} USD/order`
                    : '—'}
                </span>
              </div>
              <div className="kv">
                <span className="k">Worst single fill</span>
                <span className="v">
                  {relSlip.worst_adverse_usd != null
                    ? `${num(relSlip.worst_adverse_usd, 2)} USD`
                    : '—'}
                </span>
              </div>
            </div>

            <h3 style={{ margin: '14px 0 8px' }}>Decisions covered today</h3>
            {rel.data?.practice_coverage_today ? (
              <div className="kv-grid">
                <div className="kv">
                  <span className="k">Covered</span>
                  <span className="v">
                    {rel.data.practice_coverage_today.covered} of{' '}
                    {rel.data.practice_coverage_today.expected} expected
                    H1 closes
                  </span>
                </div>
                {(rel.data.practice_coverage_today.missed || []).map((m) => (
                  <div className="kv" key={m.close}>
                    <span className="k">
                      Missed {new Date(m.close * 1000).toISOString().slice(11, 16)}Z
                    </span>
                    <span className="v down">{m.reason}</span>
                  </div>
                ))}
              </div>
            ) : (
              <Empty>No coverage data yet.</Empty>
            )}
            {rel.data?.power && !rel.data.power.error ? (
              <div className="kv-grid" style={{ marginTop: 8 }}>
                <div className="kv">
                  <span className="k">Power plan</span>
                  <span className={rel.data.power.ok ? 'v up' : 'v down'}>
                    {rel.data.power.scheme} · sleep-after-AC{' '}
                    {rel.data.power.ac_sleep_seconds ?? '—'}s · lid{' '}
                    {rel.data.power.lid_action_ac ?? '—'} · keep-awake{' '}
                    {rel.data.power.keep_awake_held ? 'HELD' : 'not held'}
                  </span>
                </div>
                {(rel.data.power.warnings || []).map((w) => (
                  <div className="notice err" key={w}>{w}</div>
                ))}
                {!rel.data.power.ok ? (
                  <div className="small faint">{rel.data.power.steps}</div>
                ) : null}
              </div>
            ) : null}
            {rel.data?.env_status ? (
              <div className="kv-grid" style={{ marginTop: 8 }}>
                <div className="kv">
                  <span className="k">.env / alerts</span>
                  <span className={rel.data.env_status.env_file_present ? 'v up' : 'v down'}>
                    {rel.data.env_status.detail}
                  </span>
                </div>
              </div>
            ) : null}

            <h3 style={{ margin: '14px 0 8px' }}>Heartbeat, alerts and self-test</h3>
            <div className="kv-grid">
              <div className="kv">
                <span className="k">Telegram alerts</span>
                <span className={`v ${relTelegram.configured ? 'up' : 'down'}`}>
                  {relTelegram.configured
                    ? `configured (${relTelegram.sent_count ?? 0} sent)`
                    : 'NOT configured — set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env'}
                </span>
              </div>
              <div className="kv">
                <span className="k">External heartbeat</span>
                <span className={`v ${relBeat.healthchecks_configured ? 'up' : 'down'}`}>
                  {relBeat.healthchecks_configured
                    ? `pinging Healthchecks (last ${agoText(relBeat.last_ping_at)})`
                    : 'NOT configured — set HEALTHCHECKS_PING_URL in .env'}
                </span>
              </div>
              <div className="kv">
                <span className="k">Adopted basket (manual XAU)</span>
                <span className="v">
                  {rel.data?.adopted?.enabled
                    ? `ON · peak ${num(rel.data.adopted.peak_net, 2)} · floor ${num(rel.data.adopted.floor_level, 2)} · target ${num(rel.data.adopted.target_usd, 0)} · trail ${rel.data.adopted.trailing_level != null ? num(rel.data.adopted.trailing_level, 2) : 'armed at target'}`
                    : `OFF · ${(rel.data?.adopted?.tickets || []).length} tickets watched (never touched while off)`}
                </span>
              </div>
              <div className="kv">
                <span className="k">Monitor healthy</span>
                <span className="v">
                  {relBeat.monitor_healthy == null
                    ? '—'
                    : relBeat.monitor_healthy
                      ? 'yes'
                      : 'NO — see sync/scanner above'}
                </span>
              </div>
              <div className="kv">
                <span className="k">Self-test</span>
                <span className="v">
                  {rel.data?.selftest_last
                    ? `${rel.data.selftest_last.passed}/${rel.data.selftest_last.passed + rel.data.selftest_last.failed} passed (${agoText(rel.data.selftest_last.checked_at)})`
                    : 'not run yet'}
                  {' '}
                  <button
                    className="btn sm"
                    disabled={testing}
                    onClick={async () => {
                      setTesting(true);
                      await api.selftest();
                      setTesting(false);
                      rel.reload();
                    }}
                  >
                    {testing ? 'Running…' : 'Run now'}
                  </button>
                </span>
              </div>
            </div>
            {(rel.data?.selftest_last?.checks || []).some((c) => !c.ok) && (
              <div className="col" style={{ marginTop: 8 }}>
                {(rel.data.selftest_last.checks || [])
                  .filter((c) => !c.ok)
                  .map((c) => (
                    <Gate key={c.name} name={c.name} pass={false} detail={c.detail} />
                  ))}
              </div>
            )}
          </>
        )}
      </Panel>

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