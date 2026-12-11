/** Console: the live WebSocket event stream plus UI-side actions, newest at the bottom. */
import { useEffect, useRef, useState } from 'react';
import { clearConsole, useApp } from '../state/app';

export function Console() {
  const lines = useApp((s) => s.console);
  const [filter, setFilter] = useState('');
  const [level, setLevel] = useState<'all' | 'warn' | 'error'>('all');
  const body = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    const el = body.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines]);
  const f = filter.toLowerCase();
  const shown = lines.filter(
    (l) => (level === 'all' || (level === 'warn' ? l.level !== 'info' : l.level === 'error')) && (!f || l.text.toLowerCase().includes(f) || l.source.toLowerCase().includes(f)),
  );
  return (
    <div className="panel" data-testid="console">
      <div className="toolbar" style={{ padding: '2px 8px' }}>
        <input className="input" placeholder="filter" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter console" style={{ width: 200 }} />
        <select className="select" value={level} onChange={(e) => setLevel(e.target.value as typeof level)} aria-label="Level">
          <option value="all">all</option>
          <option value="warn">warnings+</option>
          <option value="error">errors</option>
        </select>
        <span className="faint">{shown.length} lines</span>
        <button className="btn ghost" style={{ marginLeft: 'auto' }} onClick={clearConsole}>
          Clear
        </button>
      </div>
      <div
        className="panel-body console"
        ref={body}
        role="log"
        aria-live="polite"
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 20;
        }}
      >
        {shown.length === 0 && <div className="empty">No events yet. Service events (runs, node progress, revisions) stream here.</div>}
        {shown.map((l) => (
          <div key={l.seq} className={`line ${l.level === 'error' ? 'err-text' : l.level === 'warn' ? 'warn-text' : ''}`}>
            <span className="t">{l.ts.slice(11, 23)}</span>
            <span className="k dim" title={l.source}>{l.source}</span>
            <span className="m">{l.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
