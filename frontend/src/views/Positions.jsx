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

  // Read the LIVE book, not the merged display rows.
  //
  // `open` includes rows from the dead external paper session, which is
  // still reconstructed from its event log with one stranded position.
  // Counting those made this tile read 3 while the header read 2 - two
  // numbers for one book on one screen. The external row is still shown
  // below, clearly marked; it is just not part of the count the risk
  // controls act on, so it must not be part of the count here.
  const openCount =
    account.open_positions_live ?? account.open_positions ?? open.length;

  // Every statistic below EXCLUDES records that cannot be believed.
  //
  // 19 of 23 closed records predate the ticket fix, and two of them
  // carry an exit price ~35 points from their entry with an R near 6 on
  // a 1.5R target. Counting them produced an 82.6% win rate and a 6.36
  // profit factor over wreckage. `excluding_untrusted` is the figure to
  // quote; the other is shown beneath it so the gap stays visible rather
  // than being discovered later.
  const figures = account.figures;
  const clean = figures?.excluding_untrusted;
  const dirty = figures?.including_untrusted;

  const realised =
    clean?.net_profit ??
    (account.balance != null && account.starting_balance != null
      ? account.balance - account.starting_balance
      : 0);

  // The live book's balance, named once so the tile and the fallback
  // above read the same value rather than two lookups that could drift.
  const balance = account.balance;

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
          value={openCount}
          note={
            maxOpen
              ? `limit ${maxOpen}${
                  perGroup ? `, ${perGroup} per group` : ''
                }${openCount !== open.length ? ' (live book)' : ''}`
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
          note={
            clean && dirty && dirty.net_profit !== clean.net_profit
              ? `${clean.count} believable trade${
                  clean.count === 1 ? '' : 's'
                } · excludes ${
                  figures.counts.untrusted
                } unverified record${
                  figures.counts.untrusted === 1 ? '' : 's'
                }`
              : undefined
          }
        />
        <Stat
          label="Balance"
          value={num(balance)}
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
          {data.external.archived ?? 0} archived,{' '}
          {data.external.closed} closed ·{' '}
          {data.external.running ? 'running' : 'not running'} ·{' '}
          {data.external.note}
        </div>
      )}

      {!!data?.archived?.length && (
        <div className="card">
          <div className="tiny faint">
            ARCHIVED — NOT OPEN. An entry with no exit, in a paper
            session that was stopped. Nobody owns it, it cannot be
            closed, and a mark on it is not a result. Kept rather than
            deleted, and excluded from every tile and total above.
          </div>
          <div className="stack" style={{ marginTop: 10 }}>
            {data.archived.map((p) => (
              <div key={`archived-${p.ticket}`} className="row">
                <div>
                  <strong>{p.canonical}</strong>{' '}
                  <span className="tiny faint">
                    {p.direction} {p.lots} lots @ {p.entry} · ticket{' '}
                    {p.ticket} · {p.state} · SL {p.stop_loss} · TP{' '}
                    {p.take_profit} · mark {money(p.profit, true)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {clean && dirty && (
        <div className="card">
          <div className="tiny faint">
            What counts as a result, and what does not. Nothing is deleted
            — every record is still in the ledger below.
          </div>
          <div className="stats" style={{ marginTop: 8 }}>
            <Stat
              label="Believable trades"
              value={clean.count}
              note={`of ${figures.counts.closed_total} closed`}
            />
            <Stat
              label="Win rate"
              value={clean.win_rate == null ? '—' : `${clean.win_rate}%`}
              note={`${clean.wins}W / ${clean.losses}L`}
            />
            <Stat
              label="Expectancy"
              value={
                clean.expectancy_r == null ? '—' : `${clean.expectancy_r}R`
              }
              tone={
                clean.expectancy_r > 0
                  ? 'up'
                  : clean.expectancy_r < 0
                    ? 'down'
                    : ''
              }
            />
            <Stat
              label="Net"
              value={money(clean.net_profit, true)}
              tone={clean.net_profit > 0 ? 'up' : clean.net_profit < 0 ? 'down' : ''}
            />
          </div>
          <div className="tiny faint" style={{ marginTop: 10 }}>
            If the {figures.counts.untrusted} unverified record
            {figures.counts.untrusted === 1 ? ' is' : 's are'} counted, the
            same figures read {dirty.count} trades, {dirty.win_rate}% win
            rate, {dirty.expectancy_r}R expectancy and{' '}
            {money(dirty.net_profit, true)} net. That is the number this
            screen used to show.{' '}
            {figures.outlier_tickets?.length
              ? `Tickets ${figures.outlier_tickets.join(', ')} carry an exit price ~35 points from entry at R near 6 on a 1.5R target — a close resolved to the wrong position.`
              : ''}
          </div>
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
                    SL {num(p.stop_loss, 2)} (backstop) · TP {num(p.take_profit, 2)} (backstop) ·{' '}
                    {p.profit_pips ?? 0} pips
                    {p.r_multiple != null && ` · ${p.r_multiple}R`}
                  </span>
                  {p.exit_plan ? (
                    <span className="tiny faint">Exit plan: {p.exit_plan}</span>
                  ) : null}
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
                    <td className="text faint">
                      {p.exit_summary || p.close_reason}
                      {p.exit_summary ? (
                        <span className="tiny faint"> — raw: {p.close_reason}</span>
                      ) : null}
                    </td>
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