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
 * The chat has exactly two actions, pause entries and resume entries, and
 * neither happens on the message that asks for it. The server issues a
 * one-shot token; this screen sends it back only when you press the
 * confirm button (or type `confirm <token>` yourself). Every other
 * request - an order, a risk change, MT5, a backtest - comes back as a
 * refusal with a reason, and the UI prints the refusal rather than
 * pretending the request was understood.
 *
 * No AI is involved. The replies are produced by `mig/chat.py` from the
 * status snapshot, which is why this view works with the network on but
 * nothing else: it has no key, no model, and no file access.
 */

const INTRO = {
  role: 'mig',
  text:
    "I'm MiG. I can tell you what the engine is doing ('status'), " +
    "summarise the session ('report'), and pause or resume entries - " +
    'each of those needs a confirmation. I can also take a manual order ' +
    "like 'sell gold', 'buy btc 0.01' or 'sell 0.01 XAUUSD stop 3720 " +
    "target 3650' — if no stop is given I propose one from H1 ATR and " +
    "show the risk; reply 'yes' to confirm when only one proposal is " +
    'pending, or confirm with the code. Same manual gates as the panel. ' +
    'I cannot close or force a trade, and I cannot change risk, gates or settings.',
};

function Bubble({ message, onConfirm, busy }) {
  const isMiG = message.role === 'mig';

  return (
    <div className={`mig-msg ${isMiG ? 'mig' : 'operator'}`}>
      <div className={`mig-bubble${message.refused ? ' refused' : ''}`}>
        {message.text}
      </div>

      {message.requires_confirmation && message.token ? (
        <button
          type="button"
          className="btn danger mig-confirm"
          disabled={busy}
          onClick={() => onConfirm(message.token)}
        >
          Confirm {message.action === 'resume_entries' ? 'resume' : 'pause'} entries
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

          <div className="mig-stats">
            <div>
              <span className="label">Entries</span>
              <strong
                className={
                  snapshot?.entries_enabled === false ? 'down' : 'up'
                }
              >
                {snapshot
                  ? snapshot.entries_enabled
                    ? 'ON'
                    : 'OFF'
                  : '—'}
              </strong>
            </div>
            <div>
              <span className="label">Open</span>
              <strong>{snapshot?.open_count ?? '—'}</strong>
            </div>
            <div>
              <span className="label">State</span>
              <strong>{snapshot?.state || '—'}</strong>
            </div>
            <div>
              <span className="label">Broker</span>
              <strong className={snapshot?.can_reach_broker ? 'up' : 'down'}>
                {snapshot ? (snapshot.can_reach_broker ? 'reached' : 'paper') : '—'}
              </strong>
            </div>
            <div>
              <span className="label">MT5</span>
              <strong>{snapshot ? (snapshot.mt5_enabled ? 'ON' : 'OFF') : '—'}</strong>
            </div>
            <div>
              <span className="label">Live account</span>
              <strong>
                {snapshot
                  ? snapshot.allow_live_account
                    ? 'ALLOWED'
                    : 'not allowed'
                  : '—'}
              </strong>
            </div>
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
            placeholder="Ask 'status', or 'pause entries'"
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
