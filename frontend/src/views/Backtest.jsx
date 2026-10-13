import React, { useState } from 'react';
import { api, num, money } from '../api.js';
import { useFetch } from '../hooks.jsx';
import { Panel, Stat, Empty, Loading, Badge } from '../components/ui.jsx';

/**
 * Backtest.
 *
 * Runs the live signal chain over historical candles. The number it
 * produces describes the system you actually have, because there is
 * no second copy of the entry logic to drift out of sync.
 */
export default function Backtest({ toast }) {
  const list = useFetch(api.instruments, []);
  const [canonical, setCanonical] = useState('XAUUSD');
  const [timeframe, setTimeframe] = useState('H1');
  const [candles, setCandles] = useState(400);
  const [threshold, setThreshold] = useState('');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);

  const instruments = list.data?.instruments || [];

  const run = async () => {
    setBusy(true);
    setResult(null);

    try {
      const payload = {
        canonical,
        timeframe,
        candles: Number(candles),
      };

      if (threshold) payload.score_threshold = Number(threshold);

      const response = await api.backtest(payload);

      if (response.error) {
        toast(response.message || response.error, 'err');
        setResult({ error: response.message || response.error });
      } else {
        setResult(response);
        toast('Backtest complete.', 'ok');
      }
    } finally {
      setBusy(false);
    }
  };

  const perf = result?.performance;

  return (
    <div className="stack">
      <Panel
        title="Backtest"
        subtitle="Historical candles through the live engine. Pessimistic fills: when a candle contains both a stop and a target, the stop is assumed first."
      >
        <div className="toolbar">
          <select value={canonical} onChange={(e) => setCanonical(e.target.value)}>
            {instruments.map((i) => (
              <option key={i.canonical} value={i.canonical}>
                {i.label}
              </option>
            ))}
          </select>

          <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
            {['M15', 'M30', 'H1', 'H4', 'D1'].map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>

          <select value={candles} onChange={(e) => setCandles(Number(e.target.value))}>
            {[200, 300, 400, 600, 800, 1200].map((n) => (
              <option key={n} value={n}>
                {n} candles
              </option>
            ))}
          </select>

          <input
            type="number"
            placeholder="Score threshold"
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            style={{ width: 130 }}
          />

          <button className="btn primary" onClick={run} disabled={busy}>
            {busy ? 'Running…' : 'Run backtest'}
          </button>
        </div>

        {result?.error && <div className="notice err">{result.error}</div>}
      </Panel>

      {perf && (
        <>
          <div className="stats">
            <Stat
              label="Net Profit"
              value={money(perf.net_profit, true)}
              tone={perf.net_profit > 0 ? 'up' : 'down'}
              note={`balance ${num(result.final_balance)}`}
            />
            <Stat label="Trades" value={perf.total} note={`${result.signals_taken} signals`} />
            <Stat
              label="Win Rate"
              value={`${perf.win_rate}%`}
              note={`${perf.wins}W / ${perf.losses}L`}
            />
            <Stat
              label="Profit Factor"
              value={perf.profit_factor ?? '—'}
              tone={perf.profit_factor > 1 ? 'up' : perf.profit_factor ? 'down' : ''}
            />
            <Stat label="Expectancy" value={money(perf.expectancy)} />
            <Stat label="Max Drawdown" value={num(perf.max_drawdown)} tone="down" />
            <Stat label="Total Pips" value={num(perf.total_pips, 1)} />
            <Stat label="Duration" value={`${result.duration}s`} />
          </div>

          <Panel title="Where the money came from">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Exit reason</th>
                    <th>Count</th>
                    <th>Net</th>
                  </tr>
                </thead>
                <tbody>
                  {(perf.by_reason || []).map((r) => (
                    <tr key={r.reason}>
                      <td className="text">{r.reason}</td>
                      <td>{r.count}</td>
                      <td className={r.net > 0 ? 'up' : 'down'}>
                        {money(r.net, true)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          {result.trades?.length > 0 && (
            <Panel title="Trades">
              <div className="table-wrap tall" style={{ maxHeight: '50vh' }}>
                <table>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Dir</th>
                      <th>Lots</th>
                      <th>Entry</th>
                      <th>Exit</th>
                      <th>Pips</th>
                      <th>R</th>
                      <th>Profit</th>
                      <th>Reason</th>
                      <th>Patterns</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.trades.map((t, i) => (
                      <tr key={t.ticket}>
                        <td className="faint">{i + 1}</td>
                        <td className={t.direction === 'BUY' ? 'bull' : 'bear'}>
                          {t.direction}
                        </td>
                        <td>{t.lots}</td>
                        <td>{num(t.entry, 2)}</td>
                        <td>{num(t.current, 2)}</td>
                        <td>{num(t.profit_pips, 1)}</td>
                        <td>{t.r_multiple ?? '—'}</td>
                        <td className={t.profit > 0 ? 'up' : 'down'}>
                          {money(t.profit, true)}
                        </td>
                        <td className="text faint">{t.close_reason}</td>
                        <td className="text faint">
                          {(t.pattern_names || []).join(', ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}

          <div className="notice warn">
            A backtest is not a promise. It assumes the price path inside
            each candle, and it cannot know what the market would have done
            around news. Treat the profit factor and drawdown as more
            informative than the net figure.
          </div>
        </>
      )}

      {!result && !busy && (
        <Panel>
          <Empty>
            Choose an instrument and run a backtest. Results appear here.
          </Empty>
        </Panel>
      )}
    </div>
  );
}