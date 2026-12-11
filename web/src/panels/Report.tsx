/**
 * Report export: generate a report on the service for the viewed revision and list stored
 * reports. Generation is a background job on the service (202 + job); `state/reports.ts` polls
 * it until the report is ready and keeps the state while this tab is hidden.
 *
 * Report files need the API token, which never goes into a URL, so they are fetched with the
 * header and saved as downloads (`blob:`). Opened from disk, report.html enforces its own
 * Content-Security-Policy (no scripts, no network). It is not rendered inside the UI: an
 * `about:srcdoc` or `blob:` document inherits the UI's policy, whose `style-src 'self'` would
 * strip the report's inline styles.
 */
import { useState } from 'react';
import { api, downloadFile } from '../api/client';
import { useReports, useRevisions } from '../api/hooks';
import { ErrorBanner, Loading } from '../components/bits';
import { shortHash } from '../lib/format';
import { useStore } from '../lib/store';
import { useApp } from '../state/app';
import { cancelReport, generateReport, reportBusy, reportStore } from '../state/reports';

/** Files every generated report contains (aeroforge.service.report: report.html, report.md, evidence.json). */
const REPORT_FILES = ['report.html', 'report.md', 'evidence.json'];

export function Report() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const reports = useReports(project);
  const revs = useRevisions(project);
  const [compareTo, setCompareTo] = useState<string>('');
  const [downloadError, setDownloadError] = useState<unknown>(null);
  const job = useStore(reportStore, (s) => s);
  const busy = reportBusy(job, project);
  const mine = job.project === project;
  const generate = () => project && void generateReport(project, revision, compareTo || null);
  if (!project) return <div className="empty">Select a project.</div>;
  return (
    <div className="panel" data-testid="report">
      <div className="toolbar">
        <button className="btn primary" onClick={generate} disabled={busy} data-testid="generate-report">
          {busy ? 'Generating…' : 'Generate report'}
        </button>
        {busy && (
          <>
            <span className="pill st-running" data-testid="report-job" data-state={job.job?.state ?? 'starting'}>
              <span className="dot" /> {job.job ? `job ${job.job.id.slice(0, 8)}` : 'starting'}
              {typeof job.job?.progress.stage === 'string' ? ` · ${job.job.progress.stage}` : ''}
            </span>
            <button className="btn ghost" onClick={() => void cancelReport()} disabled={!job.job} data-testid="cancel-report">
              Cancel
            </button>
          </>
        )}
        {mine && !busy && job.done && (
          <span className="ok-text" data-testid="report-ready">
            report {job.done.id} ready
          </span>
        )}
        {mine && !busy && job.job?.state === 'cancelled' && <span className="warn-text">report job cancelled</span>}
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
      {mine && <ErrorBanner error={job.error} />}
      <ErrorBanner error={downloadError} />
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
                  {r.complete === false && (
                    <span
                      className="tag st-failed"
                      data-testid={`report-incomplete-${r.id}`}
                      title={`The job writing this report stopped part-way; missing: ${(r.missing ?? []).join(', ')}. Generate it again.`}
                    >
                      incomplete
                    </span>
                  )}
                  {REPORT_FILES.filter((f) => !(r.missing ?? []).includes(f)).map((f) => (
                    <button
                      key={f}
                      className="btn ghost"
                      data-testid={`download-${r.id}-${f}`}
                      title={`Download ${f}`}
                      onClick={() => {
                        setDownloadError(null);
                        downloadFile(api.reportFileUrl(project, r.id, f), `${r.id}-${f}`).catch((e: unknown) => setDownloadError(e));
                      }}
                    >
                      {f}
                    </button>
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
