import React, { useState } from 'react';
import { api } from '../api.js';
import { usePoll } from '../hooks.jsx';
import { Panel, Gate, Loading, Badge, Empty } from '../components/ui.jsx';

/**
 * PAPER TRADING
 * =============
 *
 * The one manual control the autonomous engine has. Turning it on
 * starts the scanner and lets it open paper positions on the signals
 * the deterministic engine produces. Turning it off stops it opening
 * anything new.
 *
 * Off does NOT close open positions, and that is deliberate. Stopping
 * the bot from opening more is not the same instruction as closing
 * what it already holds, and a switch that silently flattened live
 * risk would be a switch nobody would trust to press.
 *
 * The button reflects state read back from the server, never local
 * state. A switch whose label is driven by the click handler rather
 * than by what the engine reports will happily read ON while the
 * scanner has failed to start.
 */

/**
 * TRADE ACTIVITY
 * ==============
 *
 * What the bot actually did, as opposed to what it said it would do.
 *
 * The switch panel above shows the current pass: one line per
 * instrument with a score and a reason. That answers "why has it not
 * traded". This panel answers the other half — "when it traded, what
 * happened", which is the only question that says whether a strategy
 * works.
 *
 * Three things are kept separate on purpose:
 *
 *   Bot vs manual   The bot's own trades are the strategy's record.
 *                  A position placed by hand from the Trade screen
 *                  is not evidence of anything, so it is labelled and
 *                  left out of the win rate. Mixing them would let a
 *                  single manual winner flatter a losing strategy.
 *
 *   Open vs closed  An open position has no result yet. Showing its
 *                  running P/L in the same column as a realised one
 *                  invites reading unrealised profit as profit.
 *
 *   R multiples     A $40 win on a $200 stop and a $40 win on a $10
 *                  stop are the same number and not the same trade.
 *                  The stop distance is printed so the result can be
 *                  judged, because a strategy that wins often by
 *                  small amounts still loses money once costs are
 *                  counted.
 *
 * The close reason matters as much as the P/L. "STOP" and "TARGET"
 * are the strategy working. Anything else — a manual close, a kill
 * switch, a session filter — is the operator working, and reading it
 * as a strategy result is how a backtest ends up flattering itself.
 */

const money = (value) => {
  const n = Number(value || 0);
  return `${n >= 0 ? '+' : '-'}$${Math.abs(n).toFixed(2)}`;
};

const pips = (value) => {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return `${n >= 0 ? '+' : ''}${n.toFixed(1)}`;
};

const age = (seconds) => {
  const n = Number(seconds);
  if (!Number.isFinite(n) || n < 0) return '—';

  const days = Math.floor(n / 86400);
  const hours = Math.floor((n % 86400) / 3600);
  const minutes = Math.floor((n % 3600) / 60);

  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
};

const Reason = ({ value }) => {
  const map = {
    STOP: { text: 'Stop loss hit', tone: 'var(--neg)' },
    TARGET: { text: 'Target reached', tone: 'var(--pos)' },
  };

  const known = map[value];

  if (known) return <b style={{ color: known.tone }}>{known.text}</b>;

  return (
    <span className="faint tiny">
      {value
        ? `Closed ${String(value).toLowerCase().replace(/_/g, ' ')}`
        : '—'}
    </span>
  );
};

function TradeActivity({ activity }) {
  const open = activity?.open || [];
  const closed = activity?.closed || [];
  const summary = activity?.summary || {};
  const threshold = activity?.autopilot?.threshold;

  const nothing = open.length === 0 && closed.length === 0;

  return (
    <Panel
      title="Bot Trade Activity"
      subtitle={
        threshold
          ? `Every position the bot opened by itself, and every one it closed. Trades at a score of ${threshold} or above.`
          : 'Every position the bot opened by itself, and every one it closed.'
      }
    >
      {nothing ? (
        <Empty>
          Nothing yet. The bot opens a position when an instrument
          scores {threshold ?? '—'} or above, and the account is
          scanned every few minutes.
        </Empty>
      ) : (
        <>
          <div className="stats" style={{ marginBottom: 14 }}>
            <div className="stat">
              <span className="k">Open now</span>
              <span className="v">{summary.open_count ?? 0}</span>
            </div>

            <div className="stat">
              <span className="k">Bot trades closed</span>
              <span className="v">{summary.bot_closed ?? 0}</span>
            </div>

            {/* MANUAL_CLOSE for the current run, not the lifetime.
                A run a person flattened is not a strategy sample, and
                a counter that has to be reconstructed from the ledger
                afterwards is not a counter. Red the moment it is not
                zero, because zero is the only clean value.

                A dash, not a zero, when the field is missing: a server
                process running the previous build cannot report this
                count, and "0" would claim a clean run it never checked. */}
            <div className="stat">
              <span className="k">Operator closes (run)</span>
              <span
                className="v"
                style={{
                  color:
                    (summary.run_manual_closed ?? 0) > 0
                      ? 'var(--neg)'
                      : undefined,
                }}
              >
                {summary.run_manual_closed == null
                  ? '—'
                  : summary.run_manual_closed}
              </span>
            </div>

            <div className="stat">
              <span className="k">Win rate</span>
              <span className="v">
                {summary.win_rate == null ? '—' : `${summary.win_rate}%`}
              </span>
            </div>

            <div className="stat">
              <span className="k">Net realised</span>
              <span
                className="v"
                style={{
                  color: (summary.net ?? 0) < 0 ? 'var(--neg)' : 'var(--pos)',
                }}
              >
                {money(summary.net)}
              </span>
            </div>

            <div className="stat">
              <span className="k">Balance</span>
              <span className="v">
                ${(summary.balance ?? 0).toLocaleString()}
              </span>
            </div>
          </div>

          {open.length > 0 && (
            <>
              <h3 style={{ margin: '0 0 8px' }}>Open ({open.length})</h3>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Instrument</th>
                      <th>Side</th>
                      <th className="right">Lots</th>
                      <th className="right">Entry</th>
                      <th className="right">Stop</th>
                      <th className="right">Target</th>
                      <th className="right">P/L</th>
                      <th className="right">R</th>
                    </tr>
                  </thead>

                  <tbody>
                    {open.map((row) => (
                      <tr key={`open-${row.ticket}`}>
                        <td className="text">
                          {row.label}
                          {row.source === 'manual' && (
                            <span className="tiny faint"> · manual</span>
                          )}
                        </td>

                        <td
                          className="text"
                          style={{
                            color:
                              row.direction === 'BUY'
                                ? 'var(--pos)'
                                : 'var(--neg)',
                          }}
                        >
                          {row.direction}
                        </td>

                        <td className="right">{row.lots}</td>
                        <td className="right">{row.entry}</td>
                        <td className="right faint">{row.stop_loss ?? '—'}</td>
                        <td className="right faint">{row.take_profit ?? '—'}</td>

                        <td
                          className="right"
                          style={{
                            color:
                              (row.profit ?? 0) < 0 ? 'var(--neg)' : 'var(--pos)',
                          }}
                        >
                          {money(row.profit)}
                        </td>

                        <td className="right faint">
                          {row.r_multiple ?? '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {closed.length > 0 && (
            <>
              <h3 style={{ margin: '18px 0 8px' }}>
                Closed ({closed.length})
              </h3>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Instrument</th>
                      <th>Side</th>
                      <th className="right">Entry → exit</th>
                      <th className="right">Pips</th>
                      <th className="right">R</th>
                      <th>Closed by</th>
                      <th className="right">Held</th>
                      <th className="right">Result</th>
                    </tr>
                  </thead>

                  <tbody>
                    {closed.map((row) => (
                      <tr key={`closed-${row.ticket}`}>
                        <td className="text">
                          {row.label}
                          {row.source === 'manual' && (
                            <span className="tiny faint"> · manual</span>
                          )}
                        </td>

                        <td
                          className="text"
                          style={{
                            color:
                              row.direction === 'BUY'
                                ? 'var(--pos)'
                                : 'var(--neg)',
                          }}
                        >
                          {row.direction}
                        </td>

                        <td className="right mono tiny">
                          {row.entry} → {row.exit}
                        </td>

                        <td
                          className="right"
                          style={{
                            color:
                              (row.profit_pips ?? 0) < 0
                                ? 'var(--neg)'
                                : 'var(--pos)',
                          }}
                        >
                          {pips(row.profit_pips)}
                        </td>

                        <td className="right faint">
                          {row.r_multiple ?? '—'}
                        </td>

                        <td className="text">
                          <Reason value={row.reason} />
                        </td>

                        <td className="right faint tiny">
                          {age(row.duration_seconds)}
                        </td>

                        <td
                          className="right"
                          style={{
                            color:
                              (row.profit ?? 0) < 0 ? 'var(--neg)' : 'var(--pos)',
                          }}
                        >
                          {money(row.profit)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {summary.manual_closed > 0 && (
            <p className="tiny faint" style={{ marginTop: 8 }}>
              {summary.manual_closed} closed trade
              {summary.manual_closed === 1 ? '' : 's'} in the list above
              ended by a person, not by a stop or a target
              {summary.run_label && summary.run_manual_closed != null
                ? ` - ${summary.run_manual_closed} of them in ${summary.run_label}. `
                : '. '}
              They are left out of the win rate, net and profit factor:
              an operator exit is a decision about the trade, not a
              result of the strategy.
            </p>
          )}

          <div className="notice" style={{ marginTop: 12 }}>
            A position closes on its own when price reaches the stop or
            the target, whichever comes first. If both are inside the
            same candle the stop is filled first, because assuming the
            favourable order is how a losing strategy looks profitable
            in a test.
          </div>
        </>
      )}
    </Panel>
  );
}

/**
 * Bot Control.
 *
 * The safety gate, with each gate's individual verdict, then the
 * controls. Arming sits behind an explicit confirmation because it
 * is the one action that changes what happens to money.
 */
export default function Control({ toast, reload }) {
  const { data, loading, reload: reloadControl } = usePoll(api.admin, 4000, []);
  const health = usePoll(api.health, 3000, []);
  const paper = usePoll(api.paperTrading, 3000, []);
  const activity = usePoll(api.paperActivity, 4000, []);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const safety = health.data?.safety || {};
  const gates = safety.gates || [];
  const armed = safety.armed;
  const dryRun = safety.dry_run;

  const autopilot = paper.data || {};
  const paperOn = autopilot.enabled === true;

  const mt5 = usePoll(api.mt5Route, 3000, []);
  const [mt5Busy, setMt5Busy] = useState(false);
  const [mt5Notice, setMt5Notice] = useState(null);
  const [preflight, setPreflight] = useState(null);

  const route = mt5.data || {};
  const routeOn = route.armed === true || route.enabled === true;
  const routeRisk = route.risk || {};
  const routeAccount = route.account || {};
  const [closeLossUsd, setCloseLossUsd] = useState(
    routeRisk.close_loss_usd ?? ''
  );
  const [closeProfitUsd, setCloseProfitUsd] = useState(
    routeRisk.close_profit_usd ?? ''
  );

  const updateThresholds = async () => {
    setMt5Busy(true);
    setMt5Notice(null);

    try {
      const result = await api.setMt5Route('set-thresholds', {
        close_loss_usd: closeLossUsd === '' ? null : closeLossUsd,
        close_profit_usd: closeProfitUsd === '' ? null : closeProfitUsd,
      });

      setMt5Notice({
        kind: result.ok ? 'ok' : 'err',
        text: result.reason || 'Thresholds updated.',
      });

      mt5.reload();
      reloadControl();
      reload();
    } catch (error) {
      setMt5Notice({ kind: 'err', text: String(error) });
    } finally {
      setMt5Busy(false);
    }
  };

  const closeAnyPosition = async (ticket, reason) => {
    setMt5Busy(true);
    setMt5Notice(null);

    try {
      const result = await api.mt5CloseAny(ticket, reason || 'OPERATOR CLOSE');

      setMt5Notice({
        kind: result.ok ? 'ok' : 'err',
        text:
          result.reason ||
          (result.ok ? 'Position closed.' : 'The route refused the close.'),
      });

      mt5.reload();
      reloadControl();
      reload();
    } catch (error) {
      setMt5Notice({ kind: 'err', text: String(error) });
    } finally {
      setMt5Busy(false);
    }
  };

  const runRoute = async (action, extra) => {
    setMt5Busy(true);
    setMt5Notice(null);

    try {
      const result = await api.setMt5Route(action, extra);

      setMt5Notice({
        kind: result.ok ? 'ok' : 'err',
        text:
          result.reason ||
          (result.ok ? 'Done.' : 'The route refused the action.'),
      });

      if (action === 'preflight') {
        setPreflight(result);
      }

      mt5.reload();
      reloadControl();
      reload();
    } catch (error) {
      setMt5Notice({ kind: 'err', text: String(error) });
    } finally {
      setMt5Busy(false);
    }
  };

  const preflightRoute = async () => {
    setMt5Busy(true);
    setMt5Notice(null);

    try {
      const result = await api.mt5RoutePreflight();

      setPreflight(result);
      setMt5Notice({
        kind: result.ok ? 'ok' : 'err',
        text:
          result.reason ||
          (result.ok ? 'Every check passed.' : 'A check failed.'),
      });
    } catch (error) {
      setMt5Notice({ kind: 'err', text: String(error) });
    } finally {
      setMt5Busy(false);
    }
  };

  const togglePaper = async () => {
    setBusy(true);
    setNotice(null);

    try {
      const result = await api.setPaperTrading(!paperOn);

      setNotice({
        kind: result.ok ? 'ok' : 'err',
        text: result.reason || result.message || 'Switch failed.',
      });

      toast(
        result.reason || (paperOn ? 'Paper trading off.' : 'Paper trading on.'),
        result.ok ? 'ok' : 'err'
      );

      paper.reload();
      reload();
    } catch (error) {
      setNotice({ kind: 'err', text: String(error) });
      toast(String(error), 'err');
    } finally {
      setBusy(false);
    }
  };

  const act = async (fn, label) => {
    setBusy(true);
    setNotice(null);

    try {
      const result = await fn();

      setNotice({
        kind: result.ok ? 'ok' : 'err',
        text: result.reason || result.message || `${label} failed.`,
      });

      toast(result.reason || `${label} done.`, result.ok ? 'ok' : 'err');
      reloadControl();
      reload();
    } catch (error) {
      setNotice({ kind: 'err', text: String(error) });
      toast(String(error), 'err');
    } finally {
      setBusy(false);
    }
  };

  if (loading && !data) return <Loading />;

  return (
    <div className="stack">
      {/* ---- Paper trading switch ---- */}
      <Panel
        title="Autonomous Paper Trading"
        subtitle="The bot scans, decides and manages its own simulated positions."
      >
        <div
          className="row spread"
          style={{ marginBottom: 14, alignItems: 'center' }}
        >
          <div>
            <div style={{ fontSize: 22, fontWeight: 700, letterSpacing: '0.5px' }}>
              {autopilot.label || 'PAPER TRADING: OFF'}
            </div>

            {paperOn && (
              <div className="tiny faint" style={{ marginTop: 4 }}>
                AI STATUS:{' '}
                <b
                  style={{
                    color:
                      autopilot.ai_status === 'TRADING'
                        ? 'var(--pos)'
                        : 'var(--warn)',
                  }}
                >
                  {autopilot.ai_status}
                </b>
              </div>
            )}
          </div>

          <button
            className={`btn lg ${paperOn ? 'danger' : 'primary'}`}
            disabled={busy || !armed}
            onClick={togglePaper}
          >
            {paperOn ? 'Stop paper trading' : 'Start paper trading'}
          </button>
        </div>

        {!armed && (
          <div className="notice warn" style={{ marginBottom: 12 }}>
            The bot is disarmed, so it cannot open positions. Arm it
            below first.
          </div>
        )}

        <div className="notice" style={{ marginBottom: 12 }}>
          {autopilot.detail ||
            'Autonomous paper trading is off.'}
        </div>

        <div className="stats">
          <div className="stat">
            <span className="k">Passes</span>
            <span className="v">{autopilot.passes ?? 0}</span>
          </div>

          <div className="stat">
            <span className="k">Positions opened</span>
            <span className="v">{autopilot.opened ?? 0}</span>
          </div>

          <div className="stat">
            <span className="k">Open now</span>
            <span className="v">{autopilot.open_positions ?? 0}</span>
          </div>

          <div className="stat">
            <span className="k">Balance</span>
            <span className="v">
              ${(autopilot.balance ?? 0).toLocaleString()}
            </span>
          </div>

          <div className="stat">
            <span className="k">Floating</span>
            <span
              className="v"
              style={{
                color: (autopilot.floating ?? 0) < 0 ? 'var(--neg)' : 'var(--pos)',
              }}
            >
              {(autopilot.floating ?? 0) >= 0 ? '+' : ''}
              ${(autopilot.floating ?? 0).toFixed(2)}
            </span>
          </div>
        </div>

        {/* Per-instrument decisions, so a quiet panel is explicable. */}
        {paperOn && Object.keys(autopilot.decisions || {}).length > 0 && (
          <div className="table-wrap" style={{ marginTop: 12 }}>
            <table>
              <thead>
                <tr>
                  <th>Instrument</th>
                  <th>Read</th>
                  <th className="right">Score</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(autopilot.decisions || {}).map(
                  ([canonical, d]) => (
                    <tr key={canonical}>
                      <td className="text">
                        {data?.instruments?.[canonical]?.label || canonical}
                      </td>
                      <td
                        className="text"
                        style={{
                          color:
                            d.bias === 'BULLISH'
                              ? 'var(--pos)'
                              : d.bias === 'BEARISH'
                              ? 'var(--neg)'
                              : undefined,
                        }}
                      >
                        {d.bias || d.decision}
                      </td>
                      <td className="right">{d.score ?? '—'}</td>
                      <td className="text faint tiny">
                        {d.opened
                          ? `OPENED ${d.direction || ''}`.trim()
                          : d.skipped || d.reason || d.decision}
                      </td>
                    </tr>
                  )
                )}
              </tbody>
            </table>
          </div>
        )}

        <div className="notice warn" style={{ marginTop: 12 }}>
          Simulation only. Orders go to the virtual account and never to
          a broker. Switching off stops new positions being opened; it
          does not close existing ones, and it deletes nothing.
        </div>

        {autopilot.persistence && (
          <p className="tiny faint" style={{ marginTop: 8 }}>
            Account saved to{' '}
            <span className="mono">{autopilot.persistence.path}</span>{' '}
            ({autopilot.persistence.exists
              ? `${autopilot.persistence.bytes} bytes`
              : 'not written yet'}
            ). Balance, open positions and history survive a restart.
          </p>
        )}
      </Panel>

      {/* ---- Guarded EXNESS DEMO route ---- */}
      <Panel
        title="Exness DEMO Trading"
        subtitle="A separate venue from PAPER SIMULATOR. It trades only XAUUSDz on Exness-MT5Trial10, exactly 0.01 lots, one position at a time, one per setup, only after a full preflight, and holds the first ticket for your confirmation."
      >
        <div
          className="row spread"
          style={{ marginBottom: 14, alignItems: 'center' }}
        >
          <div>
            <div
              style={{
                fontSize: 22,
                fontWeight: 700,
                letterSpacing: '0.5px',
                color: routeOn ? 'var(--warn)' : undefined,
              }}
            >
              {route.label || 'EXNESS DEMO: OFF'}
            </div>

            <div className="tiny faint" style={{ marginTop: 4 }}>
              {route.server || 'Exness-MT5Trial10'} ·{' '}
              {route.symbol || 'XAUUSDz'} · fixed{' '}
              {route.fixed_lots ?? route.max_lots ?? 0.01} lot ·{' '}
              {route.max_positions ?? 1} position · 1 per setup
            </div>
          </div>

          <div className="row" style={{ gap: 8 }}>
            <button
              className="btn"
              disabled={mt5Busy}
              onClick={preflightRoute}
            >
              Preflight
            </button>

            <button
              className={`btn lg ${routeOn ? 'danger' : 'primary'}`}
              disabled={mt5Busy || (!routeOn && paperOn)}
              onClick={() => {
                if (routeOn) {
                  if (
                    window.confirm(
                      'Stop EXNESS DEMO entries? Open positions stay open under the broker stop and target.'
                    )
                  ) {
                    runRoute('stop');
                  }
                  return;
                }

                if (
                  !window.confirm(
                    `Start EXNESS DEMO trading on ${route.server || 'Exness-MT5Trial10'}? ` +
                      `It will trade ${route.symbol || 'XAUUSDz'} only, exactly ${route.fixed_lots ?? route.max_lots ?? 0.01} lots, one position, one per setup. ` +
                      'The first confirmed ticket is held until you confirm it. ' +
                      'This is a real demo broker account, not the paper simulator.'
                  )
                ) {
                  return;
                }

                runRoute('start');
              }}
            >
              {routeOn ? 'Disarm Exness DEMO (kill switch)' : 'Start Exness DEMO'}
            </button>
          </div>
        </div>

        {!armed && (
          <div className="notice warn" style={{ marginBottom: 12 }}>
            The bot is disarmed, so the route cannot send anything. Arm
            the bot below first.
          </div>
        )}

        {paperOn && (
          <div className="notice warn" style={{ marginBottom: 12 }}>
            Autonomous paper trading is ON. Stop it before starting the
            EXNESS DEMO route; the two books must not run at once.
          </div>
        )}

        <div className={`notice ${routeOn ? 'warn' : ''}`} style={{ marginBottom: 12 }}>
          {route.last_error
            ? route.last_error
            : route.note ||
              'The route is off. No MT5 connection is opened by this panel while it is off.'}
        </div>

        <div className="stats">
          <div className="stat">
            <span className="k">Venue</span>
            <span className="v" style={{ fontSize: 14 }}>
              {route.venue || 'EXNESS DEMO'}
            </span>
          </div>

          <div className="stat">
            <span className="k">Account</span>
            <span className="v" style={{ fontSize: 14 }}>
              {routeAccount.login || '—'}
              {routeAccount.name ? ` · ${routeAccount.name}` : ''}
            </span>
          </div>

          <div className="stat">
            <span className="k">Balance</span>
            <span className="v">
              {routeAccount.balance == null
                ? '—'
                : `$${Number(routeAccount.balance).toLocaleString()}`}
            </span>
          </div>

          <div className="stat">
            <span className="k">Day start</span>
            <span className="v">
              {routeAccount.day_start_balance == null
                ? '—'
                : `$${Number(routeAccount.day_start_balance).toLocaleString()}`}
            </span>
          </div>

          <div className="stat">
            <span className="k">Loss used</span>
            <span
              className="v"
              style={{
                color:
                  routeRisk.loss_limit != null &&
                  routeRisk.loss_used >= routeRisk.loss_limit
                    ? 'var(--neg)'
                    : undefined,
              }}
            >
              {routeRisk.loss_limit == null
                ? '—'
                : `$${Number(routeRisk.loss_used || 0).toFixed(2)} / $${Number(
                    routeRisk.loss_limit
                  ).toFixed(2)}`}
            </span>
          </div>

          <div className="stat">
            <span className="k">Trades today</span>
            <span className="v">
              {routeRisk.trades_today ?? 0} /{' '}
              {routeRisk.max_daily_trades ?? 20}
            </span>
          </div>

          <div className="stat">
            <span className="k">Loss streak</span>
            <span className="v">
              {routeRisk.consecutive_losses ?? 0} /{' '}
              {routeRisk.max_consecutive_losses ?? 4}
            </span>
          </div>

          <div className="stat">
            <span className="k">Open now</span>
            <span className="v">
              {routeRisk.open_positions ?? 0} /{' '}
              {route.max_positions ?? 1}
            </span>
          </div>

          <div className="stat">
            <span className="k">Passes</span>
            <span className="v">{route.passes ?? 0}</span>
          </div>
        </div>

        {/* ---- P&L thresholds for closing any position ---- */}
        <div
          className="row spread"
          style={{ marginTop: 14, marginBottom: 12, padding: 10, background: 'var(--bg2)', borderRadius: 6 }}
        >
          <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 8 }}>
            Close any position (bot or manual)
          </div>
          <div className="row" style={{ gap: 8, marginBottom: 8 }}>
            <input
              type="number"
              step="0.01"
              min="0"
              placeholder="Close on loss $USD"
              value={closeLossUsd}
              onChange={(e) => setCloseLossUsd(e.target.value)}
              style={{
                flex: 1,
                padding: '6px 8px',
                fontSize: 13,
                border: '1px solid var(--border)',
                borderRadius: 4,
                background: 'var(--bg)',
              }}
            />
            <input
              type="number"
              step="0.01"
              min="0"
              placeholder="Close on profit $USD"
              value={closeProfitUsd}
              onChange={(e) => setCloseProfitUsd(e.target.value)}
              style={{
                flex: 1,
                padding: '6px 8px',
                fontSize: 13,
                border: '1px solid var(--border)',
                borderRadius: 4,
                background: 'var(--bg)',
              }}
            />
            <button
              className="btn"
              disabled={mt5Busy}
              onClick={updateThresholds}
            >
              Set thresholds
            </button>
          </div>
          <div className="tiny faint">
            Leave blank to disable. Checked every scan pass while the
            route is armed. One position is closed per pass.
          </div>
        </div>

        {/* ---- All positions (bot and manual) with close-any ---- */}
        {(routeRisk.all_positions || []).length > 0 && (
          <div style={{ marginTop: 12 }}>
            <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 8 }}>
              Open positions — close any ticket
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {(routeRisk.all_positions || []).map((p) => (
                <div
                  key={p.ticket}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '6px 10px',
                    background: 'var(--bg2)',
                    borderRadius: 6,
                    border: '1px solid var(--border)',
                  }}
                >
                  <div style={{ flex: 1, fontSize: 13 }}>
                    <div style={{ fontWeight: 600 }}>
                      Ticket {p.ticket} · {p.symbol || 'XAUUSDz'}
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--faint)' }}>
                      {p.magic === 20260001 ? 'Bot' : 'Manual'} ·{' '}
                      {p.type === 0 ? 'BUY' : 'SELL'} · {p.volume ?? 0.01} lots
                      · entry {p.price_open ?? '—'}
                    </div>
                    <div>
                      SL {p.sl ?? '—'} · TP {p.tp ?? '—'} ·
                      {'profit' in p
                        ? `$${Number(p.profit).toFixed(2)}`
                        : 'P&L —'}
                    </div>
                  </div>
                  <button
                    className="btn danger"
                    disabled={mt5Busy}
                    onClick={() =>
                      closeAnyPosition(
                        p.ticket,
                        window.prompt(
                          `Close ticket ${p.ticket}? Reason (optional):`,
                          'OPERATOR CLOSE'
                        ) || 'OPERATOR CLOSE'
                      )
                    }
                  >
                    Close
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {route.unknown && (
          <div className="notice warn" style={{ marginTop: 12 }}>
            ORDER RESULT UNKNOWN. An order may be live even though no
            ticket was confirmed. Send nothing else. Reconcile the
            broker's positions and history before clearing anything.
          </div>
        )}

        {route.first_order && (
          <div
            className={`notice ${route.first_order_hold ? 'warn' : ''}`}
            style={{ marginTop: 12 }}
          >
            <strong>
              {route.first_order_hold
                ? 'FIRST ORDER HELD — awaiting your confirmation'
                : 'FIRST ORDER CONFIRMED'}
            </strong>

            <div className="tiny" style={{ marginTop: 6 }}>
              Ticket {route.first_order.ticket} ·{' '}
              {route.first_order.direction} {route.first_order.lots} lots
              @ {route.first_order.entry} · broker SL{' '}
              {route.first_order.stop_loss ?? '—'} · broker TP{' '}
              {route.first_order.take_profit ?? '—'} · retcode{' '}
              {route.first_order.retcode ?? '—'} · spread{' '}
              {route.first_order.spread_points ?? '—'} points
            </div>

            {route.first_order_hold && (
              <div style={{ marginTop: 8 }}>
                <button
                  className="btn"
                  disabled={mt5Busy}
                  onClick={() => {
                    const typed = window.prompt(
                      'Type CONFIRM FIRST ORDER to release the hold. ' +
                        'Check the ticket and its broker-held SL and TP first.'
                    );

                    if (typed === 'CONFIRM FIRST ORDER') {
                      runRoute('confirm-first', { confirm: typed });
                    }
                  }}
                >
                  Confirm first order
                </button>
              </div>
            )}
          </div>
        )}

        {routeRisk.halted && (
          <div className="notice warn" style={{ marginTop: 12 }}>
            ROUTE HALTED: {routeRisk.halt_reason || 'a risk gate refused.'}
            <div style={{ marginTop: 8 }}>
              <button
                className="btn"
                disabled={mt5Busy}
                onClick={() => {
                  const typed = window.prompt(
                    'This clears an MT5 risk halt. Type CLEAR MT5 HALT to confirm.'
                  );

                  if (typed === 'CLEAR MT5 HALT') {
                    runRoute('clear-halt', { confirm: typed });
                  }
                }}
              >
                Clear MT5 halt
              </button>
            </div>
          </div>
        )}

        {preflight && (
          <div style={{ marginTop: 14 }}>
            <div className="tiny faint" style={{ marginBottom: 8 }}>
              {preflight.login
                ? `Preflight for ${preflight.login} @ ${preflight.server}`
                : 'Preflight'}
            </div>

            <div className="col" style={{ marginBottom: 8 }}>
              {(preflight.checks || []).map((c, i) => (
                <Gate key={i} name={c.name} pass={c.pass} detail={c.detail} />
              ))}
            </div>

            <div className={`notice ${preflight.ok ? '' : 'warn'}`}>
              {preflight.reason}
            </div>
          </div>
        )}

        <div className="notice" style={{ marginTop: 12 }}>
          This is a real Exness demo account, not the paper simulator.
          Every order is exactly{' '}
          {route.fixed_lots ?? route.max_lots ?? 0.01} lots, one position,
          and one position per setup. START sends no order: the first
          ticket appears here only after the broker confirms a fill, and
          that first ticket is held until you confirm it. The broker holds
          the stop and target. Disarming stops new entries without closing
          a position; there is no Close All on this route.
        </div>

        {route.kill_switch && (
          <div className="tiny faint" style={{ marginTop: 8 }}>
            Kill switch: {route.kill_switch}
          </div>
        )}

        {mt5Notice && (
          <div
            className={`notice ${mt5Notice.kind === 'ok' ? '' : 'warn'}`}
            style={{ marginTop: 8 }}
          >
            {mt5Notice.text}
          </div>
        )}
      </Panel>

      <TradeActivity activity={activity.data} />

      <Panel
        title="Bot Control"
        subtitle={
          // Reported, not asserted. The old fixed line said "The bot
          // starts disarmed", which is only true when
          // TRADING_ENABLED is False in config.py - and that file has
          // it True, so a restart re-arms and the claim was false.
          //
          // The API cannot separate "the file says True" from
          // "someone pressed Arm", because arm() and disarm() mutate
          // config.TRADING_ENABLED in memory. So this states only what
          // is knowable and true right now.
          health.data?.safety?.armed
            ? 'Armed. Orders may be sent. Disarming lasts until the process restarts.'
            : 'Disarmed. Orders cannot be sent.'
        }
      >
        <div className="col" style={{ marginBottom: 14 }}>
          {gates.length ? (
            gates.map((g, i) => (
              <Gate key={i} name={g.name} pass={g.pass} detail={g.detail} />
            ))
          ) : (
            <Empty>Waiting for the API.</Empty>
          )}
        </div>

        {safety.reason && (
          <div className={`notice ${safety.mode_ok ? '' : 'warn'}`}>
            {safety.reason}
          </div>
        )}

        <div className="toolbar" style={{ marginTop: 14, marginBottom: 0 }}>
          <button
            className="btn primary lg"
            disabled={armed || busy}
            onClick={() => {
              if (
                window.confirm(
                  'Arm the bot? Signals will open paper positions on the next scan. Confirm the account mode above is correct.'
                )
              ) {
                act(api.arm, 'Arm');
              }
            }}
          >
            {armed ? 'Armed' : 'Arm the bot'}
          </button>

          <button
            className="btn danger lg"
            disabled={!armed || busy}
            onClick={() => {
              if (
                window.confirm(
                  'Kill switch. Stop the scanner and block all orders?'
                )
              ) {
                act(api.disarm, 'Disarm');
              }
            }}
          >
            Kill switch
          </button>

          <button
            className="btn"
            disabled={busy}
            onClick={() => {
              if (dryRun && !window.confirm('Dry run is ON. Turn it OFF?')) {
                return;
              }
              act(() => api.dryRun(!dryRun), 'Dry run');
            }}
          >
            {dryRun ? 'Turn off dry run' : 'Enable dry run'}
          </button>

          <button
            className="btn"
            disabled={health.data?.scanner?.running || busy}
            onClick={() => act(api.startScanner, 'Start scanner')}
          >
            Start scanner
          </button>

          <button
            className="btn"
            disabled={!health.data?.scanner?.running || busy}
            onClick={() => act(api.stopScanner, 'Stop scanner')}
          >
            Stop scanner
          </button>

          <button
            className="btn"
            disabled={busy}
            onClick={() => act(api.scan, 'Scan')}
          >
            Scan once
          </button>
        </div>

        {notice && (
          <div className={`notice ${notice.kind}`}>{notice.text}</div>
        )}
      </Panel>

      <div className="two-col">
        <Panel title="Current State">
          <div className="col">
            <div className="kv">
              <span className="k">Account mode</span>
              <span className="v">
                {safety.expected_mode} (actual: {safety.actual_mode})
              </span>
            </div>
            <div className="kv">
              <span className="k">Data source</span>
              <span className="v">
                {data?.account?.broker || 'Paper'}
                {safety.paper && <Badge kind="menu"> simulated </Badge>}
              </span>
            </div>
            <div className="kv">
              <span className="k">Trading</span>
              <span className="v">
                {armed ? 'ARMED' : 'disarmed'}
              </span>
            </div>
            <div className="kv">
              <span className="k">Dry run</span>
              <span className="v">{dryRun ? 'ON' : 'off'}</span>
            </div>
            <div className="kv">
              <span className="k">Provider mode</span>
              <span className="v">{data?.providers?.mode}</span>
            </div>
            <div className="kv">
              <span className="k">Scanner</span>
              <span className="v">
                {health.data?.scanner?.running ? 'running' : 'stopped'}
              </span>
            </div>
          </div>
        </Panel>

        <Panel
          title="Danger Zone"
          subtitle="Resets the simulated account and every stored signal."
        >
          <p className="small muted" style={{ marginBottom: 10 }}>
            Clears the paper account, all signal and trade history, and the
            performance tables. There is no undo.
          </p>
          <button
            className="btn danger"
            disabled={busy}
            onClick={() => {
              if (
                window.confirm(
                  'Reset everything? This deletes all history permanently.'
                )
              ) {
                act(api.reset, 'Reset');
              }
            }}
          >
            Reset account and history
          </button>
        </Panel>
      </div>
    </div>
  );
}