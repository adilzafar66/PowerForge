"use client";

import { useState } from "react";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

import { equipmentLabels } from "@/components/classification-fields";
import { docButtonClass, StatusChip } from "@/components/documents-ui";
import { EvidencePagination, extractionChipTone, extractionWarning, PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { itemActive, itemLabel, OperationAction, OperationProgress, useExtractionOperations } from "@/components/extraction-lifecycle";
import type { UpdateEvidenceRoute } from "@/components/extraction-evidence-panel";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { documentTypeLabel, type DocumentType } from "@/lib/documents";
import { apiErrorOf } from "@/lib/api";
import { activeExtractionRuns, currentRunAttempts, failedRunPages, getHistory, getRunDetail, getRunSources, runHistoryAction, runState, type DocumentScope, type ExtractionStatus, type HistoricalClassificationReview, type HistoryRun, type ReviewClassificationFields, type RunDetail } from "@/lib/extraction";
import { pageRanges, type ReviewedClassification } from "@/lib/extraction-operations";
import { formatDateShort } from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { Disclosure } from "@/components/ui/disclosure";
import { KeyValueList } from "@/components/ui/key-value-list";
import { SidebarHeading } from "@/components/ui/sidebar-heading";

const runCard = "space-y-2 rounded-[9px] border border-border p-3 text-workspace-caption";

const label = (stage: string) => stage === "EQUIPMENT_RECOGNITION" ? "Equipment recognition"
  : stage === "ATTRIBUTE_EXTRACTION" ? "Attribute extraction" : readableKey(stage);

export const clearEvidenceContext = {
  equipmentGroup: null, candidate: null, fragment: null, groupCursor: null,
  memberCursor: null, returnPage: null, search: null, pageScope: null, equipmentType: null,
  mapping: null, kind: null, origin: null, ownership: null, review: null,
  directTab: null, reviewLocator: null,
};

export function ExtractionRunHistory({ scope, runId, update, canMutate, currentProcessingId, onReextract, status }: {
  scope: DocumentScope; runId: string | null; update: UpdateEvidenceRoute;
  canMutate: boolean; status?: ExtractionStatus; currentProcessingId?: string | null; onReextract: (run: HistoryRun, forceOcrPages: number[]) => void;
}) {
  const [cursor, setCursor] = useState<string | null>(null);
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const operations = useExtractionOperations(scope, scope.documentId);
  const execution = activeExtractionRuns(status);
  const query = useQuery({
    queryKey: [...key, "history", cursor],
    queryFn: ({ signal }) => getHistory(scope, cursor, signal),
    refetchInterval: ({ state }) => jobInterval(execution.length > 0 || !!status?.pending_operation || !!state.data?.items.some((run) => isRunning(run.status)), state.fetchFailureCount),
  });
  const entries = operations.items.flatMap((operation) => operation.items
    .filter((item) => item.revision_document_id === scope.documentId).map((item) => ({ operation, item })));
  const active = [...new Map(entries.filter(({ item }) => itemActive(item)).map((entry) =>
    [entry.item.extraction.run_id ?? entry.operation.id, entry])).values()];
  const preAdmission = entries.filter(({ item }) => !item.extraction.run_id && !itemActive(item));
  const activeIds = new Set([
    ...execution.map((run) => run.id),
    ...active.flatMap(({ item }) => item.extraction.run_id ? [item.extraction.run_id] : []),
  ]);
  const runList = query.data?.items ?? [];
  const unrepresented = [...activeIds].filter((id) => !active.some(({ item }) => item.extraction.run_id === id));
  const missing = unrepresented.filter((id) => !runList.some((run) => run.id === id));
  const fetched = useQueries({ queries: missing.map((id) => ({
    queryKey: [...key, "run", id],
    queryFn: ({ signal }: { signal: AbortSignal }) => getRunDetail(scope, id, signal),
  })) });
  const standalone = unrepresented.flatMap((id) => {
    const run = runList.find((row) => row.id === id) ?? fetched[missing.indexOf(id)]?.data?.run;
    const current = execution.find((entry) => entry.id === id);
    return run ? [{ ...run, status: current?.status ?? run.status }] : [];
  });
  const activeCount = activeIds.size + active.filter(({ item }) => !item.extraction.run_id).length;
  const count = Math.max(0, (query.data?.total ?? 0) - activeIds.size);
  const select = (id: string) => {
    const run = [...runList, ...standalone].find((entry) => entry.id === id);
    update({
      ...(id !== runId ? { ...clearEvidenceContext, page: run?.selected_pages[0] ?? 1 } : {}),
      extractionRun: id, evidenceTab: null,
    });
  };
  return <>
    <SidebarHeading title="Extraction runs" description="Monitor progress and review previous runs"
      count={query.data && (activeCount ? `${activeCount} active · ${count} previous ${count === 1 ? "run" : "runs"}`
        : `${count} ${count === 1 ? "run" : "runs"}`)} />
    <div className="space-y-3 px-4 py-3">
      {(query.isPending || operations.pending) && <p role="status" className="text-workspace-caption text-muted">Loading Run Logs…</p>}
      {query.error && <PanelMessage error retry={() => void query.refetch()}>{apiErrorOf(query.error).detail}</PanelMessage>}
      {operations.error && <PanelMessage error>Operation progress could not be refreshed.</PanelMessage>}
      {active.map((active) => <section key={active.operation.id} className={runCard}>
        <RunHeading title="Current operation" state={itemLabel(active.item)} date={active.operation.created_at} />
        {active.operation.items.length > 1 && <p className="m-0 text-workspace-caption text-muted">Batch · {active.operation.items.length} documents</p>}
        {active.item.route && <p className="m-0 text-muted">{active.item.route === "DIRECT" ? "Direct · Confirmed equipment" : readableKey(active.item.route)}</p>}
        {active.item.reviewed_classification && <ClassificationReview classification={active.item.reviewed_classification} />}
        <OperationProgress item={active.item} />
        {active.item.route === "DIRECT" && active.item.extraction.run_id && <ActiveDirectReview
          scope={scope} runId={active.item.extraction.run_id} onResults={() => update({
            ...clearEvidenceContext, extractionRun: active.item.extraction.run_id, evidenceTab: null, page: active.item.pages[0] ?? 1,
          })} />}
        {canMutate && active.item.can_cancel && <OperationAction scope={scope} {...active} action="cancel" />}
        <RunTechnicalDetails operationId={active.operation.id} runId={active.item.extraction.run_id ?? undefined} />
      </section>)}
      {standalone.map((run) => <RunCard key={run.id} scope={scope} run={run} title="Current operation"
        canMutate={canMutate} active currentProcessingId={currentProcessingId} onResults={select} onReextract={onReextract} />)}
      {fetched.some((query) => query.isPending) && <p role="status">Loading active run…</p>}
      {fetched.some((query) => query.isError) && <PanelMessage error>Active run details are unavailable.</PanelMessage>}
      {!operations.pending && query.data?.items.length === 0 && !preAdmission.length && !activeCount && <PanelMessage>No extraction runs for this document.</PanelMessage>}
      {preAdmission.map((entry) => <section key={entry.operation.id} className={runCard}>
        <RunHeading title="Preparation operation" state={itemLabel(entry.item)} date={entry.operation.created_at} />
        <p className="m-0 text-muted">Pages {pageRanges(entry.item.pages)} · No extraction run admitted</p>
        {entry.item.blocked_reason && <p className={extractionWarning}>{entry.item.blocked_reason === "CLASSIFICATION_CHANGED"
          ? "Resume to use the original approved classification." : readableKey(entry.item.blocked_reason)}</p>}
        {canMutate && !activeCount && (entry.item.layout.can_retry || entry.item.can_resume) && <OperationAction scope={scope} {...entry} action="retry" />}
        {entry.item.reviewed_classification && <ClassificationReview classification={entry.item.reviewed_classification} />}
        <RunTechnicalDetails operationId={entry.operation.id} />
      </section>)}
      {query.data?.items.filter((run) => !activeIds.has(run.id)).map((run, index) => {
        const latestRun = !cursor && index === 0 && (!status?.extraction.latest_attempt ||
          status.extraction.latest_attempt.id === run.id);
        return <RunCard key={run.id} scope={scope} run={run} title={latestRun ? "Latest run" : "Previous run"}
          latestFinished={latestRun} canMutate={canMutate && !activeCount} currentProcessingId={currentProcessingId}
          onResults={select} onReextract={onReextract} />;
      })}
      {query.data && <EvidencePagination page={query.data} onChange={setCursor} />}
    </div>
  </>;
}

function ActiveDirectReview({ scope, runId, onResults }: { scope: DocumentScope; runId: string; onResults: () => void }) {
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const detail = useQuery({
    queryKey: [...key, "run", runId],
    queryFn: ({ signal }) => getRunDetail(scope, runId, signal),
    refetchInterval: ({ state }) => jobInterval(true, state.fetchFailureCount),
  });
  return <>
    {detail.data?.can_browse_candidates && <button type="button" className={docButtonClass("tiny")} onClick={onResults}>View published results</button>}
    {detail.data?.classification_review && <Disclosure label="Compare classification">
      <HistoricalReview review={detail.data.classification_review} canReextract={false} />
    </Disclosure>}
  </>;
}

function RunHeading({ title, state, date }: { title: string; state: string; date: string }) {
  return <>
    <div className="flex items-center justify-between gap-2">
      <strong className="text-workspace-label">{title}</strong>
      <StatusChip tone={extractionChipTone(state === "Completed" ? "ready" :
        state === "Failed" || state === "Partially completed" || state === "Blocked" ? "review" :
          ["Queued", "Running", "Preparing sources"].includes(state) ? "running" : "neutral")}>{state}</StatusChip>
    </div>
    <p className="m-0 text-workspace-caption text-muted"><time dateTime={date}>{formatDateShort(date, true)}</time></p>
  </>;
}

function RunCard({ scope, run, title, canMutate, active = false, latestFinished = false, currentProcessingId, onResults, onReextract }: {
  scope: DocumentScope; run: HistoryRun; title: string; canMutate: boolean; active?: boolean; latestFinished?: boolean;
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
    refetchInterval: ({ state }) => jobInterval(active, state.fetchFailureCount),
  });
  const canReextract = canMutate && !active && currentProcessingId === run.processing_run_id;
  const sources = useQuery({
    queryKey: [...key, "sources", run.id],
    queryFn: ({ signal }) => getRunSources(scope, run.id, signal),
    enabled: open && canReextract,
  });
  const data = detail.data;
  const latest = currentRunAttempts(data?.attempts ?? []);
  const failed = failedRunPages(latest);
  const failureCodes = [...new Set(latest.flatMap(({ status, error_code }) =>
    status === "FAILED" && error_code && error_code !== "PREREQUISITE_FAILED" ? [error_code] : [],
  ))];
  const failureReasons = (failureCodes.length ? failureCodes : run.error_code ? [run.error_code] : [])
    .map((code) => code === "PROVIDER_TIMEOUT" ? "The extraction provider timed out."
      : code === "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN" ? "An earlier provider outcome is unknown."
      : readableKey(code));
  const capacityIssues = [...new Set(latest.flatMap(({ input_capacity: capacity }) => capacity ? [
    `${capacity.kind === "image" ? "Extraction image" : "Encoded extraction request"} is ${capacity.actual_bytes.toLocaleString()} bytes. The limit is ${capacity.limit_bytes.toLocaleString()} bytes.`,
  ] : []))];
  const finished = latest.filter((attempt) => attempt.stage === "ATTRIBUTE_EXTRACTION" &&
    ["COMPLETED", "FAILED", "CANCELLED"].includes(attempt.status)).length;
  const unknown = action === "retry" && !!data?.attempts.some((attempt) => attempt.retryable && attempt.error_code === "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN");
  const canView = run.status === "COMPLETED" || (run.equipment_count ?? 0) > 0 || (run.attribute_count ?? 0) > 0 || data?.can_browse_candidates;
  const stageCounts: [string, string][] = ["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"].flatMap((stage) => {
    const items = latest.filter((attempt) => attempt.stage === stage);
    const skipped = items.filter((item) => item.stage_outcome === "NO_ELIGIBLE_ATTRIBUTES").length;
    return items.length ? [[label(stage), `${items.filter((item) => item.status === "COMPLETED").length}/${items.length}${skipped ? ` · ${skipped} skipped` : ""}`]] : [];
  });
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
  return <section className={runCard}>
    <RunHeading title={title} state={runState(run).label} date={run.created_at} />
    <p className="m-0 text-muted">Pages {pageRanges(run.selected_pages)} · {active ? Math.max(finished, run.pages_processed) : run.pages_processed}/{run.selected_pages.length} {active ? "selected pages finished" : "succeeded"}</p>
    <p className="m-0 text-muted">{run.profile_version === "phase-65-direct-v1"
      ? "Direct · Confirmed equipment · 0 recognition calls" : "Standard · Page-level recognition and attributes"}</p>
    {!active && canView && <p className="m-0 text-muted">{run.profile_version === "phase-65-direct-v1"
      ? (run.attribute_count ? `${run.attribute_count} attributes` : "No attributes extracted")
      : run.status === "COMPLETED" && run.equipment_count === 0
      ? "No equipment recognized" : `${run.equipment_count ?? 0} equipment · ${run.attribute_count ?? 0} attributes`}</p>}
    {!!data?.attempts.some((attempt) => attempt.discrepancies?.length) && <div className={extractionWarning}>
      <p className="m-0 font-semibold">Equipment scope review</p>
      {data.attempts.flatMap((attempt) => attempt.discrepancies?.map((issue, index) =>
        <p className="m-0" key={`${attempt.id}-${index}`}>Page {attempt.page_numbers[0]} · {issue.detail}</p>) ?? [])}
    </div>}
    {(failed.length > 0 || failureReasons.length > 0 || capacityIssues.length > 0) && <div className={extractionWarning}>
      {failed.length > 0 && <p className="m-0">Failed pages {pageRanges(failed)}</p>}
      {failureReasons.map((reason) => <p key={reason} className="m-0">{reason}</p>)}
      {capacityIssues.map((issue) => <p key={issue} className="m-0">{issue}</p>)}
    </div>}
    {active && <KeyValueList items={stageCounts} />}
    <div className="flex flex-wrap gap-2">
      {canView && <button type="button" className={docButtonClass(latestFinished ? "primary" : "tiny", "tiny")} onClick={() => onResults(run.id)}>View results</button>}
      {canMutate && data?.can_retry && <button type="button" className={docButtonClass(canView ? "tiny" : "primary", "tiny")} onClick={() => { setAck(false); setAction("retry"); }}>Retry</button>}
      {canMutate && active && data?.can_cancel && <button type="button" className={docButtonClass("tiny")} onClick={() => setAction("cancel")}>Cancel extraction</button>}
    </div>
    <Disclosure label="Run details" onToggle={(event) => setOpen(event.currentTarget.open)}>
      {open && <div className="mt-2 space-y-2.5">
        {detail.isPending && <p role="status" className="text-muted">Loading run details…</p>}
        {detail.error && <PanelMessage error retry={() => void detail.refetch()}>Run details are unavailable.</PanelMessage>}
        <KeyValueList items={[
          ...(!active ? stageCounts : []),
          ["Pinned source", `Pages ${pageRanges(run.selected_pages)}`],
          ...runMetrics(data),
        ]} />
        {data?.reviewed_classification && <ClassificationReview classification={data.reviewed_classification} />}
        {data?.classification_review && <HistoricalReview review={data.classification_review} canReextract={canReextract} />}
        {data?.confirmed_equipment && <KeyValueList items={[
          ["Pinned equipment", equipmentIdentity(data.confirmed_equipment.decision)],
          ["Equipment reference", data.confirmed_equipment.id],
          ...(!data.reviewed_classification && data.confirmed_equipment.decision.source_prediction_id ? [
            ["Accepted prediction", data.confirmed_equipment.decision.source_prediction_id] as [string, string],
          ] : []),
        ]} />}
        {data?.reviewed_reuse && <ClassificationReview classification={data.reviewed_reuse.classification} reused />}
        {canReextract && <button type="button" className={docButtonClass("tiny")} disabled={!sources.isSuccess}
          onClick={() => onReextract(run, sources.data!.items.filter((item) => item.force_ocr).map((item) => item.page_number))}>Re-extract</button>}
        {canReextract && sources.error && <PanelMessage error retry={() => void sources.refetch()}>The original source selection is unavailable.</PanelMessage>}
        {canMutate && !active && !canReextract && <p className="text-muted">The original processing source is unavailable for a new review.</p>}
        <RunTechnicalDetails operationId={data?.operation_id ?? undefined} runId={run.id} model={run.model} profile={run.profile_version} />
      </div>}
    </Disclosure>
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

function runMetrics(detail: RunDetail | undefined): [string, string][] {
  if (!detail) return [];
  const items: [string, string][] = [];
  const { run, execution, attempts } = detail;
  const started = run.started_at ? Date.parse(run.started_at) : NaN;
  const finished = run.finished_at ? Date.parse(run.finished_at) : NaN;
  if (finished >= started) {
    const seconds = (finished - started) / 1000;
    const elapsed = seconds < 60 ? `${seconds.toFixed(1)} s`
      : `${Math.floor(seconds / 60)} min ${Math.floor(seconds % 60)} s`;
    items.push(["Total extraction duration", elapsed]);
  }
  if (execution?.estimated_cost_usd != null) {
    items.push(["Total extraction cost (estimate)", `USD ${execution.estimated_cost_usd}`]);
  }
  const attributeAttempts = attempts.filter((attempt) => attempt.stage === "ATTRIBUTE_EXTRACTION");
  const recorded = attributeAttempts.flatMap((attempt) => attempt.assertion_validation?.counts ?? []);
  if (recorded.length) {
    const counts = recorded.reduce((sum, value) => ({
      received: sum.received + value.received,
      accepted: sum.accepted + value.accepted,
      quarantined: sum.quarantined + value.quarantined,
    }), { received: 0, accepted: 0, quarantined: 0 });
    items.push(
      ["Assertions received", String(counts.received)],
      ["Assertions accepted", String(counts.accepted)],
      ["Assertions quarantined", String(counts.quarantined)],
    );
    if (attributeAttempts.some((attempt) => attempt.provider_calls > 0 && !attempt.assertion_validation?.counts)) {
      items.push(["Validation coverage", "Recorded counts only"]);
    }
  }
  return items;
}

function equipmentIdentity(identity: Pick<ReviewedClassification, "registry_type" | "subtype" | "tag">) {
  const key = [identity.registry_type, identity.subtype].filter(Boolean).join("/");
  return [equipmentLabels[key] ?? key, identity.tag].filter(Boolean).join(" · ");
}

function classificationSummary(decision: ReviewClassificationFields) {
  return [
    documentTypeLabel(decision.document_type as DocumentType),
    equipmentIdentity(decision) || (decision.equipment_choice && readableKey(decision.equipment_choice)),
    decision.scope && readableKey(decision.scope),
  ].filter(Boolean).join(" · ");
}

function HistoricalReview({ review, canReextract }: { review: HistoricalClassificationReview; canReextract: boolean }) {
  const fields: Record<string, string> = {
    document_type: "Document type", registry_type: "Equipment type", equipment_choice: "Equipment classification",
    subtype: "Equipment subtype", scope: "Equipment scope", tag: "Equipment tag", route: "Extraction route",
  };
  const route = (value: string) => value === "TOPOLOGY_DEFERRED" ? "Topology deferred" : readableKey(value);
  return <section aria-label="Classification comparison" className="space-y-2 border-t border-border pt-2">
    <h4 className="m-0 font-semibold text-ink">Classification comparison</h4>
    <p className={review.severity === "WARNING" ? extractionWarning : "m-0 text-muted"}>
      <strong>{review.severity === "WARNING" ? "Review recommended" : readableKey(review.severity)}.</strong>{" "}
      {review.explanation}
    </p>
    <KeyValueList items={[
      ["Original route", route(review.original_route)],
      ["Original classification", review.original ? classificationSummary(review.original) : "Snapshot unavailable"],
      ["Current route", route(review.current_route)],
      ["Current classification", classificationSummary(review.current)],
      ...(review.changed_fields.length ? [["Changed fields", review.changed_fields.map((field) => fields[field] ?? readableKey(field)).join(", ")] as [string, string]] : []),
    ]} />
    {review.severity === "WARNING" && canReextract && <p className="m-0 text-muted">
      Re-extract to apply the current classification. Retry and Resume use the original approval.
    </p>}
  </section>;
}

function ClassificationReview({ classification, reused }: { classification: ReviewedClassification; reused?: boolean }) {
  const provenance = !classification.scope ? "No complete decision" : classification.source_prediction_id
    ? classification.edited_fields?.length ? "Accepted AI suggestion with edits" : "Accepted AI suggestion"
    : classification.manually_confirmed ? "Confirmed manually" : "Confirmed classification";
  const title = reused ? "Latest review for reused results" : "Classification at submission";
  return <section aria-label={title} className="space-y-1 [overflow-wrap:anywhere]">
    <p className="m-0 font-semibold">{title}</p>
    <KeyValueList items={[
      ["Classification", [readableKey(classification.document_type),
        equipmentIdentity(classification) || (classification.equipment_choice && readableKey(classification.equipment_choice)),
        classification.scope && readableKey(classification.scope)].filter(Boolean).join(" · ")],
      ["Confirmation", provenance],
      ...(classification.decision_revision === 0 && classification.scope && classification.inherited_from_revision_id
        ? [["Copied from revision", classification.inherited_from_revision_id] as [string, string]] : []),
      ...(classification.source_prediction_id
        ? [["Accepted prediction", classification.source_prediction_id] as [string, string]] : []),
      ...(classification.edited_fields?.length
        ? [["Edited fields", classification.edited_fields.map(readableKey).join(", ")] as [string, string]] : []),
    ]} />
  </section>;
}

function RunTechnicalDetails({ runId, operationId, model, profile }: {
  runId?: string; operationId?: string; model?: string; profile?: string;
}) {
  const items: [string, string][] = [];
  if (runId) items.push(["Run identifier", runId]);
  if (operationId) items.push(["Operation identifier", operationId]);
  if (model) items.push(["AI model", model]);
  if (profile) items.push(["Extraction profile version", profile]);
  return <Disclosure label="Technical details">
    <KeyValueList className="mt-2 select-text" items={items} />
  </Disclosure>;
}
