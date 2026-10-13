import React, { useState } from 'react';
import { api, num, money, ago, profitClass } from '../api.js';
import { usePoll } from '../hooks.jsx';
import { Panel, Stat, Badge, Empty, Loading } from '../components/ui.jsx';

export default function Positions({ toast, reload }) {
  const { data, loading, reload: reloadData } = usePoll(api.positions, 5000, []);

  // The limit is read from the server, not written into this file.
  //
  // It said "limit 3" here for as long as the screen existed, which is
  // fine until MAX_OPEN_POSITIONS changes in config.py — then the
  // screen keeps reporting the old number while the bot obeys the new
  // one. A dashboard that states a limit the engine is not enforcing
  // is worse than one that states none, because it looks authoritative.
  const settings = usePoll(api.settings, 30000, []);

  const [busy, setBusy] = useState(null);

  const open = data?.open || [];
  const closed = data?.closed || [];
  const account = data?.account || {};

  // Close-all posts to the internal broker. Including external tickets
  // in that list would report closing trades that never closed.
  const closableOpen = open.filter((p) => p.closable !== false);

  const maxOpen = settings.data?.risk?.max_open_positions;
  const perGroup = data?.exposure?.max_per_group;

  // Derived from equity, not read from account.floating_profit.
//
// floating_profit belongs to whichever broker summary produced the
// account block, and when the external session is the thing trading
// that summary is the idle internal one - so the tile read 0.00
// directly beneath a live row showing +41.27. Two numbers on one
// screen, same field, different accounts.
const floating =
  account.equity != null && account.balance != null
    ? account.equity - account.balance
    : account.floating_profit ?? 0;

const realised =
  account.balance != null && account.starting_balance != null
    ? account.balance - account.starting_balance
    : (account.external_balance ?? 0) -
      (account.starting_balance ?? 10000);

  const closeOne = async (ticket) => {
    if (!window.confirm(`Close ticket ${ticket}?`)) return;

    setBusy(ticket);

    try {
      const result = await api.close(ticket);

      if (result.ok) {
        toast('Position closed.', 'ok');
        reloadData();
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
      !window.confirm(
        'Close every open position? This cannot be undone. Note the bot must be armed to close.'
      )
    )
      return;

    setBusy('all');

    try {
      const result = await api.closeAll();

      if (result.ok) {
        toast(`Closed ${result.closed} position(s).`, 'ok');
        reloadData();
        reload();
      } else {
        toast(result.reason || 'Close all failed.', 'err');
      }
    } finally {
      setBusy(null);
    }
  };

  if (loading && !data) return <Loading />;

  return (
    <div className="stack">
      <div className="stats">
        <Stat
          label="Open"
          value={open.length}
          note={
            maxOpen
              ? `limit ${maxOpen}${
                  perGroup ? `, ${perGroup} per group` : ''
                }`
              : undefined
          }
        />
        <Stat
          label="Floating"
          value={money(floating, true)}
          tone={floating > 0 ? 'up' : floating < 0 ? 'down' : ''}
        />
        <Stat
          label="Realised"
          value={money(realised, true)}
          tone={realised > 0 ? 'up' : realised < 0 ? 'down' : ''}
        />
        <Stat
          label="Balance"
          value={num(account.balance)}
          note={
            account.balance_origin
              ? account.balance_origin
              : `from ${num(account.starting_balance)}`
          }
        />
      </div>

      {data?.external && (
        <div className="tiny faint">
          External paper session: {data.external.open} open,{' '}
          {data.external.closed} closed ·{' '}
          {data.external.running ? 'running' : 'not running'} ·{' '}
          {data.external.note}
        </div>
      )}

      <Panel
        title="Open Positions"
        action={
          closableOpen.length > 0 && (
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
          <div className="list">
            {open.map((p) => (
              <div className="item" key={p.ticket}>
                <div className="item-main">
                  <span className="item-title">
                    {p.label || p.canonical}
                    <Badge kind={p.direction === 'BUY' ? 'bull' : 'bear'}>
                      {p.direction}
                    </Badge>
                  </span>
                  <span className="item-sub">
                    {p.lots} lots @ {num(p.entry, 2)} · ticket {p.ticket}
                    {p.source === 'external' && (
                      <>
                        {' · '}
                        <span className="faint">
                          external paper session
                        </span>
                      </>
                    )}
                  </span>
                  <span className="tiny faint">
                    SL {num(p.stop_loss, 2)} · TP {num(p.take_profit, 2)} ·{' '}
                    {p.profit_pips ?? 0} pips
                    {p.r_multiple != null && ` · ${p.r_multiple}R`}
                  </span>
                  <span className="tiny faint">
                    MFE {p.mfe ?? 0}p · MAE {p.mae ?? 0}p ·{' '}
                    {p.duration_seconds ?? 0}s
                  </span>
                </div>
                <div className="item-side">
                  <span className={`price ${profitClass(p.profit)}`}>
                    {money(p.profit, true)}
                  </span>
                  {/* An external ticket belongs to another process's
                      broker. Posting a close for it would address the
                      internal one, which has never heard of it, so the
                      button is hidden rather than left to fail. */}
                  {p.closable !== false && (
                    <button
                      className="btn sm danger"
                      onClick={() => closeOne(p.ticket)}
                      disabled={busy !== null}
                    >
                      {busy === p.ticket ? '…' : 'Close'}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Empty>No open positions.</Empty>
        )}
      </Panel>

      <Panel title="Closed Positions">
        {closed.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Closed</th>
                  <th>Instrument</th>
                  <th>Dir</th>
                  <th>Reason</th>
                  <th>Lots</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Pips</th>
                  <th>R</th>
                  <th>Net P&L</th>
                  <th>Duration</th>
                  <th>Origin</th>
                </tr>
              </thead>
              <tbody>
                {closed.map((p) => (
                  <tr key={`${p.source || 'internal'}-${p.ticket}`}>
                    <td className="faint">{ago(p.closed_at)}</td>
                    <td className="text">{p.label || p.canonical}</td>
                    <td className={p.direction === 'BUY' ? 'bull' : 'bear'}>
                      {p.direction}
                    </td>
                    <td className="text faint">{p.close_reason}</td>
                    <td>{p.lots}</td>
                    <td className="faint">{num(p.entry, 2)}</td>
                    <td className="faint">{num(p.exit_price ?? p.current, 2)}</td>
                    <td>{num(p.profit_pips, 1)}</td>
                    <td>{p.r_multiple ?? '—'}</td>
                    <td className={profitClass(p.profit)}>
                      {money(p.profit, true)}
                    </td>
                    <td className="faint">{p.duration_seconds}s</td>
                    <td className="text faint">
                      {p.source === 'external' ? 'external' : 'internal'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>No closed positions yet.</Empty>
        )}
      </Panel>
    </div>
  );
}