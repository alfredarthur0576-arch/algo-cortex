import React from 'react';
import { api } from '../api.js';
import { usePoll } from '../hooks.jsx';
import { Panel, Empty, Loading, Badge, Stat } from '../components/ui.jsx';

/**
 * Signal feed.
 *
 * A read-only view of the alert-only candlestick observer. Nothing on
 * this screen is an order, a suggestion or an instruction. The hit
 * rate is what the logged follow-through measured, not proof of an
 * edge, and the panel says so rather than implying otherwise.
 */

const HORIZONS = [4, 8, 16];

function hit(value) {
  if (value === null || value === undefined) return '—';
  return `${Number(value).toFixed(1)}%`;
}

function n(value) {
  if (!value) return '0';
  return String(value);
}

function when(iso) {
  if (!iso) return '—';
  const seconds = Math.floor(Date.now() / 1000 - Date.parse(iso) / 1000);

  if (Number.isNaN(seconds)) return '—';
  if (seconds < 60) return `${Math.max(0, seconds)}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

function tierKind(tier) {
  if (tier === 'Strong') return 'bull';
  if (tier === 'Watch') return 'warn';
  return 'neutral';
}

function dirKind(direction) {
  if (direction === 'BULL') return 'bull';
  if (direction === 'BEAR') return 'bear';
  return 'neutral';
}

function Matrix({ matrix, patterns }) {
  const timeframes = [...new Set(matrix.map((row) => row.timeframe))];

  if (!matrix.length) {
    return <Empty>No events logged yet.</Empty>;
  }

  return (
    <div className="stack">
      {patterns.map((pattern) => {
        const rows = matrix.filter((row) => row.pattern === pattern);

        if (!rows.length) return null;

        return (
          <div key={pattern}>
            <h3 style={{ margin: '10px 0 6px', textTransform: 'capitalize' }}>
              {pattern.replace(/_/g, ' ')}
            </h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>TF</th>
                    <th>N</th>
                    {HORIZONS.map((h) => (
                      <th key={h}>{h} bars</th>
                    ))}
                    <th>ATR @16</th>
                  </tr>
                </thead>
                <tbody>
                  {timeframes.map((timeframe) => {
                    const row =
                      rows.find((r) => r.timeframe === timeframe) || {};

                    return (
                      <tr key={timeframe}>
                        <td className="text">{timeframe}</td>
                        <td>{n(row.n16 ?? row.n4)}</td>
                        {HORIZONS.map((h) => (
                          <td
                            key={h}
                            className={
                              (row[`hit${h}`] ?? 0) >= 55
                                ? 'up'
                                : (row[`hit${h}`] ?? 0) < 45
                                  ? 'down'
                                  : ''
                            }
                          >
                            {hit(row[`hit${h}`])}
                          </td>
                        ))}
                        <td className="faint">{row.matr16 ?? '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}
    </div>
  );
}

export default function SignalFeed() {
  const { data, loading } = usePoll(api.signalFeed, 15000, []);

  if (loading && !data) return <Loading />;

  const events = data?.events || [];
  const stats = data?.stats || {};
  const status = data?.status || {};
  const limits = data?.limits || {};
  const counts = stats.counts || {};
  const patterns = data?.patterns || [];
  const telegram = status.telegram || {};

  return (
    <div className="stack">
      <Panel
        title="Signal Feed"
        subtitle={data?.note || 'Alert-only candlestick observer.'}
        action={
          <div className="row">
            <Badge kind={status.running ? 'pos' : 'neutral'}>
              {status.running ? 'observer on' : 'observer idle'}
            </Badge>
            <Badge kind={telegram.configured ? 'pos' : 'warn'}>
              {telegram.configured ? 'telegram ready' : 'telegram unconfigured'}
            </Badge>
          </div>
        }
      >
        <div className="stats">
          <Stat label="Events" value={n(counts.events)} note="logged" />
          <Stat
            label="Strong"
            value={n(counts.strong)}
            note="context label, not proven"
          />
          <Stat label="Watch" value={n(counts.watch)} />
          <Stat label="Info" value={n(counts.info)} />
          <Stat
            label="Alerts sent"
            value={`${n(counts.alerts_sent)} / ${n(limits.daily_alert_cap)}`}
            note="Total sent / daily cap"
            accent
          />
          <Stat
            label="Last pass"
            value={when(status.last_run_iso)}
            note={status.last_error || 'no errors'}
          />
        </div>
      </Panel>

      <Panel
        title="Hit rate by pattern and timeframe"
        subtitle="Measured from logged follow-through. Not proof of an edge."
      >
        <Matrix matrix={stats.matrix || []} patterns={patterns} />
      </Panel>

      <Panel
        title="Recent events"
        subtitle="Every pattern is logged on M5, M15, H1 and H4. Only Strong M15/H1/H4 may alert."
      >
        {events.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>TF</th>
                  <th>Pattern</th>
                  <th>Dir</th>
                  <th>Tier</th>
                  <th>Session</th>
                  <th>Alert</th>
                  <th>4</th>
                  <th>8</th>
                  <th>16</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => {
                  const alert = event.alert || {};
                  const context = event.context || {};
                  const outcomes = event.outcomes || {};

                  return (
                    <tr key={event.event_id}>
                      <td className="faint">{when(event.close_time)}</td>
                      <td className="text">{event.timeframe}</td>
                      <td className="text">
                        {(event.pattern || '').replace(/_/g, ' ')}
                      </td>
                      <td>
                        <Badge kind={dirKind(event.direction)}>
                          {event.direction}
                        </Badge>
                      </td>
                      <td>
                        <Badge kind={tierKind(event.tier)}>{event.tier}</Badge>
                      </td>
                      <td className="text faint">
                        {context.session || '—'}
                      </td>
                      <td className="text faint">
                        {alert.sent ? 'sent' : alert.reason || '—'}
                      </td>
                      {HORIZONS.map((h) => {
                        const outcome = outcomes[String(h)];
                        return (
                          <td
                            key={h}
                            className={
                              outcome?.hit === true
                                ? 'up'
                                : outcome?.hit === false
                                  ? 'down'
                                  : 'faint'
                            }
                          >
                            {outcome
                              ? outcome.hit === null
                                ? outcome.up
                                  ? '↑'
                                  : '↓'
                                : outcome.hit
                                  ? 'hit'
                                  : 'miss'
                              : '·'}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>
            No events yet. The observer writes a line for each closed candle
            that forms a pattern.
          </Empty>
        )}
      </Panel>
    </div>
  );
}
