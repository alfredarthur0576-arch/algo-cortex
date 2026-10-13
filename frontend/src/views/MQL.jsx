/**
 * MQL5 Expert Advisor
 * ===================
 *
 * Generates a MetaTrader 5 EA that mirrors this bot's risk and filter
 * rules, so they can run natively inside a terminal instead of over a
 * socket.
 *
 * What this is, stated on the screen as well as in the code
 * ----------------------------------------------------------
 * It is a code generator. It is not an AI that has "learned MQL", and
 * presenting it as one would be misleading in a way that matters,
 * because the natural next step after "it learned MQL" is "so let it
 * run my account".
 *
 * The generated EA implements the parts where a mistake costs money:
 * sizing, the mandatory stop, ATR stops and targets, the spread and
 * session filters, both circuit breakers, and break-even and trailing
 * stops that only ever tighten.
 *
 * It does not implement the candlestick pattern detectors, the
 * confluence scoring, the multi-timeframe combination, or the learning
 * layer. Those remain in Python. Both lists are shown below the code
 * so nobody has to guess which is which.
 */

import React, { useState } from 'react';
import { api } from '../api.js';
import { usePoll, useToast } from '../hooks.jsx';
import { Panel, Badge, Empty, Loading, Stat } from '../components/ui.jsx';

export default function MQL({ instrument }) {
  const [canonical, setCanonical] = useState(instrument || 'XAUUSD');
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState(false);
  const instruments = usePoll(api.instruments, 120000, []);
  const [, showToast] = useToast();

  async function generate() {
    setLoading(true);
    setCopied(false);

    const response = await api.mql(canonical);

    setLoading(false);
    setResult(response);
  }

  async function copy() {
    if (!result?.code) return;

    try {
      await navigator.clipboard.writeText(result.code);

      setCopied(true);
      showToast?.('Code copied');

      // Cleared rather than left showing "copied" forever, which
      // would be a lie the moment anything else was selected.
      setTimeout(() => setCopied(false), 2500);
    } catch {
      showToast?.('Clipboard blocked. Select the text and copy manually.');
    }
  }

  return (
    <div className="stack">
      <Panel
        title="Generate an MQL5 Expert Advisor"
        subtitle="Your broker's risk and filter rules, compiled from this bot's config."
      >
        <div className="notice warn" style={{ marginBottom: 12 }}>
          <b>Read this before using it.</b> This is generated text.
          It is not compiled or tested here. It does not contain the
          pattern engine &mdash; see the lists below the code for
          exactly what is and is not implemented.
        </div>

        <div className="row" style={{ marginBottom: 12 }}>
          <select
            value={canonical}
            onChange={(e) => setCanonical(e.target.value)}
          >
            {(instruments.data?.instruments || []).map((spec) => (
              <option key={spec.canonical} value={spec.canonical}>
                {spec.label || spec.canonical}
              </option>
            ))}
          </select>

          <button
            className="btn primary"
            onClick={generate}
            disabled={loading}
          >
            {loading ? 'Generating…' : 'Generate'}
          </button>

          {result?.code && (
            <button className="btn" onClick={copy}>
              {copied ? 'Copied' : 'Copy code'}
            </button>
          )}
        </div>

        {!result && !loading && (
          <Empty>
            Choose an instrument and generate. Nothing is uploaded and
            nothing is compiled &mdash; the code is built locally in
            this bot from its own config.
          </Empty>
        )}
      </Panel>

      {result?.error && (
        <div className="notice err">{result.error}</div>
      )}

      {result?.code && (
        <>
          <Panel
            title={`${result.canonical} — ${result.language}`}
            subtitle={`${result.lines} lines · generated ${new Date().toLocaleString()}`}
          >
            <pre className="code-block">{result.code}</pre>
          </Panel>

          <Panel title="What this EA implements">
            <div className="stats" style={{ marginBottom: 10 }}>
              <Stat
                label="Implemented"
                value={result.implemented.length}
                tone=""
                note="translated from the bot"
              />
              <Stat
                label="Not implemented"
                value={result.not_implemented.length}
                tone="warnc"
                note="stays in Python"
              />
            </div>

            <div className="two-col">
              <div>
                <h3 className="tiny" style={{ color: 'var(--positive)' }}>
                  TRANSLATED &mdash; FULLY
                </h3>

                {result.implemented.map((item, i) => (
                  <div key={i} className="small" style={{ padding: '2px 0' }}>
                    ✓ {item}
                  </div>
                ))}
              </div>

              <div>
                <h3 className="tiny" style={{ color: 'var(--warn)' }}>
                  NOT TRANSLATED &mdash; STAYS IN PYTHON
                </h3>

                {result.not_implemented.map((item, i) => (
                  <div key={i} className="small" style={{ padding: '2px 0' }}>
                    ✕ {item}
                  </div>
                ))}
              </div>
            </div>
          </Panel>

          <Panel title="Why the pattern engine is not translated">
            <div className="notice">
              Thirty seven candlestick patterns, with context
              awareness, confluence scoring, multi-timeframe bias
              combination, performance weighting and regime detection
              is a substantial body of logic. Producing a
              partial translation would give you an EA that compiles
              cleanly, runs without error, and trades nothing &mdash;
              which is worse than not having it, because it looks
              like it is working.
            </div>

            <div className="notice" style={{ marginTop: 10 }}>
              The direction inputs <code>InpBuyScore</code> and{' '}
              <code>InpSellScore</code> are the seam. Set them from
              the Python engine and the EA handles sizing, stops and
              position management natively. Leave both at zero and it
              manages existing positions and opens nothing, which is
              the correct behaviour for an untested strategy.
            </div>
          </Panel>

          <Panel title="How to use it">
            <ol className="small" style={{ paddingLeft: 18, lineHeight: 1.9 }}>
              {result.how_to_use.map((step, i) => (
                <li key={i}>{step}</li>
              ))}
            </ol>

            <div className="notice warn" style={{ marginTop: 10 }}>
              Test in MetaTrader's strategy tester using the same lot
              sizes you would actually trade, then on a demo account
              for at least two weeks. The bot's own backtest results
              were thin, so a strategy tester run here is a
              prerequisite rather than a formality.
            </div>
          </Panel>

          <Panel title="Generated by">
            <div className="small faint">
              ALgO-CORTEX, broker-agnostic by runtime symbol discovery.
              Instrument specs, risk percentages, thresholds and stop
              multipliers are all read from config.py at generation
              time, so the EA and this bot cannot drift apart on the
              numbers that decide how much money is at risk.
              <div style={{ marginTop: 6 }}>
                <Badge kind="neutral">MQL5</Badge>{' '}
                <Badge kind="neutral">uncompiled</Badge>{' '}
                <Badge kind="neutral">unverified fills</Badge>
              </div>
            </div>
          </Panel>
        </>
      )}
    </div>
  );
}