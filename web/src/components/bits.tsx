/** Small shared presentational components. */
import type { ReactNode } from 'react';
import { formatQuantity } from '../lib/format';
import { displayUnitsFor } from '../lib/units';
import { app, useApp } from '../state/app';

const PV_LABEL: Record<string, string> = {
  ai_hypothesis: 'AI hypothesis',
  analytical: 'analytical',
  solver_output: 'solver output',
  experimental_data: 'experimental',
  validated: 'validated',
  human_approved: 'human approved',
  unreviewed: 'unreviewed input',
};
const PV_SHORT: Record<string, string> = {
  ai_hypothesis: 'AI',
  analytical: 'ANL',
  solver_output: 'SOL',
  experimental_data: 'EXP',
  validated: 'VAL',
  human_approved: 'APR',
  unreviewed: 'UNR',
};

/** Provenance class tag (shown wherever a number appears). */
export function Provenance({ value, long = false }: { value: string | null | undefined; long?: boolean }) {
  if (!value) return <span className="tag faint" title="no provenance recorded">—</span>;
  return (
    <span className={`tag solid pv-${value}`} title={`provenance: ${PV_LABEL[value] ?? value}`} data-provenance={value}>
      {long ? (PV_LABEL[value] ?? value) : (PV_SHORT[value] ?? value)}
    </span>
  );
}

/**
 * Review status of a revision: `approved` (by a human), `agent_applied` (committed by an AI
 * agent in agent mode, not reviewed: never shown as approved, D-049) or `draft`.
 */
export function RevisionStatus({ status }: { status: string }) {
  if (status === 'agent_applied')
    return (
      <span className="tag pv-ai_hypothesis" data-revision-status={status} title="Applied by an AI agent; not reviewed by a human">
        agent-applied · unreviewed
      </span>
    );
  return (
    <span className={`tag ${status === 'approved' ? 'pv-human_approved' : 'faint'}`} data-revision-status={status}>
      {status}
    </span>
  );
}

export function StateTag({ state }: { state: string }) {
  return (
    <span className={`tag st-${state}`} data-state={state}>
      <span className="dot" />
      {state}
    </span>
  );
}

/** Preferred display unit for an SI unit (user-selectable, persisted). */
export function useDisplayUnit(si: string): string {
  return useApp((s) => s.displayUnits[si] ?? si);
}

export function setDisplayUnit(si: string, unit: string): void {
  app.set((s) => ({ ...s, displayUnits: { ...s.displayUnits, [si]: unit } }));
}

/** A value with unit in the preferred display unit; SI shown on hover (and inline if `showSi`). */
export function QuantityText({ valueSi, unit, showSi = false }: { valueSi: number; unit: string; showSi?: boolean }) {
  const disp = useDisplayUnit(unit);
  const q = formatQuantity(valueSi, unit, disp);
  return (
    <span className="num" title={q.si ? `${q.si.text} ${q.si.unit} (SI)` : `${q.text} ${q.unit} (SI)`} data-value-si={String(valueSi)} data-unit-si={unit}>
      {q.text}
      {q.unit && <span className="dim"> {q.unit}</span>}
      {showSi && q.si && (
        <span className="faint">
          {' '}
          = {q.si.text} {q.si.unit}
        </span>
      )}
    </span>
  );
}

export function UnitPicker({ si }: { si: string }) {
  const disp = useDisplayUnit(si);
  const opts = displayUnitsFor(si);
  if (opts.length <= 1) return <span className="dim mono">{si === '1' ? '—' : si}</span>;
  return (
    <select className="select mono" value={disp} onChange={(e) => setDisplayUnit(si, e.target.value)} aria-label={`display unit for ${si}`} title="display unit">
      {opts.map((u) => (
        <option key={u} value={u}>
          {u}
        </option>
      ))}
    </select>
  );
}

/** Honest "this capability does not exist (yet)" state — never placeholder data. */
export function Unavailable({ title, children, capability }: { title: string; capability?: string; children?: ReactNode }) {
  return (
    <div className="unavailable" role="status" data-unavailable={capability ?? title}>
      <h4>{title}</h4>
      {capability && (
        <div>
          Missing capability: <code>{capability}</code>
        </div>
      )}
      {children}
    </div>
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div className="banner err" role="alert">
      {msg}
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return <div className="empty">Loading {what}…</div>;
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  tools,
}: {
  tabs: { id: T; label: string; hint?: string }[];
  value: T;
  onChange: (t: T) => void;
  label: string;
  tools?: ReactNode;
}) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          className="tab"
          aria-selected={t.id === value}
          tabIndex={t.id === value ? 0 : -1}
          onClick={() => onChange(t.id)}
          onKeyDown={(e) => {
            const i = tabs.findIndex((x) => x.id === value);
            if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
              const n = tabs[(i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
              if (n) {
                onChange(n.id);
                const sib = (e.currentTarget.parentElement?.querySelectorAll('[role=tab]') ?? [])[tabs.indexOf(n)];
                (sib as HTMLElement | undefined)?.focus();
              }
              e.preventDefault();
            }
          }}
          data-testid={`tab-${t.id}`}
        >
          {t.label}
          {t.hint && <span className="kbd-hint">{t.hint}</span>}
        </button>
      ))}
      {tools && <div className="tabs-tools">{tools}</div>}
    </div>
  );
}
