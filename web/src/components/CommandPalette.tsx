import { useEffect, useMemo, useRef, useState } from 'react';
import { commandStore, runCommand, type Command } from '../lib/commands';
import { rank } from '../lib/fuzzy';
import { formatCombo, IS_MAC } from '../lib/keys';
import { useStore } from '../lib/store';

function Highlight({ text, indices }: { text: string; indices: number[] }) {
  const set = new Set(indices);
  return (
    <>
      {[...text].map((ch, i) => (set.has(i) ? <mark key={i}>{ch}</mark> : <span key={i}>{ch}</span>))}
    </>
  );
}

export function CommandPalette({ onClose }: { onClose: () => void }) {
  const commands = useStore(commandStore, (m) => m);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const restore = useRef<Element | null>(document.activeElement);

  const items = useMemo(() => {
    const all = [...commands.values()].sort((a, b) => a.group.localeCompare(b.group) || a.title.localeCompare(b.title));
    return rank(all, q, (c: Command) => `${c.group}: ${c.title}`);
  }, [commands, q]);

  useEffect(() => {
    input.current?.focus();
    const r = restore.current;
    return () => {
      if (r instanceof HTMLElement) r.focus();
    };
  }, []);

  const exec = (c: Command) => {
    const en = c.enabled?.() ?? true;
    if (en !== true) return;
    onClose();
    // run after the palette unmounts so focus restoration doesn't fight the command
    setTimeout(() => runCommand(c.id), 0);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') setSel((s) => Math.min(items.length - 1, s + 1));
    else if (e.key === 'ArrowUp') setSel((s) => Math.max(0, s - 1));
    else if (e.key === 'Enter') {
      const it = items[sel];
      if (it) exec(it.item);
    } else if (e.key === 'Escape') onClose();
    else return;
    e.preventDefault();
    e.stopPropagation();
  };

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Command palette" onKeyDown={onKey}>
        <input
          ref={input}
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setSel(0);
          }}
          placeholder="Type a command…"
          aria-label="Command"
          aria-controls="palette-list"
          aria-activedescendant={items[sel] ? `cmd-${items[sel].item.id}` : undefined}
          role="combobox"
          aria-expanded="true"
        />
        <ul id="palette-list" role="listbox">
          {items.length === 0 && <li className="dim">No matching command</li>}
          {items.map(({ item, hit }, i) => {
            const en = item.enabled?.() ?? true;
            const label = `${item.group}: ${item.title}`;
            const off = item.group.length + 2;
            return (
              <li
                key={item.id}
                id={`cmd-${item.id}`}
                role="option"
                aria-selected={i === sel}
                aria-disabled={en !== true}
                className={en !== true ? 'disabled' : undefined}
                onMouseMove={() => setSel(i)}
                onClick={() => exec(item)}
                title={en !== true ? en : undefined}
              >
                <span className="group">{item.group}</span>
                <span className="title">
                  <Highlight text={label.slice(off)} indices={hit.indices.filter((x) => x >= off).map((x) => x - off)} />
                  {en !== true && <span className="faint"> — {en}</span>}
                </span>
                {item.shortcut && <kbd>{formatCombo(item.shortcut, IS_MAC)}</kbd>}
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
