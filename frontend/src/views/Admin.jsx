import React from 'react';
import { api, num } from '../api.js';
import { useFetch } from '../hooks.jsx';
import { Panel, Loading, Empty, Badge, Gate } from '../components/ui.jsx';

/**
 * Admin.
 *
 * Diagnostics and, most importantly, the symbol resolution table.
 * This is where a broker that names things unusually becomes
 * visible instead of looking like a bot that silently found nothing.
 */
export default function Admin() {
  const { data, loading } = useFetch(api.admin, []);

  if (loading) return <Loading />;
  if (!data) return <Empty>Could not load diagnostics.</Empty>;

  const providers = data.providers?.providers || {};
  const assignment = data.providers?.assignment || {};

  return (
    <div className="stack">
      <div className="two-col">
        <Panel title="Connection">
          <div className="col">
            <div className="kv">
              <span className="k">Application</span>
              <span className="v">
                {data.app} v{data.version}
              </span>
            </div>
            <div className="kv">
              <span className="k">Data source</span>
              <span className="v">
                {data.account?.broker || 'Paper'}
                {data.providers?.mode === 'AUTO' && (
                  <Badge kind="menu"> auto </Badge>
                )}
              </span>
            </div>
            <div className="kv">
              <span className="k">Provider mode</span>
              <span className="v">{data.providers?.mode}</span>
            </div>
            <div className="kv">
              <span className="k">Instruments resolved</span>
              <span className="v">
                {data.providers?.resolved_count}/{data.providers?.total}
              </span>
            </div>
            <div className="kv">
              <span className="k">Patterns known</span>
              <span className="v">{data.patterns_known}</span>
            </div>
            <div className="kv">
              <span className="k">Frontend built</span>
              <span className="v">{data.frontend_built ? 'yes' : 'no'}</span>
            </div>
            <div className="kv">
              <span className="k">Python</span>
              <span className="v">{data.python?.version}</span>
            </div>
            <div className="kv">
              <span className="k">Database</span>
              <span className="v tiny">{data.database_path}</span>
            </div>
          </div>
        </Panel>

        <Panel title="Data Providers">
          <div className="col">
            {Object.values(providers).map((p) => (
              <div className="item" key={p.name}>
                <div className="item-main">
                  <span className="item-title">
                    {p.label}
                    {p.realtime && <Badge kind="pos">real-time</Badge>}
                    {!p.requires_auth && <Badge kind="menu">no key</Badge>}
                  </span>
                  <span className="tiny faint">{p.note}</span>
                  {p.last_error && (
                    <span className="tiny down">{p.last_error}</span>
                  )}
                </div>
                <div className="item-side">
                  <Badge kind={p.available ? 'pos' : 'neg'}>
                    {p.available ? 'available' : 'unavailable'}
                  </Badge>
                </div>
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <Panel
        title="Symbol Resolution"
        subtitle="Which provider serves each instrument, and why."
      >
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Instrument</th>
                <th>Group</th>
                <th>Provider</th>
                <th>Real-time</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(assignment).map(([canonical, info]) => (
                <tr key={canonical}>
                  <td className="text">{canonical}</td>
                  <td className="text faint">{info.label}</td>
                  <td>{info.provider}</td>
                  <td className={info.realtime ? 'up' : 'faint'}>
                    {info.realtime ? 'yes' : 'delayed'}
                  </td>
                  <td className="text faint">{info.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {(data.providers?.unresolved || []).length > 0 && (
          <>
            <h3 style={{ margin: '14px 0 8px' }}>Not resolved</h3>
            <div className="list">
              {data.providers.unresolved.map((u) => (
                <div className="item" key={u.canonical}>
                  <div className="item-main">
                    <span className="item-title">{u.label}</span>
                    <span className="tiny faint">{u.reason}</span>
                  </div>
                  <Badge kind="neg">unresolved</Badge>
                </div>
              ))}
            </div>
          </>
        )}
      </Panel>

      <div className="two-col">
        <Panel title="Risk Governor">
          {(data.governor?.checks || []).length ? (
            <div className="col">
              {data.governor.checks.map((c, i) => (
                <Gate key={i} name={c.name} pass={c.pass} detail={c.detail} />
              ))}
            </div>
          ) : (
            <Empty>No governor data.</Empty>
          )}
        </Panel>

        <Panel title="Storage">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Table</th>
                  <th className="right">Rows</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(data.database || {}).map(([k, v]) => (
                  <tr key={k}>
                    <td className="text">{k}</td>
                    <td className="right">{v}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        {/* ---- AI provider ---- */}
        <Panel
          title="AI provider"
          subtitle="Which model answers, and what is configured."
        >
          {data.ai ? (
            <>
              <div className="stats" style={{ marginBottom: 12 }}>
                <Stat
                  label="Primary"
                  value={String(data.ai.primary || '—').toUpperCase()}
                  tone={
                    data.ai.openrouter?.configured ? 'pos' : 'warnc'
                  }
                  note="answers first"
                />

                <Stat
                  label="Fallback"
                  value={
                    data.ai.fallback_enabled
                      ? String(
                          data.ai.openrouter?.configured
                            ? 'gemini'
                            : data.ai.gemini?.configured
                              ? 'openrouter'
                              : 'none',
                        ).toUpperCase()
                      : 'OFF'
                  }
                  note="used only on failure"
                />

                <Stat
                  label="Model"
                  value={data.ai.openrouter?.model || '—'}
                  note={
                    data.ai.openrouter?.reasoning_effort
                      ? `reasoning: ${data.ai.openrouter.reasoning_effort}`
                      : 'no reasoning channel'
                  }
                />

                <Stat
                  label="Output budget"
                  value={data.ai.max_output_tokens ?? '—'}
                  note="tokens, incl. reasoning"
                />
              </div>

              <div className="kv-grid" style={{ marginBottom: 12 }}>
                <div className="kv">
                  <span className="k">OpenRouter key</span>
                  <span className="v">
                    {data.ai.openrouter?.configured
                      ? 'configured'
                      : 'missing'}
                  </span>
                </div>

                <div className="kv">
                  <span className="k">Base URL</span>
                  <span className="v tiny mono">
                    {data.ai.openrouter?.base_url || '—'}
                  </span>
                </div>

                <div className="kv">
                  <span className="k">JSON mode</span>
                  <span className="v">
                    {data.ai.openrouter?.json_mode ? 'on' : 'off'}
                  </span>
                </div>

                <div className="kv">
                  <span className="k">Gemini key</span>
                  <span className="v">
                    {data.ai.gemini?.configured ? 'configured' : 'missing'}
                  </span>
                </div>

                <div className="kv">
                  <span className="k">Min gap</span>
                  <span className="v">
                    {data.ai.min_seconds_between_calls}s
                  </span>
                </div>

                <div className="kv">
                  <span className="k">Veto weight</span>
                  <span className="v">{data.ai.veto_weight}</span>
                </div>
              </div>

              {data.ai.note && (
                <div className="notice">{data.ai.note}</div>
              )}

              {!data.ai.openrouter?.configured &&
                !data.ai.gemini?.configured && (
                  <div className="notice warn" style={{ marginTop: 10 }}>
                    No AI provider is configured. The bot trades
                    without one; every AI panel will report
                    UNAVAILABLE rather than failing.
                  </div>
                )}
            </>
          ) : (
            <Empty>No AI configuration reported.</Empty>
          )}
        </Panel>
      </div>
    </div>
  );
}