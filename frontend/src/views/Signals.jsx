import React, { useState } from 'react';
import { api, num, ago } from '../api.js';
import { usePoll } from '../hooks.jsx';
import { Panel, Empty, Loading, SignalRow, Badge } from '../components/ui.jsx';

/**
 * Signals.

 * Every signal with its reason. The point is that a WAIT states
 * which gate blocked it, so a screen full of silence never leaves
 * you wondering whether the bot is broken or genuinely has nothing
 * to say.
 */
export default function Signals({ onSelect, toast, reload }) {
  const { data, loading, reload: reloadSignals } = usePoll(api.signals, 6000, []);
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState(false);

  const signals = (data?.signals || []).filter((s) => {
    if (filter === 'all') return true;
    if (filter === 'SIGNAL') return s.decision === 'SIGNAL';
    return (s.execution_decision || '') === filter;
  });

  const history = data?.history || [];

  const runScan = async () => {
    setBusy(true);
    toast('Scanning…');

    try {
      const result = await api.scan();

      if (result.error) {
        toast(`Scan failed: ${result.error}`, 'err');
      } else {
        toast(
          `Scan done in ${result.duration}s. ${result.signals} signal(s) found, ${result.opened} opened.`,
          'ok'
        );
        reloadSignals();
        reload();
      }
    } finally {
      setBusy(false);
    }
  };

  if (loading && !data) return <Loading />;

  return (
    <Panel
      title="Signals"
      subtitle="Every signal the engine produced, with the reason it was or was not acted on."
      action={
        <div className="row">
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">All signals</option>
            <option value="SIGNAL">Actionable</option>
            <option value="OPENED">Opened</option>
            <option value="DRY_RUN">Dry run</option>
            <option value="DISARMED">Generated but disarmed</option>
            <option value="AI_VETOED">AI vetoed</option>
            <option value="BLOCKED">Blocked</option>
          </select>
          <button className="btn sm primary" onClick={runScan} disabled={busy}>
            {busy ? 'Scanning…' : 'Run scan now'}
          </button>
        </div>
      }
    >
      {signals.length ? (
        <div className="list tall">
          {signals.map((s, i) => (
            <SignalRow key={`${s.canonical}-${i}`} signal={s} onClick={() => onSelect(s.canonical)} />
          ))}
        </div>
      ) : (
        <Empty>
          No signals this scan. The threshold is {65} by default; the Monitor
          screen shows which gate is blocking.
        </Empty>
      )}

      {history.length > 0 && (
        <>
          <h3 style={{ margin: '16px 0 8px' }}>Logged history</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Instrument</th>
                  <th>Dir</th>
                  <th>Score</th>
                  <th>Decision</th>
                  <th>Patterns</th>
                  <th>AI</th>
                </tr>
              </thead>
              <tbody>
                {history.map((h) => (
                  <tr key={h.id}>
                    <td className="faint">{ago(h.timestamp)}</td>
                    <td className="text">{h.canonical}</td>
                    <td className={h.direction === 'BUY' ? 'bull' : 'bear'}>
                      {h.direction || '—'}
                    </td>
                    <td>{num(h.score, 0)}</td>
                    <td className="text">
                      {h.decision || '—'}
                      {h.was_taken ? ' ✓' : ''}
                    </td>
                    <td className="text faint">{h.pattern_names || '—'}</td>
                    <td className="text faint">{h.ai_verdict || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Panel>
  );
}