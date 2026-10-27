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