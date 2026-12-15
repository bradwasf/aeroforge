/**
 * Settings: a modal sheet rendered from the registry that `GET /api/settings` sends (labels,
 * help, types, bounds, Basic/Advanced placement), so no user ever edits a file.
 *
 * - Basic | Advanced tabs, a section list and a search over every setting.
 * - Appearance applies at once (and is kept by the service, see state/uiprefs.ts). Every other
 *   section has its own Save / Discard and sends one batch with `expected` (the values the
 *   edits were based on); unsaved edits are registered as drafts (state/drafts.ts).
 * - Raising an AI agent limit: the service answers `confirmation_required`; a dialog lists each
 *   change ("old → new · consequence") with Raise limits / Cancel.
 * - A value changed in another window (a `settings.updated` event or a `settings_conflict`
 *   answer) gets an inline choice: Keep mine / Use the new value.
 * - A stored section that cannot be used is shown with its offending fields, and can be
 *   repaired: keep the valid fields (drop only the bad keys) or reset the section.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { api } from '../api/client';
import { useHealth, useProjects, useSettings, useSolvers } from '../api/hooks';
import { queryCache, useQuery } from '../api/query';
import type { AssistantStatus } from '../api/types';
import { providerLine } from '../lib/assistant';
import { commandForShortcut } from '../lib/commands';
import {
  applyLabel,
  buildRequest,
  checkValue,
  conflicts as findConflicts,
  CONFIG_SECTIONS,
  dropDrafts,
  editDraft,
  externalTools,
  formatBytes,
  formatValue,
  isVisible,
  machineHelp,
  matchesSearch,
  previewLoosening,
  problemsFor,
  resolveConflict,
  same,
  saveSettings,
  serviceAddress,
  storedFieldErrors,
  type Drafts,
  type FieldDesc,
  type Loosening,
  type Problem,
  type SectionDesc,
  type SettingsDoc,
  type SettingsUpdate,
} from '../lib/settings';
import { useStore } from '../lib/store';
import { themeStore } from '../lib/theme';
import { app, closeSettings, useApp, type SettingsView } from '../state/app';
import { useDraft } from '../state/drafts';
import { uiSyncStore } from '../state/uiprefs';
import { ErrorBanner, Loading, Tabs } from './bits';
import { ExternalTools, FieldControl, McpConnect, ReadOnlyRow, SolverList } from './settings/controls';

/** The read-only section added to the registry's: where this installation keeps its data. */
const ABOUT: SectionDesc = { id: 'about', level: 'basic', title: 'About this installation', description: 'Where AeroForge keeps its data on this computer.', fields: [] };
/** Sections that apply at once (no Save / Discard). */
const IMMEDIATE = new Set(['appearance']);

export function Settings() {
  const view = useApp((s) => s.settings);
  return view ? <SettingsSheet view={view} /> : null;
}

/**
 * Keep keyboard focus inside `ref` while mounted; on unmount, give it back to where it was or,
 * when that is gone (opened from the command palette, which has closed), to the topbar's
 * Settings button.
 */
function useFocusTrap(ref: React.RefObject<HTMLElement | null>, initial?: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    const restore = document.activeElement;
    (initial?.current ?? ref.current)?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !ref.current) return;
      const els = [...ref.current.querySelectorAll<HTMLElement>('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(
        (el) => !el.hasAttribute('disabled') && el.tabIndex >= 0 && el.offsetParent !== null,
      );
      if (!els.length) return;
      const first = els[0]!;
      const last = els[els.length - 1]!;
      const inside = ref.current.contains(document.activeElement);
      if (e.shiftKey && (document.activeElement === first || !inside)) {
        last.focus();
        e.preventDefault();
      } else if (!e.shiftKey && (document.activeElement === last || !inside)) {
        first.focus();
        e.preventDefault();
      }
    };
    const el = ref.current;
    el?.addEventListener('keydown', onKey);
    return () => {
      el?.removeEventListener('keydown', onKey);
      if (restore instanceof HTMLElement && restore.isConnected && restore !== document.body) restore.focus();
      else document.querySelector<HTMLElement>('[data-testid="open-settings"]')?.focus();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
}

interface Notice {
  section: string;
  kind: 'ok' | 'err' | 'warn';
  text: string;
}
interface Confirm {
  title: string;
  intro: string;
  items: Loosening[];
  action: string;
  run: () => void;
}

function SettingsSheet({ view }: { view: SettingsView }) {
  const q = useSettings();
  const doc = q.data;
  const health = useHealth();
  const projects = useProjects();
  const assistant = useQuery<AssistantStatus>('assistant', api.assistantStatus);
  const theme = useStore(themeStore, (t) => t);
  const displayUnits = useApp((s) => s.displayUnits);
  const sync = useStore(uiSyncStore, (s) => s);

  const [drafts, setDrafts] = useState<Drafts>({});
  const [typing, setTyping] = useState<Record<string, string>>({}); // text that is not a value yet
  const [rejected, setRejected] = useState<Record<string, string>>({}); // the service's field errors
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [leaving, setLeaving] = useState(false);

  const sheet = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  useFocusTrap(sheet, search);

  const sections = useMemo(() => (doc ? [...doc.sections.filter((s) => s.level === 'basic'), ABOUT, ...doc.sections.filter((s) => s.level !== 'basic')] : [ABOUT]), [doc]);
  const fieldsByKey = useMemo(() => new Map((doc?.sections ?? []).flatMap((s) => s.fields.map((f) => [f.key, f] as const))), [doc]);
  const sectionOf = (key: string) => sections.find((s) => s.fields.some((f) => f.key === key));

  // the section and tab shown: a named section decides the tab
  const named = view.section ? sections.find((s) => s.id === view.section) : undefined;
  const level = named?.level ?? view.level;
  const visibleSections = sections.filter((s) => s.level === level);
  const current = named && named.level === level ? named : visibleSections[0];
  const show = (patchView: Partial<SettingsView>) => app.set((s) => ({ ...s, settings: { ...(s.settings ?? view), ...patchView } }));

  // values as stored, with the appearance values from the local stores (they apply at once)
  const stored = useMemo<Record<string, unknown>>(() => ({ ...(doc?.values ?? {}), 'ui.theme': theme, 'ui.display_units': displayUnits }), [doc, theme, displayUnits]);
  const effective = useMemo(() => ({ ...stored, ...Object.fromEntries(Object.entries(drafts).map(([k, d]) => [k, d.value])) }), [stored, drafts]);
  const conflictKeys = useMemo(() => (doc ? findConflicts(drafts, doc.values, fieldsByKey) : []), [doc, drafts, fieldsByKey]);
  const storedErrors = useMemo(() => (doc ? storedFieldErrors(doc) : {}), [doc]);

  const dirtySections = useMemo(() => {
    const out = new Set<string>();
    for (const k of Object.keys(drafts)) {
      const s = sectionOf(k);
      if (s) out.add(s.id);
    }
    return out;
  }, [drafts, sections]); // eslint-disable-line react-hooks/exhaustive-deps
  useDraft(dirtySections.size ? `unsaved settings (${[...dirtySections].map((id) => sections.find((s) => s.id === id)?.title ?? id).join(', ')})` : null);

  const tryClose = () => (dirtySections.size ? setLeaving(true) : closeSettings());

  // --- editing ---------------------------------------------------------------------------
  const change = (f: FieldDesc, v: unknown) => {
    setRejected((r) => without(r, f.key));
    setTyping((t) => without(t, f.key));
    if (f.key === 'ui.theme') {
      if (v === 'system' || v === 'light' || v === 'dark') themeStore.set(v);
      return;
    }
    if (f.key === 'ui.display_units') {
      app.set((s) => ({ ...s, displayUnits: { ...(v as Record<string, string>) } }));
      return;
    }
    setDrafts((d) => (v === undefined ? dropDrafts(d, [f.key]) : editDraft(d, f.key, v, doc?.values[f.key])));
  };
  const setTypingError = (key: string, msg: string | null) => setTyping((t) => (msg ? { ...t, [key]: msg } : without(t, key)));

  /** Ask the service whether a value would be accepted (paths), without saving it. */
  const check = async (f: FieldDesc, v: unknown) => {
    if (checkValue(f, v)) return;
    const out = await saveSettings(api.putSettings, { changes: { [f.key]: v }, dry_run: true });
    if (out.kind === 'invalid') setRejected((r) => ({ ...r, [f.key]: out.errors[f.key] ?? out.message }));
    else setRejected((r) => without(r, f.key));
  };

  // --- saving ----------------------------------------------------------------------------
  const send = async (sectionId: string, body: SettingsUpdate, onSaved: (doc: SettingsDoc) => void, confirmTitle: string) => {
    setBusy(sectionId);
    setNotice(null);
    const out = await saveSettings(api.putSettings, body);
    setBusy(null);
    switch (out.kind) {
      case 'saved':
        onSaved(out.doc); // drafts first, so the new values never look like a conflict
        queryCache.set('settings', out.doc);
        void queryCache.invalidate('assistant');
        return;
      case 'confirm':
        setConfirm({
          title: confirmTitle,
          intro: 'These changes give AI agents more room. Only you can make them; they are recorded in the settings audit log.',
          items: out.items,
          action: 'Raise limits',
          run: () => void send(sectionId, { ...body, confirm_loosen: true }, onSaved, confirmTitle),
        });
        return;
      case 'conflict':
        await queryCache.invalidate('settings');
        setNotice({ section: sectionId, kind: 'warn', text: 'Some of these settings were changed in another window. Choose, for each, which value to keep, then save again.' });
        return;
      case 'invalid':
        setRejected((r) => ({ ...r, ...out.errors }));
        setNotice({ section: sectionId, kind: 'err', text: Object.keys(out.errors).some((k) => fieldsByKey.has(k)) ? 'Nothing was saved: fix the fields marked below.' : out.message });
        return;
      default:
        setNotice({ section: sectionId, kind: 'err', text: `Nothing was saved: ${out.message}` });
    }
  };

  const save = (sec: SectionDesc, keys: string[]) => {
    const mine = keys.filter((k) => k in drafts);
    if (!mine.length) return;
    void send(
      sec.id,
      buildRequest(mine, drafts, fieldsByKey),
      () => {
        setDrafts((d) => dropDrafts(d, mine));
        setRejected((r) => without(r, ...mine));
        setNotice({ section: sec.id, kind: 'ok', text: 'Saved.' });
      },
      'Raise AI agent limits?',
    );
  };
  const discard = (keys: string[]) => {
    setDrafts((d) => dropDrafts(d, keys));
    setTyping((t) => without(t, ...keys));
    setRejected((r) => without(r, ...keys));
    setNotice(null);
  };

  const repair = (sectionId: string, p: Problem, mode: 'keep' | 'reset') => {
    const body: SettingsUpdate = mode === 'keep' ? { repair: [p.section] } : { reset: p.section === 'file' ? [...CONFIG_SECTIONS] : [p.section] };
    void send(
      sectionId,
      body,
      (d) => {
        const gone = d.repaired?.[p.section] ?? [];
        setNotice({ section: sectionId, kind: 'ok', text: mode === 'keep' ? `Repaired${gone.length ? `: removed ${gone.join(', ')}` : ''}.` : 'Reset to the defaults.' });
      },
      mode === 'keep' ? 'Keep the valid fields?' : 'Reset these settings?',
    );
  };

  // --- keyboard ---------------------------------------------------------------------------
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (confirm) setConfirm(null);
      else if (leaving) setLeaving(false);
      else if (query) setQuery('');
      else tryClose();
      return;
    }
    // no workspace shortcut acts behind the sheet: single keys (which still type), and Mod
    // combos (Mod+R, Mod+Enter, …) too, whose browser default (a reload) stays off as elsewhere
    if ((e.metaKey || e.ctrlKey || e.altKey) && commandForShortcut(e.nativeEvent)) e.preventDefault();
    e.stopPropagation();
  };

  // --- rendering --------------------------------------------------------------------------
  const ctx: RowContext = {
    doc,
    stored,
    effective,
    drafts,
    fieldsByKey,
    conflictKeys,
    errors: { ...storedErrors, ...rejected, ...typing },
    projects: projects.data ?? [],
    assistant: assistant.data ?? null,
    disabled: busy !== null,
    change,
    setTypingError,
    check: (f, v) => void check(f, v),
    resolve: (key, choice) => {
      setTyping((t) => without(t, key));
      setDrafts((d) => resolveConflict(d, key, choice, doc?.values[key]));
    },
  };

  const searching = query.trim().length > 0;
  const results = searching
    ? sections
        .map((s) => ({ s, fields: s.fields.filter((f) => matchesSearch(f, s.title, query) && isVisible(f, effective, fieldsByKey)) }))
        .filter((r) => r.fields.length > 0)
    : [];

  const renderSection = (s: SectionDesc, fields: readonly FieldDesc[], heading: 'h3' | 'h4') => {
    if (s.id === 'about') return <About key={s.id} doc={doc} version={health.data?.version ?? null} />;
    const keys = fields.map((f) => f.key);
    const problems = doc ? problemsFor(doc, s.fields.map((f) => f.key)) : [];
    const immediate = IMMEDIATE.has(s.id);
    const dirty = keys.filter((k) => k in drafts);
    // text that is not a value yet, or an edit the client can already tell is out of range
    const blocked = keys.some((k) => k in typing || (k in drafts && checkValue(fieldsByKey.get(k)!, drafts[k]!.value) !== null));
    const looser = previewLoosening(fields, drafts);
    // one polite summary per section; each field's own text is tied to it by aria-describedby
    const errs = fields.filter((f) => ctx.errors[f.key] ?? (f.key in drafts ? checkValue(f, drafts[f.key]!.value) : null)).map((f) => f.label);
    const H = heading;
    return (
      <section key={s.id} className="settings-section" aria-labelledby={`settings-h-${s.id}`} data-testid={`settings-section-${s.id}`}>
        <H id={`settings-h-${s.id}`} className="settings-title">
          {s.title}
          {s.fields.some((f) => f.guard === 'agent_limit') && <LockBadge />}
        </H>
        {heading === 'h3' && <p className="dim settings-desc">{s.description}</p>}
        {problems.map((p) => (
          <ProblemBanner key={p.section} problem={p} fieldsByKey={fieldsByKey} busy={busy !== null} onRepair={(mode) => repair(s.id, p, mode)} />
        ))}
        {immediate && sync.error && <div className="banner warn">Display preferences are used here but could not be saved: {sync.error}</div>}
        <SectionFields section={s} fields={fields} ctx={ctx} />
        {s.id === 'mcp' && doc?.context?.mcp_client && <McpConnect client={doc.context.mcp_client} />}
        {s.id === 'components' && <ComponentsInfo doc={doc} />}
        <p className="sr-only" role="status" aria-live="polite" data-testid={`settings-errors-${s.id}`}>
          {errs.length === 0 ? '' : `${errs.length === 1 ? '1 setting needs' : `${errs.length} settings need`} attention: ${errs.join(', ')}.`}
        </p>
        {notice?.section === s.id && (
          <div className={`banner ${notice.kind === 'ok' ? 'info' : notice.kind}`} role={notice.kind === 'err' ? 'alert' : 'status'} data-testid="settings-notice">
            {notice.text}
          </div>
        )}
        {!immediate && (
          <div className="settings-foot">
            {looser.length > 0 && <span className="warn-text grow">Raises {looser.length === 1 ? 'an AI agent limit' : `${looser.length} AI agent limits`}: you will be asked to confirm.</span>}
            {dirty.length > 0 && !looser.length && <span className="dim grow">{dirty.length === 1 ? '1 unsaved change' : `${dirty.length} unsaved changes`}</span>}
            <button type="button" className="btn" disabled={!dirty.length || busy !== null} onClick={() => discard(keys)} data-testid={`settings-discard-${s.id}`}>
              Discard
            </button>
            <button type="button" className="btn primary" disabled={!dirty.length || blocked || busy !== null} onClick={() => save(s, keys)} data-testid={`settings-save-${s.id}`}>
              {busy === s.id ? 'Saving…' : 'Save'}
            </button>
          </div>
        )}
      </section>
    );
  };

  return (
    <div className="overlay settings-overlay" onMouseDown={(e) => e.target === e.currentTarget && tryClose()}>
      <div ref={sheet} className="settings-sheet" role="dialog" aria-modal="true" aria-labelledby="settings-title" onKeyDown={onKeyDown} data-testid="settings">
        <header className="settings-head">
          <h2 id="settings-title">Settings</h2>
          <input
            ref={search}
            className="input grow"
            type="search"
            placeholder="Search settings…"
            aria-label="Search settings"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            data-testid="settings-search"
          />
          <button type="button" className="btn ghost icon" aria-label="Close settings" onClick={tryClose} data-testid="settings-close">
            ×
          </button>
        </header>
        {!searching && (
          <Tabs
            tabs={[
              { id: 'basic', label: 'Basic' },
              { id: 'advanced', label: 'Advanced' },
            ]}
            value={level}
            onChange={(l) => show({ level: l, section: null })}
            label="Settings level"
          />
        )}
        <div className={`settings-body${searching ? ' searching' : ''}`}>
          {!searching && (
            <nav className="settings-nav" aria-label={`${level === 'basic' ? 'Basic' : 'Advanced'} settings sections`}>
              {visibleSections.map((s) => {
                const invalid = doc ? problemsFor(doc, s.fields.map((f) => f.key)).length > 0 : false;
                return (
                  <button
                    key={s.id}
                    type="button"
                    aria-current={s.id === current?.id ? 'true' : undefined}
                    onClick={() => show({ section: s.id, level: s.level })}
                    data-testid={`settings-nav-${s.id}`}
                  >
                    <span className="grow">{s.title}</span>
                    {s.fields.some((f) => f.guard === 'agent_limit') && <LockBadge small />}
                    {invalid && (
                      <span className="err-text" title="Cannot be used until repaired">
                        !<span className="sr-only"> (invalid)</span>
                      </span>
                    )}
                    {dirtySections.has(s.id) && (
                      <span className="warn-text" title="Unsaved changes">
                        ●<span className="sr-only"> (unsaved)</span>
                      </span>
                    )}
                  </button>
                );
              })}
            </nav>
          )}
          <div className="settings-main">
            {!doc && q.status !== 'error' && <Loading what="settings" />}
            {!doc && q.error && <ErrorBanner error={q.error} />}
            {doc && q.error && <div className="banner warn">Showing the last settings loaded: {q.error.message}</div>}
            {doc && !searching && current && renderSection(current, current.fields, 'h3')}
            {!doc && !searching && current?.id === 'about' && renderSection(ABOUT, [], 'h3')}
            {searching && results.length === 0 && <div className="empty">No setting matches “{query.trim()}”.</div>}
            {searching && results.map(({ s, fields }) => renderSection(s, fields, 'h4'))}
          </div>
        </div>
        {confirm && (
          <ConfirmDialog title={confirm.title} actionLabel={confirm.action} onCancel={() => setConfirm(null)} onConfirm={() => (setConfirm(null), confirm.run())}>
            <p>{confirm.intro}</p>
            <ul className="settings-loosen" data-testid="settings-loosenings">
              {confirm.items.map((it) => {
                const f = fieldsByKey.get(it.field);
                const fmt = (v: unknown) => (f ? formatValue(f, v) : JSON.stringify(v));
                return (
                  <li key={it.field}>
                    <strong>{it.label}</strong>: {fmt(it.old)} → {fmt(it.new)}
                    {it.consequence && <span className="dim"> · {it.consequence}</span>}
                  </li>
                );
              })}
            </ul>
          </ConfirmDialog>
        )}
        {leaving && (
          <ConfirmDialog
            title="Discard unsaved settings?"
            actionLabel="Discard and close"
            cancelLabel="Keep editing"
            danger
            onCancel={() => setLeaving(false)}
            onConfirm={() => {
              setDrafts({});
              closeSettings();
            }}
          >
            <p>Unsaved changes in: {[...dirtySections].map((id) => sections.find((s) => s.id === id)?.title ?? id).join(', ')}.</p>
          </ConfirmDialog>
        )}
      </div>
    </div>
  );
}

const without = <T,>(o: Record<string, T>, ...keys: string[]): Record<string, T> => {
  if (!keys.some((k) => k in o)) return o;
  const n = { ...o };
  for (const k of keys) delete n[k];
  return n;
};

// ---------------------------------------------------------------------------------------------
// rows
// ---------------------------------------------------------------------------------------------
interface RowContext {
  doc: SettingsDoc | undefined;
  stored: Record<string, unknown>;
  effective: Record<string, unknown>;
  drafts: Drafts;
  fieldsByKey: ReadonlyMap<string, FieldDesc>;
  conflictKeys: readonly string[];
  errors: Record<string, string>;
  projects: readonly { id: string; name?: string | null }[];
  assistant: AssistantStatus | null;
  disabled: boolean;
  change: (f: FieldDesc, v: unknown) => void;
  setTypingError: (key: string, msg: string | null) => void;
  check: (f: FieldDesc, v: unknown) => void;
  resolve: (key: string, choice: 'mine' | 'theirs') => void;
}

/** The fields of a section; the assistant's per-provider fields are grouped by provider. */
function SectionFields({ section, fields, ctx }: { section: SectionDesc; fields: readonly FieldDesc[]; ctx: RowContext }) {
  const shown = fields.filter((f) => isVisible(f, ctx.effective, ctx.fieldsByKey));
  const groups: { id: string | null; fields: FieldDesc[] }[] = [];
  for (const f of shown) {
    const m = /^assistant\.providers\.([^.]+)\.(enabled|model|effort)$/.exec(f.key);
    const id = section.id === 'assistant' && m ? m[1]! : null;
    const last = groups.at(-1);
    if (last && last.id === id) last.fields.push(f);
    else groups.push({ id, fields: [f] });
  }
  const providerName = (id: string) => ctx.fieldsByKey.get('assistant.provider')?.options.find((o) => o.value === id)?.label ?? id;
  const info = (id: string) => ctx.assistant?.providers.find((p) => p.id === id) ?? null;
  const found = (id: string) => ctx.assistant === null || info(id)?.found !== false || groups.some((g) => g.id === id && g.fields.some((f) => f.key in ctx.drafts));
  const elsewhere = groups.filter((g) => g.id !== null && !found(g.id));
  return (
    <div className="settings-fields">
      {groups
        .filter((g) => g.id === null || found(g.id))
        .map((g, i) =>
          g.id === null ? (
            g.fields.map((f) => <Row key={f.key} f={f} ctx={ctx} />)
          ) : (
            <fieldset key={g.id ?? i} className="settings-group" data-testid={`settings-provider-${g.id}`}>
              <legend>
                {providerName(g.id)}
                {info(g.id) && <span className="faint"> · {providerLine(info(g.id)!).text}</span>}
              </legend>
              {g.fields.map((f) => (
                <Row key={f.key} f={f} ctx={ctx} />
              ))}
            </fieldset>
          ),
        )}
      {elsewhere.length > 0 && (
        <details className="settings-group">
          <summary className="dim">Providers not found on this computer ({elsewhere.length})</summary>
          {elsewhere.map((g) => (
            <fieldset key={g.id} className="settings-group" data-testid={`settings-provider-${g.id}`}>
              <legend>{providerName(g.id!)}</legend>
              {g.fields.map((f) => (
                <Row key={f.key} f={f} ctx={ctx} />
              ))}
            </fieldset>
          ))}
        </details>
      )}
    </div>
  );
}

function LockBadge({ small = false }: { small?: boolean }) {
  return (
    <span className={small ? 'settings-lock' : 'tag settings-lock'} title="Only you can change this; AI agents cannot" aria-label="AI agent limit: only you can change it">
      <LockIcon />
      {!small && 'agents cannot change'}
    </span>
  );
}

/** Suggestions for a provider's model and effort, from what the assistant detected. */
function suggestions(f: FieldDesc, ctx: RowContext): string[] {
  const m = /^assistant\.providers\.([^.]+)\.(model|effort)$/.exec(f.key);
  const p = m ? ctx.assistant?.providers.find((x) => x.id === m[1]) : null;
  if (!p || !m) return [];
  if (m[2] === 'model') return p.models.map((x) => x.id);
  const model = p.models.find((x) => x.id === (ctx.effective[`assistant.providers.${p.id}.model`] ?? p.model));
  return model?.efforts ?? [];
}

function Row({ f, ctx }: { f: FieldDesc; ctx: RowContext }) {
  const id = `setting-${f.key.replace(/[^\w-]/g, '-')}`;
  const drafted = f.key in ctx.drafts;
  const value = ctx.effective[f.key];
  const stored = ctx.stored[f.key];
  const conflict = ctx.conflictKeys.includes(f.key);
  const error = ctx.errors[f.key] ?? (drafted ? checkValue(f, value) : null);
  const override = ctx.doc?.overrides?.[f.key];
  const apply = applyLabel(f);
  const extra = machineHelp(f, ctx.doc, ctx.effective);
  const sugg = suggestions(f, ctx);
  const atDefault = f.type === 'secret' || same(value, f.default);
  const describedBy = [`${id}-help`, error ? `${id}-err` : null, conflict ? `${id}-conflict` : null].filter(Boolean).join(' ');
  return (
    <div className={`settings-row${drafted ? ' changed' : ''}`} data-testid={`setting-${f.key}`} data-changed={drafted || undefined}>
      <div className="settings-label">
        <label id={`${id}-label`} htmlFor={id}>
          {f.label}
        </label>
        <span id={`${id}-help`} className="dim settings-help">
          {f.help}
          {extra && <> {extra}</>}
        </span>
        <span className="settings-badges">
          {apply && (
            <span className="tag faint" title="When a change takes effect">
              {apply}
            </span>
          )}
          {f.guard === 'agent_limit' && <LockBadge />}
        </span>
      </div>
      <div className="settings-control">
        <FieldControl
          field={f}
          value={value}
          stored={stored}
          drafted={drafted}
          id={id}
          labelId={`${id}-label`}
          describedBy={describedBy}
          invalid={!!error}
          disabled={ctx.disabled}
          projects={ctx.projects}
          onChange={(v) => ctx.change(f, v)}
          onInvalid={(msg) => ctx.setTypingError(f.key, msg)}
          check={(v) => ctx.check(f, v)}
          listId={sugg.length > 0 ? `${id}-list` : undefined}
        />
        {sugg.length > 0 && (
          <datalist id={`${id}-list`}>
            {sugg.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        )}
        {f.type !== 'secret' && f.type !== 'unit_map' && (
          <span className="faint settings-default">
            {/* "Default: Default" says nothing: a setting whose default is "not set" shows only Reset */}
            {!(f.default == null && /^default$/i.test(f.null_label ?? '')) && <>Default: {formatValue(f, f.default)}</>}
            <button type="button" className="btn ghost" disabled={atDefault || ctx.disabled} onClick={() => ctx.change(f, f.default)} aria-label={`Reset ${f.label} to the default`} data-testid={`setting-reset-${f.key}`}>
              Reset
            </button>
          </span>
        )}
        {f.type === 'unit_map' && !atDefault && (
          <button type="button" className="btn ghost" disabled={ctx.disabled} onClick={() => ctx.change(f, f.default)} data-testid={`setting-reset-${f.key}`}>
            Reset to SI
          </button>
        )}
        {override && (
          <span className="tag warn-text" data-testid={`setting-override-${f.key}`}>
            Overridden for this session by {override.source} {String(override.value)}
          </span>
        )}
        {conflict && ctx.doc && (
          <span id={`${id}-conflict`} className="banner warn settings-conflict" role="status" data-testid={`setting-conflict-${f.key}`}>
            Changed in another window to {formatValue(f, ctx.doc.values[f.key])}.
            <button type="button" className="btn" onClick={() => ctx.resolve(f.key, 'mine')}>
              Keep mine
            </button>
            <button type="button" className="btn" onClick={() => ctx.resolve(f.key, 'theirs')}>
              Use the new value
            </button>
          </span>
        )}
        {error && (
          <span id={`${id}-err`} className="field-err" data-testid={`setting-error-${f.key}`}>
            {error}
          </span>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// an invalid stored section, and its repair
// ---------------------------------------------------------------------------------------------
function ProblemBanner({ problem: p, fieldsByKey, busy, onRepair }: { problem: Problem; fieldsByKey: ReadonlyMap<string, FieldDesc>; busy: boolean; onRepair: (mode: 'keep' | 'reset') => void }) {
  const file = p.section === 'file';
  return (
    <div className="banner err settings-problem" role="alert" data-testid={`settings-problem-${p.section}`}>
      <div className="stack" style={{ gap: 4 }}>
        <strong>{file ? 'The settings cannot be read.' : 'Some of these settings cannot be used.'}</strong>
        <span>{p.effect}</span>
        {p.fields.length > 0 && (
          <ul className="settings-offending">
            {p.fields.map((x) => (
              <li key={x.field + x.message}>
                <span className={fieldsByKey.has(x.field) ? undefined : 'mono'}>{fieldsByKey.get(x.field)?.label ?? x.field}</span>: {x.message}
              </li>
            ))}
          </ul>
        )}
        {p.fields.length === 0 && <span className="mono">{p.message}</span>}
        <span className="hstack">
          {!file && (
            <button type="button" className="btn" disabled={busy} onClick={() => onRepair('keep')} data-testid={`settings-repair-${p.section}`}>
              Keep the valid fields
            </button>
          )}
          <button type="button" className="btn danger" disabled={busy} onClick={() => onRepair('reset')} data-testid={`settings-reset-${p.section}`}>
            {file ? 'Start from the defaults' : 'Reset section'}
          </button>
          <span className="faint">The current content is kept as a copy.</span>
        </span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Components: what the component manager keeps that is not a setting (read-only)
// ---------------------------------------------------------------------------------------------
function ComponentsInfo({ doc }: { doc: SettingsDoc | undefined }) {
  const ctx = doc?.context;
  const installed = useQuery('components', api.listComponents);
  return (
    <div className="settings-fields" data-testid="settings-components-info">
      {ctx?.official_source_url && <ReadOnlyRow label="Official source address" value={ctx.official_source_url} help="Used when Use the official source is on. It cannot be changed." />}
      {ctx?.components_dir && <ReadOnlyRow label="Component store" value={ctx.components_dir} help="Where installed components and these settings are kept on this computer." />}
      <ExternalTools tools={installed.data ? externalTools(installed.data) : installed.error ? null : []} />
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// About this installation (read-only)
// ---------------------------------------------------------------------------------------------
function About({ doc, version }: { doc: SettingsDoc | undefined; version: string | null }) {
  const ctx = doc?.context;
  const hw = doc?.hardware;
  const solvers = useSolvers();
  const address = serviceAddress(ctx);
  return (
    <section className="settings-section" aria-labelledby="settings-h-about" data-testid="settings-section-about">
      <h3 id="settings-h-about" className="settings-title">
        {ABOUT.title}
      </h3>
      <p className="dim settings-desc">{ABOUT.description}</p>
      <div className="settings-fields">
        {ctx && <ReadOnlyRow label="Data folder" value={ctx.home} help="Your projects and these settings. Chosen when AeroForge starts, so it is not a setting." />}
        {ctx && <ReadOnlyRow label="State folder" value={ctx.state_dir} help="This computer's sign-in token and the saved API key; never part of your project data." />}
        {ctx?.components_dir && <ReadOnlyRow label="Component store" value={ctx.components_dir} help="Solvers and databases installed through Updates & Data." />}
        {ctx?.tools_dir && <ReadOnlyRow label="Tools folder" value={ctx.tools_dir} help="Searched first for solver programs (for example a build of AVL or XFOIL)." />}
        {address && <ReadOnlyRow label="Service address" value={address.value} help={address.help} />}
        {version && <ReadOnlyRow label="Version" value={version} mono={false} />}
        <SolverList solvers={solvers.data ?? (solvers.error ? null : [])} />
        {hw && (
          <ReadOnlyRow
            label="This computer"
            value={[hw.cpu_count ? `${hw.cpu_count} cores` : null, hw.total_memory_bytes ? `${formatBytes(hw.total_memory_bytes)} memory` : null, hw.platform].filter(Boolean).join(' · ')}
            mono={false}
          />
        )}
        {ctx?.host_app === 'desktop' && (
          <div className="banner info" data-testid="settings-desktop-card">
            Update checks and the update channel are in the app menu: Updates &amp; Data…
          </div>
        )}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
// confirmation
// ---------------------------------------------------------------------------------------------
function ConfirmDialog({
  title,
  children,
  actionLabel,
  cancelLabel = 'Cancel',
  danger = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  children: ReactNode;
  actionLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  useFocusTrap(box, cancel);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div
        ref={box}
        className="dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="settings-confirm-title"
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            onCancel();
          }
        }}
        data-testid="settings-confirm"
      >
        <h3 id="settings-confirm-title">{title}</h3>
        {children}
        <div className="actions">
          <button ref={cancel} type="button" className="btn" onClick={onCancel} data-testid="settings-confirm-cancel">
            {cancelLabel}
          </button>
          <button type="button" className={`btn ${danger ? 'danger' : 'primary'}`} onClick={onConfirm} data-testid="settings-confirm-ok">
            {actionLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

function LockIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" style={{ flex: 'none', verticalAlign: '-2px' }}>
      <path fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" d="M5 7V5a3 3 0 0 1 6 0v2" />
      <rect x="3" y="7" width="10" height="7" rx="1.5" fill="currentColor" />
    </svg>
  );
}
