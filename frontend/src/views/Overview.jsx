import React from 'react';
import { api, num, money, ago, biasClass } from '../api.js';
import { usePoll } from '../hooks.jsx';
import {
  Panel, Stat, Badge, Bar, Empty, Loading,
  SignalRow, BiasBadge,
} from '../components/ui.jsx';

export default function Overview({ onSelect, account, reload }) {
  const { data, loading } = usePoll(api.overview, 6000, []);
  const perf = data?.performance || {};
  const positions = data?.positions || [];
  const signals = data?.signals || [];

  const net = perf.net_profit ?? 0;
  const totalTrades = perf.total_trades ?? 0;

  if (loading && !data) return <Loading />;

  return (
    <div className="stack">
      {/* Account block, grouped as one panel rather than loose
          tiles so it reads as a single financial statement. */}
      <Panel
        title="Account Information"
        subtitle={
          data?.account?.is_demo
            ? 'Simulated account trading real market data.'
            : undefined
        }
      >
        <div className="stats">
          <Stat
            label="Account"
            value={data?.account?.account || '—'}
            note={data?.account?.broker || ''}
            tone={data?.account?.is_demo ? 'up' : 'down'}
          />
          <Stat label="Paper balance" value={num(data?.account?.balance)} />
          <Stat label="Paper equity" value={num(data?.account?.equity)} />
          <Stat label="Paper free margin" value={num(data?.account?.free_margin)} />
          <Stat
            label="Paper unrealised P/L"
            value={money(data?.account?.floating_profit, true)}
            tone={
              data?.account?.floating_profit > 0
                ? 'up'
                : data?.account?.floating_profit < 0
                ? 'down'
                : ''
            }
          />
        </div>
      </Panel>

      {/* Performance row. Total Profit and Win Performance are
          separate from Win Rate on purpose: a high win rate with
          poor profit factor is a losing system. */}
      <div className="stats">
        <Stat label="Total Trades" value={totalTrades} note={`${positions.length} open now`} />
        <Stat label="Win Rate" value={totalTrades ? `${perf.win_rate}%` : '—'} />
        <Stat
          label="Win Performance"
          value={totalTrades ? `${perf.wins}W / ${perf.losses}L` : '—'}
          note={totalTrades ? 'wins and losses' : 'no closed trades'}
        />
        <Stat
          label="Total Profit (paper)"
          value={money(net, true)}
          tone={net > 0 ? 'up' : net < 0 ? 'down' : ''}
          note={perf.gross_profit ? `gross ${num(perf.gross_profit)} / ${num(perf.gross_loss)}` : ''}
        />
        <Stat
          label="Paper return"
          value={
            data?.account?.starting_balance
              ? `${num(((data.account.total_profit ?? net) / data.account.starting_balance) * 100, 2)}%`
              : '—'
          }
          note="of paper starting balance"
        />
        <Stat label="Total Pips" value={perf.total_pips ?? '—'} />
        <Stat
          label="Profit Factor"
          value={perf.profit_factor ?? '—'}
          tone={perf.profit_factor > 1 ? 'up' : perf.profit_factor ? 'down' : ''}
          note={totalTrades ? `expectancy ${money(perf.expectancy)}` : ''}
        />
      </div>

      <div className="two-col">
        <div className="stack">
          <Panel
            title="Active Signals"
            subtitle="Every signal this scan, taken or not, with its reason."
          >
            {signals.length ? (
              <div className="list tall">
                {signals.map((s, i) => (
                  <SignalRow key={`${s.canonical}-${i}`} signal={s} onClick={() => onSelect(s.canonical)} />
                ))}
              </div>
            ) : (
              <Empty>
                No signals yet. Run a scan from Bot Control, or wait for the
                scanner.
              </Empty>
            )}
          </Panel>
        </div>

        <div className="stack">
          <Panel title="Scanner" subtitle="Background market pass.">
            <div className="kv-grid">
              <Stat
                label="Status"
                value={data?.scanner?.running ? 'Running' : 'Stopped'}
                tone={data?.scanner?.running ? 'up' : 'warnc'}
              />
              <Stat label="Passes" value={data?.scanner?.scan_count ?? 0} />
              <Stat label="Last pass" value={ago(data?.scanner?.last_scan)} />
              <Stat label="Duration" value={`${data?.scanner?.duration ?? '—'}s`} />
              <Stat label="Interval" value={`${data?.scanner?.interval ?? '—'}s`} />
              <Stat label="Scanned" value={data?.scanner?.instruments_scanned ?? 0} />
            </div>
            {data?.scanner?.last_error && (
              <div className="notice err">
                {data.scanner.last_error.message}
              </div>
            )}
          </Panel>

          <Panel title="Storage">
            <table>
              <thead>
                <tr>
                  <th>Table</th>
                  <th className="right">Rows</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(data?.database || {}).map(([k, v]) => (
                  <tr key={k}>
                    <td className="text">{k}</td>
                    <td className="right">{v}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>

          {positions.length > 0 && (
            <Panel title="Open Positions">
              <div className="list">
                {positions.slice(0, 6).map((p) => (
                  <div className="item" key={p.ticket}>
                    <div className="item-main">
                      <span className="item-title">
                        {p.label || p.canonical}
                        <Badge kind={p.direction === 'BUY' ? 'bull' : 'bear'}>
                          {p.direction}
                        </Badge>
                      </span>
                      <span className="item-sub">
                        {p.lots} lots @ {num(p.entry, 2)} · {p.profit_pips ?? 0} pips
                      </span>
                    </div>
                    <div className="item-side">
                      <span
                        className={`price ${p.profit > 0 ? 'up' : p.profit < 0 ? 'down' : ''}`}
                      >
                        {money(p.profit, true)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}