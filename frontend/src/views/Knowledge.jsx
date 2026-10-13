import React from 'react';
import { api, num } from '../api.js';
import { usePoll } from '../hooks.jsx';
import { Panel, Badge, Empty, Loading, Stat } from '../components/ui.jsx';

/**
 * Knowledge.
 *
 * Shows what the book extraction found, and cross-checks it against
 * what the engine actually implements.
 *
 * The cross-check is the point. A book saying a pattern needs one
 * thing and the code requiring another is a bug in the code, and
 * this screen makes that visible rather than leaving it to be
 * discovered in live trading.
 */
export default function Knowledge() {
  const { data, loading, reload } = usePoll(api.books, 30000, []);

  if (loading && !data) return <Loading text="Reading books" />;

  if (data?.error) {
    return (
      <Panel title="Knowledge">
        <div className="notice err">{data.error}</div>
      </Panel>
    );
  }

  const check = data?.cross_check || {};
  const sources = data?.sources || [];
  const comparison = check.comparison || [];

  const documented = comparison.filter((c) => c.in_books);
  const missing = comparison.filter((c) => !c.in_books);

  return (
    <div className="stack">
      <Panel
        title="Book Knowledge"
        subtitle="Pattern definitions extracted from your trading books and injected into the AI prompt."
        action={
          <button className="btn sm" onClick={reload}>
            Re-check
          </button>
        }
      >
        {sources.length === 0 ? (
          <Empty>
            No books found. Drop PDFs into a books folder inside the
            project, or leave them in Downloads, then re-check.
          </Empty>
        ) : (
          <div className="col">
            {sources.map((s) => (
              <div className="item" key={s.path}>
                <div className="item-main">
                  <span className="item-title">{s.name}</span>
                  <span className="item-sub text">
                    {s.pages} pages · {num(s.words, 0)} words ·{' '}
                    {s.patterns} patterns documented
                  </span>
                </div>
                <div className="item-side">
                  <Badge kind="pos">indexed</Badge>
                </div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      {sources.length > 0 && (
        <>
          <div className="stats">
            <Stat
              label="Books"
              value={sources.length}
              note={num(
                sources.reduce((n, s) => n + s.words, 0),
                0
              ) + ' words'}
            />
            <Stat
              label="Patterns documented"
              value={check.documented ?? 0}
              note={`of ${check.checked ?? 0} cross-checked`}
            />
            <Stat
              label="Not in books"
              value={missing.length}
              tone={missing.length ? 'warnc' : 'up'}
              note="not a defect, just absent"
            />
          </div>

          <Panel
            title="Cross-check"
            subtitle="What the books say against what the code implements."
          >
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Pattern</th>
                    <th>In books</th>
                    <th>Engine rule</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.map((c) => (
                    <tr key={c.pattern}>
                      <td className="text">{c.pattern}</td>
                      <td>
                        <Badge
                          kind={c.in_books ? 'pos' : 'neutral'}
                        >
                          {c.in_books ? 'yes' : 'no'}
                        </Badge>
                      </td>
                      <td className="text faint">
                        {c.implemented}
                      </td>
                      <td className="text faint">
                        {c.sources[0] || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          {documented.length > 0 && (
            <Panel
              title="Extracted text"
              subtitle="What the AI sees when reviewing these patterns."
            >
              <div className="col">
                {documented.map((c) => (
                  <details key={c.pattern} className="book-entry">
                    <summary>
                      <Badge kind="menu">{c.pattern}</Badge>
                      <span className="faint small">
                        {/* Page numbers, so a claim can be checked
                            against the book rather than believed. */}
                        {c.cites?.length
                          ? c.cites.join(', ')
                          : c.sources.join(', ')}
                      </span>
                    </summary>
                    <div className="book-label">What the book says</div>
                    <div className="book-text">{c.text}</div>
                    <div className="book-label">What the code does</div>
                    <div className="book-code">{c.implemented}</div>
                  </details>
                ))}
              </div>
            </Panel>
          )}
        </>
      )}
    </div>
  );
}