import React, { useState } from 'react';
import { api, num, biasClass } from '../api.js';
import { usePoll, useFetch } from '../hooks.jsx';
import {
  Panel, Badge, Bar, Empty, Loading, KV, Gate,
  CandleChart, CandleAnatomy, TimeframeTabs, BiasBadge,
} from '../components/ui.jsx';

/**
 * Analyzer.

 * One instrument, in full depth: the live candle chart, the candle
 * anatomy, every pattern with its context, the indicators, the
 * confluence reasoning, the complete trade plan, and the AI read.
 *
 * This is the screen for learning what the bot actually sees. The
 * Market Intelligence grid tells you a market is interesting; this
 * tells you why.
 */
export default function Analyzer({ selected, onSelect, toast }) {
  const [timeframe, setTimeframe] = useState('M15');
  const [aiResult, setAiResult] = useState(null);
  const [aiBusy, setAiBusy] = useState(false);

  const list = useFetch(api.instruments, []);
  const instruments = list.data?.instruments || [];

  const canonical = selected || instruments[0]?.canonical || null;

  const analysis = useFetch(
    () => (canonical ? api.analyze(canonical) : Promise.resolve(null)),
    [canonical]
  );

  const candles = usePoll(
    () =>
      canonical
        ? api.candles(canonical, timeframe, 150)
        : Promise.resolve(null),
    10000,
    [canonical, timeframe]
  );

  if (list.loading) return <Loading />;

  if (!instruments.length) {
    return (
      <Panel title="Analyzer">
        <Empty>
            No instruments resolved. The provider list comes from the
            resolver, not from a page you can open here; check the
            Providers panel on the Bot Control screen.
          </Empty>
      </Panel>
    );
  }

  const data = analysis.data;
  const setupTf = 'M15';
  const setup = data?.timeframes?.[setupTf] || {};
  const indicators = setup.indicators || {};
  const signal = data?.signal || {};

  const askAI = async () => {
    setAiBusy(true);
    setAiResult(null);

    try {
      const result = await api.aiReview(canonical);

      if (result.error || !result.verdict) {
        toast(result.message || result.error || 'AI call failed.', 'err');
      } else {
        setAiResult(result);
      }
    } finally {
      setAiBusy(false);
    }
  };

  return (
    <div className="two-col">
      <div className="stack">
        {/* Instrument picker */}
        <Panel title="Instrument">
          <div className="inst-tabs">
            {instruments.map((inst) => (
              <button
                key={inst.canonical}
                className={`inst${canonical === inst.canonical ? ' active' : ''}`}
                onClick={() => {
                  onSelect(inst.canonical);
                  setAiResult(null);
                }}
                title={inst.reason}
              >
                {inst.label}
              </button>
            ))}
          </div>

          <TimeframeTabs
            value={timeframe}
            onChange={setTimeframe}
            available={candles.data?.timeframe ? undefined : instruments.find((i) => i.canonical === canonical)?.timeframes}
          />

          {candles.loading && <Loading text="Loading candles" />}

          {candles.data && (
            <CandleChart
              data={candles.data}
              digits={candles.data?.quote?.digits ?? 2}
            />
          )}

          {candles.data?.quote && <QuoteStrip quote={candles.data.quote} />}
        </Panel>

        {/* Live candle reading */}
        <Panel
          title="Live Candle Reading"
          subtitle={
            candles.data?.forming
              ? 'The forming bar is interpolated, not confirmed.'
              : undefined
          }
        >
          <CandleAnatomy
            candle={
              candles.data?.forming || candles.data?.candles?.slice(-1)[0]
            }
          />

          <h3 style={{ margin: '16px 0 8px' }}>Patterns on the setup timeframe</h3>
          {(setup.patterns || []).length ? (
            <div className="list">
              {setup.patterns.map((p, i) => (
                <div className="item" key={`${p.name}-${i}`}>
                  <div className="item-main">
                    <span className="item-title">
                      {p.name}
                      <Badge kind={biasClass(p.bias)}>{p.bias}</Badge>
                      <Badge kind="neutral">{p.category}</Badge>
                    </span>
                    <span className="item-sub text">{p.description}</span>
                    <span className="tiny faint">
                      trend {p.trend} · {p.position} · {p.age ?? 0} bar(s) ago
                    </span>
                  </div>
                  <div className="item-side">
                    <span className="mono small">
                      {num(p.adjusted_confidence ?? p.confidence, 0)}
                    </span>
                    <Bar score={p.adjusted_confidence ?? p.confidence} />
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <Empty>No patterns on this timeframe.</Empty>
          )}
        </Panel>

        {/* Indicators and confluence */}
        <div className="two-col" style={{ gridTemplateColumns: '1fr 1fr' }}>
          <Panel title="Indicators">
            <div className="ind-grid">
              <Ind k="Bias" v={setup.bias} tone={biasClass(setup.bias)} />
              <Ind k="Score" v={num(setup.score, 0)} />
              <Ind
                k="RSI"
                v={
                  indicators.rsi
                    ? `${num(indicators.rsi.value, 1)} ${indicators.rsi.zone}`
                    : '—'
                }
                tone={
                  indicators.rsi?.value >= 70
                    ? 'bear'
                    : indicators.rsi?.value <= 30
                    ? 'bull'
                    : ''
                }
              />
              <Ind
                k="MACD"
                v={indicators.macd?.cross || 'no cross'}
                tone={
                  indicators.macd?.cross === 'bullish'
                    ? 'bull'
                    : indicators.macd?.cross === 'bearish'
                    ? 'bear'
                    : ''
                }
              />
              <Ind
                k="MA Trend"
                v={indicators.sma?.trend || '—'}
                tone={biasClass(indicators.sma?.trend)}
              />
              <Ind
                k="ADX"
                v={
                  indicators.adx
                    ? `${num(indicators.adx.adx, 0)} ${indicators.adx.regime}`
                    : '—'
                }
              />
              <Ind
                k="ATR"
                v={indicators.atr ? num(indicators.atr.value, 5) : '—'}
              />
              <Ind k="Volume" v={indicators.volume?.assessment || '—'} />
              <Ind
                k="Stoch"
                v={
                  indicators.stochastic
                    ? `${num(indicators.stochastic.k, 0)}/${num(indicators.stochastic.d, 0)}`
                    : '—'
                }
              />
              <Ind
                k="Structure"
                v={data?.structure?.trend || '—'}
              />
              <Ind k="Provider" v={data?.provider || '—'} />
            </div>
          </Panel>

          <Panel title="Confluence" subtitle="Where the indicators agree and disagree.">
            {setup.confluence ? (
              <div className="col">
                <div className="row spread">
                  <span className="small muted">Adjusted bias</span>
                  <BiasBadge bias={setup.confluence.adjusted_bias} />
                </div>
                <div className="row spread">
                  <span className="small muted">Score</span>
                  <span className="mono">{num(setup.confluence.score, 0)}</span>
                </div>
                {(setup.confluence.agreements || []).map((a, i) => (
                  <div className="cf plus" key={`a${i}`}>
                    <span>+</span>
                    <span>{a}</span>
                  </div>
                ))}
                {(setup.confluence.disagreements || []).map((d, i) => (
                  <div className="cf minus" key={`d${i}`}>
                    <span>−</span>
                    <span>{d}</span>
                  </div>
                ))}
                {!(
                  setup.confluence.agreements?.length ||
                  setup.confluence.disagreements?.length
                ) && <Empty>No confluence notes.</Empty>}
              </div>
            ) : (
              <Empty>No confluence data.</Empty>
            )}
          </Panel>
        </div>

        {/* Trade plan */}
        <Panel title="Trade Plan" subtitle="The full order specification.">
          {signal.decision === 'SIGNAL' && signal.plan ? (
            <div className="kv-grid">
              <KV
                k="Direction"
                v={signal.direction}
                tone={signal.direction === 'BUY' ? 'up' : 'down'}
              />
              <KV k="Entry" v={num(signal.entry, 5)} />
              <KV k="Stop loss" v={num(signal.stop_loss, 5)} tone="down" />
              <KV k="Take profit" v={num(signal.take_profit, 5)} tone="up" />
              <KV k="R:R" v={signal.risk_reward} />
              <KV k="Size" v={`${signal.lots} lots`} />
              <KV
                k="Risk"
                v={num(signal.plan?.sizing?.actual_risk, 2)}
              />
              <KV k="Stop reason" v={signal.plan?.stop_loss_reason} />
            </div>
          ) : (
            <div className="col">
              <div className="row spread">
                <span className="small muted">Decision</span>
                <Badge kind="neutral">{signal.decision || 'WAIT'}</Badge>
              </div>
              <div className="row spread">
                <span className="small muted">Score</span>
                <span className="mono">{num(signal.score, 0)}</span>
              </div>
              {(signal.reasons || []).map((r, i) => (
                <div className="notice" key={i}>
                  {r}
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>

      {/* --- Right rail --- */}
      <div className="stack">
        <Panel title="Filters" subtitle="What is blocking a trade right now.">
          {(data?.filters?.checks || []).length ? (
            <div className="col">
              {data.filters.checks.map((c, i) => (
                <Gate key={i} name={c.name} pass={c.pass} detail={c.reason} />
              ))}
            </div>
          ) : (
            <Empty>No filter data.</Empty>
          )}

          {data?.gap_risk && (
            <div className="notice warn">
              {data.gap_risk.note}
            </div>
          )}
        </Panel>

        <Panel title="Levels">
          {data?.key_levels?.support || data?.key_levels?.resistance ? (
            <div className="col">
              {data.key_levels.resistance && (
                <KV
                  k="Resistance"
                  v={`${num(data.key_levels.resistance.price, 5)} (${data.key_levels.resistance.distance_pips}p)`}
                  tone="down"
                />
              )}
              {data.key_levels.support && (
                <KV
                  k="Support"
                  v={`${num(data.key_levels.support.price, 5)} (${data.key_levels.support.distance_pips}p)`}
                  tone="up"
                />
              )}
              <div className="small faint">
                Support tested {data.key_levels.support?.touches ?? 0}× ·
                resistance {data.key_levels.resistance?.touches ?? 0}×
              </div>
            </div>
          ) : (
            <Empty>No levels computed.</Empty>
          )}
        </Panel>

        <Panel
          title="AI Analyst"
          subtitle="Reviews the pattern engine. Never places trades."
        >
          <button className="btn sm" onClick={askAI} disabled={aiBusy}>
            {aiBusy ? 'Asking…' : 'Ask the AI'}
          </button>

          {aiResult && (
            <div className="col" style={{ marginTop: 10 }}>
              <div className="row spread">
                <BiasBadge
                  bias={
                    aiResult.verdict === 'BULLISH'
                      ? 'BULLISH'
                      : aiResult.verdict === 'BEARISH'
                      ? 'BEARISH'
                      : null
                  }
                />
                <span className="tiny faint">
                  {aiResult.confidence
                    ? `${Math.round(aiResult.confidence * 100)}% confidence`
                    : ''}
                  {aiResult.latency_seconds
                    ? ` · ${aiResult.latency_seconds}s`
                    : ''}
                  {aiResult.provider
                    ? ` · ${aiResult.provider}`
                    : ''}
                </span>
              </div>

              {/* Which model answered, and whether the primary had
                  to fail first. A silent fallback would otherwise
                  look identical to a working primary. */}
              {(aiResult.fell_back || aiResult.attempts?.length > 1) && (
                <div className="notice warn">
                  Answered by {aiResult.provider} after{' '}
                  {(aiResult.attempts || [])
                    .filter((a) => !a.ok)
                    .map((a) => `${a.provider} (${a.error})`)
                    .join(', ')}{' '}
                  failed.
                </div>
              )}

              {/* A rescued schema is a guess about intent, not
                  something the model stated, and has to be labelled
                  as such. */}
              {aiResult.schema_mismatch && (
                <div className="notice warn">
                  <b>Wrong format.</b> {aiResult.schema_note}
                </div>
              )}

              <p className="small">{aiResult.summary}</p>
              {aiResult.concerns?.length > 0 && (
                <>
                  <h3>Concerns</h3>
                  <ul className="small muted" style={{ paddingLeft: 16 }}>
                    {aiResult.concerns.map((c, i) => (
                      <li key={i}>{c}</li>
                    ))}
                  </ul>
                </>
              )}
              {aiResult.watch_for?.length > 0 && (
                <>
                  <h3 style={{ marginTop: 8 }}>Watch for</h3>
                  <ul className="small muted" style={{ paddingLeft: 16 }}>
                    {aiResult.watch_for.map((c, i) => (
                      <li key={i}>{c}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}

function Ind({ k, v, tone }) {
  return (
    <div className="ind">
      <span className="k">{k}</span>
      <span className={`v ${tone || ''}`}>{v || '—'}</span>
    </div>
  );
}

function QuoteStrip({ quote }) {
  const d = quote.digits ?? 2;

  return (
    <div className="kv-grid" style={{ marginTop: 10 }}>
      <KV k="Bid" v={num(quote.bid, d)} />
      <KV k="Ask" v={num(quote.ask, d)} />
      <KV k="Spread" v={`${quote.spread_points} pts`} />
      <KV k="Pip value" v={num(quote.pip_value_per_lot, 2)} />
      <KV k="Contract" v={quote.contract_size ?? '—'} />
    </div>
  );
}