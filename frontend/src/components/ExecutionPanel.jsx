/**
 * Execution Panel
 * ===============
 *
 * Chooses where orders go, and says plainly what that choice means.
 *
 * Two things this screen is careful about.
 *
 * The destination is never inferred. It is always paper unless a
 * person changes it, and the active one is named in the header at all
 * times. A dashboard that quietly routes to a real broker because a
 * terminal happened to be open is how that mistake is made.
 *
 * The consequences are shown before the button is pressed, not after.
 * Switching to MT5 verifies the demo gate first and refuses if it
 * fails, so the screen can never display "MT5" while sitting on an
 * account it cannot trade.
 */

import React, { useState } from 'react';
import { api, num, money } from '../api.js';
import { useToast } from '../hooks.jsx';
import { Panel, Stat, Badge, Empty } from './ui.jsx';

/* ----------------------------------------------------------------
   One entry from the audit log.
   ---------------------------------------------------------------- */
function Attempt({ entry }) {
  const request = entry.request || {};
  const result = entry.result || {};

  const ok = result.ok === true;

  const failed =
    result.ok === false ||
    String(entry.event).includes('blocked') ||
    String(entry.event).includes('refused') ||
    String(entry.event).includes('rejected') ||
    String(entry.event).includes('error') ||
    String(entry.event).includes('unconfirmed');

  const when = entry.at_iso
    ? entry.at_iso.replace('T', ' ').slice(0, 19)
    : String(entry.at || '').slice(0, 19);

  return (
    <tr className={failed ? 'down' : ok ? 'up' : ''}>
      <td className="mono tiny">{when}</td>

      <td>
        {request.canonical || (entry.extra && entry.extra.ticket) || '—'}
      </td>

      <td>
        {request.direction
          ? `${request.direction} ${request.lots}`
          : entry.event.replace(/_(attempt|done|failed|error)$/, '')}
      </td>

      <td className="mono tiny">
        {request.stop_loss != null ? num(request.stop_loss, 2) : '—'}
      </td>

      <td className="mono tiny">
        {result.retcode ?? '—'}
      </td>

      <td className="tiny">
        {result.retcode_comment ||
          result.reason ||
          entry.event.replace(/_/g, ' ')}
      </td>

      <td>
        <Badge
          kind={
            failed ? 'neg' : ok ? 'pos' : 'neutral'
          }
        >
          {failed ? 'FAILED' : ok ? 'FILLED' : entry.event.split('_')[0]}
        </Badge>
      </td>
    </tr>
  );
}

/* ================================================================
   MAIN
   ================================================================ */

export default function ExecutionPanel({
  execution,
  onChanged,
  tradesDisabled,
  disabledReason,
}) {
  const [showLog, setShowLog] = useState(false);
  const [busy, setBusy] = useState(null);
  const [, showToast] = useToast();

  const current = execution?.current || 'paper';
  const active = execution?.active || {};
  const backends = execution?.backends || {};
  const attempts = execution?.attempts || [];

  const mt5 = backends.mt5 || {};
  const paper = backends.paper || {};

  const isMt5 = current === 'mt5';

  // The account block lives on the backend's status, under `account`
  // for MT5 and absent for paper. Balance is read from the same
  // place rather than from a separate call, so the number on screen
  // and the number the backend last read cannot disagree.
  const account = active.account || {};

  const balance = isMt5 ? account.balance : null;

  // Hedging matters enough to state. One symbol can hold several
  // independent positions, so the positions table legitimately
  // repeats an instrument and a position-count limit is consumed
  // faster than the row count suggests.
  const hedging = active.hedging;

  const modeLabel =
    account.margin_mode_label ||
    (hedging ? 'HEDGING' : hedging === false ? 'NETTING' : '');

  async function choose(name) {
    setBusy(name);

    const result = await api.selectBackend(name);

    setBusy(null);

    if (result?.ok) {
      showToast?.(result.reason);
      onChanged?.();
      return;
    }

    // The refusal reason is the useful part. "Cannot switch to MT5:
    // this is a LIVE account" is actionable; a generic failure is not.
    showToast?.(result?.reason || 'Could not switch');

    onChanged?.();
  }

  return (
    <Panel
      title="Execution"
      subtitle="Where orders go, and what that choice means."
      action={
        <div className="row">
          <Badge kind={isMt5 ? 'warn' : 'pos'}>
            {isMt5 ? 'MT5 DEMO' : 'PAPER'}
          </Badge>

          {execution?.demo_only && (
            <Badge kind="neutral">demo only</Badge>
          )}
        </div>
      }
    >
      {/* ---- What is live right now ---- */}
      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat
          label="Destination"
          value={isMt5 ? 'MetaTrader 5' : 'Paper'}
          tone={isMt5 ? 'warnc' : ''}
          note={isMt5 ? 'real orders, demo money' : 'simulated'}
        />

        <Stat
          label="Account"
          value={isMt5 ? account.label || '—' : 'Virtual'}
          note={
            isMt5
              ? account.server || ''
              : 'no real account involved'
          }
        />

        {/* Hedging is stated rather than assumed. On a hedging
            account one symbol can hold several independent
            positions, so the positions table legitimately repeats an
            instrument and the position-count limit is consumed
            faster than the row count suggests. */}
        {isMt5 && (
          <Stat
            label="Position mode"
            value={modeLabel || '—'}
            tone={hedging ? 'warnc' : ''}
            note={
              hedging
                ? 'several positions per symbol'
                : 'one net position per symbol'
            }
          />
        )}

        <Stat
          label="Balance"
          value={isMt5 ? money(balance) : 'virtual'}
          note={
            isMt5
              ? `${money(account.equity ?? 0)} equity`
              : 'no real money'
          }        />

        <Stat
          label="Positions"
          value={execution?.active?.open_positions ?? 0}
          note={isMt5 ? 'read from the broker' : 'in memory'}
        />
      </div>

      {/* ---- Switching is a deliberate act ---- */}
      <div className="row" style={{ gap: 8, marginBottom: 12 }}>
        <button
          className={`btn ${current === 'paper' ? 'primary' : ''}`}
          disabled={busy !== null || current === 'paper'}
          onClick={() => choose('paper')}
        >
          Paper
        </button>

        <button
          className={`btn ${current === 'mt5' ? 'primary' : ''}`}
          disabled={
            busy !== null ||
            current === 'mt5' ||
            !mt5.enabled
          }
          onClick={() => choose('mt5')}
        >
          {busy === 'mt5' ? 'Checking…' : 'MT5 Demo'}
        </button>

        <span className="tiny faint">
          Reverts to paper when the server restarts.
        </span>
      </div>

      {!mt5.enabled && (
        <div className="notice warn" style={{ marginBottom: 12 }}>
          <b>MT5 execution is off.</b> {mt5.reason}
        </div>
      )}

      {mt5.enabled && !mt5.demo_verified && (
        <div className="notice warn" style={{ marginBottom: 12 }}>
          <b>MT5 is enabled but not verified.</b> {mt5.reason}
          <br />
          <br />
          The usual causes are: MetaTrader 5 not open, no account
          logged in, <b>Algo Trading</b> switched off in Tools →
          Options → Expert Advisors, or the account logged in is a
          <b> live</b> account rather than the demo one.
        </div>
      )}

      {isMt5 && mt5.demo_verified && (
        <div className="notice ok" style={{ marginBottom: 12 }}>
          Connected to <b>{account.label}</b>. This is a demo account,
          verified from the broker&apos;s own response. Orders will
          really be sent, to demo money.
        </div>
      )}

      {tradesDisabled && (
        <div className="notice warn" style={{ marginBottom: 12 }}>
          <b>No order will be sent.</b> {disabledReason}
        </div>
      )}

      {/* ---- MT5 specifics, only when it is the destination ---- */}
      {isMt5 && active.limits && (
        <>
          <h3 className="tiny" style={{ marginBottom: 6 }}>
            LIMITS IN FORCE
          </h3>

          <div className="kv-grid" style={{ marginBottom: 12 }}>
            <div className="kv">
              <span className="k">Max lots</span>
              <span className="v">{active.limits.max_lots}</span>
            </div>
            <div className="kv">
              <span className="k">Min stop</span>
              <span className="v">{active.limits.min_stop_pips} pips</span>
            </div>
            <div className="kv">
              <span className="k">Slippage</span>
              <span className="v">
                {active.limits.deviation_points} pts
              </span>
            </div>
            <div className="kv">
              <span className="k">Requote retries</span>
              <span className="v">{active.limits.requote_retries}</span>
            </div>
            <div className="kv">
              <span className="k">Fill confirm</span>
              <span className="v">
                {active.limits.fill_confirm_timeout}s
              </span>
            </div>
            <div className="kv">
              <span className="k">Close all</span>
              <span className="v">own positions only</span>
            </div>
          </div>

          <div className="notice" style={{ marginBottom: 12 }}>
            {active.note}
          </div>
        </>
      )}

      {/* ---- Paper specifics ---- */}
      {!isMt5 && (
        <div className="notice" style={{ marginBottom: 12 }}>
          {paper.note || (
            <>
              Simulated. Modelled spread and slippage, pessimistic
              fills. Safe to trade without consequences.
            </>
          )}
        </div>
      )}

      {/* ---- Audit log ---- */}
      <div className="row" style={{ marginBottom: 8 }}>
        <button
          className="btn sm"
          onClick={() => setShowLog((s) => !s)}
        >
          {showLog ? 'Hide' : 'Show'} order log
        </button>

        <span className="tiny faint">
          {attempts.length} recent attempt
          {attempts.length === 1 ? '' : 's'}
        </span>

        <span style={{ marginLeft: 'auto' }} />

        {isMt5 && (
          <button
            className="btn sm danger"
            disabled={busy !== null}
            onClick={async () => {
              if (!window.confirm(
                'Close every position this bot opened on the MT5 ' +
                'demo account? Positions you opened by hand are ' +
                'left alone.',
              )) {
                return;
              }

              setBusy('closeall');

              const result = await api.executeCloseAll();

              setBusy(null);

              if (result?.ok) {
                const legs = result.symbols?.length || 0;

                showToast?.(
                  `Closed ${result.closed} of ${result.attempted}` +
                    (legs ? ` across ${legs} instrument(s)` : '') +
                    '.',
                );
              } else {
                // A partial close is the interesting case. Say which
                // instrument failed rather than only that something
                // did, because in hedging mode one symbol can hold
                // several positions and a failure on one leg leaves
                // the rest open.
                const failed = (result?.symbols || [])
                  .filter((s) => s.failed)
                  .map((s) => `${s.symbol}: ${s.reasons?.[0] || 'failed'}`);

                showToast?.(
                  failed.length
                    ? failed.join(' | ')
                    : result?.reason || 'Close-all failed',
                );
              }

              onChanged?.();
            }}
          >
            Close all mine
          </button>
        )}
      </div>

      {showLog && (
        attempts.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Instrument</th>
                  <th>Order</th>
                  <th>Stop</th>
                  <th>Code</th>
                  <th>Result</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {[...attempts].reverse().map((entry, index) => (
                  <Attempt
                    key={`${entry.at}-${index}`}
                    entry={entry}
                  />
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>
            No orders attempted yet. The log records every attempt,
            including the rejected ones, because the broker&apos;s own
            rejection message is usually the only useful clue.
          </Empty>
        )
      )}
    </Panel>
  );
}