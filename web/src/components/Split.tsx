/**
 * Two-pane resizable split. One pane ("fixed") has a pixel size that the user drags or adjusts
 * with the keyboard (focus the gutter: ←/→ or ↑/↓ by 16 px, Shift for 64 px, Enter to
 * collapse/restore); the other pane takes the rest. Sizes persist per `id` in localStorage.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

interface Props {
  id: string;
  dir: 'row' | 'col';
  /** Which child has the fixed size: the first ('start') or the second ('end'). */
  fixed: 'start' | 'end';
  initial: number;
  min?: number;
  max?: number;
  label: string;
  children: [ReactNode, ReactNode];
}

const KEY = (id: string) => `aeroforge.split.${id}`;

function load(id: string, fallback: number): number {
  try {
    const v = Number(localStorage.getItem(KEY(id)));
    return Number.isFinite(v) && v > 0 ? v : fallback;
  } catch {
    return fallback;
  }
}

export function Split({ id, dir, fixed, initial, min = 120, max = 1200, label, children }: Props) {
  const [size, setSize] = useState(() => load(id, initial));
  const [collapsed, setCollapsed] = useState(false);
  const [dragging, setDragging] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try {
      localStorage.setItem(KEY(id), String(Math.round(size)));
    } catch {
      /* storage unavailable: sizes simply don't persist */
    }
  }, [id, size]);

  const clamp = useCallback((v: number) => Math.min(max, Math.max(min, v)), [min, max]);

  const onPointerDown = (e: React.PointerEvent) => {
    const el = root.current;
    if (!el) return;
    e.preventDefault();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    setDragging(true);
    setCollapsed(false);
    const rect = el.getBoundingClientRect();
    const move = (ev: PointerEvent) => {
      const pos = dir === 'row' ? ev.clientX - rect.left : ev.clientY - rect.top;
      const total = dir === 'row' ? rect.width : rect.height;
      setSize(clamp(fixed === 'start' ? pos : total - pos));
    };
    const up = () => {
      setDragging(false);
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 64 : 16;
    const grow = dir === 'row' ? (fixed === 'start' ? 'ArrowRight' : 'ArrowLeft') : fixed === 'start' ? 'ArrowDown' : 'ArrowUp';
    const shrink = dir === 'row' ? (fixed === 'start' ? 'ArrowLeft' : 'ArrowRight') : fixed === 'start' ? 'ArrowUp' : 'ArrowDown';
    if (e.key === grow) setSize((s) => clamp(s + step));
    else if (e.key === shrink) setSize((s) => clamp(s - step));
    else if (e.key === 'Enter') setCollapsed((c) => !c);
    else return;
    e.preventDefault();
  };

  const px = collapsed ? 0 : size;
  const fixedStyle = dir === 'row' ? { width: px, flex: 'none' } : { height: px, flex: 'none' };
  const fluidStyle = { flex: 1 };
  const [a, b] = children;
  return (
    <div ref={root} className={`split split-${dir}`}>
      <div className="pane" style={fixed === 'start' ? fixedStyle : fluidStyle}>
        {a}
      </div>
      <div
        className={`gutter${dragging ? ' dragging' : ''}`}
        role="separator"
        aria-label={label}
        aria-orientation={dir === 'row' ? 'vertical' : 'horizontal'}
        aria-valuenow={Math.round(px)}
        aria-valuemin={min}
        aria-valuemax={max}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onKeyDown={onKeyDown}
        onDoubleClick={() => setCollapsed((c) => !c)}
      />
      <div className="pane" style={fixed === 'end' ? fixedStyle : fluidStyle}>
        {b}
      </div>
    </div>
  );
}
