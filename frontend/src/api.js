/**
 * API client.
 *
 * Relative URLs only, because the Python server serves the built
 * dashboard from the same origin. In development Vite proxies /api
 * through, so the same paths work either way.
 */

const BASE = '';

async function request(path, options) {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });

  let body = null;

  try {
    body = await res.json();
  } catch {
    body = null;
  }

  if (!res.ok) {
    const message =
      (body && (body.message || body.reason || body.error)) ||
      `HTTP ${res.status}`;

    // Return rather than throw. Most failures here are a normal
    // state (no broker, no candles) and the UI shows them inline.
    return { error: message, status: res.status };
  }

  return body;
}

export const get = (path) => request(path);

export const post = (path, payload) =>
  request(path, {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  });

// ============================================================
// ENDPOINTS
// ============================================================

export const api = {
  health: () => get('/api/health'),
  theme: () => get('/api/theme'),
  account: () => get('/api/account'),
  overview: () => get('/api/overview'),
  instruments: () => get('/api/instruments'),
  intelligence: () => get('/api/intelligence'),
  signals: () => get('/api/signals'),
  // Alert-only candlestick feed. Read-only: there is no POST
  // counterpart, and nothing on this path can open a trade.
  signalFeed: () => get('/api/signal-feed'),
  positions: () => get('/api/positions'),
  performance: () => get('/api/performance'),
  patterns: () => get('/api/patterns'),
  sessions: () => get('/api/sessions'),
  settings: () => get('/api/settings'),
  books: () => get('/api/books'),
  learning: () => get('/api/learning'),
  admin: () => get('/api/admin'),
  governor: () => get('/api/governor'),
  ideas: () => get('/api/ideas'),
  news: () => get('/api/news'),
  platforms: () => get('/api/platforms'),
  tuning: () => get('/api/tuning'),

  analyze: (canonical) => get(`/api/analyze/${canonical}`),
  chartOverlay: (canonical, timeframe) =>
    get(`/api/chart-overlay?instrument=${encodeURIComponent(canonical)}&timeframe=${encodeURIComponent(timeframe)}`),
  syncStatus: () => get('/api/sync-status'),
  reliability: () => get('/api/reliability'),
  selftest: () => get('/api/selftest'),
  newsContext: () => get('/api/news-context'),
  entryTrace: () => get('/api/entry-trace'),
  refreshNewsContext: () =>
    post('/api/control/news-context/refresh', {}),
  analysisEvents: () => get('/api/analysis-events'),
  candles: (canonical, timeframe, count = 150) =>
    get(`/api/candles/${canonical}?timeframe=${timeframe}&count=${count}`),

  mql: (canonical) => get(`/api/mql/${canonical}`),
  manual: (canonical) =>
    get(`/api/manual?instrument=${encodeURIComponent(canonical)}`),

  scan: () => post('/api/scan'),
  backtest: (payload) => post('/api/backtest', payload),

  arm: () => post('/api/control/arm'),
  disarm: () => post('/api/control/disarm'),
  dryRun: (enabled) => post('/api/control/dry-run', { enabled }),
  startScanner: (interval) => post('/api/control/start', { interval }),
  stopScanner: () => post('/api/control/stop'),
  // Owner resume of a RED drawdown pause (entries only; open
  // positions/stops/exit manager are never touched by the guard).
  resumeDrawdown: () => post('/api/control/drawdown/resume', {}),

  // Autonomous paper trading. The label shown on the switch is read
  // from the server's response rather than assumed from the click, so
  // a refused start cannot leave the button reading ON.
  paperTrading: () => get('/api/control/paper-trading/status'),
  setPaperTrading: (enabled) =>
    post('/api/control/paper-trading', { enabled }),
  // Guarded EXNESS DEMO route. A separate switch from paper trading:
  // it runs a preflight, and only a complete pass arms it in-process.
  // The label is read back from the engine, never assumed from a click.
  mt5Route: () => get('/api/control/mt5-route/status'),
  mt5RoutePreflight: () => get('/api/control/mt5-route/preflight'),
  setMt5Route: (action, extra) =>
    post('/api/control/mt5-route', { action, ...(extra || {}) }),
  // The first confirmed ticket is held until the operator types the
  // exact phrase. Deliberately separate from START: arming is not the
  // same decision as accepting the first fill's broker terms.
  mt5ConfirmFirst: (confirm) =>
    post('/api/control/mt5-route', { action: 'confirm-first', confirm }),
  // Closing is exact-ticket only. There is no Close All on this route.
  mt5CloseOwned: (ticket, reason) =>
    post('/api/control/mt5-route', {
      action: 'close-owned',
      ticket,
      reason,
    }),
  // Close any position by ticket, regardless of who opened it. The
  // route never opens non-bot positions, but the operator may close
  // one at any time (phone trade, losing position, profitable trade,
  // whatever).
  mt5CloseAny: (ticket, reason) =>
    post('/api/control/mt5-route', {
      action: 'close-any',
      ticket,
      reason,
    }),
  // Every position the bot opened and every one it closed, with the
  // entry, stop, target and reason. This is the record you read to
  // find out whether the strategy works.
  paperActivity: () => get('/api/paper/activity'),
  // The long-running paper session started from outside the server
  // process. It has its own broker instance, so it cannot appear in
  // paperActivity() and needed its own read-only path. Kept separate
  // on purpose: mixing it into the in-process account would make a
  // session look like the bot's own trading record.
  externalSession: () => get('/api/paper/external-session'),
  close: (ticket) => post('/api/control/close', { ticket }),
  // `source` names the caller in the append-only control audit and in
  // the ledger's closed_via. Without it a dashboard click and a script
  // posting to the same URL are indistinguishable after the fact.
  closeAll: () => post('/api/control/close-all', {
    source: 'dashboard_button',
  }),
  reset: () => post('/api/control/reset', { confirm: 'RESET' }),
  // Execution. Every order goes through here rather than through
// /api/manual/order, because the execution layer knows the broker's
// real limits and decides which destination it lands on.
execution: () => get('/api/execution'),
selectBackend: (name) =>
  post('/api/execution/backend', { backend: name }),
executePlace: (payload) => post('/api/execution/place', payload),
executeClose: (ticket, reason) =>
  post('/api/execution/close', { ticket, reason }),
executeCloseAll: () => post('/api/execution/close-all', {}),

aiReview: (canonical) => post('/api/ai/review', { canonical }),

  // Manual trading. The stop loss is not optional: the server
  // rejects any order without one, which is deliberate. A client
  // that quietly omitted it would be worse than one that refuses.
  placeOrder: (payload) => post('/api/manual/order', payload),
  closeManual: (ticket) => post('/api/manual/close', { ticket }),

  setTuning: (name, value) => post('/api/tuning', { name, value }),
  resetTuning: () => post('/api/tuning/reset'),

  // MiG. The status and heartbeat are read-only; the chat is the only
  // POST, and the server decides whether a message is an answer, a
  // refusal, or a request that still needs a confirmation token.
  migStatus: () => get('/api/mig/status'),
  migHeartbeat: () => get('/api/mig/heartbeat'),
  migActions: () => get('/api/mig/actions'),
  migChat: (message) => post('/api/mig/chat', { message }),
};

// ============================================================
// FORMATTING
// ============================================================

export function num(value, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return Number(value).toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function money(value, signed = false) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  const n = Number(value);
  const sign = signed && n > 0 ? '+' : '';
  return sign + n.toFixed(2);
}

export function pct(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return `${Number(value).toFixed(digits)}%`;
}

export function ago(timestamp) {
  if (!timestamp) return '—';

  const seconds = Math.floor(Date.now() / 1000 - timestamp);

  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export function clockUTC() {
  return new Date().toISOString().slice(11, 19);
}

export function biasClass(bias) {
  if (bias === 'BULLISH') return 'bull';
  if (bias === 'BEARISH') return 'bear';
  return 'neutral';
}

export function scoreColor(score) {
  if (score >= 65) return 'var(--bull-stroke)';
  if (score >= 40) return 'var(--warn)';
  return 'var(--text-faint)';
}

export function profitClass(value) {
  if (value > 0) return 'up';
  if (value < 0) return 'down';
  return '';
}
