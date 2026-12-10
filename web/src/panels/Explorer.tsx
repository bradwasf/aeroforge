/** Project explorer: projects, revisions of the selected project, and the components tree. */
import { useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import { useModel, useProjects, useRevisions } from '../api/hooks';
import { queryCache } from '../api/query';
import type { RevisionInfo } from '../api/types';
import { ErrorBanner, Loading } from '../components/bits';
import { NewProjectDialog } from '../components/NewProjectDialog';
import { useCommands } from '../lib/commands';
import { revisionCountLabel, shortHash } from '../lib/format';
import { componentTree, type TreeNode } from '../lib/model';
import { app, log, patch, selectProject, useApp } from '../state/app';

function relTime(iso: string): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return iso;
  return new Date(t).toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

/** Roving-focus list keyboard handling: ↑/↓ move focus between `[data-rove]` rows. */
function roveKeys(e: React.KeyboardEvent<HTMLElement>) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const rows = [...e.currentTarget.querySelectorAll<HTMLElement>('[data-rove]')];
  const i = rows.indexOf(document.activeElement as HTMLElement);
  const n = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))];
  n?.focus();
  e.preventDefault();
}

function Projects() {
  const q = useProjects();
  const current = useApp((s) => s.project);
  const [creating, setCreating] = useState(false);
  useCommands(
    () => [
      { id: 'project.new', title: 'New project…', group: 'Project', shortcut: 'Mod+Alt+N', run: () => setCreating(true) },
      { id: 'project.refresh', title: 'Refresh projects', group: 'Project', run: () => queryCache.invalidate('projects') },
    ],
    [],
  );
  return (
    <section aria-label="Projects">
      <div className="section-head">
        Projects
        <span className="tools">
          <button className="btn ghost icon" title="New project (⌥⌘N)" aria-label="New project" onClick={() => setCreating(true)} data-testid="new-project">
            +
          </button>
        </span>
      </div>
      {q.status === 'loading' && <Loading what="projects" />}
      {q.error && <ErrorBanner error={q.error} />}
      {q.data && q.data.length === 0 && <div className="empty">No projects yet. Create one with “+” or the command palette.</div>}
      <ul className="list" role="listbox" aria-label="Projects" onKeyDown={roveKeys}>
        {q.data?.map((p) => (
          <li
            key={p.id}
            className="row clickable"
            role="option"
            aria-selected={p.id === current}
            tabIndex={0}
            data-rove
            data-testid={`project-${p.id}`}
            onClick={() => selectProject(p.id)}
            onKeyDown={(e) => e.key === 'Enter' && selectProject(p.id)}
            title={p.error ?? p.id}
          >
            <span className="grow">{p.name ?? p.id}</span>
            {p.log_integrity === 'broken' && (
              <span className="tag st-failed" data-testid={`log-broken-${p.id}`} title={`Event log integrity check failed: ${p.log_problem ?? ''}`}>
                log
              </span>
            )}
            {p.error ? <span className="tag st-failed">error</span> : <span className="faint num" title={p.revision_count == null ? 'revision count unknown' : undefined}>{revisionCountLabel(p.revision_count)}</span>}
          </li>
        ))}
      </ul>
      {creating && <NewProjectDialog onClose={() => setCreating(false)} />}
    </section>
  );
}

function RevisionRow({ r, viewing, project }: { r: RevisionInfo; viewing: boolean; project: string }) {
  const select = () => patch({ revision: r.is_head ? null : r.id, selection: app.get().selection });
  return (
    <li
      className="row clickable"
      role="option"
      aria-selected={viewing}
      tabIndex={0}
      data-rove
      data-testid={`revision-${r.id.slice(0, 12)}`}
      onClick={select}
      onKeyDown={(e) => e.key === 'Enter' && select()}
      title={`${r.id}\n${r.author} (${r.author_kind}) · ${r.timestamp}\n${r.message}`}
    >
      <span className="mono faint">{shortHash(r.id, 7)}</span>
      <span className="grow">{r.message}</span>
      {r.author_kind === 'ai_agent' && <span className="tag pv-ai_hypothesis">AI</span>}
      <span className={`tag ${r.status === 'approved' ? 'pv-human_approved' : 'faint'}`}>{r.status}</span>
      {r.is_head && <span className="tag solid" style={{ color: 'var(--accent)' }}>HEAD</span>}
      <span className="faint" style={{ fontSize: 'var(--fs-xs)' }}>
        {relTime(r.timestamp)}
      </span>
      <span className="sr-only">{project}</span>
    </li>
  );
}

function Revisions({ project }: { project: string }) {
  const q = useRevisions(project);
  const viewing = useApp((s) => s.revision);
  const sorted = useMemo(() => [...(q.data ?? [])].sort((a, b) => b.timestamp.localeCompare(a.timestamp)), [q.data]);
  const current = sorted.find((r) => (viewing ? r.id === viewing : r.is_head));
  useCommands(
    () => [
      {
        id: 'revision.approve',
        title: 'Approve viewed revision',
        group: 'Revision',
        enabled: () => (current && current.status === 'draft' ? true : 'viewed revision is not a draft'),
        run: async () => {
          if (!current) return;
          try {
            await api.approveRevision(project, current.id);
            log('info', project, `approved ${shortHash(current.id, 7)}`);
          } catch (e) {
            log('error', project, `approve failed: ${e instanceof Error ? e.message : String(e)}`);
          }
          queryCache.invalidate(`revisions:${project}`);
          queryCache.invalidate(`model:${project}`);
        },
      },
      {
        id: 'revision.checkout',
        title: 'Make viewed revision the head',
        group: 'Revision',
        enabled: () => (current && !current.is_head ? true : 'already the head'),
        run: async () => {
          if (!current) return;
          try {
            await api.setHead(project, current.id);
            patch({ revision: null });
          } catch (e) {
            log('error', project, `set head failed: ${e instanceof Error ? e.message : String(e)}`);
          }
          queryCache.invalidate(`revisions:${project}`);
        },
      },
      { id: 'revision.head', title: 'View head revision', group: 'Revision', run: () => patch({ revision: null }) },
    ],
    [project, current?.id, current?.status, current?.is_head],
  );
  return (
    <section aria-label="Revisions">
      <div className="section-head">
        Revisions
        {current && current.status === 'draft' && (
          <span className="tools">
            <button className="btn" onClick={() => void runApprove(project, current.id)} title="Approve this draft (human action)" data-testid="approve">
              Approve
            </button>
          </span>
        )}
      </div>
      {q.error && <ErrorBanner error={q.error} />}
      <ul className="list" role="listbox" aria-label="Revisions" onKeyDown={roveKeys}>
        {sorted.map((r) => (
          <RevisionRow key={r.id} r={r} project={project} viewing={r === current} />
        ))}
      </ul>
    </section>
  );
}

async function runApprove(project: string, id: string) {
  try {
    await api.approveRevision(project, id);
    log('info', project, `approved ${shortHash(id, 7)}`);
  } catch (e) {
    log('error', project, `approve failed: ${e instanceof Error ? e.message : String(e)}`);
  }
  queryCache.invalidate(`revisions:${project}`);
  queryCache.invalidate(`model:${project}`);
  queryCache.invalidate('projects');
}

function TreeItem({ n, depth, open, toggle }: { n: TreeNode; depth: number; open: Set<string>; toggle: (id: string) => void }) {
  const sel = useApp((s) => (s.selection?.kind === 'component' ? s.selection.path : null));
  const isOpen = open.has(n.id);
  const hasKids = n.children.length > 0;
  const select = () => patch({ selection: { kind: 'component', path: n.path }, right: 'parameters' });
  return (
    <>
      <li
        className="row clickable"
        role="treeitem"
        aria-level={depth + 1}
        aria-expanded={hasKids ? isOpen : undefined}
        aria-selected={sel === n.path}
        tabIndex={0}
        data-rove
        data-testid={`tree-${n.path}`}
        style={{ paddingLeft: 8 + depth * 14 }}
        onClick={() => (hasKids ? toggle(n.id) : select())}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            if (hasKids) toggle(n.id);
            else select();
          }
          else if (e.key === 'ArrowRight' && hasKids && !isOpen) toggle(n.id);
          else if (e.key === 'ArrowLeft' && hasKids && isOpen) toggle(n.id);
        }}
      >
        <span className="tree-twisty">{hasKids ? (isOpen ? '▾' : '▸') : ''}</span>
        <span className="grow">{n.label}</span>
        {n.kind && n.kind !== 'group' && n.kind !== 'section' && n.kind !== 'meta' && <span className="faint mono">{n.kind}</span>}
        {hasKids && <span className="faint num">{n.children.length}</span>}
      </li>
      {hasKids && isOpen && n.children.map((c) => <TreeItem key={c.id} n={c} depth={depth + 1} open={open} toggle={toggle} />)}
    </>
  );
}

function Components({ project }: { project: string }) {
  const revision = useApp((s) => s.revision);
  const q = useModel(project, revision);
  const tree = useMemo(() => (q.data ? componentTree(q.data.model) : []), [q.data]);
  const [open, setOpen] = useState<Set<string>>(() => new Set(['/geometry/wings', '/geometry/bodies', '/geometry/rotors']));
  const ref = useRef<HTMLUListElement>(null);
  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  useCommands(
    () => [
      {
        id: 'view.focusTree',
        title: 'Focus components tree',
        group: 'View',
        shortcut: 'Mod+Shift+E',
        global: true,
        run: () => {
          // in the narrow layout the explorer may be hidden: show it first, then focus
          patch({ pane: 'explorer' });
          setTimeout(() => ref.current?.querySelector<HTMLElement>('[data-rove]')?.focus(), 0);
        },
      },
    ],
    [],
  );
  return (
    <section aria-label="Components">
      <div className="section-head">
        Components
        {q.data && (
          <span className="tools faint mono" title={`model hash ${q.data.revision.model_hash}`}>
            {String((q.data.model as { meta?: { vehicle_class?: string } }).meta?.vehicle_class ?? '')}
          </span>
        )}
      </div>
      {q.status === 'loading' && <Loading what="model" />}
      {q.error && <ErrorBanner error={q.error} />}
      <ul className="list" role="tree" aria-label="Components" ref={ref} onKeyDown={roveKeys}>
        {tree.map((n) => (
          <TreeItem key={n.id} n={n} depth={0} open={open} toggle={toggle} />
        ))}
      </ul>
    </section>
  );
}

export function Explorer() {
  const project = useApp((s) => s.project);
  return (
    <div className="panel" data-testid="explorer">
      <div className="panel-body">
        <Projects />
        {project && <Revisions project={project} />}
        {project && <Components project={project} />}
      </div>
    </div>
  );
}
