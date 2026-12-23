import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { errorMessage, operations, request, RequestError, type Api, type Tool, type User } from "./api";
import CreateJob from "./CreateJob";
import { ErrorNotice } from "./jobs";
import { History, Operations, Overview } from "./pages";

const sessionKey = "cloudflow_token";

function Brand() {
  return <span className="brand"><span className="brand-mark" aria-hidden="true">C</span><span>cloudflow<span className="brand-dot">.</span></span></span>;
}

function readRoute() {
  const [page, name] = window.location.hash.slice(1).split("/");
  const tool = name && Object.hasOwn(operations, name) ? name as Tool : "smart_fit";
  return { page: page === "create" || page === "history" || page === "operations" ? page : "overview", tool };
}

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem(sessionKey) ?? "");
  const [notice, setNotice] = useState("");

  function startSession(token: string) {
    localStorage.setItem(sessionKey, token);
    setToken(token);
    setNotice("");
    window.location.hash = "overview";
  }

  const endSession = useCallback((expired = false) => {
    localStorage.removeItem(sessionKey);
    setToken("");
    setNotice(expired ? "Your session expired. Sign in to continue." : "");
    window.location.hash = "overview";
  }, []);

  const api = useCallback<Api>(async (path, init) => {
    try {
      return await request(path, init, token);
    } catch (error) {
      if (error instanceof RequestError && error.status === 401 && !init?.signal?.aborted &&
        localStorage.getItem(sessionKey) === token) endSession(true);
      throw error;
    }
  }, [token, endSession]);

  return token ? <Workspace key={token} api={api} onSignOut={endSession} /> : <Auth onSuccess={startSession} notice={notice} />;
}

function Auth({ onSuccess, notice }: { onSuccess: (token: string) => void; notice: string }) {
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const locked = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked.current) return;
    const fields = new FormData(event.currentTarget);
    const password = String(fields.get("password") ?? "");
    const length = Array.from(password).length;
    if (register && (length < 8 || length > 128)) {
      setError("Password must contain 8 to 128 characters.");
      return;
    }
    if (!register && length > 128) {
      setError("Password must contain 1 to 128 characters.");
      return;
    }
    locked.current = true;
    setBusy(true);
    setError("");
    try {
      const { data } = await request<{ access_token: string }>("/auth/" + (register ? "register" : "login"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: fields.get("email"), password }),
      });
      onSuccess(data.access_token);
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return <main className="auth-shell">
    <section className="auth-card panel">
      <Brand />
      <h1>{register ? "Create your account" : "Sign in to CloudFlow"}</h1>
      <p>{register ? "Start processing images in your private workspace." : "Access your image tools and saved results."}</p>
      <form onSubmit={(event) => void submit(event)} className="fields">
        <label>Email<input name="email" type="email" autoComplete="email" required /></label>
        <label>Password<input name="password" type="password" aria-describedby={register ? "password-hint" : undefined}
          autoComplete={register ? "new-password" : "current-password"} required /></label>
        {register && <p id="password-hint" className="hint">Use 8 to 128 characters. Avoid common or easy-to-guess passwords.</p>}
        <ErrorNotice message={error || notice} />
        <button type="submit" className="button primary" disabled={busy}>{busy ? "Please wait…" : register ? "Create account" : "Sign in"} <span aria-hidden="true">→</span></button>
      </form>
      <p className="auth-switch">{register ? "Already have an account?" : "New to CloudFlow?"}{" "}
        <button type="button" className="text-button" disabled={busy} onClick={() => { setRegister(!register); setError(""); }}>
          {register ? "Sign in" : "Create account"}
        </button>
      </p>
    </section>
  </main>;
}

const nav = [
  { id: "overview", label: "Overview", symbol: "◫" },
  { id: "create", label: "Create", symbol: "＋" },
  { id: "history", label: "History", symbol: "◷" },
  { id: "operations", label: "Operations", symbol: "▥" },
] as const;

function Workspace({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const [route, setRoute] = useState(readRoute);
  const [user, setUser] = useState<User>();
  const [error, setError] = useState("");
  const [identityRefresh, setIdentityRefresh] = useState(0);
  const [revision, setRevision] = useState(0);
  const update = () => setRevision((value) => value + 1);

  useEffect(() => {
    const onRoute = () => setRoute((previous) => {
      const next = readRoute();
      return next.page === "create" ? next : { ...next, tool: previous.tool };
    });
    window.addEventListener("hashchange", onRoute);
    return () => window.removeEventListener("hashchange", onRoute);
  }, []);
  useEffect(() => { window.scrollTo(0, 0); }, [route.page]);
  useEffect(() => {
    const controller = new AbortController();
    void api<User>("/auth/me", { signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted) return;
      setUser(data);
      setError("");
    }).catch((error) => { if (!controller.signal.aborted) setError(errorMessage(error)); });
    return () => controller.abort();
  }, [api, identityRefresh]);

  const title = nav.find((item) => item.id === route.page)?.label;
  return <div className="workspace">
    <a className="skip" href="#workspace-main" onClick={(event) => {
      event.preventDefault();
      document.getElementById("workspace-main")?.focus();
    }}>Skip to content</a>
    <aside className="sidebar">
      <div className="sidebar-top"><a href="#overview" aria-label="CloudFlow overview"><Brand /></a>
        <button className="button secondary mobile-signout" onClick={() => onSignOut()}>Sign out</button></div>
      <nav aria-label="Workspace">
        {nav.filter((item) => item.id !== "operations" || user?.is_admin).map((item) =>
          <a key={item.id} href={item.id === "create" ? "#create/" + route.tool : "#" + item.id}
            aria-current={item.id === route.page ? "page" : undefined}>
            <span aria-hidden="true" className="nav-symbol">{item.symbol}</span>{item.label}
          </a>)}
      </nav>
      <div className="sidebar-account"><span className="avatar" aria-hidden="true">{user?.email[0].toUpperCase() ?? "C"}</span>
        <div><strong title={user?.email}>{user?.email ?? "CloudFlow account"}</strong>
          <button className="text-button" onClick={() => onSignOut()}>Sign out</button></div>
      </div>
    </aside>
    <div className="workspace-body">
      <header className="topbar"><span>Workspace <span aria-hidden="true">/</span> <strong>{title}</strong></span>
        {user && <span className="topbar-account">{user.email}</span>}</header>
      <main id="workspace-main" tabIndex={-1} className="content">
        <ErrorNotice message={error} retry={() => setIdentityRefresh((value) => value + 1)} />
        {route.page === "overview" && <Overview api={api} revision={revision} onChange={update} />}
        <CreateJob api={api} tool={route.tool} visible={route.page === "create"} revision={revision} onChange={update} />
        {route.page === "history" && <History api={api} revision={revision} onChange={update} />}
        {route.page === "operations" && (user?.is_admin ? <Operations api={api} /> :
          <header className="page-heading"><h1>Operations</h1><p>{user ? "Administrator access is required." : "Checking your access…"}</p></header>)}
      </main>
    </div>
  </div>;
}
