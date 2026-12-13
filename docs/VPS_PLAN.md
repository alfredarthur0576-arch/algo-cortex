# VPS Deployment Plan (Master Brief Item 5) — plan only, nothing purchased

Status: plan for owner approval. No server bought, nothing
deployed by this document.

## Why Windows

The MT5 terminal runs on Windows only (natively). The bot
attaches to the running terminal, so the host must be a
Windows VPS. Linux/Wine hosting of MT5 is possible but
unsupported and fragile — not recommended for an unattended
forward test. Our strategy is D1 (daily closes), so raw
latency to the broker is irrelevant; uptime is everything.

## Sizing and cost (researched 2026-12-13)

Requirement: 2 vCPU, 4 GB RAM, ~60 GB SSD, Windows Server
(the scanner + MT5 + dashboard fit comfortably; 2 GB plans
are too tight with the terminal open).

- General Windows VPS, licence included: ~**$24/month**
  for 2 vCPU / 4 GB (vpsdex 2026 Windows VPS guide).
- Forex-specialist MT5 VPS (licence included, broker-adjacent
  hosting): **$27–35/month** (Raff $26.99, QuantVPS $29.99,
  ForexVPS $32, FXVM $35 — comparison dated 2026-12-08).
- Hyperscaler route (Vultr): ~$52/month all-in for
  2 CPU / 4 GB including the Windows licence line.

Recommendation: budget **$25–35/month (~$300–420/year)**,
EU region (Amsterdam/London) close to Exness infrastructure.
The reliability layer's heartbeat is the uptime guarantee
that matters: if the VPS dies, pings stop and the owner is
alerted even with every machine switched off.

## Setup checklist (execution order)

1. Provision Windows Server 2022, 2 vCPU / 4 GB, EU region.
2. Harden RDP: unique strong credentials, firewall default
   deny inbound except RDP from owner IP/Tailscale; install
   Tailscale for private dashboard access.
3. Install MetaTrader 5; log in to the Exness demo account
   (*****474 / Exness-MT5Trial10) **in the terminal GUI** —
   password never enters the repo or .env (preferred path
   already in code). Enable Algo Trading in terminal options.
4. Install Python 3.14 + pip packages (`pyyaml tzdata`);
   install Node LTS only if building the frontend on-box
   (otherwise copy a locally built `frontend/dist`).
5. Clone the private repo with a read-only deploy key.
6. Create `.env` on-box only: `TELEGRAM_BOT_TOKEN`,
   `TELEGRAM_CHAT_ID`, `HEALTHCHECKS_PING_URL`,
   `OPENROUTER_API_KEY` (each optional but recommended).
7. Run as a service: NSSM (or Task Scheduler at-boot) →
   `python -u run.py` in the repo dir, restart-on-failure,
   logs to files. Dashboard binds localhost only; reach it
   via Tailscale/SSH tunnel — never expose :8000 publicly.
8. Verify: startup self-test 8/8 (or explainable), heartbeat
   pings arriving at Healthchecks, `/api/reliability` green,
   journal rows appearing, demo proof in preflight.
9. Backups: nightly zip of `data/` (ledger, journal,
   reliability state, slippage) kept 30 days; code is git.
   Weekly forward-review files generated on-box; pull them
   via Tailscale/rsync for the record.

## Operating rules (ties to the freeze)

- Updates only via git pull + restart, and during the
  forward test only under the protocol's change control
  (version bump + CHANGELOG + TRIAL_LOG amendment).
- Boot never arms the route (by design): after any restart
  the owner re-arms manually in the dashboard (first-order
  hold applies). Handle the stale `armed.lock` check then.
- Windows Update active-hours set to weekends; expect the
  heartbeat to catch any update reboot that stalls the bot.

## Risks

- Trial demo accounts can expire or be reset by the broker
  (verify the login monthly; a balance reset will trip the
  RED drawdown pause until resumed — by design).
- Provider downtime: heartbeat detects, nothing prevents;
  D1 strategy tolerates a missed day (signal persists to
  next close, entries logged as missed in reluctance).
- RDP is the attack surface: Tailscale-only access, no
  public 8000/3389 exposure beyond the provider firewall.

## Decision needed

Provider + budget approval ($25–35/month tier recommended).
On go: provision per checklist, migrate with a clean
`git clone` (never copy the live `data/` ledger mid-test —
start the VPS forward clock only by owner decision).
