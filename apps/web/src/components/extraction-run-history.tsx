"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { docButtonClass, StatusChip } from "@/components/documents-ui";
import { EvidencePagination, PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { itemActive, itemLabel, OperationAction, OperationProgress, useExtractionOperations } from "@/components/extraction-lifecycle";
import type { UpdateEvidenceRoute } from "@/components/extraction-evidence-panel";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { apiErrorOf } from "@/lib/api";
import { getHistory, getRunDetail, getRunSources, getSourceLayout, runHistoryAction, runState, type DocumentScope, type HistoryRun, type RunAttempt, type SourceBinding } from "@/lib/extraction";
import { pageRanges } from "@/lib/extraction-operations";
import { formatDateShort } from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";

const label = (stage: string) => stage === "EQUIPMENT_RECOGNITION" ? "Equipment recognition"
  : stage === "ATTRIBUTE_EXTRACTION" ? "Attribute extraction" : readableKey(stage);

export const clearEvidenceContext = {
  equipmentGroup: null, candidate: null, fragment: null, groupCursor: null,
  memberCursor: null, returnPage: null, search: null, pageScope: null, equipmentType: null,
  mapping: null, kind: null, origin: null, ownership: null, review: null,
};

export function ExtractionRunHistory({ scope, runId, update, canMutate, currentProcessingId, onReextract }: {
  scope: DocumentScope; runId: string | null; update: UpdateEvidenceRoute;
  canMutate: boolean; currentProcessingId?: string | null; onReextract: (run: HistoryRun, forceOcrPages: number[]) => void;
}) {
  const [cursor, setCursor] = useState<string | null>(null);
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const operations = useExtractionOperations(scope, scope.documentId);
  const query = useQuery({
    queryKey: [...key, "history", cursor],
    queryFn: ({ signal }) => getHistory(scope, cursor, signal),
    refetchInterval: ({ state }) => jobInterval(!!state.data?.items.some((run) => isRunning(run.status)), state.fetchFailureCount),
  });
  const entries = operations.items.flatMap((operation) => operation.items
    .filter((item) => item.revision_document_id === scope.documentId).map((item) => ({ operation, item })));
  const active = entries.find(({ item }) => itemActive(item));
  const preAdmission = entries.filter(({ item }) => !item.extraction.run_id && !itemActive(item));
  const activeRun = active?.item.extraction.run_id ??
    query.data?.items.find((run) => isRunning(run.status))?.id;
  const count = (query.data?.total ?? 0) - Number(!!activeRun);
  const currentRun = query.data?.items.find((run) => run.id === activeRun);
  const select = (id: string) => {
    const run = query.data?.items.find((entry) => entry.id === id);
    update({
      ...(id !== runId ? { ...clearEvidenceContext, page: run?.selected_pages[0] ?? 1 } : {}),
      extractionRun: id, evidenceTab: null,
    });
  };
  return <div className="space-y-3">
    <header className="space-y-1">
      <h2 className="m-0 text-workspace-subheading font-bold">Extraction runs</h2>
      <p className="m-0 text-workspace-caption text-muted">Monitor progress and review previous runs</p>
      {query.data && <p className="m-0 text-workspace-label font-semibold">
        {active || activeRun ? `1 active · ${Math.max(0, count)} previous runs` : `${count} ${count === 1 ? "run" : "runs"}`}
      </p>}
    </header>
    {(query.isPending || operations.pending) && <p role="status" className="text-workspace-caption text-muted">Loading Run Logs…</p>}
    {query.error && <PanelMessage error retry={() => void query.refetch()}>{apiErrorOf(query.error).detail}</PanelMessage>}
    {operations.error && <PanelMessage error>Operation progress could not be refreshed.</PanelMessage>}
    {active ? <section className="space-y-2 rounded-md border border-border bg-soft/60 p-3">
      <RunHeading title="Current operation" state={itemLabel(active.item)} date={active.operation.created_at} />
      {active.operation.items.length > 1 && <p className="m-0 text-workspace-caption text-muted">Batch · {active.operation.items.length} documents</p>}
      <OperationProgress item={active.item} />
      {canMutate && active.item.can_cancel && <OperationAction scope={scope} {...active} action="cancel" />}
    </section> : currentRun && <RunCard scope={scope} run={currentRun} title="Current operation"
      canMutate={canMutate} active currentProcessingId={currentProcessingId} onResults={select} onReextract={onReextract} />}
    {!operations.pending && query.data?.items.length === 0 && !preAdmission.length && !active && <PanelMessage>No extraction runs for this document.</PanelMessage>}
    {preAdmission.map((entry) => <section key={entry.operation.id} className="space-y-2 rounded-md border border-border p-3 text-workspace-caption">
      <RunHeading title="Preparation operation" state={itemLabel(entry.item)} date={entry.operation.created_at} />
      <p className="m-0 text-muted">Pages {pageRanges(entry.item.pages)} · No extraction run admitted</p>
      {entry.item.blocked_reason && <p className="m-0 text-warning">{readableKey(entry.item.blocked_reason)}</p>}
      {canMutate && !active && (entry.item.layout.can_retry || entry.item.can_resume) && <OperationAction scope={scope} {...entry} action="retry" />}
    </section>)}
    {query.data?.items.filter((run) => run.id !== activeRun).map((run, index) => (
      <RunCard key={run.id} scope={scope} run={run} title={!cursor && index === 0 ? "Latest finished run" : "Previous run"}
        canMutate={canMutate && !active && !activeRun} currentProcessingId={currentProcessingId}
        onResults={select} onReextract={onReextract} />
    ))}
    {query.data && <EvidencePagination page={query.data} onChange={setCursor} />}
  </div>;
}

function RunHeading({ title, state, date }: { title: string; state: string; date: string }) {
  return <div className="flex items-start justify-between gap-2">
    <div className="text-workspace-label"><strong>{title}</strong>
      <p className="m-0 text-workspace-caption text-muted">{formatDateShort(date)}</p>
    </div>
    <StatusChip tone={state === "Completed" ? "green" : state === "Failed" || state === "Partially completed" ? "yellow" : "gray"}>{state}</StatusChip>
  </div>;
}

function RunCard({ scope, run, title, canMutate, active = false, currentProcessingId, onResults, onReextract }: {
  scope: DocumentScope; run: HistoryRun; title: string; canMutate: boolean; active?: boolean;
  currentProcessingId?: string | null; onResults: (id: string) => void; onReextract: (run: HistoryRun, forceOcrPages: number[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [action, setAction] = useState<"retry" | "cancel" | null>(null);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const client = useQueryClient();
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const detail = useQuery({
    queryKey: [...key, "run", run.id], queryFn: ({ signal }) => getRunDetail(scope, run.id, signal),
    enabled: active || open || run.status === "FAILED" || run.status === "PARTIALLY_COMPLETED",
  });
  const canReextract = canMutate && !active && currentProcessingId === run.processing_run_id;
  const sources = useQuery({
    queryKey: [...key, "sources", run.id],
    queryFn: ({ signal }) => getRunSources(scope, run.id, signal),
    enabled: open && canReextract,
  });
  const data = detail.data;
  const latest = new Map<string, RunAttempt>();
  for (const attempt of data?.attempts ?? []) {
    const key = `${attempt.stage}:${attempt.page_numbers.join(",")}`;
    if ((latest.get(key)?.attempt_number ?? 0) < attempt.attempt_number) latest.set(key, attempt);
  }
  const failed = [...new Set([...latest.values()].filter((attempt) => attempt.status === "FAILED")
    .flatMap((attempt) => attempt.page_numbers))].sort((a, b) => a - b);
  const unknown = action === "retry" && !!data?.attempts.some((attempt) => attempt.retryable && attempt.error_code === "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN");
  const canView = run.status === "COMPLETED" || (run.equipment_count ?? 0) > 0 || (run.attribute_count ?? 0) > 0 || data?.can_browse_candidates;
  async function submit() {
    if (!action || busy || (unknown && !ack)) return;
    setError(null);
    setBusy(true);
    try {
      await runHistoryAction(scope, run.id, action, ack);
      setAction(null);
      await client.invalidateQueries({ queryKey: keys.extraction(scope.projectId, scope.revisionId) });
    } catch (error) { setError(apiErrorOf(error).detail); }
    finally { setBusy(false); }
  }
  return <section className="space-y-2 rounded-md border border-border bg-panel p-3 text-workspace-caption">
    <RunHeading title={title} state={runState(run).label} date={run.created_at} />
    <p className="m-0 text-muted">Pages {pageRanges(run.selected_pages)} · {run.pages_processed}/{run.selected_pages.length} requested pages {active ? "finished" : "succeeded"}</p>
    {!active && canView && <p className="m-0 text-muted">{run.equipment_count ?? 0} equipment · {run.attribute_count ?? 0} attributes</p>}
    {failed.length > 0 ? <p className="m-0 text-warning">Failed pages {pageRanges(failed)}</p> :
      run.error_code && <p className="m-0 text-warning">{readableKey(run.error_code)}</p>}
    {(active || open) && ["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"].map((stage) => {
      const items = [...latest.values()].filter((attempt) => attempt.stage === stage);
      return items.length > 0 && <p key={stage} className="m-0 text-muted">{label(stage)} · {items.filter((item) => item.status === "COMPLETED").length}/{items.length}</p>;
    })}
    <div className="flex flex-wrap gap-2">
      {canView && <button type="button" className={docButtonClass("tiny")} onClick={() => onResults(run.id)}>View results</button>}
      {canMutate && data?.can_retry && <button type="button" className={docButtonClass("primary", "tiny")} onClick={() => { setAck(false); setAction("retry"); }}>Retry</button>}
      {canMutate && active && data?.can_cancel && <button type="button" className={docButtonClass("tiny")} onClick={() => setAction("cancel")}>Cancel extraction</button>}
    </div>
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-semibold">Run details</summary>
      <p className="break-all text-muted">Pinned processing source {run.processing_run_id}</p>
      {canReextract && <button type="button" className={docButtonClass("tiny")} disabled={!sources.isSuccess}
        onClick={() => onReextract(run, sources.data!.items.filter((item) => item.force_ocr).map((item) => item.page_number))}>Re-extract</button>}
      {canReextract && sources.error && <PanelMessage error retry={() => void sources.refetch()}>The original source selection is unavailable.</PanelMessage>}
      {canMutate && !active && !canReextract && <p className="text-muted">The original processing source is unavailable for a new review.</p>}
      {open && <RunDiagnostics scope={scope} run={run} attempts={data?.attempts ?? []} />}
    </details>
    {action && <ConfirmDialog presentation="workspace" title={action === "retry" ? "Retry extraction?" : "Cancel extraction?"}
      message={action === "retry" ? "Resume eligible work on this run. Successful stages and the pinned source are retained." : "Stop the remaining work for this document only. Published results remain accessible. Calls already sent may still incur charges."}
      confirmLabel={busy ? "Submitting…" : action === "retry" ? "Retry" : "Cancel extraction"}
      confirmDisabled={busy || (unknown && !ack)} danger={action === "cancel"}
      onConfirm={() => void submit()} onCancel={() => { if (!busy) setAction(null); }}
      controls={<>{unknown && <label className="mb-3 flex gap-2"><input type="checkbox" checked={ack} onChange={(event) => setAck(event.target.checked)} />
        I acknowledge that an earlier provider outcome is unknown and another call may be charged.</label>}
        {error && <p role="alert" className="text-danger">{error}</p>}</>} />}
  </section>;
}

function RunDiagnostics({ scope, run, attempts }: { scope: DocumentScope; run: HistoryRun; attempts: RunAttempt[] }) {
  const [open, setOpen] = useState(false);
  const sources = useQuery({
    queryKey: [...keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId), "sources", run.id],
    queryFn: ({ signal }) => getRunSources(scope, run.id, signal), enabled: open,
  });
  return <details className="mt-2" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer">Technical diagnostics</summary>
    <p className="break-all">Run {run.id} · {run.model} · {run.profile_version}</p>
    {sources.error && <PanelMessage error retry={() => void sources.refetch()}>Pinned source bindings are unavailable.</PanelMessage>}
    {!!sources.data?.items.length && <ul className="space-y-1 break-all">
      {sources.data.items.map((binding) => <li key={binding.page_id}>
        Page {binding.page_number} · Preparation {binding.prepared_result_id} · Layout {binding.spatial_result_id}
        <SourceLayoutDetails scope={scope} binding={binding} />
      </li>)}
    </ul>}
    <ol className="list-none space-y-2 p-0" aria-label="Extraction attempts">
      {attempts.map((attempt) => <Attempt key={attempt.id} attempt={attempt} />)}
    </ol>
  </details>;
}

function SourceLayoutDetails({ scope, binding }: { scope: DocumentScope; binding: SourceBinding }) {
  const [open, setOpen] = useState(false);
  const layout = useQuery({
    queryKey: [...keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId), "layout", binding.spatial_result_id],
    queryFn: ({ signal }) => getSourceLayout(scope, binding, signal),
    enabled: open,
  });
  return (
    <details className="break-normal" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer">Source layout</summary>
      {open && layout.isPending && <p role="status">Loading source layout…</p>}
      {layout.error && <PanelMessage error retry={() => void layout.refetch()}>Source layout unavailable.</PanelMessage>}
      {layout.data && layout.data.manifest.tables.length === 0 && <p>No resolved tables on this page.</p>}
      {layout.data?.manifest.unresolved.map((item) => <p key={item.ref}>{readableKey(item.reason)}</p>)}
      {layout.data?.manifest.tables.map((table, index) => (
        <section key={table.ref} className="mt-2 overflow-x-auto">
          <h4>Source table {index + 1} · {table.rows} rows by {table.columns} columns</h4>
          <p>{readableKey(table.structure_basis)} · Headers {readableKey(table.header_basis).toLowerCase()}</p>
          <table className="mt-1 text-left">
            <caption className="sr-only">Source cell positions and reading counts</caption>
            <thead><tr><th scope="col">Cell</th><th scope="col">Source readings</th></tr></thead>
            <tbody>{table.cells.map((cell) => (
              <tr key={cell.ref}><td className="pr-2">Row {cell.row + 1}, column {cell.column + 1}
                {(cell.row_span > 1 || cell.column_span > 1) && ` (${cell.row_span} × ${cell.column_span})`}
              </td><td>{cell.readings.length} · {readableKey(cell.state)}</td></tr>
            ))}</tbody>
          </table>
        </section>
      ))}
    </details>
  );
}

function Attempt({ attempt }: { attempt: RunAttempt }) {
  const validation = attempt.assertion_validation;
  const counts = validation?.counts;
  const capacity = attempt.input_capacity;
  return (
    <li className="rounded-md border border-border p-2">
      <strong>{label(attempt.stage)}</strong>
      <p>Page {pageRanges(attempt.page_numbers)} · Attempt {attempt.attempt_number} · {runState(attempt).label}</p>
      {attempt.stage === "EQUIPMENT_RECOGNITION" && attempt.status === "FAILED" && <p>Recognition failed.</p>}
      {attempt.stage === "EQUIPMENT_RECOGNITION" && attempt.stage_outcome === "RESULT" && (
        attempt.output_counts?.candidates === 0 ? <p>No equipment recognized.</p>
        : (attempt.output_counts?.recognition_missing_locations ?? 0)
          + (attempt.output_counts?.recognition_invalid_locations ?? 0)
          + (attempt.output_counts?.recognition_ineligible_locations ?? 0) > 0
          ? <p>Recognition completed with incomplete evidence. {attempt.output_counts?.recognition_missing_locations ?? 0} missing, {attempt.output_counts?.recognition_invalid_locations ?? 0} invalid, {attempt.output_counts?.recognition_ineligible_locations ?? 0} ineligible.</p>
          : null
      )}
      {attempt.stage_outcome === "NO_ELIGIBLE_ATTRIBUTES" && <p>Skipped: no recognized equipment eligible for attributes.</p>}
      {attempt.error_code && <p className="text-warning">{readableKey(attempt.error_code)}</p>}
      {capacity && <p className="text-warning">
        {capacity.kind === "image" ? "Extraction image" : "Encoded extraction request"} is{" "}
        {capacity.actual_bytes.toLocaleString()} bytes. The limit is {capacity.limit_bytes.toLocaleString()} bytes.
      </p>}
      {validation?.state === "PARTIALLY_VALIDATED" && <p className="text-warning">Partially validated</p>}
      {counts && <p>{counts.received} received · {counts.accepted} schema-valid · {counts.quarantined} quarantined</p>}
      {!counts && attempt.stage === "ATTRIBUTE_EXTRACTION" && attempt.provider_calls > 0 &&
        <p>Assertion counts unavailable.</p>}
      {!!validation?.rejections.length && <details>
        <summary className="cursor-pointer">Quarantined assertions</summary>
        <p>These assertions failed schema validation and have no candidates.</p>
        <ul>{validation.rejections.map((issue, index) => <li key={index}>
          {issue.error_type} · {issue.path.join(".")}
        </li>)}</ul>
        {counts && counts.quarantined > validation.rejections.length &&
          <p>Showing {validation.rejections.length} of {counts.quarantined} rejections.</p>}
      </details>}
      <p className="text-muted">Calls {attempt.provider_calls} · Tokens {attempt.usage ? `${attempt.usage.input_tokens} in / ${attempt.usage.output_tokens} out` : "unavailable"}
        {attempt.latency_ms != null && ` · ${attempt.latency_ms} ms`} · Cost {attempt.estimated_cost ? `${attempt.estimated_cost.amount} ${attempt.estimated_cost.currency} (${attempt.estimated_cost.pricing_version})` : "unavailable"}</p>
      {!!(attempt.validation_diagnostics.length || attempt.stage_diagnostics.length) && <details>
        <summary className="cursor-pointer">Diagnostics</summary>
        <ul className="break-words">
          {attempt.validation_diagnostics.map((issue, index) => <li key={index}>
            {readableKey(issue.category)} · {issue.error_type}{issue.path.length ? ` · ${issue.path.join(".")}` : ""}
          </li>)}
          {attempt.stage_diagnostics.map((issue, index) => <li key={index}>{readableKey(issue.code)}{issue.ref && ` · ${issue.ref}`}</li>)}
        </ul>
      </details>}
    </li>
  );
}
