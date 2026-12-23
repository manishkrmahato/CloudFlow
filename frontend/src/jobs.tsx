import { useRef, useState } from "react";
import { errorMessage, formatBytes, operations, type Api, type Job } from "./api";

const statusLabels = { QUEUED: "Queued", PROCESSING: "Processing", COMPLETED: "Completed", FAILED: "Failed" };

export function ErrorNotice({ message, retry }: { message?: string; retry?: () => void }) {
  if (!message) return null;
  return <div className="notice error" role="alert"><span>{message}</span>
    {retry && <button type="button" className="text-button" onClick={retry}>Try again</button>}
  </div>;
}

export function JobList({ jobs, api, onChange, empty = "No jobs yet." }: {
  jobs: Job[]; api: Api; onChange: () => void; empty?: string;
}) {
  if (jobs.length === 0) return <p className="empty">{empty}</p>;
  return <div className="job-list">
    <div className="job-columns" aria-hidden="true"><span>File</span><span>Tool</span><span>Status</span><span>Action</span></div>
    <ul aria-label="Jobs">{jobs.map((job) => <JobEntry key={job.id} job={job} api={api} onChange={onChange} />)}</ul>
  </div>;
}

function JobEntry({ job, api, onChange }: { job: Job; api: Api; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [error, setError] = useState("");
  const [download, setDownload] = useState<{ url: string; expires: number }>();
  const completed = job.status === "COMPLETED";
  const failed = job.status === "FAILED";
  const result = job.result_metadata;

  async function action() {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError("");
    try {
      if (completed) {
        const { data } = await api<{ url: string; expires_in: number }>("/jobs/" + job.id + "/download");
        const url = new URL(data.url);
        if (!["http:", "https:"].includes(url.protocol)) throw new Error("The download link is invalid.");
        setDownload({ url: url.href, expires: Date.now() + data.expires_in * 1000 });
      } else {
        await api("/jobs/" + job.id + "/retry", { method: "POST" });
        onChange();
      }
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return <li className="job-entry">
    <div className="job-name">
      <span className="file-symbol" aria-hidden="true">▧</span>
      <div><strong>{job.filename}</strong><small>{job.preset_label ? job.preset_label + " · " : ""}
        {new Date(job.created_at).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
      </small></div>
    </div>
    <div className="job-tool">{operations[job.operation] ?? job.operation}
      {result && <small>{result.width} × {result.height} · {result.format.toUpperCase()} · {formatBytes(result.bytes)}</small>}
      {job.cache_hit && <small>Reused saved result</small>}
      {job.attempt_count > 1 && <small>Attempt {job.attempt_count}</small>}
    </div>
    <span className={"status status-" + job.status.toLowerCase()}>{statusLabels[job.status]}</span>
    <div className="job-action">
      {(completed || failed) && <button className="button secondary" type="button" onClick={() => void action()} disabled={busy}>
        {busy ? (completed ? "Preparing…" : "Retrying…") : completed ? (download ? "New link" : "Download") : "Retry"}
      </button>}
      {download && completed && <a className="button primary" href={download.url} target="_blank" rel="noreferrer"
        onClick={(event) => {
          if (Date.now() >= download.expires) {
            event.preventDefault();
            setDownload(undefined);
            setError("This download link expired. Choose Download to create another.");
          }
        }}>Save file <span aria-hidden="true">↓</span></a>}
    </div>
    {job.error_message && failed && <p className="job-error">{job.error_message}
      {job.error_message.includes("Could not meet") && <> Try a larger size target or adjust quality and dimensions in a new job.</>}
    </p>}
    {error && <div className="job-error"><ErrorNotice message={error} /></div>}
  </li>;
}
