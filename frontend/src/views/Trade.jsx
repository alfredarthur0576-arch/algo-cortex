/**
 * Trade
 * =====
 *
 * Manual trading, and the spread controls that govern whether the bot
 * will enter at all.
 *
 * Two things are deliberately absent from this screen.
 *
 * There is no switch to live money. Changing what real money is at
 * stake requires editing config.py and restarting, because a control
 * that arms a live account should not be one click away from the
 * button that places a trade. The panel shows whether the bot is
 * armed and why an order will or will not go through, but the
 * decision to arm stays in the file.
 *
 * There is no risk percentage control either, for the same reason.
 * Spread tolerance decides which trades are taken; the risk
 * percentage decides how much money each one loses when it is wrong.
 * Only the first of those is adjustable here.
 */

import React, { useState, useEffect, useMemo, useRef } from 'react';
import { api, num, money } from '../api.js';
import { usePoll, useToast } from '../hooks.jsx';
import { Panel, Stat, Badge, Empty } from '../components/ui.jsx';
import ExecutionPanel from '../components/ExecutionPanel.jsx';

/* ----------------------------------------------------------------
   A row in the lot ladder. Clicking one fills the form, which is
   the only reason this is a table rather than a sentence.
   ---------------------------------------------------------------- */
function Ladder({ rows, digits, selected, onPick }) {
  if (!rows?.length) return null;

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Stop (pips)</th>
            <th>Stop price</th>
            <th>Lots</th>
            <th>Risk</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.pips}
              className={`ladder-row${
                selected === row.pips ? ' on' : ''
              }`}
              onClick={() => onPick(row)}
            >
              <td>{row.pips}</td>
              <td className="mono">
                {num(row.buy_stop, digits)} / {num(row.sell_stop, digits)}
              </td>
              <td className="mono">{row.lots}</td>
              <td className="mono down">{money(row.risk)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ================================================================
   SPREAD AND SIGNAL TUNING
   ================================================================ */

function Tuning({ tuning, onChanged }) {
  const [, showToast] = useToast();
  const [busy, setBusy] = useState(null);

  async function change(name, value) {
    setBusy(name);

    const result = await api.setTuning(name, value);

    setBusy(null);

    if (result?.error || result?.ok === false) {
      showToast?.(result?.reason || result?.error || 'Rejected');
      return;
    }

    if (result?.snapped_from != null) {
      showToast?.(
        `${result.value} ${result.unit} (snapped from ${result.snapped_from})`,
      );
    }

    onChanged?.();
  }

  async function resetAll() {
    const result = await api.resetTuning();

    showToast?.(result?.reason || 'Reset');
    onChanged?.();
  }

  const entries = tuning?.tunables || [];

  // Only the spread controls get the 0.1 to 0.7 step buttons. The
  // others have steps that make those buttons meaningless, and
  // offering 0.1 to 0.7 for a score threshold would be nonsense.
  const spread = entries.filter((e) => e.name.startsWith('spread_'));
  const other = entries.filter((e) => !e.name.startsWith('spread_'));

  function Steps({ entry }) {
    return (
      <div className="field" key={entry.name}>
        <label>
          {entry.label}
          {entry.changed ? ' *' : ''}
        </label>

        <div className="steps">
          {entry.presets.map((preset) => (
            <button
              key={preset}
              className={`step-btn${
                Math.abs(entry.value - preset) < 1e-9 ? ' on' : ''
              }`}
              disabled={busy === entry.name}
              onClick={() => change(entry.name, preset)}
            >
              {preset}
            </button>
          ))}
        </div>

        <div className="hint">
          {num(entry.value, 2)} {entry.unit}
          {entry.changed && ` (default ${entry.default})`}
          {' \u00b7 '}
          range {entry.min} to {entry.max}
        </div>
      </div>
    );
  }

  return (
    <Panel
      title="Spread and sensitivity"
      subtitle="How tight the bot's entry conditions are. Live, no restart."
      action={
        <button className="btn sm" onClick={resetAll}>
          Reset to config
        </button>
      }
    >
      {!tuning ? (
        <Empty>Loading controls.</Empty>
      ) : (
        <>
          {tuning.note && (
            <div className="notice" style={{ marginBottom: 12 }}>
              {tuning.note}
            </div>
          )}

          <div
            className="form-grid"
            style={{ marginBottom: 14 }}
          >
            {spread.map((entry) => (
              <Steps key={entry.name} entry={entry} />
            ))}
          </div>

          <div className="form-grid">
            {other.map((entry) => (
              <div className="field" key={entry.name}>
                <label>
                  {entry.label}
                  {entry.changed ? ' *' : ''}
                </label>

                <div className="steps">
                  {entry.presets.map((preset) => (
                    <button
                      key={preset}
                      className={`step-btn wide${
                        Math.abs(entry.value - preset) < 1e-9 ? ' on' : ''
                      }`}
                      disabled={busy === entry.name}
                      onClick={() => change(entry.name, preset)}
                    >
                      {preset}
                    </button>
                  ))}
                </div>

                <div className="hint">
                  {num(entry.value, 2)} {entry.unit}
                  {entry.changed && ` (default ${entry.default})`}
                </div>
              </div>
            ))}
          </div>

          {tuning.active && (
            <div className="notice" style={{ marginTop: 12 }}>
              In force now &mdash; minimum score{' '}
              <b>{config_value(tuning.active.MIN_SIGNAL_SCORE)}</b>,
              news window <b>{tuning.active.news_window_minutes} min</b>,
              FX spread ceiling{' '}
              <b>{config_value(tuning.active.MAX_SPREAD_PIPS.forex)} pips</b>.
              Risk per trade and the circuit breakers are not adjustable
              here; they live in config.py.
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

function config_value(value) {
  if (value == null) return '\u2014';

  return Number.isInteger(value) ? value : Number(value).toFixed(1);
}

/* ================================================================
   MAIN
   ================================================================ */

export default function Trade({ instrument, onInstrument }) {
  const [tick, setTick] = useState(0);
  const [showToast] = useToast();

  const health = usePoll(api.health, 5000, []);
  const instruments = usePoll(api.instruments, 120000, []);

  // tick is a dependency so that changing a control refetches
  // immediately. Without it the 30 second poll eventually catches up,
  // and in the meantime the button you just pressed still reads as
  // unselected, which reads as a broken control.
  const tuning = usePoll(api.tuning, 30000, [tick]);

  const execution = usePoll(api.execution, 8000, [tick]);

  const canonical = instrument || 'XAUUSD';

  // tick is in the dependency list so that placing a trade refetches
  // the panel immediately. Without it the lot ladder would still be
  // sized against the balance from before the order.
  const panel = usePoll(
    () => api.manual(canonical),
    5000,
    [canonical, tick],
  );

  const [direction, setDirection] = useState('BUY');
  const [lots, setLots] = useState('');
  const [stopPips, setStopPips] = useState('30');
  const [stopLoss, setStopLoss] = useState('');
  const [takeProfit, setTakeProfit] = useState('');
  const [riskSizing, setRiskSizing] = useState(true);
  const [placing, setPlacing] = useState(false);
  const [result, setResult] = useState(null);
  const [pickedPips, setPickedPips] = useState(30);

  // A ref, not state: the guard has to hold across re-renders within
  // one click, and state is not readable synchronously inside the
  // handler that sets it.
  const inFlight = useRef(false);

  const state = panel.data;

  // Reload when the instrument changes, and clear a stale result so
  // a success message from the previous instrument is never shown
  // against the new one.
  useEffect(() => {
    setResult(null);
    setStopLoss('');
    setTakeProfit('');
    setLots('');
    setPickedPips(30);
  }, [canonical]);

  const price = state?.price;
  const digits = state?.digits ?? 2;

  // Live preview of where the stop and target would sit, so the
  // consequence of the numbers is visible before the button is
  // pressed rather than after.
  const preview = useMemo(() => {
    if (!price) return null;

    const pip = state?.pip || 0.0001;

    let sl = null;

    if (stopLoss) {
      sl = Number(stopLoss);
    } else if (stopPips) {
      const distance = Number(stopPips) * pip;

      if (distance > 0) {
        sl = direction === 'BUY' ? price - distance : price + distance;
      }
    }

    const tp = takeProfit ? Number(takeProfit) : null;

    const riskPips = sl ? Math.abs(price - sl) / pip : null;

    return {
      stop: sl,
      target: tp,
      riskPips,
      rewardPips: sl && tp ? Math.abs(tp - price) / pip : null,
      rr: sl && tp ? Math.abs(tp - price) / Math.abs(price - sl) : null,
    };
  }, [price, stopLoss, stopPips, takeProfit, direction, state]);

  function pickLadder(row) {
    setPickedPips(row.pips);
    setStopPips(String(row.pips));
    setStopLoss('');
    setTakeProfit('');

    if (riskSizing) setLots('');
  }

  async function place() {
    // ---- Idempotency guard ----
    //
    // This screen polls several times a second's worth of state and
    // the button is reachable by double-click, Enter twice, or a
    // re-render. Without this, any of those opens two positions at
    // a real broker, and a demo account still charges the spread
    // twice. A ref guards the whole handler rather than just
    // disabling the button, because a disabled button is a UI
    // convention and a ref is a fact.
    if (inFlight.current) return;

    inFlight.current = true;
    setPlacing(true);
    setResult(null);

    const payload = {
      instrument: canonical,
      direction,
      take_profit: takeProfit || null,
    };

    if (riskSizing) {
      // The backend sizes from the stop, using the same formula the
      // automatic path uses, so a manual trade is not accidentally
      // sized by a different rule.
      payload.lots = 0;
      payload.risk_sizing = true;

      const pip = state?.pip || 0.0001;
      const distance = Number(stopPips) * pip;

      payload.stop_loss =
        stopLoss ||
        (distance > 0
          ? direction === 'BUY'
            ? price - distance
            : price + distance
          : null);
    } else {
      payload.lots = Number(lots) || 0;
      payload.stop_loss =
        stopLoss ||
        (() => {
          const pip = state?.pip || 0.0001;
          const distance = Number(stopPips) * pip;

          if (!(distance > 0)) return null;

          return direction === 'BUY'
            ? price - distance
            : price + distance;
        })();
    }

    // The signature is what the server dedupes on, so it must be
    // derived from what is actually being sent.
    payload.idempotency_key = [
      canonical,
      direction,
      payload.lots || 'auto',
    ].join('|');

    const response = await api.executePlace(payload);

    inFlight.current = false;
    setPlacing(false);
    setResult(response);

    if (response?.ok) {
      showToast?.(
        `${response.direction} ${response.lots} ${canonical} ` +
          (response.entry
            ? `at ${response.entry}`
            : `ticket ${response.ticket}`),
      );

      setStopLoss('');
      setTakeProfit('');
      setLots('');
      setTick((t) => t + 1);
    }
  }

  const armed = health.data?.safety?.armed;
  const dryRun = health.data?.safety?.dry_run;

  // Two independent switches govern whether an order can go out, and
  // conflating them is how someone ends up with a screen that says
  // "ready" while nothing can be sent.
  //
  //   TRADING_ENABLED  the master switch, off by default, no UI
  //   MT5_ENABLED      whether MetaTrader is an option at all
  //
  // Both are checked by the server, so this is display only. The
  // server is the authority, and the button stays disabled because a
  // button that appears live and is not is worse than one that is
  // visibly inert.
  const masterOff = !armed;

  const activeBackend = execution.data?.current || 'paper';
  const isMt5 = activeBackend === 'mt5';

  const blocked = masterOff;

  const disabledReason = masterOff
    ? 'TRADING_ENABLED is False in config.py. Set it True and restart. ' +
      'There is deliberately no switch on this screen for it.'
    : null;

  return (
    <div className="stack">
      {/* ---- Order form ---- */}
      <Panel
        title="Place a trade"
        subtitle={`${state?.label || canonical} \u00b7 manual order, same safety gates as the bot`}
        action={
          <div className="row">
            <Badge kind={isMt5 ? 'warn' : 'pos'}>
              {isMt5 ? 'MT5 DEMO' : 'PAPER'}
            </Badge>
            <Badge kind={armed ? 'pos' : 'neg'}>
              {armed ? 'armed' : 'disarmed'}
            </Badge>
            <Badge kind={dryRun ? 'neutral' : 'warn'}>
              {dryRun ? 'dry run' : 'orders would open'}
            </Badge>
          </div>
        }
      >
        {panel.error ? (
          <div className="notice warn">{panel.error}</div>
        ) : !state?.ok ? (
          <Empty>{state?.reason || 'Loading price.'}</Empty>
        ) : (
          <>
            {/* Why it will not go through, stated before the user
                presses the button rather than after. */}
            {blocked && (
              <div className="notice warn" style={{ marginBottom: 12 }}>
                <b>No order will be sent.</b>{' '}
                {disabledReason}
              </div>
            )}

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Price" value={num(price, digits)} />
              <Stat
                label="Spread"
                value={`${num(state.spread_pips, 1)} pips`}
                note={`ceiling ${num(
                  tuning.data?.active?.MAX_SPREAD_PIPS?.[state.group] ?? 0,
                  1,
                )} pips`}
              />
              <Stat
                label="Balance"
                value={money(state.balance)}
                note={`risk ${state.risk_percent}% = ${money(
                  (state.balance * state.risk_percent) / 100,
                )}`}
              />
              <Stat
                label="Pip value"
                value={`$${state.pip_value}`}
                note={`pip = ${state.pip}`}
              />
              <Stat
                label="Minimum R:R"
                value={`${state.min_rr}R`}
                note="warns below this"
              />
            </div>

            <div className="form-grid" style={{ marginBottom: 12 }}>
              <div className="field">
                <label>Instrument</label>
                <select
                  value={canonical}
                  onChange={(e) => onInstrument?.(e.target.value)}
                >
                  {(instruments.data?.instruments || []).map(
                    (spec) => (
                      <option
                        key={spec.canonical}
                        value={spec.canonical}
                      >
                        {spec.label || spec.canonical}
                      </option>
                    ),
                  )}
                </select>
                {!instruments.data?.instruments?.length && (
                  <div className="hint">Loading instrument list.</div>
                )}
              </div>

              <div className="field">
                <label>Direction</label>
                <div className="dir-toggle">
                  <button
                    className={`dir-btn buy${
                      direction === 'BUY' ? ' on' : ''
                    }`}
                    onClick={() => setDirection('BUY')}
                  >
                    BUY
                  </button>
                  <button
                    className={`dir-btn sell${
                      direction === 'SELL' ? ' on' : ''
                    }`}
                    onClick={() => setDirection('SELL')}
                  >
                    SELL
                  </button>
                </div>
              </div>

              <div className="field">
                <label>Stop loss (pips)</label>
                <input
                  type="number"
                  step="0.1"
                  value={stopPips}
                  disabled={!!stopLoss}
                  onChange={(e) => {
                    setStopPips(e.target.value);
                    setStopLoss('');
                  }}
                />
                <div className="hint">
                  {preview?.riskPips != null
                    ? `= ${num(preview.stop, digits)} from entry`
                    : 'A stop is required. No exceptions.'}
                </div>
              </div>

              <div className="field">
                <label>Stop loss (price)</label>
                <input
                  type="number"
                  step={10 ** -digits}
                  value={stopLoss}
                  placeholder="absolute price"
                  onChange={(e) => setStopLoss(e.target.value)}
                />
                <div className="hint">
                  {stopLoss
                    ? 'Overrides the pip count'
                    : 'Optional, for an exact level'}
                </div>
              </div>

              <div className="field">
                <label>Take profit (price)</label>
                <input
                  type="number"
                  step={10 ** -digits}
                  value={takeProfit}
                  placeholder="optional"
                  onChange={(e) => setTakeProfit(e.target.value)}
                />
                <div className="hint">
                  {preview?.rr != null
                    ? `${num(preview.rr, 2)}R reward:risk`
                    : `bot normally wants ${state.min_rr}R`}
                </div>
              </div>

              <div className="field">
                <label>Lots</label>
                <input
                  type="number"
                  step={state.lot_step}
                  value={lots}
                  disabled={riskSizing}
                  placeholder="auto"
                  onChange={(e) => setLots(e.target.value)}
                />
                <label
                  style={{
                    display: 'flex',
                    flexDirection: 'row',
                    alignItems: 'center',
                    gap: 6,
                    textTransform: 'none',
                    letterSpacing: 0,
                    cursor: 'pointer',
                  }}
                >
                  <input
                    type="checkbox"
                    checked={riskSizing}
                    style={{ width: 'auto' }}
                    onChange={(e) => {
                      setRiskSizing(e.target.checked);

                      if (e.target.checked) setLots('');
                    }}
                  />
                  size from risk
                </label>
              </div>
            </div>

            <div className="row" style={{ gap: 10 }}>
              <button
                className={`btn lg ${
                  direction === 'SELL' ? 'danger' : 'primary'
                }`}
                disabled={placing || blocked}
                onClick={place}
              >
                {placing
                  ? 'Placing…'
                  : `${direction} ${
                      riskSizing ? '(risk sized)' : lots || ''
                    } ${state.label}`}
              </button>

              {preview?.rr != null && preview.rr < state.min_rr && (
                <Badge kind="warn">
                  R:R {num(preview.rr, 2)} is below {state.min_rr}
                </Badge>
              )}
            </div>

            {result && !result.ok && (
              <div className="notice err" style={{ marginTop: 12 }}>
                {result.reason || result.message || result.error}
              </div>
            )}

            {result?.ok && (
              <div className="notice ok" style={{ marginTop: 12 }}>
                Placed ticket {result.ticket} &mdash;{' '}
                {result.direction} {result.lots} lots at{' '}
                {num(result.entry, digits)}
                {result.stop_loss != null &&
                  `, stop ${num(result.stop_loss, digits)} (${result.risk_pips} pips)`}
                {result.take_profit != null &&
                  `, target ${num(result.take_profit, digits)}`}
                . Risk {money(result.risk_amount)}.
                {result.dry_run
                  ? ' Dry run, so no real position was opened.'
                  : ''}
                {result.warning && ` ${result.warning}`}
              </div>
            )}
          </>
        )}
      </Panel>

      {/* ---- Execution ---- */}
      <ExecutionPanel
        execution={execution.data}
        onChanged={() => setTick((t) => t + 1)}
        tradesDisabled={blocked}
        disabledReason={disabledReason}
      />

      {/* ---- Lot ladder ---- */}
      {state?.ok && (
        <Panel
          title="Stop distance against position size"
          subtitle={`Every row risks ${num(state.risk_percent, 2)}% of the balance. Click one to load it.`}
        >
          <Ladder
            rows={state.lot_ladder}
            digits={digits}
            selected={pickedPips}
            onPick={pickLadder}
          />

          <div className="notice" style={{ marginTop: 10 }}>
            Two prices are shown per row: the stop for a buy and the
            stop for a sell. Which side it goes on depends on
            direction, and showing only one invites a sign error.
          </div>
        </Panel>
      )}

      {/* ---- Tuning ---- */}
      <Tuning
        tuning={tuning.data}
        onChanged={() => setTick((t) => t + 1)}
      />
    </div>
  );
}