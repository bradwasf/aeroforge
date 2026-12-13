/**
 * Settings controls, one per registry type (docs/design/settings.md §1):
 * int/float (unit suffix, bounds), duration (s / min / h) and bytes (MiB / GiB) stored in SI,
 * nullable ("No limit" disables the input), enum (segmented for up to three options, else a
 * select with each option's description), bool, path and text lists, project list, secret
 * (never pre-filled, never read back), the display-unit table, and read-only values with Copy.
 *
 * A control reports a valid value with `onChange`, and text it cannot read as a value with
 * `onInvalid` (the row shows it and Save waits until it is fixed).
 */
import { useId, useState, type KeyboardEvent, type ReactNode } from 'react';
import { displayUnitsFor } from '../../lib/units';
import {
  bestUnit,
  formatValue,
  fromUnit,
  IMPERIAL_UNITS,
  mcpClientSnippet,
  normalizeUnits,
  parseNumber,
  same,
  solverLine,
  toUnit,
  UNIT_QUANTITIES,
  unitsFor,
  type FieldDesc,
  type InstalledComponent,
  type McpClient,
  type UnitChoice,
} from '../../lib/settings';

export interface ControlProps {
  field: FieldDesc;
  /** The value shown: the unsaved edit if there is one, else the stored value. */
  value: unknown;
  /** The stored value (for a secret: `{set, origin, updated, matches}`). */
  stored: unknown;
  /** Whether `value` is an unsaved edit. */
  drafted: boolean;
  onChange: (value: unknown) => void;
  onInvalid: (message: string | null) => void;
  /** id of the main input (the row's label points at it) and of the help/error text. */
  id: string;
  /** id of the row's label: the accessible name of a control that is a group, which a
   * `<label htmlFor>` cannot name. */
  labelId?: string;
  describedBy: string;
  invalid?: boolean;
  disabled?: boolean;
  projects?: readonly { id: string; name?: string | null }[];
  /** Ask the service to check a value without saving it (path lists, on blur). */
  check?: (value: unknown) => void;
  /** id of a datalist of suggestions (text fields). */
  listId?: string;
}

export function FieldControl(p: ControlProps) {
  switch (p.field.type) {
    case 'int':
    case 'float':
    case 'duration':
    case 'bytes':
      return p.field.nullable ? <Nullable {...p} /> : <NumberControl {...p} />;
    case 'enum':
      return <EnumControl {...p} />;
    case 'bool':
      return <BoolControl {...p} />;
    case 'string':
    case 'path':
      return <TextControl {...p} />;
    case 'path_list':
    case 'string_list':
      return <ListControl {...p} />;
    case 'project_list':
      return <ProjectListControl {...p} />;
    case 'secret':
      return <SecretControl {...p} />;
    case 'unit_map':
      return <UnitMapControl {...p} />;
    default:
      return <span className="dim mono">{formatValue(p.field, p.value)}</span>;
  }
}

// ---------------------------------------------------------------------------------------------
// numbers, durations, sizes
// ---------------------------------------------------------------------------------------------
const numText = (v: unknown, unit: UnitChoice | null): string => (typeof v === 'number' ? String(unit ? toUnit(v, unit) : v) : '');

function NumberControl(p: ControlProps & { disabledByNull?: boolean }) {
  const { field: f } = p;
  const units = unitsFor(f.type);
  const start = typeof p.value === 'number' ? p.value : typeof f.default === 'number' ? f.default : null;
  const [unit, setUnit] = useState<UnitChoice | null>(units ? bestUnit(start ?? 0, units) : null);
  const [text, setText] = useState(numText(p.value, unit));
  // Follow the value when it changes from outside (Reset, Discard, another window); a change
  // this control made itself already matches the text, which then stays as typed.
  const [synced, setSynced] = useState(p.value);
  if (!same(synced, p.value)) {
    setSynced(p.value);
    const n = parseNumber(text);
    const typed = n === null ? null : unit ? fromUnit(n, unit, f.type) : n;
    if (!same(typed, p.value)) {
      const u = units && typeof p.value === 'number' ? bestUnit(p.value, units) : unit;
      if (u !== unit) setUnit(u);
      setText(numText(p.value, u));
    }
  }

  const commit = (t: string, u: UnitChoice | null) => {
    const n = parseNumber(t);
    if (n === null) {
      p.onInvalid(t.trim() ? 'Enter a number.' : `${f.label} cannot be empty.`);
      return;
    }
    const v = u ? fromUnit(n, u, f.type) : n;
    if ((f.type === 'int' || f.type === 'bytes') && !Number.isInteger(v)) {
      p.onInvalid('Enter a whole number.');
      return;
    }
    p.onInvalid(null);
    p.onChange(v);
  };
  const disabled = p.disabled || p.disabledByNull;
  const suffix = !units && f.unit ? f.unit : null;
  return (
    <span className="hstack settings-num">
      <input
        id={p.id}
        className={`input num${p.invalid ? ' invalid' : ''}`}
        inputMode={f.type === 'int' || f.type === 'bytes' ? 'numeric' : 'decimal'}
        value={disabled && p.disabledByNull ? '' : text}
        placeholder={p.disabledByNull ? (f.null_label ?? '') : undefined}
        disabled={disabled}
        aria-invalid={p.invalid || undefined}
        aria-describedby={p.describedBy}
        onChange={(e) => {
          setText(e.target.value);
          commit(e.target.value, unit);
        }}
        data-testid={`setting-input-${f.key}`}
      />
      {units && unit && (
        <select
          className="select"
          aria-label={`${f.label}: unit`}
          value={unit.id}
          disabled={disabled}
          onChange={(e) => {
            const u = units.find((x) => x.id === e.target.value) ?? unit;
            setUnit(u);
            // the value stays and is shown in the new unit; text that was not a number is
            // replaced by it, so its error goes too
            if (typeof p.value === 'number') {
              setText(numText(p.value, u));
              p.onInvalid(null);
            } else commit(text, u);
          }}
          data-testid={`setting-unit-${f.key}`}
        >
          {units.map((u) => (
            <option key={u.id} value={u.id}>
              {u.id}
            </option>
          ))}
        </select>
      )}
      {suffix && <span className="dim mono">{suffix}</span>}
    </span>
  );
}

/** A nullable number: a checkbox with the null label ("No limit") disables the input. */
function Nullable(p: ControlProps) {
  const { field: f } = p;
  const isNull = p.value === null || p.value === undefined;
  // the last limit shown, restored when "No limit" is unticked again
  const [last, setLast] = useState<unknown>(isNull ? null : p.value);
  if (!isNull && !same(last, p.value)) setLast(p.value);
  const fallback = () => last ?? f.default ?? f.minimum ?? (f.exclusive_minimum != null ? f.exclusive_minimum + 1 : 1);
  return (
    <span className="hstack" style={{ flexWrap: 'wrap' }}>
      <label className="hstack">
        <input
          type="checkbox"
          checked={isNull}
          disabled={p.disabled}
          onChange={(e) => {
            p.onInvalid(null);
            p.onChange(e.target.checked ? null : fallback());
          }}
          data-testid={`setting-null-${f.key}`}
        />
        {f.null_label ?? 'None'}
      </label>
      <NumberControl {...p} disabledByNull={isNull} />
    </span>
  );
}

// ---------------------------------------------------------------------------------------------
// choices
// ---------------------------------------------------------------------------------------------
interface Choice {
  value: unknown;
  label: string;
  description: string;
}
const NULL_KEY = '\u0000null';
const choiceKey = (v: unknown) => (v === null || v === undefined ? NULL_KEY : JSON.stringify(v));

function EnumControl(p: ControlProps) {
  const { field: f } = p;
  const choices: Choice[] = [...(f.nullable ? [{ value: null, label: f.null_label ?? 'None', description: '' }] : []), ...f.options.map((o) => ({ value: o.value, label: o.label, description: o.description }))];
  const current = choices.find((c) => same(c.value, p.value));
  if (choices.length <= 3) return <Segmented {...p} choices={choices} />;
  return (
    <span className="stack" style={{ gap: 2 }}>
      <select
        id={p.id}
        className={`select${p.invalid ? ' invalid' : ''}`}
        value={choiceKey(p.value)}
        disabled={p.disabled}
        aria-describedby={p.describedBy}
        onChange={(e) => {
          const c = choices.find((x) => choiceKey(x.value) === e.target.value);
          if (c) p.onChange(c.value);
        }}
        data-testid={`setting-input-${f.key}`}
      >
        {!current && <option value={choiceKey(p.value)}>{String(p.value)}</option>}
        {choices.map((c) => (
          <option key={choiceKey(c.value)} value={choiceKey(c.value)}>
            {c.label}
          </option>
        ))}
      </select>
      {current?.description && (
        <span className={`field-hint${String(current.value) === 'agent' && f.guard === 'agent_limit' ? ' warn-text' : ''}`} data-testid={`setting-option-help-${f.key}`}>
          {current.description}
        </span>
      )}
    </span>
  );
}

/** Up to three options: a group of buttons that behaves as a radio group. */
function Segmented(p: ControlProps & { choices: Choice[] }) {
  const { field: f, choices } = p;
  const idx = choices.findIndex((c) => same(c.value, p.value));
  const current = choices[idx];
  const move = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const n = (i + d + choices.length) % choices.length;
    p.onChange(choices[n]!.value);
    const sib = e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role=radio]')[n];
    sib?.focus();
  };
  return (
    <span className="stack" style={{ gap: 2 }}>
      <span className="hstack settings-segmented" role="radiogroup" id={p.id} aria-labelledby={p.labelId} aria-describedby={p.describedBy} data-testid={`setting-input-${f.key}`}>
        {choices.map((c, i) => {
          const on = i === idx;
          return (
            <button
              key={choiceKey(c.value)}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on || (idx < 0 && i === 0) ? 0 : -1}
              className={`btn${on ? ' on' : ''}`}
              disabled={p.disabled}
              onClick={() => p.onChange(c.value)}
              onKeyDown={(e) => move(e, i)}
              title={c.description || undefined}
            >
              {c.label}
            </button>
          );
        })}
      </span>
      {current?.description && <span className="field-hint">{current.description}</span>}
    </span>
  );
}

function BoolControl(p: ControlProps) {
  const { field: f } = p;
  if (f.nullable)
    return (
      <select
        id={p.id}
        className="select"
        value={p.value === null || p.value === undefined ? '' : p.value ? 'on' : 'off'}
        disabled={p.disabled}
        aria-describedby={p.describedBy}
        onChange={(e) => p.onChange(e.target.value === '' ? null : e.target.value === 'on')}
        data-testid={`setting-input-${f.key}`}
      >
        <option value="">{f.null_label ?? 'Default'}</option>
        <option value="on">On</option>
        <option value="off">Off</option>
      </select>
    );
  return (
    <input id={p.id} type="checkbox" checked={p.value === true} disabled={p.disabled} aria-describedby={p.describedBy} onChange={(e) => p.onChange(e.target.checked)} data-testid={`setting-input-${f.key}`} />
  );
}

// ---------------------------------------------------------------------------------------------
// text, paths, lists
// ---------------------------------------------------------------------------------------------
function TextControl(p: ControlProps) {
  const { field: f } = p;
  // an empty field means "not set" for a setting that may be empty
  return (
    <input
      id={p.id}
      className={`input${f.type === 'path' ? ' mono' : ''}${p.invalid ? ' invalid' : ''}`}
      style={{ width: '100%', maxWidth: 420 }}
      value={typeof p.value === 'string' ? p.value : ''}
      placeholder={f.nullable ? (f.null_label ?? '') : undefined}
      disabled={p.disabled}
      spellCheck={false}
      autoComplete="off"
      list={p.listId}
      aria-invalid={p.invalid || undefined}
      aria-describedby={p.describedBy}
      onChange={(e) => p.onChange(e.target.value === '' && f.nullable ? null : e.target.value)}
      onBlur={() => f.type === 'path' && typeof p.value === 'string' && p.check?.(p.value)}
      data-testid={`setting-input-${f.key}`}
    />
  );
}

function ListControl(p: ControlProps) {
  const { field: f } = p;
  const items = Array.isArray(p.value) ? (p.value as unknown[]).map(String) : [];
  const set = (next: string[]) => p.onChange(next);
  const isPath = f.type === 'path_list';
  return (
    <div className="stack settings-list" style={{ gap: 4 }} id={p.id} role="group" aria-labelledby={p.labelId} aria-describedby={p.describedBy} data-testid={`setting-input-${f.key}`}>
      {items.length === 0 && <span className="faint">{isPath ? 'No folders.' : 'None.'}</span>}
      {items.map((it, i) => (
        <span className="hstack" key={i}>
          <input
            className={`input${isPath ? ' mono' : ''}`}
            style={{ flex: 1, minWidth: 0, maxWidth: 420 }}
            value={it}
            aria-label={`${f.label} ${i + 1}`}
            placeholder={isPath ? '/absolute/folder' : f.key === 'components.sources' ? 'https://…/index.json' : 'pattern'}
            disabled={p.disabled}
            spellCheck={false}
            onChange={(e) => set(items.map((x, j) => (j === i ? e.target.value : x)))}
            onBlur={() => p.check?.(items)}
          />
          <button type="button" className="btn" disabled={p.disabled} onClick={() => set(items.filter((_, j) => j !== i))} aria-label={`Remove ${it || `entry ${i + 1}`}`}>
            Remove
          </button>
        </span>
      ))}
      <span>
        <button type="button" className="btn" disabled={p.disabled || (f.max_items != null && items.length >= f.max_items)} onClick={() => set([...items, ''])}>
          Add {isPath ? 'folder' : f.key === 'components.sources' ? 'source' : 'entry'}
        </button>
      </span>
    </div>
  );
}

function ProjectListControl(p: ControlProps) {
  const { field: f } = p;
  const all = p.value === null || p.value === undefined;
  const chosen = new Set(Array.isArray(p.value) ? (p.value as string[]) : []);
  const projects = p.projects ?? [];
  // projects that are allowed but no longer exist stay listed, so they can be removed
  const ids = [...projects.map((x) => x.id), ...[...chosen].filter((id) => !projects.some((x) => x.id === id))];
  return (
    <div className="stack" style={{ gap: 4 }} id={p.id} role="group" aria-labelledby={p.labelId} aria-describedby={p.describedBy} data-testid={`setting-input-${f.key}`}>
      <label className="hstack">
        <input type="checkbox" checked={all} disabled={p.disabled} onChange={(e) => p.onChange(e.target.checked ? null : [])} data-testid={`setting-null-${f.key}`} />
        {f.null_label ?? 'All projects'}
      </label>
      {!all && (
        <div className="stack settings-checklist" style={{ gap: 2 }}>
          {ids.length === 0 && <span className="faint">No projects yet.</span>}
          {ids.map((id) => {
            const name = projects.find((x) => x.id === id)?.name;
            return (
              <label className="hstack" key={id}>
                <input
                  type="checkbox"
                  checked={chosen.has(id)}
                  disabled={p.disabled}
                  onChange={(e) => p.onChange(e.target.checked ? [...chosen, id] : [...chosen].filter((x) => x !== id))}
                />
                {name ?? id}
                {name && name !== id && <span className="faint mono">{id}</span>}
              </label>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// secret: write-only
// ---------------------------------------------------------------------------------------------
interface SecretState {
  set?: boolean;
  origin?: string | null;
  matches?: boolean;
}

function SecretControl(p: ControlProps) {
  const { field: f } = p;
  const st = (p.stored ?? {}) as SecretState;
  const [replacing, setReplacing] = useState(false);
  // The input is uncontrolled: what is typed lives only in the DOM property and in the draft,
  // never in a rendered `value` attribute (which page.content() or getAttribute would show).
  // Clearing it means a new, empty input: `generation` is its key.
  const [generation, setGeneration] = useState(0);
  // after a save or a discard the draft is gone: forget what was typed
  const [wasDrafted, setWasDrafted] = useState(p.drafted);
  if (wasDrafted !== p.drafted) {
    setWasDrafted(p.drafted);
    if (!p.drafted) {
      setGeneration((g) => g + 1);
      setReplacing(false);
    }
  }
  if (p.drafted && p.value === null)
    return (
      <span className="hstack" data-testid={`setting-input-${f.key}`}>
        <span className="warn-text">The saved key will be removed when you save.</span>
        <button type="button" className="btn" onClick={() => p.onChange(undefined)}>
          Keep it
        </button>
      </span>
    );
  if (st.set && !replacing)
    return (
      <span className="hstack" style={{ flexWrap: 'wrap' }} data-testid={`setting-input-${f.key}`}>
        <span data-testid="secret-state">
          Key saved{st.origin ? ` for ${st.origin}` : ''}
          {st.matches === false && <span className="warn-text"> · not sent: the server URL is now another server</span>}
        </span>
        <button type="button" className="btn" disabled={p.disabled} onClick={() => setReplacing(true)}>
          Replace
        </button>
        <button type="button" className="btn danger" disabled={p.disabled} onClick={() => p.onChange(null)}>
          Remove
        </button>
      </span>
    );
  return (
    <span className="hstack" data-testid={`setting-input-${f.key}`}>
      <input
        key={generation}
        id={p.id}
        type="password"
        className={`input mono${p.invalid ? ' invalid' : ''}`}
        style={{ width: 280 }}
        placeholder={st.set ? 'New key' : 'No key saved'}
        autoComplete="new-password"
        spellCheck={false}
        disabled={p.disabled}
        aria-describedby={p.describedBy}
        onChange={(e) => {
          // an empty field is no change (the saved key, if any, stays)
          p.onChange(e.target.value === '' ? undefined : e.target.value);
        }}
        data-testid="secret-input"
      />
      {st.set && (
        <button
          type="button"
          className="btn"
          onClick={() => {
            setReplacing(false);
            setGeneration((g) => g + 1);
            p.onChange(undefined);
          }}
        >
          Cancel
        </button>
      )}
    </span>
  );
}

// ---------------------------------------------------------------------------------------------
// display units
// ---------------------------------------------------------------------------------------------
function UnitMapControl(p: ControlProps) {
  const { field: f } = p;
  const map = (p.value && typeof p.value === 'object' ? p.value : {}) as Record<string, string>;
  const set = (si: string, u: string) => p.onChange(normalizeUnits({ ...map, [si]: u }));
  const preset = same(normalizeUnits(map), {}) ? 'si' : same(normalizeUnits(map), IMPERIAL_UNITS) ? 'imperial' : 'custom';
  return (
    <div className="stack" style={{ gap: 6, width: '100%' }} id={p.id} role="group" aria-labelledby={p.labelId} aria-describedby={p.describedBy} data-testid={`setting-input-${f.key}`}>
      <span className="hstack" role="radiogroup" aria-labelledby={`${p.labelId ?? ''} ${p.id}-preset`.trim()}>
        <span id={`${p.id}-preset`} className="dim">
          Preset
        </span>
        {(
          [
            ['si', 'SI', {}],
            ['imperial', 'Imperial', IMPERIAL_UNITS],
          ] as const
        ).map(([id, label, units]) => (
          <button key={id} type="button" role="radio" aria-checked={preset === id} className={`btn${preset === id ? ' on' : ''}`} disabled={p.disabled} onClick={() => p.onChange({ ...units })}>
            {label}
          </button>
        ))}
        {preset === 'custom' && <span className="faint">Custom</span>}
      </span>
      <table className="grid settings-units">
        <tbody>
          {UNIT_QUANTITIES.map(([si, label]) => {
            const opts = displayUnitsFor(si);
            const cur = map[si] ?? si;
            return (
              <tr key={si}>
                <td>{label}</td>
                <td>
                  <select className="select mono" aria-label={`${label} unit`} value={cur} disabled={p.disabled || opts.length < 2} onChange={(e) => set(si, e.target.value)}>
                    {!opts.includes(cur) && <option value={cur}>{cur}</option>}
                    {opts.map((u) => (
                      <option key={u} value={u}>
                        {u === '1' ? 'ratio (1)' : u}
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// read-only values
// ---------------------------------------------------------------------------------------------
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState<'copied' | 'failed' | null>(null);
  return (
    <>
      <button
        type="button"
        className="btn"
        aria-label={`Copy ${label}`}
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(
            () => setDone('copied'),
            () => setDone('failed'),
          );
        }}
      >
        Copy
      </button>
      <span className="faint" role="status" aria-live="polite">
        {done === 'copied' ? 'Copied' : done === 'failed' ? 'Select and copy it' : ''}
      </span>
    </>
  );
}

/** A read-only setting: its value and a Copy button. */
export function ReadOnlyRow({ label, value, help, mono = true, children }: { label: string; value: string; help?: string; mono?: boolean; children?: ReactNode }) {
  const id = useId();
  return (
    <div className="settings-row" data-testid={`setting-readonly-${label}`}>
      <div className="settings-label">
        <span id={`${id}-l`}>{label}</span>
        {help && <span className="dim settings-help">{help}</span>}
      </div>
      <div className="settings-control hstack" style={{ flexWrap: 'wrap' }}>
        <span className={mono ? 'mono' : undefined} aria-labelledby={`${id}-l`} style={{ overflowWrap: 'anywhere' }}>
          {value}
        </span>
        <CopyButton text={value} label={label} />
        {children}
      </div>
    </div>
  );
}

/** "Connect a client": the MCP client configuration for this installation, ready to copy. */
export function McpConnect({ client }: { client: McpClient }) {
  const id = useId();
  const text = mcpClientSnippet(client);
  return (
    <div className="settings-row" data-testid="settings-mcp-connect">
      <div className="settings-label">
        <span id={`${id}-l`}>Connect a client</span>
        <span id={`${id}-h`} className="dim settings-help">
          Add this to the MCP client&apos;s own configuration for your user (not to a project file an AI agent could edit). What the client may do is set above.
        </span>
      </div>
      <div className="settings-control stack" style={{ gap: 6, alignItems: 'stretch' }}>
        {!client.available && <span className="warn-text">This copy of AeroForge does not include the MCP server, so a client cannot start it yet.</span>}
        <pre className="mono settings-snippet" tabIndex={0} aria-labelledby={`${id}-l`} aria-describedby={`${id}-h`} data-testid="settings-mcp-snippet">
          {text}
        </pre>
        <span className="hstack">
          <CopyButton text={text} label="client configuration" />
        </span>
      </div>
    </div>
  );
}

/** User-provided tools the component manager registered (read-only). */
export function ExternalTools({ tools }: { tools: readonly InstalledComponent[] | null }) {
  const id = useId();
  return (
    <div className="settings-row" data-testid="settings-external-tools">
      <div className="settings-label">
        <span id={`${id}-l`}>External tools</span>
        <span className="dim settings-help">
          Programs you built or installed yourself and registered as components, for example a build of AVL or XFOIL. Registering one runs it once to check its version, so it is done with aeroforge components register-external in a terminal, where you confirm it.
        </span>
      </div>
      <div className="settings-control">
        {tools === null ? (
          <span className="faint">Could not be listed.</span>
        ) : tools.length === 0 ? (
          <span className="faint">None registered.</span>
        ) : (
          <ul className="settings-readonly-list" aria-labelledby={`${id}-l`}>
            {tools.map((t) => (
              <li key={`${t.id}-${t.version}-${t.revision}`}>
                <strong>{t.id}</strong> {t.detected_version ?? t.version}: <span className="mono">{t.path}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

/** Solvers this service can use, and why one cannot be (read-only; in About). */
export function SolverList({ solvers }: { solvers: readonly { id: string; name: string; available: boolean; version?: string | null; reason?: string }[] | null }) {
  const id = useId();
  return (
    <div className="settings-row" data-testid="settings-solvers">
      <div className="settings-label">
        <span id={`${id}-l`}>Solvers</span>
        <span className="dim settings-help">What analyses can use on this computer. Installing, updating and removing solvers is in Updates &amp; Data.</span>
      </div>
      <div className="settings-control">
        {solvers === null ? (
          <span className="faint">Could not be listed.</span>
        ) : solvers.length === 0 ? (
          <span className="faint">No solver is registered.</span>
        ) : (
          <ul className="settings-readonly-list" aria-labelledby={`${id}-l`}>
            {solvers.map((s) => (
              <li key={s.id} data-available={s.available || undefined}>
                <strong>{s.name}</strong> <span className={s.available ? 'dim' : 'warn-text'}>{solverLine(s)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
