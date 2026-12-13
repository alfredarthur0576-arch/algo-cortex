import React, { useState, useCallback } from 'react';
import { api, num, money, clockUTC } from './api.js';
import { usePoll, useToast } from './hooks.jsx';
import { ThemeToggle } from './components/ui.jsx';

import Workspace from './views/Workspace.jsx';
import Navigator from './views/Navigator.jsx';
import Overview from './views/Overview.jsx';
import Intelligence from './views/Intelligence.jsx';
import Signals from './views/Signals.jsx';
import SignalFeed from './views/SignalFeed.jsx';
import Ideas from './views/Ideas.jsx';
import Trade from './views/Trade.jsx';
import Positions from './views/Positions.jsx';
import Monitor from './views/Monitor.jsx';
import Backtest from './views/Backtest.jsx';
import Knowledge from './views/Knowledge.jsx';
import MQL from './views/MQL.jsx';
import Control from './views/Control.jsx';
import Settings from './views/Settings.jsx';
import MiG from './views/MiG.jsx';
import MiGHead from './components/MiGHead.jsx';

/* ============================================================
   Navigation

   Workspace is first because it is where the work happens: the
   live chart, the selected instrument, and every open position.
   Everything else is a detail view off it.

   Order follows the sequence you would actually work in: find an
   instrument, read the market, find ideas, place a trade, then
   review what happened.
   ============================================================ */

const TABS = [
  { key: 'workspace', label: 'Workspace' },
  { key: 'navigator', label: 'Navigator' },
  { key: 'intelligence', label: 'Market Intelligence' },
  { key: 'ideas', label: 'Trade Ideas' },
  { key: 'signals', label: 'Signals' },
  { key: 'signal-feed', label: 'Signal Feed' },
  { key: 'trade', label: 'Trade' },
  { key: 'positions', label: 'Positions' },
  { key: 'monitor', label: 'Monitor' },
  { key: 'backtest', label: 'Backtest' },
  { key: 'knowledge', label: 'Knowledge' },
  { key: 'mql', label: 'MQL5' },
  { key: 'mig', label: 'MiG' },
  { key: 'control', label: 'Bot Control' },
  { key: 'settings', label: 'Settings' },
];

const VIEWS = {
  workspace: Workspace,
  navigator: Navigator,
  intelligence: Intelligence,
  ideas: Ideas,
  signals: Signals,
  'signal-feed': SignalFeed,
  trade: Trade,
  positions: Positions,
  monitor: Monitor,
  backtest: Backtest,
  knowledge: Knowledge,
  mql: MQL,
  mig: MiG,
  control: Control,
  settings: Settings,
};

/* Admin was removed from the navigation at the user's request.
   The view file and the /api/admin route are both still there: the
   Bot Control screen reads api.admin for its account and scanner
   state, and the API is part of the surface other things depend on.
   Only the menu entry is gone. If it is ever wanted back, re-add the
   import, the TABS entry and the VIEWS entry. */

export default function App() {
  // Workspace is the default view, not Overview. The chart is what
  // you open this for.
  const [tab, setTab] = useState('workspace');
  const [selected, setSelected] = useState(null);
  const [toast, showToast] = useToast();
  const [tick, setTick] = useState(0);

  // The header polls faster than the heavy screens, which load on
  // demand when their tab is opened.
  const health = usePoll(api.health, 4000, []);
  const account = usePoll(api.account, 5000, []);
  const sessions = usePoll(api.sessions, 20000, []);

  // The head is the one thing that must be readable before any other
  // number: is the engine scanning, and is it allowed to enter? Polled
  // here rather than only on the MiG tab, so it is present on every
  // screen. The state is the server's, derived from the last scan.
  const mig = usePoll(api.migHeartbeat, 4000, []);

  // Dashboard <-> MT5 sync light + mode banner data. Read-only:
  // compares the broker book with the route ledger when armed.
  const sync = usePoll(api.syncStatus, 5000, []);

  // Drawdown tier pill for the banner (reliability layer). Polled
  // slowly; the pill only appears at ORANGE/RED.
  const reliability = usePoll(api.reliability, 15000, []);

  // Which side is trading: the bot, or the person reading this.
  //
  // Polled here rather than only on the Control screen because the
  // question it answers is "whose trade am I looking at". A mode that
  // can only be seen on one tab is a mode that gets forgotten, and
  // then the wrong one gets assumed.
  const trading = usePoll(api.paperTrading, 3000, []);

  // Three states, not two.
  //
  // Before the first poll returns, enabled is undefined. Treating that
  // as false paints the badge MANUAL - which is a lie during every
  // reload, and a lie in the direction that matters: it announces the
  // bot is standing down while it is in fact trading. It was caught on
  // screen mid-load, showing MANUAL and AUTOMATIC at once.
  //
  // Unknown gets its own look. Guessing which of two opposite states
  // is true is worse than admitting we have not asked yet.
  const tradingState = trading.data
    ? (trading.data.enabled === true ? 'auto' : 'manual')
    : 'unknown';
  const automatic = tradingState === 'auto';

  const reloadAll = useCallback(() => setTick((t) => t + 1), []);

  // Selecting an instrument switches to the Workspace view so the
  // chart follows it. This used to target a separate Analyzer view,
  // which no longer exists, so clicking an instrument rendered a
  // blank screen.
  const openInstrument = useCallback((canonical) => {
    setSelected(canonical);
    setTab('workspace');
  }, []);

  // Trading an instrument opens the Trade screen with that instrument
  // already loaded, rather than the chart. These are different
  // intents: one is "let me look at it", the other is "let me act on
  // it", and routing both to the Workspace meant the second one
  // needed three extra clicks.
  const tradeInstrument = useCallback((canonical) => {
    setSelected(canonical);
    setTab('trade');
  }, []);

  const safety = health.data?.safety || {};
  const acct = account.data || {};
  const floating = acct.floating_profit ?? 0;

  const View = VIEWS[tab];

  return (
    <div className="app">
      {/* --- Header --- */}
      <header className="header">
        {/* MiG lives at the top-left, before the name: the first thing
            on the page is whether the engine is alive. Clicking the
            head opens the chat. */}
        <MiGHead
          heartbeat={mig.data?.heartbeat}
          onClick={() => setTab('mig')}
        />

        <div className="brand">
          <img src="./logo.png" alt="ALgO-CORTEX" />
          <div className="brand-text">
            <h1>ALgO-CORTEX</h1>
            <p>
              {acct.broker || 'Paper'} · {acct.currency || 'USD'}
            </p>
          </div>
        </div>

        <div className="header-metrics">
          <div className="metric">
            <span className="label">Paper balance</span>
            <strong>{num(acct.balance)}</strong>
          </div>
          <div className="metric">
            <span className="label">Paper equity</span>
            <strong>{num(acct.equity)}</strong>
          </div>
          <div className="metric">
            <span className="label">Paper floating</span>
            <strong
              className={floating > 0 ? 'up' : floating < 0 ? 'down' : ''}
            >
              {money(floating, true)}
            </strong>
          </div>
          <div className="metric">
            <span className="label">Paper free margin</span>
            <strong>{num(acct.free_margin)}</strong>
          </div>
          <div className="metric">
            <span className="label">Leverage</span>
            <strong>1:{acct.leverage ?? '—'}</strong>
          </div>
          <div className="metric">
            <span className="label">Open</span>
            <strong>{acct.open_positions ?? 0}</strong>
          </div>
        </div>

        <div className="header-right">
          {/* Who is trading: the bot, or the person looking at this.
              Two buttons rather than a toggle, because the state has to
              be readable without clicking anything.

              AUTOMATIC means the bot opens positions AND honours the
              stops and targets on everything open. MANUAL means it
              opens nothing - and any position already open is handed
              to you: it stays open, its stops keep working, and it is
              reported as your trade rather than the bot's.

              Ownership, not risk, is what moves. A stop is risk
              control rather than a strategy opinion, so handing a
              position over does not quietly disarm the thing that
              stops it going against you. */}
          <div className="trade-mode" data-mode={tradingState}>
            <span className="trade-mode-label">
              {tradingState === 'auto'
                ? 'AUTOMATIC'
                : tradingState === 'manual'
                  ? 'MANUAL'
                  : '—'}
            </span>
            <div className="mode">
              <button
                className={tradingState === 'auto' ? 'active' : ''}
                data-mode="AUTO"
                title="The bot looks for setups and opens trades."
                onClick={async () => {
                  if (tradingState === 'auto') return;
                  await api.setPaperTrading(true);
                  reloadAll();
                  showToast(
                    'AUTOMATIC. The bot will look for setups and open trades.',
                    'ok'
                  );
                }}
              >
                AUTO
              </button>
              <button
                className={tradingState === 'manual' ? 'active' : ''}
                data-mode="MANUAL"
                title="The bot opens nothing. Positions already open are yours to manage."
                onClick={async () => {
                  if (tradingState === 'manual') return;
                  const open = account.data?.open_positions ?? 0;
                  const res = await api.setPaperTrading(false);
                  reloadAll();

                  // Tell the truth about what happened to the book.
                  //
                  // Nothing was closed - switching mode is not a
                  // decision to exit - but those positions now belong
                  // to the person who switched, so they will be
                  // reported as manual trades rather than the bot's.
                  const moved = res?.handed_over_count ?? 0;

                  showToast(
                    moved > 0
                      ? `MANUAL. ${moved} open position(s) are now yours to manage - not closed, and their stops still apply.`
                      : open > 0
                        ? 'MANUAL. The bot will not open new trades.'
                        : 'MANUAL. The bot will not open new trades.',
                    'ok'
                  );
                }}
              >
                MANUAL
              </button>
            </div>
          </div>

          {/* Account mode reflects reality, it does not change it.
              Switching means editing config.py and restarting, so
              clicking explains that rather than pretending to
              switch. */}
          <div
            className="mode"
            title="Which account type the bot may trade"
          >
            <button
              className={safety.expected_mode === 'DEMO' ? 'active' : ''}
              data-mode="DEMO"
              onClick={() => {
                if (safety.actual_mode === 'DEMO') {
                  showToast('Already on DEMO.', 'ok');
                } else {
                  showToast(
                    'To change account mode, edit ACCOUNT_MODE in config.py and restart.'
                  );
                }
              }}
            >
              DEMO
            </button>
            <button
              className={safety.expected_mode === 'REAL' ? 'active' : ''}
              data-mode="REAL"
              onClick={() => {
                if (safety.actual_mode === 'REAL') {
                  showToast('Already on REAL.', 'ok');
                } else {
                  showToast(
                    'LIVE requires editing ACCOUNT_MODE and ALLOW_LIVE_ACCOUNT in config.py, then restarting. There is no switch here on purpose.'
                  );
                }
              }}
            >
              REAL
            </button>
          </div>

          <span
            className={`pill ${
              health.data ? (health.error ? 'bad' : 'ok') : 'warn'
            }`}
          >
            <span className="dot" />
            {health.error ? 'Offline' : health.data ? 'Online' : '…'}
          </span>

          <span
            className={`pill ${
              // ARMED is only true when a broker order is genuinely
              // possible. The in-process switch being on is not that,
              // and a badge claiming it is made the page look like
              // it could place a real order while it cannot.
              safety.can_reach_broker
                ? 'ok'
                : 'warn'
            }`}
            title={
              safety.can_reach_broker
                ? 'Orders can reach the broker.'
                : `MT5 routing disabled. Orders cannot reach a broker.${
                    safety.armed ? ' The in-process switch is on.' : ''
                  }`
            }
          >
            {!safety.can_reach_broker
              ? 'SAFE - MT5 DISABLED'
              : safety.armed
              ? 'ARMED'
              : 'DISARMED'}
          </span>

          {safety.dry_run && <span className="pill info">DRY RUN</span>}

          <ThemeToggle />
        </div>
      </header>

      {/* --- Mode + sync banner. Route OFF is a first-class mode
          (analysis-only), not an error: amber says so. Red is
          reserved for a real mismatch or stale data. --- */}
      <div className={`mode-banner ${sync.data?.state || 'warn'}`}>
        <span className={`dot ${sync.data?.state || 'warn'}`} />
        <b>
          {sync.data?.route_armed
            ? 'ROUTE ARMED'
            : health.data?.mt5_route?.state === 'ARMED'
              ? 'ROUTE ARMED'
              : 'ROUTE OFF'}
        </b>
        <span>
          DEMO {sync.data?.mt5?.login_masked || '—'} ·{' '}
          {sync.data?.mt5?.server || 'Exness-MT5Trial10'}
          {sync.data?.mt5?.demo === false
            ? ' · NOT A DEMO ACCOUNT'
            : ''}
        </span>
        <span className="mode-banner-msg">
          {sync.data?.message || 'Checking MT5 sync…'}
        </span>
        {['orange', 'red'].includes(
          reliability.data?.drawdown_guard?.tier || ''
        ) && (
          <span
            className="pill"
            style={{
              border: '1px solid currentColor',
              color:
                reliability.data.drawdown_guard.tier === 'red'
                  ? '#ff6b6b'
                  : '#ffb020',
            }}
          >
            DD {reliability.data.drawdown_guard.tier.toUpperCase()}{' '}
            {reliability.data.drawdown_guard.dd_pct?.toFixed?.(1) ?? ''}%
            {reliability.data.drawdown_guard.tier === 'red'
              ? ' — entries paused'
              : ' — sizes halved'}
          </span>
        )}
      </div>

      {/* --- News and session strip.

          This replaces a trial or upsell banner, which is SaaS
          chrome with no meaning in a trading tool. The same
          high-visibility slot carries information that changes how
          you read the markets. --- */}
      <div className="strip">
        <span>
          <b>{clockUTC()}</b> UTC
        </span>
        {(sessions.data?.clocks || []).map((s) => (
          <span key={s.key} className={s.open ? 'up' : 'faint'}>
            {s.label} {s.open ? 'OPEN' : 'shut'}
          </span>
        ))}
        <span className="faint">
          {health.data?.scanner?.running
            ? `Scanning every ${health.data.scanner.interval}s`
            : 'Scanner stopped'}
        </span>
        {health.data?.scanner?.last_scan && (
          <span className="faint">
            last{' '}
            {new Date(health.data.scanner.last_scan * 1000)
              .toISOString()
              .slice(11, 16)}
          </span>
        )}
      </div>

      {/* --- Nav --- */}
      <nav className="nav">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={tab === t.key ? 'active' : ''}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {/* --- View --- */}
      <main className="content">
        <View
          key={`${tab}-${tick}`}
          selected={selected}
          onSelect={openInstrument}
          onTrade={tradeInstrument}

          // Trade.jsx reads this prop for its instrument dropdown.
          // Without it the select's onChange calls onInstrument?.(),
          // the optional chain swallows the missing function, and the
          // dropdown silently does nothing: every manual order was
          // forced onto whatever instrument happened to be selected
          // first. No error, no warning, just a control that looks
          // usable and is not.
          onInstrument={setSelected}
          instrument={selected}
          toast={showToast}
          account={acct}
          safety={safety}
          reload={reloadAll}
        />
      </main>

      <div className={`toast ${toast.kind} ${toast.visible ? 'show' : ''}`}>
        {toast.text}
      </div>
    </div>
  );
}