import { useEffect, useMemo, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, errorText, type Attempt, type Detail } from "./api";
import { Copy, Diagnostics, JsonTree, parseInspectorJson } from "./inspector";
import "./style.css";

const validationNames: Record<string, string> = {
  validated: "Fully validated", partial: "Partially validated", fatal: "Fatal response",
  empty: "Valid empty response", all_quarantined: "All assertions quarantined",
};
const recognitionAdmissionNames: Record<string, string> = {
  validated: "Equipment admitted",
  partial: "Equipment admitted · locator issues",
  fatal: "Recognition failed",
  empty: "No equipment recognized",
};
const validationName = (attempt: Attempt) => {
  if (!attempt.validation) return "Original not captured";
  return attempt.stage === "EQUIPMENT_RECOGNITION"
    ? recognitionAdmissionNames[attempt.validation]
    : validationNames[attempt.validation];
};
function sourcePages(row: Attempt) {
  if (row.page != null) return `Page ${row.page}`;
  return row.pages?.length ? `Pages ${row.pages.join(", ")}` : "Document scope";
}

const stageName = (row: Attempt) => row.stage === "EQUIPMENT_RECOGNITION" ? "Equipment recognition" : "Attribute extraction";
const date = (value: string | null) => value ? new Date(value).toLocaleString() : "Unavailable";
const retention = (row: Attempt) => row.retained === null ? "Not captured" :
  row.retained && row.expires_at && Date.parse(row.expires_at) > Date.now() ? "Within retention" : "Expired";

export function App() {
  const [signed, setSigned] = useState<boolean | null>(null);
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api("/attempts?limit=1", controller.signal).then(() => setSigned(true), (failure: Error) => {
      if (!controller.signal.aborted) { setSigned(false); if (failure.message !== "authentication_required") setError(errorText(failure)); }
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    function endSession() { setSigned(false); setError("Sign in again to view diagnostics."); }
    window.addEventListener("debugger-session-ended", endSession);
    return () => window.removeEventListener("debugger-session-ended", endSession);
  }, []);
  async function login(event: FormEvent) {
    event.preventDefault();
    setError("");
    try { await api("/login", undefined, { secret }); setSigned(true); }
    catch (failure) { setError(errorText(failure)); }
    finally { setSecret(""); }
  }
  return <>
    <header className="app-header"><div><strong>PowerForge</strong><span>Extraction Debugger</span></div>
      <div><span className="local">Local diagnostics</span>
        {signed && <button onClick={() => { setSigned(false); void api("/logout", undefined, {}).catch(() => null); }}>Sign out</button>}</div>
    </header>
    {signed === null ? <p className="notice">Checking operator session…</p> : signed ? <Workspace /> :
      <form className="login" onSubmit={login}><h1>Operator access</h1>
        <label>Startup secret<input value={secret} type="password" onChange={event => setSecret(event.target.value)}
          autoComplete="off" maxLength={1024} required /></label>
        <button className="primary">Sign in</button>{error && <p role="alert">{error}</p>}
      </form>}
  </>;
}

function Workspace() {
  const [identity, setIdentity] = useState("");
  const [query, setQuery] = useState("");
  const [validation, setValidation] = useState("");
  const [stage, setStage] = useState("");
  const [status, setStatus] = useState("");
  const [retained, setRetained] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const cursor = cursors.at(-1);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams();
    if (query) params.set("identity", query);
    if (validation) params.set("validation", validation);
    if (stage) params.set("stage", stage);
    if (status) params.set("status", status);
    if (retained) params.set("retention", retained);
    if (cursor) params.set("cursor", cursor);
    setLoading(true); setError("");
    api(`/attempts?${params}`, controller.signal).then(response => response.json()).then(data => {
      setAttempts(data.items); setNext(data.next_cursor); setLoading(false);
    }).catch(failure => { if (!controller.signal.aborted) { setError(errorText(failure)); setLoading(false); } });
    return () => controller.abort();
  }, [query, validation, retained, stage, status, cursor]);
  return <main className="workspace">
    <aside className="explorer"><h1>Attempts</h1>
      <form onSubmit={event => { event.preventDefault(); setQuery(identity.trim()); setCursors([]); }}>
        <label>Run or attempt UUID<input value={identity} onChange={event => setIdentity(event.target.value)} /></label>
        <div className="actions"><button className="primary">Search</button><button type="button"
          disabled={!identity.trim()} onClick={() => setSelected(identity.trim())}>Open attempt</button></div>
      </form>
      <div className="filters">
        <label>Stage<select value={stage} onChange={event => { setStage(event.target.value); setCursors([]); }}>
          <option value="">Any</option><option value="EQUIPMENT_RECOGNITION">Equipment recognition</option>
          <option value="ATTRIBUTE_EXTRACTION">Attribute extraction</option>
        </select></label>
        <label>Admission<select value={validation} onChange={event => { setValidation(event.target.value); setCursors([]); }}>
          <option value="">Any</option>{Object.entries(validationNames).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>Execution<select value={status} onChange={event => { setStatus(event.target.value); setCursors([]); }}>
          <option value="">Any</option><option value="COMPLETED">Completed</option><option value="FAILED">Failed</option><option value="CANCELLED">Cancelled</option>
        </select></label>
        <label>Retention<select value={retained} onChange={event => { setRetained(event.target.value); setCursors([]); }}>
          <option value="">Any</option><option value="true">Within retention</option><option value="false">Expired</option>
        </select></label>
      </div>
      {loading ? <p role="status">Loading attempts…</p> : error ? <p role="alert">{error}</p> :
        attempts.length ? <ul className="attempts">{attempts.map(row => <li key={row.attempt_id}>
          <button className="attempt" aria-pressed={row.attempt_id === selected} onClick={() => setSelected(row.attempt_id)}>
            <strong>{row.document}</strong><span>{sourcePages(row)} · Attempt {row.attempt_number} · {stageName(row)}</span>
            <span className="badge">{validationName(row)}</span><span>{row.status} · {retention(row)}</span>
            <small>{row.provider} · {row.model ?? "Model unavailable"}{row.duration_ms !== null && ` · ${row.duration_ms} ms`}</small>
            {row.stage !== "EQUIPMENT_RECOGNITION" && <small>{row.received ?? "—"} received · {row.accepted ?? "—"} accepted · {row.quarantined ?? "—"} quarantined</small>}
            <code>Run {row.run_id}</code><code>Attempt {row.attempt_id}</code><small>{date(row.finished_at)}</small>
          </button></li>)}</ul> : <p className="muted">No attempts match.</p>}
      <div className="actions"><button disabled={loading || cursors.length === 0} onClick={() => setCursors(cursors.slice(0, -1))}>Previous</button>
        <button disabled={loading || !next} onClick={() => next && setCursors([...cursors, next])}>Next</button></div>
    </aside>
    {selected ? <AttemptView key={selected} id={selected} /> :
      <div className="notice"><h2>Choose an attempt</h2><p>Search by run UUID or open an extraction attempt directly.</p></div>}
  </main>;
}

function AttemptView({ id }: { id: string }) {
  const [detail, setDetail] = useState<Detail>();
  const [error, setError] = useState("");
  const [rawError, setRawError] = useState("");
  const [raw, setRaw] = useState<string>();
  const [expanded, setExpanded] = useState(false);
  const [, refresh] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => refresh(value => value + 1), 15000);
    return () => window.clearInterval(timer);
  }, []);
  const [busy, setBusy] = useState(false);
  const fatalJSON = detail?.fatal.some(issue => issue.category === "JSON");
  const parsed = useMemo((): unknown => {
    if (raw !== undefined && !fatalJSON) {
      try { return parseInspectorJson(raw); } catch { /* show raw text */ }
    }
  }, [raw, fatalJSON]);
  useEffect(() => {
    const controller = new AbortController();
    api(`/attempts/${encodeURIComponent(id)}`, controller.signal)
      .then(response => response.text()).then(body => setDetail(parseInspectorJson(body) as Detail))
      .catch(failure => { if (!controller.signal.aborted) setError(errorText(failure)); });
    return () => controller.abort();
  }, [id]);
  if (error) return <p className="notice" role="alert">{error}</p>;
  if (!detail) return <p className="notice" role="status">Loading attempt…</p>;
  const row = detail.attempt;
  const recognition = row.stage === "EQUIPMENT_RECOGNITION";
  const retained = retention(row);
  async function reveal() {
    setBusy(true); setRawError("");
    try {
      const response = await api(`/attempts/${id}/original`, undefined, {});
      setRaw(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await response.arrayBuffer()));
    }
    catch (failure) { setRawError(errorText(failure)); }
    finally { setBusy(false); }
  }
  async function exportOriginal() {
    setBusy(true);
    try {
      const response = await api(`/attempts/${id}/export`, undefined, {});
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `extraction-${row.attempt_id}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) { setRawError(errorText(failure)); }
    finally { setBusy(false); }
  }
  return <div className={expanded ? "inspection inspector-expanded" : "inspection"}>
    <section className="overview">
      <h2>{row.document}</h2><p className="muted">{sourcePages(row)} · Attempt {row.attempt_number} · {stageName(row)}</p>
      <div className="badges"><span className="badge">{validationName(row)}</span><span className="badge">{row.status}</span>
        <span className="badge">{retained}</span></div>
      <dl className="metrics">{Object.entries(recognition ? { "Published equipment": row.published } : { Received: row.received, Accepted: row.accepted,
        Quarantined: row.quarantined, Published: row.published }).map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}</dl>
      <details><summary>Execution and response metadata</summary>
        <dl className="metadata">{Object.entries({
          "Run UUID": row.run_id, "Attempt UUID": row.attempt_id, "Finished": date(row.finished_at),
          "Provider and model": `${row.provider} · ${row.model ?? "Model unavailable"}`, "Recorded call duration": row.duration_ms === null ? null : `${row.duration_ms} ms`,
          "Input tokens": row.input_tokens, "Cached input tokens": row.cached_input_tokens, "Output tokens": row.output_tokens,
          "Estimated cost": row.cost === null ? null : `USD ${row.cost} · ${row.pricing_basis}`, "Output bytes": row.output_bytes,
          "Response SHA-256": row.output_sha256, "Expiry": date(row.expires_at), "Stage error": row.error_code,
          "Request SHA-256": detail.request_sha256, "Accepted SHA-256": detail.result_sha256,
          Schema: detail.schema_version, Prompt: detail.prompt_version, "Reasoning effort": detail.requested_reasoning_effort, "Stage fingerprint": detail.configuration_fingerprint,
          ...(!recognition && { "Output contract": row.output_version }),
        }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd><code>{value ?? "Unavailable"}</code>
          {label.endsWith("UUID") && typeof value === "string" && <Copy value={value} label={`Copy ${label}`} />}</dd></div>)}</dl>
      </details>
      <Diagnostics issues={detail.fatal} fatal />
      <Diagnostics issues={detail.rejections.flatMap((rejection) => rejection.issues)} />
      <div className="actions"><button className="primary" disabled={retained !== "Within retention" || busy || raw !== undefined} onClick={() => void reveal()}>
        {busy ? "Verifying…" : raw === undefined ? "Reveal original response" : "Original response verified"}</button>
        <button disabled={retained !== "Within retention" || busy || !!rawError}
          onClick={() => { if (window.confirm("Export a confidential original response? Keep the file private and follow the audit retention policy.")) void exportOriginal(); }}>Export original</button>
        {raw !== undefined && <button onClick={() => { setRaw(undefined); }}>Hide original</button>}</div>
      {rawError && <p role="alert">{rawError}</p>}
    </section>
    <section className="details">
      <h2>{recognition ? "Document inventory" : "Document attribute assertions"}</h2>
      {detail.validated ? <JsonTree value={detail.validated} name="Admitted document result" /> :
        <p className="muted">No admitted document result was recorded for this attempt.</p>}
      {raw !== undefined && (parsed === undefined ? <pre>{raw}</pre> : <JsonTree value={parsed} name="Original response" />)}
    </section>
  </div>;
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
