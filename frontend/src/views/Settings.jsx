import React from 'react';
import { api } from '../api.js';
import { useFetch } from '../hooks.jsx';
import { Panel, Loading, Empty, Badge } from '../components/ui.jsx';

/**
 * Settings.
 *
 * Read-only. Every value lives in config.py on the Python side, and
 * editing it here would create two sources of truth for the same
 * setting.
 */
export default function Settings() {
  const { data, loading } = useFetch(api.settings, []);
  const theme = useFetch(api.theme, []);

  if (loading) return <Loading />;

  if (!data) return <Empty>Could not load settings.</Empty>;

  const Group = ({ title, rows }) => (
    <div className="panel">
      <h2 style={{ marginBottom: 10 }}>{title}</h2>
      {rows.map(([k, v]) => (
        <div className="kv" key={k}>
          <span className="k">{k}</span>
          <span className="v">{String(v)}</span>
        </div>
      ))}
    </div>
  );

  return (
    <div className="stack">
      <Panel
        title="Settings"
        subtitle="Read-only. Edit config.py to change anything, then restart."
      >
        <div
          className="two-col"
          style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))' }}
        >
          <Group
            title="Account"
            rows={[
              ['Mode', data.account_mode],
              ['Trading enabled', data.trading_enabled ? 'yes' : 'no'],
              ['Dry run', data.dry_run ? 'ON' : 'off'],
              ['Live permitted', data.allow_live_account ? 'yes' : 'no'],
              ['Provider mode', data.provider_mode],
            ]}
          />

          <Group
            title="Risk"
            rows={[
              ['Per trade', `${data.risk.risk_per_trade_percent}%`],
              ['Daily loss limit', `${data.risk.max_daily_loss_percent}%`],
              ['Consecutive loss limit', data.risk.max_consecutive_losses],
              ['Max positions', data.risk.max_open_positions],
              ['Min reward:risk', data.risk.min_reward_risk],
              ['Min signal score', data.risk.min_signal_score],
            ]}
          />

          <Group
            title="Filters"
            rows={[
              ...Object.entries(data.filters.max_spread_pips).map(
                ([k, v]) => [`Max spread (${k})`, `${v} pips`]
              ),
              ['Min minutes to close', data.filters.min_minutes_to_close],
              ['Cooldown', `${data.filters.cooldown_minutes} min`],
            ]}
          />

          <Group
            title="Paper account"
            rows={[
              ['Starting balance', data.paper.starting_balance],
              ['Currency', data.paper.currency],
              ['Slippage', `${data.paper.slippage_pips} pips`],
            ]}
          />

          <Group
            title="Scanner"
            rows={[
              ['Interval', `${data.scanner.interval}s`],
              ['Timeframes', data.scanner.timeframes.join(', ')],
              ...Object.entries(data.scanner.roles).map(([k, v]) => [
                `${k} timeframe`,
                v,
              ]),
            ]}
          />

          <Group
            title="AI"
            rows={[
              ['Enabled', data.ai.enabled ? 'yes' : 'no'],
              ['Model', data.ai.model],
              [
                'API key',
                data.ai.key_configured ? 'configured' : (
                  <span className="warnc">not set</span>
                ),
              ],
              ['Veto weight', data.ai.veto_weight],
              ['Mode', data.ai.mode],
            ]}
          />
        </div>
      </Panel>

      {theme.data?.theme && (
        <Panel title="Theme" subtitle="The palette, served from config.THEME.">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Token</th>
                  <th>Value</th>
                  <th>Swatch</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(theme.data.theme).map(([k, v]) => (
                  <tr key={k}>
                    <td className="text">{k}</td>
                    <td>{v}</td>
                    <td>
                      <span
                        style={{
                          display: 'inline-block',
                          width: 28,
                          height: 14,
                          background: v,
                          borderRadius: 3,
                          border: '1px solid var(--border)',
                        }}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </div>
  );
}