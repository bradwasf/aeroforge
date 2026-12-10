/** Report export: generate a report on the service for the viewed revision and list stored reports. */
import { useState } from 'react';
import { api } from '../api/client';
import { useReports, useRevisions } from '../api/hooks';
import { queryCache } from '../api/query';
import { ErrorBanner, Loading } from '../components/bits';
import { useCommands } from '../lib/commands';
import { shortHash } from '../lib/format';
import { log, patch, useApp } from '../state/app';

/** Files every generated report contains (aeroforge.service.report: report.html, report.md, evidence.json). */
const REPORT_FILES = ['report.html', 'report.md', 'evidence.json'];

export function Report() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const reports = useReports(project);
  const revs = useRevisions(project);
  const [compareTo, setCompareTo] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const generate = async () => {
    if (!project) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.generateReport(project, { revision, compare_to: compareTo || null });
      log('info', project, `report ${r.id} generated`);
      await queryCache.invalidate(`reports:${project}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  useCommands(
    () => [
      { id: 'view.report', title: 'Show report export', group: 'View', shortcut: 'Alt+6', run: () => patch({ center: 'report' }) },
      { id: 'report.generate', title: 'Generate report for viewed revision', group: 'Report', run: generate, enabled: () => (project ? true : 'no project') },
    ],
    [project, revision, compareTo],
  );
  if (!project) return <div className="empty">Select a project.</div>;
  return (
    <div className="panel" data-testid="report">
      <div className="toolbar">
        <button className="btn primary" onClick={() => void generate()} disabled={busy} data-testid="generate-report">
          {busy ? 'Generating…' : 'Generate report'}
        </button>
        <label className="hstack">
          compare to
          <select className="select mono" value={compareTo} onChange={(e) => setCompareTo(e.target.value)}>
            <option value="">(none)</option>
            {revs.data?.map((r) => (
              <option key={r.id} value={r.id}>
                {shortHash(r.id, 7)} {r.message.slice(0, 40)}
              </option>
            ))}
          </select>
        </label>
        <span className="dim">The service writes the report from stored results, with provenance, into the project’s reports/ directory.</span>
      </div>
      <ErrorBanner error={error} />
      <div className="panel-body">
        {reports.status === 'loading' && !reports.data && <Loading what="reports" />}
        {reports.error && <ErrorBanner error={reports.error} />}
        {reports.data && reports.data.length === 0 && <div className="empty">No reports yet.</div>}
        <table className="grid">
          <tbody>
            {reports.data?.map((r) => (
              <tr key={r.id} data-testid={`report-${r.id}`}>
                <td className="mono">{r.id}</td>
                <td className="dim mono">{shortHash(r.revision, 7)}</td>
                <td className="dim mono">{r.compare_to ? `vs ${shortHash(r.compare_to, 7)}` : ''}</td>
                <td className="dim">{r.generated_at}</td>
                <td>
                  {REPORT_FILES.map((f) => (
                    <a key={f} className="btn ghost" href={api.reportFileUrl(project, r.id, f)} target="_blank" rel="noreferrer">
                      {f}
                    </a>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
