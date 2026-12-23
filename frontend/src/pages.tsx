import { useEffect, useState } from "react";
import { isActive, operations, useResource, type Api, type Job } from "./api";
import { ErrorNotice, JobList } from "./jobs";
import { advanced, toolDetails } from "./tools";

const activeJobs = (jobs: Job[]) => jobs.some(isActive);
type Summary = { total: number; queued: number; processing: number; completed: number; failed: number };
const activeSummary = (summary: Summary) => summary.queued + summary.processing > 0;
const symbols = ["⌗", "⇣", "▤", "≋"];
const pageSize = 8;

export function Overview({ api, revision, onChange }: { api: Api; revision: number; onChange: () => void }) {
  const summary = useResource<Summary>(api, "/jobs/summary", 6000, revision, activeSummary);
  const recent = useResource<Job[]>(api, "/jobs?limit=4", 6000, revision, activeJobs);
  const counts = summary.data;
  return <>
    <header className="overview-heading">
      <div><h1>Workspace overview</h1><p>Prepare images, build workflows, and keep track of your results.</p></div>
      <a className="button primary" href="#create/smart_fit"><span aria-hidden="true">＋</span> New job</a>
    </header>
    <section className="summary" aria-label="Your job totals">
      {[
        ["Total jobs", counts?.total],
        ["In progress", counts && counts.queued + counts.processing],
        ["Completed", counts?.completed],
        ["Failed", counts?.failed],
      ].map(([label, count]) => <div className="stat" key={label}><span>{label}</span><strong>{count ?? "·"}</strong></div>)}
    </section>
    <ErrorNotice message={summary.error} retry={summary.reload} />
    <section className="section" aria-labelledby="tools-title">
      <div className="section-heading"><h2 id="tools-title">Image tools</h2><a className="text-link" href="#create/resize">Basic tools <span aria-hidden="true">→</span></a></div>
      <div className="tool-grid">{advanced.map((tool, index) => <a className="tool-card" key={tool} href={"#create/" + tool}>
        <span className="tool-symbol" aria-hidden="true">{symbols[index]}</span>
        <div><h3>{operations[tool]}</h3><p>{toolDetails[tool]}</p></div>
        <span className="tool-arrow" aria-hidden="true">↗</span>
      </a>)}</div>
    </section>
    <section className="section" aria-labelledby="recent-title">
      <div className="section-heading"><h2 id="recent-title">Recent activity</h2><a className="text-link" href="#history">View history <span aria-hidden="true">→</span></a></div>
      <ErrorNotice message={recent.error} retry={recent.reload} />
      {recent.data ? <JobList jobs={recent.data} api={api} onChange={onChange}
        empty="Your processed images and their results will appear here." /> : !recent.error && <p role="status" className="empty">Loading recent jobs…</p>}
    </section>
  </>;
}

export function History({ api, revision, onChange }: { api: Api; revision: number; onChange: () => void }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [tool, setTool] = useState("");
  const [offset, setOffset] = useState(0);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  const params = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
  if (query) params.set("q", query);
  if (status) params.set("status", status);
  if (tool) params.set("operation", tool);
  const jobs = useResource<Job[]>(api, "/jobs?" + params, 5000, revision, activeJobs);
  const nextOffset = jobs.headers?.get("X-Next-Offset");

  return <>
    <header className="page-heading"><h1>Job history</h1><p>Find past jobs, recover failures and download completed images.</p></header>
    <div className="history-filters panel">
      <label>Search by filename<input type="search" placeholder="e.g. cover-photo.jpg" value={search} maxLength={120}
        onChange={(event) => setSearch(event.target.value)} /></label>
      <label>Status<select aria-label="Status" value={status} onChange={(event) => { setOffset(0); setStatus(event.target.value); }}>
        <option value="">All statuses</option><option value="QUEUED">Queued</option><option value="PROCESSING">Processing</option>
        <option value="COMPLETED">Completed</option><option value="FAILED">Failed</option>
      </select></label>
      <label>Tool<select aria-label="Tool" value={tool} onChange={(event) => { setOffset(0); setTool(event.target.value); }}>
        <option value="">All tools</option>{Object.entries(operations).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
    </div>
    <div className="section-heading results-heading">
      <h2>Results</h2><button className="button secondary" type="button" onClick={jobs.reload}>Refresh</button>
    </div>
    <ErrorNotice message={jobs.error} retry={jobs.reload} />
    {jobs.data ? <JobList jobs={jobs.data} api={api} onChange={onChange}
      empty={query || status || tool ? "No jobs match these filters." : "No jobs yet."} />
      : !jobs.error && <p role="status" className="empty">Loading jobs…</p>}
    {(offset > 0 || nextOffset) && <nav className="pagination" aria-label="Job history pages">
      <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</button>
      <span role="status">Page {offset / pageSize + 1}</span>
      <button className="button secondary" disabled={!nextOffset || Number(nextOffset) > 10000}
        onClick={() => setOffset(Number(nextOffset))}>Next</button>
    </nav>}
  </>;
}

type Metrics = {
  queued_jobs: number; active_attempts: number; failed_jobs: number; retries_on_retained_jobs: number;
  pending_dispatches: number; active_workers: number; completions_15m: number; cache_hits_15m: number;
  jobs_per_minute_15m: number | string; processing_p95_seconds_15m: number | null;
  sqs_approximate: Record<string, string> | null;
};
export function Operations({ api }: { api: Api }) {
  const metrics = useResource<Metrics>(api, "/admin/metrics", 30000);
  const report = metrics.data;
  return <>
    <header className="page-heading split"><div><h1>Operations</h1><p>Worker activity, queue depth, and processing performance.</p></div>
      <button className="button secondary" type="button" onClick={metrics.reload}>Refresh metrics</button></header>
    <ErrorNotice message={metrics.error} retry={metrics.reload} />
    {!report && !metrics.error && <p role="status" className="empty">Loading operational metrics…</p>}
    {report && <>
      <div className="summary metrics-summary" aria-label="Worker and queue status">
        {[
          ["Active workers", report.active_workers], ["Queued jobs", report.queued_jobs],
          ["Active attempts", report.active_attempts], ["Pending dispatches", report.pending_dispatches],
        ].map(([label, value]) => <div className="stat" key={label}><span>{label}</span><strong>{value}</strong></div>)}
      </div>
      <div className="metrics-detail">
        <MetricGroup title="Last 15 minutes" rows={[
          ["Completed jobs", report.completions_15m], ["Cache hits", report.cache_hits_15m],
          ["Jobs per minute", Number(report.jobs_per_minute_15m).toFixed(2)],
          ["Processing p95", report.processing_p95_seconds_15m === null ? "No samples" : report.processing_p95_seconds_15m.toFixed(2) + " s"],
        ]} />
        <MetricGroup title="Current status" rows={[
          ["Failed jobs", report.failed_jobs], ["Retries on retained jobs", report.retries_on_retained_jobs],
          ["SQS visible (approx.)", report.sqs_approximate?.ApproximateNumberOfMessages ?? "Unavailable"],
          ["SQS in flight (approx.)", report.sqs_approximate?.ApproximateNumberOfMessagesNotVisible ?? "Unavailable"],
        ]} />
      </div>
    </>}
  </>;
}

function MetricGroup({ title, rows }: { title: string; rows: [string, string | number][] }) {
  return <section className="panel metric-panel"><h2>{title}</h2><dl>
    {rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
  </dl></section>;
}
