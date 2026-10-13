/**
 * Trade Ideas and News
 * ====================
 *
 * What to look at, and what is scheduled to happen.
 *
 * On the ideas
 *
 * An idea is the same analysis the decision engine runs, formatted as
 * a plan: which instrument, which direction, where to enter, where
 * the stop goes, where the target is, and the reasoning behind all
 * three. It is not a second opinion from a different source. Having
 * both means that when the engine wants to trade and an idea says
 * wait, the difference is always explicable, because both come from
 * the same numbers.
 *
 * Entries are stated as conditions, not promises. "Buy above 4186.20"
 * means if price gets there. Anything phrased as certainty would be
 * describing hindsight.
 *
 * On the news
 *
 * The calendar is used to avoid being caught out, never to trade.
 * A candle system cannot see the reaction to a number before it
 * happens, so a bot that claimed to trade news would be describing a
 * backtest that filled at the pre-release price.
 */

import React from 'react';
import { api, num } from '../api.js';
import { usePoll } from '../hooks.jsx';
import {
  Panel, Stat, Badge, Empty, Loading, Bar, BiasBadge,
} from '../components/ui.jsx';

function agoLabel(timestamp, now) {
  const minutes = Math.round((now - timestamp) / 60);

  if (minutes < 0) {
    const ahead = -minutes;

    if (ahead < 60) return `in ${ahead}m`;

    return `in ${Math.floor(ahead / 60)}h ${ahead % 60}m`;
  }

  if (minutes < 60) return `${minutes}m ago`;

  return `${Math.floor(minutes / 60)}h ago`;
}

function NewsRow({ event, now }) {
  return (
    <div className="news-row">
      <span
        className={`dot ${
          event.high ? 'delayed' : 'live'
        }`}
        title={event.impact}
      />

      <span className="news-cur">{event.currency}</span>

      <span className="news-title">{event.title}</span>

      <span className="news-fig">
        {event.actual ? `actual ${event.actual}` : ''}
        {event.forecast ? `  fcst ${event.forecast}` : ''}
        {event.previous ? `  prev ${event.previous}` : ''}
      </span>

      <Badge kind={event.high ? 'warn' : 'neutral'}>
        {event.impact}
      </Badge>

      <span className="news-when">{agoLabel(event.timestamp, now)}</span>
    </div>
  );
}

export default function Ideas({ onSelect, onTrade }) {
  const ideas = usePoll(api.ideas, 20000, []);
  const news = usePoll(api.news, 120000, []);

  const rows = ideas.data?.ideas || [];
  const everything = ideas.data?.everything || [];
  const now = Date.now() / 1000;

  const gate = news.data?.gate;
  const upcoming = news.data?.upcoming || [];
  const highAhead = upcoming.filter((e) => e.high).length;

  return (
    <div className="stack">
      <Panel
        title="Trade ideas"
        subtitle={
          ideas.data
            ? `${ideas.data.actionable} of ${ideas.data.scanned} instruments are actionable`
            : 'Reading the last scan.'
        }
      >
        {ideas.error ? (
          <div className="notice warn">{ideas.error}</div>
        ) : !ideas.data ? (
          <Loading text="Building ideas" />
        ) : !rows.length ? (
          <Empty>{ideas.data.note}</Empty>
        ) : (
          <>
            {ideas.data.note && (
              <div className="notice" style={{ marginBottom: 12 }}>
                {ideas.data.note}
              </div>
            )}

            <div className="stack">
              {rows.map((idea) => {
                const lv = idea.levels;
                const digits = idea.digits ?? 2;
                const kind = idea.actionable
                  ? idea.direction === 'BUY'
                    ? 'buy'
                    : 'sell'
                  : 'wait';

                return (
                  <div key={idea.canonical} className={`idea ${kind}`}>
                    <div className="idea-head">
                      <span className="idea-name">{idea.label}</span>

                      {idea.direction && (
                        <Badge
                          kind={
                            idea.direction === 'BUY' ? 'pos' : 'neg'
                          }
                        >
                          {idea.direction}
                        </Badge>
                      )}

                      <BiasBadge bias={idea.bias} />

                      <span className={`dot ${idea.realtime ? 'live' : 'delayed'}`} />

                      <Badge kind={idea.score >= 65 ? 'pos' : 'neutral'}>
                        score {Math.round(idea.score)}
                      </Badge>

                      <Badge kind="neutral">{idea.regime}</Badge>

                      <span
                        className="mono faint"
                        style={{ marginLeft: 'auto' }}
                      >
                        {num(idea.price, digits)}
                      </span>
                    </div>

                    {lv ? (
                      <div className="levels">
                        <div className="level-cell entry">
                          <div className="k">Entry</div>
                          <div className="v">{num(lv.entry, digits)}</div>
                          <div className="n">{lv.entry_note}</div>
                        </div>

                        <div className="level-cell sl">
                          <div className="k">Stop loss</div>
                          <div className="v">{num(lv.stop_loss, digits)}</div>
                          <div className="n">
                            {lv.stop_pips} pips &middot; {lv.stop_basis}
                          </div>
                        </div>

                        <div className="level-cell tp">
                          <div className="k">Take profit</div>
                          <div className="v">
                            {num(lv.take_profit, digits)}
                          </div>
                          <div className="n">
                            {lv.target_pips} pips &middot; {lv.reward_risk}R
                          </div>
                        </div>

                        <div className="level-cell">
                          <div className="k">Distance to fill</div>
                          <div className="v">
                            {lv.entry === idea.price ? 'at market' : 'conditional'}
                          </div>
                          <div className="n">
                            {idea.setup_timeframe} setup
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div>
                        <div className="wrap">
                          {(idea.blockers || []).slice(0, 4).map((b, i) => (
                            <Badge key={i} kind="warn">
                              {b.length > 130 ? `${b.slice(0, 130)}…` : b}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}

                    {idea.levels?.warning && (
                      <div className="notice warn">
                        {idea.levels.warning}
                      </div>
                    )}

                    {/* Patterns, grouped by what they actually claim.

                        These used to be rendered as one flat bullet list,
                        which made a NEUTRAL card read as a Sell call. Gold
                        showed THREE BLACK CROWS and BULLISH BELT on the
                        same M15 candles, one after the other, both drawn
                        the same way - so whichever you read first "won",
                        and a coin flip looked like a verdict.

                        Grouped and counted, the same three patterns read
                        as what they are: one bearish shape, one neutral,
                        one weak bullish shape, with no regime behind any
                        of them. */}
                    {(() => {
                      const pats = idea.patterns || [];

                      if (!pats.length) return null;

                      const groups = [
                        { key: 'bear', label: 'Bearish shapes', bias: 'BEARISH' },
                        { key: 'neutral', label: 'Undecided shapes', bias: 'NEUTRAL' },
                        { key: 'bull', label: 'Bullish shapes', bias: 'BULLISH' },
                      ];

                      const filled = groups
                        .map((g) => ({
                          ...g,
                          items: pats.filter((p) => p.bias === g.bias),
                        }))
                        .filter((g) => g.items.length);

                      if (!filled.length) return null;

                      const mixed =
                        filled.length > 1 &&
                        filled.some((g) => g.bias === 'BEARISH') &&
                        filled.some((g) => g.bias === 'BULLISH');

                      return (
                        <div className="pat-groups">
                          <div className="pat-head">
                            Candle shapes on {idea.setup_timeframe} —{' '}
                            <span className="faint">
                              observations, not signals
                            </span>
                          </div>

                          {mixed && (
                            <div className="notice warn tight">
                              Bearish AND bullish shapes are present on the
                              same candles. They disagree, so neither is a
                              read on direction.
                            </div>
                          )}

                          {filled.map((g) => (
                            <div key={g.key} className="pat-group" data-kind={g.key}>
                              <span className="pat-label">
                                {g.label} ({g.items.length})
                              </span>
                              {g.items.map((p, i) => (
                                <div key={i} className="pat">
                                  <span className="pat-name">{p.name}</span>
                                  {p.confidence != null && (
                                    <span className="pat-conf">
                                      {Math.round(p.confidence)}%
                                    </span>
                                  )}
                                  <span className="pat-desc">{p.description}</span>
                                </div>
                              ))}
                            </div>
                          ))}
                        </div>
                      );
                    })()}

                    {/* Whatever is left is context, not patterns. */}
                    {(() => {
                      const named = new Set(
                        (idea.patterns || []).map((p) => p.name)
                      );
                      const rest = (idea.reasons || []).filter(
                        (r) => ![...named].some((n) => r.startsWith(n))
                      );
                      if (!rest.length) return null;

                      return (
                        <div className="idea-why">
                          {rest.slice(0, 4).map((r, i) => (
                            <div key={i}>• {r}</div>
                          ))}
                        </div>
                      );
                    })()}

                    <div className="row" style={{ gap: 6 }}>
                      <span className="tiny faint">
                        {idea.provider}
                        {idea.session ? ` · ${idea.session}` : ''}
                        {idea.support?.length
                          ? ` · support ${idea.support[0]}`
                          : ''}
                        {idea.resistance?.length
                          ? ` · resistance ${idea.resistance[0]}`
                          : ''}
                      </span>

                      <span style={{ marginLeft: 'auto' }} />

                      <button
                        className="btn sm"
                        onClick={() => onSelect?.(idea.canonical)}
                      >
                        Chart
                      </button>

                      <button
                        className="btn sm"
                        onClick={() => onTrade?.(idea.canonical)}
                      >
                        Trade this
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </Panel>

      <Panel
        title="Everything else"
        subtitle="Instruments that were close but are not actionable."
      >
        {everything.length > rows.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Instrument</th>
                  <th>Bias</th>
                  <th>Score</th>
                  <th>Regime</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody>
                {everything
                  .filter((i) => !rows.find((r) => r.canonical === i.canonical))
                  .map((idea) => (
                    <tr key={idea.canonical}>
                      <td className="text">{idea.label}</td>
                      <td>
                        <BiasBadge bias={idea.bias} />
                      </td>
                      <td style={{ width: 90 }}>
                        <Bar score={idea.score} />
                      </td>
                      <td className="faint">{idea.regime}</td>
                      <td className="faint tiny">
                        {idea.blockers?.[0] || '—'}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>Nothing else was analysed.</Empty>
        )}
      </Panel>

      {/* ---- News ---- */}
      <Panel
        title="Economic calendar"
        subtitle="Used to avoid a release, never to trade it."
        action={
          <div className="row">
            {news.data?.window_minutes != null && (
              <Badge kind="neutral">
                {news.data.window_minutes} min window
              </Badge>
            )}
            <Badge
              kind={highAhead ? 'warn' : 'neutral'}
            >
              {highAhead} high impact ahead
            </Badge>
          </div>
        }
      >
        {/*
            Keyed off `ok` rather than off the presence of data. A feed
            that failed still returns a valid payload with an empty
            list, so checking for rows would render "nothing scheduled"
            when the truth is that nothing could be checked.
          */}
        {news.data && news.data.ok === false ? (
          <>
            <div className="notice err">
              <b>The calendar could not be loaded.</b>{' '}
              {news.data.feed_error ||
                'The feed did not respond.'}
            </div>

            <div className="stats" style={{ marginTop: 12 }}>
              <Stat
                label="High impact ahead"
                value="unknown"
                tone="warnc"
                note="cannot be checked"
              />
              <Stat
                label="News gate"
                value={gate?.blocked ? 'Active' : 'Not active'}
                tone={gate?.blocked ? 'down' : ''}
                note="unreliable while the feed is down"
              />
              <Stat
                label="Window"
                value={`${news.data.window_minutes ?? 0} min`}
                note="configured, not enforced"
              />
            </div>

            <div className="notice warn" style={{ marginTop: 10 }}>
              This does not stop the bot trading. It means scheduled
              releases are currently invisible to it, so a trade could
              be open across an announcement. Treat it as a reason to
              check the calendar yourself, not as reassurance from an
              empty screen.
            </div>
          </>
        ) : news.error ? (
          <div className="notice warn">{news.error}</div>
        ) : !news.data ? (
          <Loading text="Loading calendar" />
        ) : (
          <>
            {news.data.feed_error && (
              <div className="notice warn" style={{ marginBottom: 10 }}>
                {news.data.feed_error}
              </div>
            )}

            {gate?.blocked && (
              <div className="notice err" style={{ marginBottom: 12 }}>
                <b>News gate is active.</b> {gate.reason}
              </div>
            )}

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat
                label="Upcoming"
                value={upcoming.length}
                note="this week"
              />
              <Stat
                label="High impact"
                value={highAhead}
                tone={highAhead ? 'warnc' : ''}
                note="may gate a trade"
              />
              <Stat
                label="Busiest currency"
                value={news.data.currency_risk?.[0]?.currency || '—'}
                note={
                  news.data.currency_risk?.[0]
                    ? `${news.data.currency_risk[0].high_impact} high impact`
                    : 'nothing scheduled'
                }
              />
              <Stat
                label="Source"
                value="Free"
                note="no API key"
              />
            </div>

            {news.data.note && (
              <div className="notice" style={{ marginBottom: 12 }}>
                {news.data.note}
              </div>
            )}

            {upcoming.length ? (
              <>
                <h3 className="tiny" style={{ marginBottom: 4 }}>
                  UPCOMING
                </h3>

                <div style={{ marginBottom: 14 }}>
                  {upcoming.slice(0, 12).map((event, i) => (
                    <NewsRow key={`${event.title}-${i}`} event={event} now={now} />
                  ))}
                </div>
              </>
            ) : (
              <Empty>Nothing scheduled.</Empty>
            )}

            {!!news.data.recent?.length && (
              <>
                <h3 className="tiny" style={{ marginBottom: 4 }}>
                  RECENTLY RELEASED
                </h3>

                {news.data.recent.slice(0, 6).map((event, i) => (
                  <NewsRow key={`${event.title}-past-${i}`} event={event} now={now} />
                ))}
              </>
            )}
          </>
        )}
      </Panel>
    </div>
  );
}