import { useState } from "react";
import type { Collection, Detail, Issue, PublishedCandidate } from "./api";

class NumericLiteral {
  constructor(readonly source: string, readonly integer: boolean) {}
}

export function parseInspectorJson(text: string): unknown {
  return JSON.parse(text, (_key, value, context?: { source?: string }) => {
    if (typeof value !== "number") return value;
    const literal = context?.source;
    if (literal && !/^-?\d+$/.test(literal)) return new NumericLiteral(literal, false);
    if (literal === "-0") return new NumericLiteral(literal, true);
    if (!Number.isSafeInteger(value)) {
      return new NumericLiteral(literal ?? "Exact digits unavailable", !!literal);
    }
    return value;
  });
}

export function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value) && !(value instanceof NumericLiteral)
    ? value as Record<string, unknown> : undefined;
}

export function display(value: unknown) {
  if (typeof value === "string") return value;
  if (value instanceof NumericLiteral) return value.source;
  try { return JSON.stringify(value) ?? "Unavailable"; }
  catch { return "Expand JSON to inspect this value"; }
}

function typedValue(value: unknown) {
  const type = value instanceof NumericLiteral ? (value.integer ? "integer" : "number")
    : value === null ? "null" : Array.isArray(value) ? "array"
    : typeof value === "number" && Number.isInteger(value) ? "integer" : typeof value;
  const content = type === "object" || type === "array"
    ? "See assertion JSON"
    : typeof value === "string"
      ? JSON.stringify(value.slice(0, 2048)) + (value.length > 2048 ? "…" : "")
      : display(value);
  return <><code>{content}</code> <span className="muted">({type})</span></>;
}

export function AssertionFields({ value, persisted = false }: { value: unknown; persisted?: boolean }) {
  const assertion = object(value);
  if (!assertion) return null;
  const proposal = object(assertion.proposal);
  const fields: [string, unknown][] = [
    ["Proposed value", persisted ? assertion.proposed_value : proposal?.value],
    ["Proposed unit", persisted ? assertion.proposed_unit : proposal?.unit],
    ["Source expression", object(assertion.source)?.expression],
    ["Condition", assertion.condition], ["Rationale", assertion.rationale],
    ["Proposed ownership", assertion.owner_mode], ["Disposition", assertion.disposition],
    ["Source corroboration", assertion.source_support],
    ["Reconciliation candidacy", assertion.reconciliation_eligibility],
  ];
  return <dl className="metadata assertion-fields" aria-label={persisted ? "Persisted candidate fields" : "Recorded assertion fields"}>
    {fields.filter(([, entry]) => entry != null).map(([label, entry]) =>
      <div key={label}><dt>{label}</dt><dd>{typedValue(entry)}</dd></div>)}
  </dl>;
}

export function Copy({ value, label }: { value: string; label: string }) {
  const [feedback, setFeedback] = useState("");
  return <button className="quiet" type="button" onClick={async () => {
    try { await navigator.clipboard.writeText(value); setFeedback("Copied"); }
    catch { setFeedback("Clipboard unavailable"); }
  }} aria-label={label}>{feedback || label}</button>;
}

export function JsonTree({ value, path = "", name = "Response", root = true }: {
  value: unknown; path?: string; name?: string; root?: boolean;
}) {
  const [limit, setLimit] = useState(40);
  const [open, setOpen] = useState(root);
  const children = value !== null && typeof value === "object" && !(value instanceof NumericLiteral)
    ? Object.entries(value) : null;
  if (!children) return <div className="json-leaf"><code>{name}: {value instanceof NumericLiteral ? value.source : JSON.stringify(value)}</code>
    <Copy value={display(value)} label="Copy value" /><Copy value={path} label="Copy path" /></div>;
  return <details open={open} onToggle={event => setOpen(event.currentTarget.open)} className="json-node">
    <summary><code>{name}</code> <span className="muted">{Array.isArray(value) ? "Array" : "Object"} · {children.length}</span></summary>
    {open && <div className="json-children"><Copy value={path} label="Copy path" />
      {children.slice(0, limit).map(([key, child]) => <JsonTree key={key} name={key} value={child}
        path={`${path}/${key.replaceAll("~", "~0").replaceAll("/", "~1")}`} root={false} />)}
      {limit < children.length && <button onClick={() => setLimit(limit + 40)}>Show more children</button>}
    </div>}
  </details>;
}

export function Diagnostics({ issues, fatal = false }: { issues: Issue[]; fatal?: boolean }) {
  if (issues.length === 0) return null;
  return <section className="diagnostics"><h3>{fatal ? "Fatal response diagnostics" : "Quarantine diagnostics"}</h3>
    <ul>{issues.map((issue, index) => <li key={index}><code>{issue.path.map((part, i) =>
      typeof part === "number" ? `[${part}]` : `${i ? "." : ""}${part}`).join("") || "Response"}</code>
      <span>{issue.error_type} · {issue.category}</span></li>)}</ul></section>;
}

export type Assertion = {
  collection: Collection; index: number; original?: unknown; validated?: unknown;
  candidate?: PublishedCandidate; issues: Issue[]; state: string;
};

export function assertions(detail: Detail, parsed: unknown): Assertion[] {
  const rows = new Map<number, Assertion>();
  const original = object(parsed)?.assertions;
  const fatal = detail.attempt.validation === "fatal";
  const collection = "assertions" as const;
  if (Array.isArray(original) && original.length <= 512) {
    original.forEach((value, index) => rows.set(index, {
      collection, index, original: value, issues: [], state: fatal ? "Fatal response" : "Accepted",
    }));
  }
  for (const rejection of detail.rejections) {
    rows.set(rejection.index, { ...rows.get(rejection.index), ...rejection, state: "Quarantined" });
  }
  const accepted = detail.validated?.assertions;
  if (!fatal && Array.isArray(accepted)) {
    const candidates = new Map(detail.candidates.map(candidate => [candidate.ordinal, candidate]));
    accepted.forEach((validated, ordinal) => {
      const row = object(validated);
      if (typeof row?.ordinal !== "number" || !Number.isInteger(row.ordinal) ||
          row.ordinal < 1 || row.ordinal > 512 || row.local_ref !== `attribute-${row.ordinal}`) return;
      const index = row.ordinal - 1;
      const prior = rows.get(index);
      if (prior?.state === "Quarantined") return;
      const candidate = candidates.get(ordinal);
      rows.set(index, { collection, index, issues: [], state: "Accepted", ...prior, validated,
        candidate: candidate?.local_ref === row.local_ref ? candidate : undefined });
    });
  }
  return [...rows.values()].sort((a, b) => a.index - b.index);
}
