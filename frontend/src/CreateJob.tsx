import { useEffect, useRef, useState, type FormEvent } from "react";
import { errorMessage, formatBytes, isActive, operations, RequestError, useResource, type Api, type Job, type Tool } from "./api";
import { ErrorNotice, JobList } from "./jobs";
import { advanced, operationFrom, ToolSettings, toolDetails } from "./tools";
import { imageDimensions } from "./imageDimensions";

const MIB = 1024 ** 2;
const accept = "image/jpeg,image/png,image/webp";
const mimeTypes = accept.split(",");
const hasActive = (jobs: Job[]) => jobs.some(isActive);

function keyFor(file: File) {
  return [file.name, file.size, file.lastModified].join(":");
}

function Preview({ file }: { file: File }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  return url && !failed ? <img src={url} alt="" width="56" height="56" decoding="async" loading="lazy"
    onError={() => setFailed(true)} /> : <span className="preview-fallback" aria-hidden="true">▧</span>;
}

function SourceImage({ file, tool }: { file: File; tool: Tool }) {
  const [dimensions, setDimensions] = useState<[number, number] | null>(null);
  useEffect(() => {
    let current = true;
    void imageDimensions(file).then((size) => {
      if (current) setDimensions(size);
    }).catch(() => undefined);
    return () => { current = false; };
  }, [file]);
  const pixels = dimensions ? dimensions[0] * dimensions[1] : 0;
  const isJpeg = file.type === "image/jpeg" || (!file.type && /\.jpe?g$/i.test(file.name));
  const hint = pixels > 8_000_000 && (advanced as readonly Tool[]).includes(tool)
    ? tool === "smart_fit" && isJpeg && pixels <= 24_000_000
      ? "Select Fit inside, choose a smaller output, and use a non-progressive JPEG."
      : "Resize the source to 8 MP or less for this tool."
    : "";
  return <>
    {pixels > 0 && pixels <= 8_000_000 ? <Preview file={file} /> : <span className="preview-fallback" aria-hidden="true">▧</span>}
    <div><strong>{file.name}</strong><small>{formatBytes(file.size)}
      {dimensions && ` · ${dimensions[0]} × ${dimensions[1]} · ${(pixels / 1_000_000).toLocaleString(undefined, { maximumFractionDigits: 2 })} MP`}
    </small>{hint && <small>{hint}</small>}</div>
  </>;
}

export default function CreateJob({ tool, api, visible, revision, onChange }: {
  tool: Tool; api: Api; visible: boolean; revision: number; onChange: () => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [submitted, setSubmitted] = useState<Job[]>([]);
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState("");
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const locked = useRef(false);
  const maxFiles = tool === "creator_studio" ? 1 : 5;
  const jobPath = submitted.length ? "/jobs?" + new URLSearchParams(submitted.map((job) => ["ids", job.id])) : null;
  const progress = useResource<Job[]>(api, visible ? jobPath : null, 3000, revision, hasActive);
  const results = progress.data ?? submitted;

  function add(newFiles: FileList) {
    if (locked.current || newFiles.length === 0) return;
    const existing = maxFiles === 1 ? [] : files;
    const list = [...new Map([...existing, ...Array.from(newFiles)].map((file) => [keyFor(file), file])).values()];
    if (list.some((file) => (file.type ? !mimeTypes.includes(file.type) : !/\.(?:jpe?g|png|webp)$/i.test(file.name)) || !file.size)) {
      setFileError("Choose a non-empty JPEG, PNG or WebP image.");
      return;
    }
    if (list.length > maxFiles || list.some((file) => file.size > 10 * MIB) ||
      list.reduce((total, file) => total + file.size, 0) > 12 * MIB) {
      setFileError(`Select up to ${maxFiles} ${maxFiles === 1 ? "image" : "images"}, 10 MiB each and 12 MiB total.`);
      return;
    }
    setFiles(list);
    setFileError("");
    setError("");
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked.current || uncertain || files.length === 0 || files.length > maxFiles) return;
    setError("");
    try {
      const parameters = operationFrom(new FormData(event.currentTarget), tool);
      const payload = new FormData();
      files.forEach((file) => payload.append("files", file));
      payload.set("operation", JSON.stringify(parameters));
      locked.current = true;
      setBusy(true);
      const { data } = await api<{ jobs: Job[] }>("/jobs", { method: "POST", body: payload });
      setSubmitted(data.jobs);
      setFiles([]);
      setFileError("");
      onChange();
    } catch (error) {
      if (error instanceof RequestError && (error.status === 0 || error.status === 503)) {
        setError(error.message + " Check Job history before resubmitting these files.");
        setUncertain(true);
        onChange();
      } else {
        setError(errorMessage(error));
      }
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return <section hidden={!visible} aria-labelledby="create-title">
    <header className="page-heading">
      <h1 id="create-title">Create a job</h1>
      <p>Choose a tool, add your images and set the output.</p>
    </header>
    <form className="editor" onSubmit={(event) => void submit(event)}>
      <fieldset disabled={busy} className="editor-panel panel">
        <legend className="visually-hidden">Source images</legend>
        <div className="panel-heading"><h2>Source images</h2><span>{files.length} / {maxFiles} selected</span></div>
        <div className={"dropzone" + (dragging ? " dragging" : "")}
          onDragOver={(event) => { event.preventDefault(); setDragging(!locked.current); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => { event.preventDefault(); setDragging(false); add(event.dataTransfer.files); }}>
          <span className="upload-symbol" aria-hidden="true">↑</span>
          <strong>Drop your images here</strong>
          <label className="button secondary file-picker">
            {files.length ? maxFiles === 1 ? "Replace image" : "Add images" : "Choose images"}
            <input aria-label="Upload images" type="file" accept={accept}
              multiple={maxFiles > 1} onChange={(event) => {
                if (event.target.files) add(event.target.files);
                event.target.value = "";
              }} />
          </label>
          <p>JPEG, PNG or WebP · {maxFiles === 1 ? "One image" : "Up to 5 images"} · 10 MiB each · 12 MiB total</p>
        </div>
        {files.length > 0 && <ul className="preview-list" aria-label="Selected images">{files.map((file) =>
          <li key={keyFor(file)}><SourceImage file={file} tool={tool} />
            <button className="button icon-button" aria-label={"Remove " + file.name} type="button" onClick={() => {
              setFiles((items) => items.filter((item) => keyFor(item) !== keyFor(file)));
              setFileError("");
            }}>×</button>
          </li>)}</ul>}
        <ErrorNotice message={files.length > maxFiles ? "Remove extra images to use Creator Studio." : fileError} />
        {(advanced as readonly Tool[]).includes(tool) && <p className="hint">{tool === "smart_fit"
          ? "Most sources: up to 8 MP. Fit inside supports up to 24 MP for non-progressive JPEGs with a smaller output."
          : "Source limit: up to 8 MP, subject to the workspace limit."}</p>}
      </fieldset>
      <fieldset disabled={busy} className="editor-panel panel">
        <legend className="visually-hidden">Processing settings</legend>
        <div className="panel-heading"><h2>Settings</h2></div>
        <label>Tool<select aria-label="Tool" value={tool} onChange={(event) => { window.location.hash = "create/" + event.target.value; }}>
          <optgroup label="Advanced">{advanced.map((name) => <option key={name} value={name}>{operations[name]}</option>)}</optgroup>
          <optgroup label="Essentials">{(Object.keys(operations) as Tool[]).filter((name) => !(advanced as readonly Tool[]).includes(name))
            .map((name) => <option key={name} value={name}>{operations[name]}</option>)}</optgroup>
        </select></label>
        <p className="hint">{toolDetails[tool]}</p>
        <ToolSettings key={tool} tool={tool} />
        <ErrorNotice message={error} />
        {uncertain && <div className="row-actions recovery"><a className="button secondary" href="#history">Check job history</a>
          <button className="button secondary" type="button" onClick={() => {
            setUncertain(false);
            setError("");
          }}>Allow resubmission</button></div>}
        <div className="editor-submit">
          <button className="button primary" type="submit" disabled={!files.length || files.length > maxFiles || busy || uncertain}>
            {busy ? "Submitting…" : "Start processing"} <span aria-hidden="true">→</span>
          </button>
        </div>
      </fieldset>
    </form>
    {results.length > 0 && <section className="section" aria-labelledby="current-jobs-title">
      <div className="section-heading"><div><h2 id="current-jobs-title">Current batch</h2>
        <p role="status">{results.filter(isActive).length} in progress · {results.filter((job) => job.status === "COMPLETED").length} completed
          · {results.filter((job) => job.status === "FAILED").length} failed</p></div>
        <button className="button secondary" type="button" onClick={progress.reload}>Refresh</button>
      </div>
      <ErrorNotice message={progress.error} retry={progress.reload} />
      <JobList jobs={results} api={api} onChange={onChange} />
    </section>}
  </section>;
}
