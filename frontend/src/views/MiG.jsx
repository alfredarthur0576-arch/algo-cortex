import React, { useState, useEffect, useRef } from 'react';
import { api } from '../api.js';
import { usePoll } from '../hooks.jsx';
import MiGHead from '../components/MiGHead.jsx';

/**
 * MiG - the front door.
 *
 * Two things on this screen: what the engine says it is doing (read-only,
 * polled) and a chat that can only answer from that same snapshot.
 *
 * The chat has three actions: pause entries, resume entries, and placing
 * a manual order by short form ('sell gold', 'buy btc 0.01', or explicit
 * stop/target). None happens on the message that asks for it. The server
 * issues a one-shot token with an expiry; this screen sends it back only
 * when you press the confirm button (or type `confirm <token>`, or a bare
 * 'yes' when only one proposal is pending). The confirm button counts
 * down to its expiry and greys out when the time runs out. Every other
 * request - closing a trade by chat, a risk change, an MT5 routing
 * change, a backtest - comes back as a refusal naming the exact reason
 * and the fix, and the UI prints it rather than pretending the request
 * was understood.
 *
 * No AI is involved. The replies are produced by `mig/chat.py` from the
 * status snapshot, which is why this view works with the network on but
 * nothing else: it has no key, no model, and no file access.
 */

const INTRO = {
  role: 'mig',
  text:
    "I'm MiG. Here's what I can do: tell you what the engines are doing " +
    "('status'); summarise the session ('report'); pause or resume " +
    "entries; and place a manual order by short form — 'sell gold', " +
    "'buy btc 0.01', or 'sell 0.01 XAUUSD stop 3720 target 3650'. Every " +
    "action needs a confirm step: I issue a one-time code (valid 2 " +
    'minutes), and you reply \'yes\' when only one proposal is pending, ' +
    "or 'confirm <code>'. If no stop is given I propose one from H1 ATR " +
    'and show the risk first. Manual orders pass the same gates as the ' +
    'dashboard panel. From this chat I cannot close a position or ' +
    'change risk, gates or settings — refusals always say why, and how ' +
    'to fix it.',
};

function Bubble({ message, onConfirm, busy }) {
  const isMiG = message.role === 'mig';
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [clicked, setClicked] = useState(false);

  const pendingProposal = Boolean(
    message.requires_confirmation && message.token && !clicked
  );
  const expiresAtMs = message.expires_at ? message.expires_at * 1000 : null;
  const remainingMs = expiresAtMs ? expiresAtMs - nowMs : null;
  const expired = pendingProposal && remainingMs !== null && remainingMs <= 0;

  useEffect(() => {
    if (!pendingProposal || !expiresAtMs) return undefined;
    const timer = setInterval(() => setNowMs(Date.now()), 500);
    return () => clearInterval(timer);
  }, [pendingProposal, expiresAtMs]);

  const confirmLabel =
    message.action === 'manual_order'
      ? 'Confirm manual order'
      : message.action === 'resume_entries'
        ? 'Confirm resume entries'
        : message.action === 'pause_entries'
          ? 'Confirm pause entries'
          : 'Confirm';

  const secondsLeft =
    remainingMs !== null ? Math.max(0, Math.ceil(remainingMs / 1000)) : null;

  return (
    <div className={`mig-msg ${isMiG ? 'mig' : 'operator'}`}>
      <div className={`mig-bubble${message.refused ? ' refused' : ''}`}>
        {message.text}
      </div>

      {pendingProposal ? (
        <button
          type="button"
          className={`btn danger mig-confirm${expired ? ' expired' : ''}`}
          disabled={busy || expired}
          title={
            expired
              ? 'This proposal has expired. Ask MiG again for a fresh one.'
              : 'One-time confirmation. Expires when the countdown ends.'
          }
          onClick={() => {
            setClicked(true);
            onConfirm(message.token);
          }}
        >
          {expired
            ? 'Expired — ask MiG again'
            : `${confirmLabel}${secondsLeft !== null ? ` (${secondsLeft}s left)` : ''}`}
        </button>
      ) : null}

      {message.blocking_rule && message.refused ? (
        <div className="mig-note">
          Blocking rule: <code>{message.blocking_rule}</code>
        </div>
      ) : null}
    </div>
  );
}

export default function MiG() {
  // One poll feeds both the head and the strip. The heartbeat comes from
  // the server already derived from the scanner's last-scan timestamp -
  // this screen never computes the state itself, so the face cannot
  // disagree with the API about whether the engine is alive.
  const live = usePoll(api.migHeartbeat, 5000, []);
  const [messages, setMessages] = useState([INTRO]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const endRef = useRef(null);

  const heartbeat = live.data?.heartbeat || null;
  const snapshot =
    live.data?.status && !live.data.error ? live.data.status : null;

  // Two engines, labelled separately. The paper autopilot being off is
  // the NORMAL state while the MT5 demo route is armed (the route owns
  // trading then), so the strip must never collapse both into one word
  // like "paused". Paper fields come from the snapshot's paper broker /
  // autopilot; route fields from its mt5_route block (route ledger +
  // selector demo proof). `can_reach_broker` is deliberately not shown:
  // it means "may reach a LIVE account" and is always false on demo.
  const route = snapshot?.mt5_route || {};
  const paper = snapshot?.paper_engine || null;
  const lastSignals = route.last_signals || snapshot?.decisions || {};
  const lastSignalText = (() => {
    const parts = Object.entries(lastSignals)
      .filter(([, row]) => row && (row.decision || row.blocking_rule))
      .map(([sym, row]) =>
        `${sym.replace('USD', '')} ${row.decision || '?'}${row.blocking_rule ? ` (${row.blocking_rule})` : ''}`);
    return parts.length ? parts.join(' · ') : '—';
  })();
  const lastSignalTitle = Object.entries(lastSignals)
    .map(([sym, row]) => `${sym}: ${row?.reason || row?.decision || 'no decision yet'}`)
    .join('\n');
  const strategyText = (() => {
    const names = [...new Set(Object.values(route.strategies || {}).filter(Boolean))];
    return names.length ? names.join(' / ') : '—';
  })();

  useEffect(() => {
    if (endRef.current?.scrollIntoView) {
      endRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [messages, busy]);

  async function send(text) {
    const message = String(text || '').trim();

    if (!message || busy) return;

    setBusy(true);
    setError(null);
    setMessages((prev) => [...prev, { role: 'operator', text: message }]);
    setDraft('');

    try {
      const reply = await api.migChat(message);

      if (reply && reply.error) {
        setError(reply.error);
        setMessages((prev) => [
          ...prev,
          { role: 'mig', text: `I could not reach the engine: ${reply.error}` },
        ]);
        return;
      }

      setMessages((prev) => [
        ...prev,
        {
          role: 'mig',
          text: reply?.say || 'I have no answer for that.',
          refused: Boolean(reply?.refused),
          requires_confirmation: Boolean(reply?.requires_confirmation),
          token: reply?.token || null,
          expires_at: reply?.expires_at || null,
          expires_in_seconds: reply?.expires_in_seconds || null,
          action: reply?.action || null,
          blocking_rule: reply?.blocking_rule || null,
        },
      ]);

      // A confirmation changes the entries switch. Re-read it from the
      // engine rather than from the reply, so the strip shows what
      // actually happened.
      if (reply && reply.entries_enabled !== undefined) {
        live.reload?.();
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  const confirm = (token) => send(`confirm ${token}`);

  return (
    <div className="mig-page">
      <div className="mig-panel">
        <div className="mig-panel-head">
          <MiGHead heartbeat={heartbeat} />

          <div className="mig-engine-blocks">
            <section className="mig-engine-block" aria-label="MT5 demo route">
              <h3>MT5 Demo Route</h3>
              <div className="mig-stats">
                <div>
                  <span className="label">Route</span>
                  <strong className={route.armed ? 'up' : 'down'}>
                    {snapshot ? (route.armed ? 'ARMED' : 'OFF') : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Send-ready</span>
                  <strong
                    className={route.send_ready ? 'up' : 'down'}
                    title={route.send_reason || ''}
                  >
                    {snapshot
                      ? route.send_ready
                        ? 'READY (demo)'
                        : `BLOCKED${route.send_reason_short ? ` — ${route.send_reason_short}` : ''}`
                      : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Strategy</span>
                  <strong
                    title={`${route.strategy_tag || ''} · logic ${route.live_logic_version || snapshot?.live_logic_version || ''}`.trim()}
                  >
                    {snapshot ? strategyText : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Last signal</span>
                  <strong title={lastSignalTitle || undefined}>
                    {snapshot ? lastSignalText : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Open positions (MT5)</span>
                  <strong>
                    {snapshot
                      ? (route.open_positions ?? '—')
                      : '—'}
                  </strong>
                </div>
              </div>
              {snapshot ? (
                <p className="mig-engine-note">
                  {route.active_entry_source?.label
                    ? `Active entry source: ${route.active_entry_source.label} · `
                    : ''}
                  {route.live_logic_version || snapshot.live_logic_version
                    ? `logic ${route.live_logic_version || snapshot.live_logic_version} · `
                    : ''}
                  demo account only; every order carries a broker stop.
                </p>
              ) : null}
            </section>

            <section className="mig-engine-block" aria-label="Paper engine">
              <h3>Paper Engine</h3>
              <div className="mig-stats">
                <div>
                  <span className="label">State</span>
                  <strong>
                    {snapshot ? (paper?.state ?? snapshot.state ?? '—') : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Entries</span>
                  <strong
                    className={
                      (paper?.entries_enabled ?? snapshot?.entries_enabled) === false
                        ? 'down'
                        : 'up'
                    }
                  >
                    {snapshot
                      ? (paper?.entries_enabled ?? snapshot.entries_enabled)
                        ? 'ON'
                        : 'OFF'
                      : '—'}
                  </strong>
                </div>
                <div>
                  <span className="label">Positions</span>
                  <strong>
                    {snapshot
                      ? (paper?.open_positions ?? snapshot.open_count ?? '—')
                      : '—'}
                  </strong>
                </div>
              </div>
              <p className="mig-engine-note">
                Simulator book only. Paper entries OFF while the MT5
                route above is armed is normal — the route owns trading.
              </p>
            </section>
          </div>
        </div>

        <div className="mig-chat" aria-live="polite">
          {messages.map((message, index) => (
            <Bubble
              key={`${index}-${message.token || ''}`}
              message={message}
              onConfirm={confirm}
              busy={busy}
            />
          ))}

          {busy ? <div className="mig-thinking">MiG is reading the engine…</div> : null}

          <div ref={endRef} />
        </div>

        {error ? <div className="mig-error">{error}</div> : null}

        <form
          className="mig-compose"
          onSubmit={(event) => {
            event.preventDefault();
            send(draft);
          }}
        >
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Ask 'status', 'sell gold', or 'pause entries'"
            aria-label="Message MiG"
            disabled={busy}
          />
          <button type="submit" className="btn primary" disabled={busy || !draft.trim()}>
            Send
          </button>
        </form>

        <p className="mig-footnote">
          Rule-based and offline. MiG answers only from the engine's
          read-only status, never from the account files directly. The
          actions are pause entries, resume entries, and manual orders —
          each confirmed and logged. Manual orders go through the same
          gates as the dashboard manual panel.
        </p>
      </div>
    </div>
  );
}
