"use client";

import { useState } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";

import { docButtonClass, StatusChip } from "@/components/documents-ui";
import { EvidencePagination, extractionChipTone, extractionWarning, PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { formatExtractionCost, itemActive, itemLabel, OperationAction, OperationBudget, OperationProgress, useExtractionOperations } from "@/components/extraction-lifecycle";
import type { UpdateEvidenceRoute } from "@/components/extraction-evidence-panel";
import { apiErrorOf } from "@/lib/api";
import { activeExtractionRuns, extractionIssueText, extractionRunMessages, getHistory, getRunDetail, runState, type AssertionRejection, type DocumentScope, type ExtractionStatus, type HistoryRun, type RunDetail } from "@/lib/extraction";
import { pageRanges } from "@/lib/extraction-operations";
import { formatDateShort } from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { Disclosure } from "@/components/ui/disclosure";
import { KeyValueList } from "@/components/ui/key-value-list";
import { SidebarHeading } from "@/components/ui/sidebar-heading";

const runCard = "space-y-2 rounded-[9px] border border-border p-3 text-workspace-caption";

export const clearEvidenceContext = {
  equipmentGroup: null, candidate: null, fragment: null, groupCursor: null, occurrence: null, claim: null,
  memberCursor: null, returnPage: null, evidencePage: null, documentLocator: null, search: null, pageScope: null, equipmentType: null,
  mapping: null, kind: null, origin: null, ownership: null, review: null,
};

export function ExtractionRunHistory({ scope, runId, update, canMutate, currentProcessingId, onReextract, status }: {
  scope: DocumentScope; runId: string | null; update: UpdateEvidenceRoute;
  canMutate: boolean; status?: ExtractionStatus; currentProcessingId?: string | null; onReextract: (run: HistoryRun) => void;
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
    [entry.item.run_id ?? entry.operation.id, entry])).values()];
  const preAdmission = entries.filter(({ item }) => !item.run_id && !itemActive(item));
  const activeIds = new Set([
    ...execution.map((run) => run.id),
    ...active.flatMap(({ item }) => item.run_id ? [item.run_id] : []),
  ]);
  const runList = [...(query.data?.items ?? [])].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const unrepresented = [...activeIds].filter((id) => !active.some(({ item }) => item.run_id === id));
  const missing = unrepresented.filter((id) => !runList.some((run) => run.id === id));
  const fetched = useQueries({ queries: missing.map((id) => ({
    queryKey: [...key, "run", id],
    queryFn: ({ signal }: { signal: AbortSignal }) => getRunDetail(scope, id, signal),
  })) });
  const standalone = unrepresented.flatMap((id) => {
    const run = runList.find((row) => row.id === id) ?? fetched[missing.indexOf(id)]?.data?.run;
    const current = execution.find((entry) => entry.id === id);
    return run ? [{ ...run, status: current?.status ?? run.status, document_phase: current?.document_phase }] : [];
  });
  const activeCount = activeIds.size + active.filter(({ item }) => !item.run_id).length;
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
        <RunHeading title={active.item.run_id ? "Latest run" : "Current operation"} state={itemLabel(active.item)}
          date={runList.find((run) => run.id === active.item.run_id)?.created_at ?? active.operation.created_at} />
        {active.operation.items.length > 1 && <p className="m-0 text-workspace-caption text-muted">Batch · {active.operation.items.length} documents</p>}
        <OperationProgress item={active.item} />
        {canMutate && active.item.can_cancel && <OperationAction scope={scope} {...active} action="cancel" />}
        <Disclosure label="Run details">
          <RunTechnicalDetails operationId={active.operation.id} runId={active.item.run_id ?? undefined} operation={active.operation} />
        </Disclosure>
      </section>)}
      {standalone.map((run) => <RunCard key={run.id} scope={scope} run={run} title="Current operation"
        canMutate={canMutate} active currentProcessingId={currentProcessingId} onResults={select} onReextract={onReextract} />)}
      {fetched.some((query) => query.isPending) && <p role="status">Loading active run…</p>}
      {fetched.some((query) => query.isError) && <PanelMessage error>Active run details are unavailable.</PanelMessage>}
      {!operations.pending && query.data?.items.length === 0 && !preAdmission.length && !activeCount && <PanelMessage>No extraction runs for this document.</PanelMessage>}
      {runList.filter((run) => !activeIds.has(run.id)).map((run, index) => {
        const latestRun = !cursor && index === 0 && (status?.extraction.latest_attempt
          ? status.extraction.latest_attempt.id === run.id : !activeIds.size);
        return <RunCard key={run.id} scope={scope} run={run} title={latestRun ? "Latest run" : "Previous run"}
          operation={entries.find(({ item }) => item.run_id === run.id)}
          latestFinished={latestRun} canMutate={canMutate && !activeCount} currentProcessingId={currentProcessingId}
          onResults={select} onReextract={onReextract} />;
      })}
      {query.data && <EvidencePagination page={query.data} onChange={setCursor} />}
      {preAdmission.map((entry) => <section key={entry.operation.id} className={runCard}>
        <RunHeading title={"Extraction could not start"} state={itemLabel(entry.item)} date={entry.operation.created_at} />
        <p className="m-0 text-muted">Pages {pageRanges(entry.item.selected_pages)}</p>
        {entry.item.blocked_reason && <p className={extractionWarning}>{entry.item.blocked_reason === "CLASSIFICATION_CHANGED"
          ? "Resume to use the original approved classification." : extractionIssueText[entry.item.blocked_reason] ?? readableKey(entry.item.blocked_reason)}</p>}
        <Disclosure label="Run details">
          <RunTechnicalDetails operationId={entry.operation.id} operation={entry.operation} />
        </Disclosure>
      </section>)}
    </div>
  </>;
}

function RunHeading({ title, state, date }: { title: string; state: string; date: string }) {
  return <>
    <div className="flex items-center justify-between gap-2">
      <strong className="text-workspace-label">{title}</strong>
      <StatusChip tone={extractionChipTone(state === "Completed" ? "ready" :
        state === "Failed" ? "failed" : ["Completed with warnings", "Partially completed", "Blocked"].includes(state) ? "review" :
          ["Queued", "Running", "Preparing sources", "Recognizing equipment", "Preparing extraction", "Extracting attributes"].includes(state) ? "running" : "neutral")}>{state}</StatusChip>
    </div>
    <p className="m-0 text-workspace-caption text-muted"><time dateTime={date}>{formatDateShort(date, true)}</time></p>
  </>;
}

function RunCard({ scope, run, title, canMutate, active = false, latestFinished = false, currentProcessingId, onResults, onReextract, operation }: {
  scope: DocumentScope; run: HistoryRun; title: string; canMutate: boolean; active?: boolean; latestFinished?: boolean;
  currentProcessingId?: string | null; onResults: (id: string) => void; onReextract: (run: HistoryRun) => void;
  operation?: { operation: Parameters<typeof OperationAction>[0]["operation"]; item: Parameters<typeof OperationProgress>[0]["item"] };
}) {
  const [open, setOpen] = useState(false);
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const detail = useQuery({
    queryKey: [...key, "run", run.id], queryFn: ({ signal }) => getRunDetail(scope, run.id, signal),
    enabled: active || open,
    refetchInterval: ({ state }) => jobInterval(active, state.fetchFailureCount),
  });
  const canReextract = canMutate && !active && currentProcessingId === run.processing_run_id;
  const data = detail.data;
  const summary = run.document_summary ?? data?.run.document_summary;
  const state = runState({ ...run, document_summary: summary });
  const canView = !summary || summary.recognition_status === "COMPLETED";
  return <section className={runCard}>
    <RunHeading title={title} state={state.label} date={run.created_at} />
    <p className="m-0 text-muted">Pages {pageRanges(run.selected_pages)}</p>
    {!active && canView && <p className="m-0 text-muted">{`${run.equipment_count ?? 0} equipment · ${run.attribute_count ?? 0} attributes`}</p>}
    {!active && extractionRunMessages({ ...run, document_summary: summary }).map((message) =>
      <p key={message} className="m-0 text-muted">{message}</p>)}
    <div className="flex flex-wrap gap-2">
      {canView && <button type="button" className={docButtonClass(latestFinished ? "primary" : "tiny", "tiny")} onClick={() => onResults(run.id)}>View results</button>}
    </div>
    <Disclosure label="Run details" onToggle={(event) => setOpen(event.currentTarget.open)}>
      {open && <div className="mt-2 space-y-2.5">
        {detail.isPending && <p role="status" className="text-muted">Loading run details…</p>}
        {detail.error && <PanelMessage error retry={() => void detail.refetch()}>Run details are unavailable.</PanelMessage>}
        <KeyValueList items={[
          ...(summary ? documentRunDetails(run, summary) : []),
          ["Pinned source", `Pages ${pageRanges(run.selected_pages)}`],
          ...runMetrics(data),
        ]} />
        {!!data?.assertion_rejections?.length && <AssertionRejections rows={data.assertion_rejections} />}
        {canReextract && <button type="button" className={docButtonClass("tiny")}
          onClick={() => onReextract(run)}>Re-extract</button>}
        {canMutate && !active && !canReextract && <p className="text-muted">The original processing source is unavailable for a new review.</p>}
        <RunTechnicalDetails operationId={data?.operation_id ?? operation?.operation.id} runId={run.id} model={run.model} stages={data?.stages}
          profile={run.profile_version} operation={operation?.operation} issues={summary?.issues} />
      </div>}
    </Disclosure>
  </section>;
}

function documentRunDetails(run: HistoryRun, summary: NonNullable<HistoryRun["document_summary"]>): [string, string][] {
  const { recognition_status: recognition, extraction_requests: total, completed_requests: completed, failed_requests: failed,
    held_requests: held, eligible_equipment: eligible, excluded_equipment: excluded,
    operational_holds: blocked, rejected_assertions: rejected } = summary;
  const extraction = total
    ? [`${completed} of ${total} completed`, failed && `${failed} failed`, held && `${held} could not proceed`].filter(Boolean).join(" · ")
    : "No requests run";
  return [
    ["Equipment recognition", recognition ? readableKey(recognition) : "Unavailable"],
    ["Attribute extraction", extraction],
    ["Equipment identified", String(run.equipment_count ?? 0)],
    ["Equipment eligible for extraction", String(eligible)],
    ...(excluded ? [["Excluded equipment", String(excluded)] as [string, string]] : []),
    ...(blocked ? [["Equipment blocked before dispatch", String(blocked)] as [string, string]] : []),
    ["Attribute assertions accepted", String(run.attribute_count ?? 0)],
    ...(rejected ? [["Attribute assertions rejected", String(rejected)] as [string, string]] : []),
  ];
}

const rejectionReasons: Record<string, string> = {
  registry_proposal_value: "The value does not match the registry type or allowed values.",
  registry_proposal_unit: "The unit is outside the allowed units for this attribute.",
  evidence_outside_request: "A citation refers to a page outside the equipment’s source pages.",
  attribute_outside_equipment_registry: "The attribute is outside this equipment’s registry fields.",
  invalid_assertion_shape: "The assertion is missing required fields or has invalid field values.",
};

function AssertionRejections({ rows }: { rows: AssertionRejection[] }) {
  return <Disclosure label="Rejected assertions">
    <ul className="m-0 list-none divide-y divide-border p-0">
      {rows.map((row, index) => <li key={`${row.attempt_id}-${row.ordinal}-${index}`} className="break-words py-2">
        <KeyValueList items={[
          ["Equipment", row.equipment ?? "Unavailable"],
          ["Attribute", row.attribute ? readableKey(row.attribute) : `Assertion ${row.ordinal}`],
          ["Rejected value", row.rejected_value == null ? "Unavailable" :
            [row.rejected_value || "(empty)", row.rejected_unit].filter(Boolean).join(" ")],
          ["Reason", rejectionReasons[row.reason] ?? readableKey(row.reason)],
        ]} />
      </li>)}
    </ul>
  </Disclosure>;
}

function runMetrics(detail: RunDetail | undefined): [string, string][] {
  if (!detail) return [];
  const items: [string, string][] = [];
  const { run, execution } = detail;
  const started = run.started_at ? Date.parse(run.started_at) : NaN;
  const finished = run.finished_at ? Date.parse(run.finished_at) : NaN;
  if (finished >= started) {
    const seconds = (finished - started) / 1000;
    const elapsed = seconds < 60 ? `${seconds.toFixed(1)} s`
      : `${Math.floor(seconds / 60)} min ${Math.floor(seconds % 60)} s`;
    items.push(["Total extraction duration", elapsed]);
  }
  if (detail.settled_document_cost_usd != null) {
    items.push(["Document cost recorded", formatExtractionCost(detail.settled_document_cost_usd)]);
  } else if (execution?.estimated_cost_usd != null) {
    items.push(["Document cost (estimate)", formatExtractionCost(execution.estimated_cost_usd)]);
  }
  if (detail.document_cost_pending) items.push(["Document cost status", "A provider charge is still being reconciled"]);
  return items;
}

function RunTechnicalDetails({ runId, operationId, model, stages, profile, operation, issues }: {
  runId?: string; operationId?: string; model?: string; stages?: RunDetail["stages"]; profile?: string;
  operation?: Parameters<typeof OperationAction>[0]["operation"]; issues?: string[];
}) {
  const items: [string, string][] = [];
  if (runId) items.push(["Run identifier", runId]);
  if (operationId) items.push(["Operation identifier", operationId]);
  if (stages) {
    for (const [key, stage] of Object.entries(stages)) {
      items.push([
        key === "EQUIPMENT_RECOGNITION" ? "Stage 1 model" : "Stage 2 model",
        `${stage.provider} · ${stage.model} · ${stage.reasoning_effort}`,
      ]);
    }
  } else if (model) items.push(["AI model", model]);
  if (profile) items.push(["Extraction profile version", profile]);
  if (issues?.length) items.push(["Diagnostic codes", issues.join(", ")]);
  return <Disclosure label="Technical details">
    <KeyValueList className="mt-2 select-text" items={items} />
    <OperationBudget budget={operation?.budget} />
  </Disclosure>;
}
