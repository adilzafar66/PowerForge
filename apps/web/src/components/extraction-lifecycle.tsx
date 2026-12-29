"use client";

import { KeyValueList } from "@/components/ui/key-value-list";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { docButtonClass, ProgressBar, StatusChip } from "@/components/documents-ui";
import { readableKey } from "@/components/extraction-evidence-ui";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { apiErrorOf } from "@/lib/api";
import { documentPageCoverage, extractionIssueText } from "@/lib/extraction";
import { keys } from "@/lib/query-keys";
import { jobInterval } from "@/lib/query-hooks";
import {
  cancelExtractionOperation, getExtractionOperation, pageRanges, recentExtractionOperations,
  retryExtractionOperation, type OperationDetail, type RevisionScope,
} from "@/lib/extraction-operations";

export type OperationItem = OperationDetail["items"][number];

export const operationActive = (status?: string) => status === "QUEUED" || status === "RUNNING";
export const itemActive = (item: OperationItem) => operationActive(item.status);
export const itemLabel = (item: OperationItem) => item.unified ?
  ({
    recognizing: "Recognizing equipment", routing: "Preparing extraction", extracting: "Extracting attributes",
    empty: "Completed", blocked: "Blocked", completed: "Completed", partial: "Partially completed",
    partially_completed: "Partially completed", failed: "Failed", cancelled: "Cancelled",
  })[item.unified.phase] : item.status === "RUNNING" && !item.extraction.run_id
  ? "Preparing sources" : item.status === "PARTIAL" ? "Partially completed" : readableKey(item.status);

export function useExtractionOperations(scope: RevisionScope, documentId?: string, enabled = true) {
  const base = keys.extraction(scope.projectId, scope.revisionId);
  const recent = useQuery({
    queryKey: [...base, "recent-operations", documentId ?? "active"],
    queryFn: ({ signal }) => recentExtractionOperations(scope, documentId, signal),
    enabled,
    refetchInterval: ({ state }) => jobInterval(!documentId, state.fetchFailureCount),
  });
  const details = useQueries({ queries: (enabled ? recent.data?.items ?? [] : []).map(({ id }) => ({
    queryKey: [...base, "operation", id],
    queryFn: ({ signal }: { signal: AbortSignal }) => getExtractionOperation(scope, id, signal),
    refetchInterval: ({ state }: { state: { data?: OperationDetail; fetchFailureCount: number } }) =>
      jobInterval(operationActive(state.data?.status), state.fetchFailureCount),
  })) });
  return {
    items: details.flatMap(({ data }) => data ? [data] : []),
    pending: recent.isPending || details.some((query) => query.isPending),
    error: recent.error ?? details.find((query) => query.error)?.error,
  };
}

export function OperationProgress({ item, documentPages }: { item: OperationItem; documentPages?: number | null }) {
  const unified = item.unified;
  if (unified) {
    const total = unified.phase === "extracting" ? unified.eligible_units : null;
    const subject = unified.batched_extraction ? "equipment extraction unit" : "extraction request";
    const complete = unified.extraction_completed ?? 0;
    const failed = unified.extraction_failed ?? 0;
    const finished = unified.extraction_settled ?? 0;
    const other = Math.max(0, finished - complete - failed);
    const warnings = [...new Set([...(unified.errors ?? []), item.blocked_reason].flatMap((code) =>
      code && extractionIssueText[code] ? [extractionIssueText[code]] : []))];
    return <div className="space-y-1 text-workspace-caption text-muted">
      <p className="m-0">{documentPages ? documentPageCoverage(item.pages.length, documentPages, true) : `Pages ${pageRanges(item.pages)}`}</p>
      {!!total && <>
        <p className="m-0">{complete} of {total} {subject}{total === 1 ? "" : "s"} completed
          {failed > 0 && ` · ${failed} failed`}{other > 0 && ` · ${other} ${item.extraction.unknown_provider_outcome ? "unconfirmed" : "stopped"}`}</p>
        <ProgressBar label={unified.batched_extraction ? "Extraction equipment units finished" : "Extraction requests finished"} value={100 * finished / total} className="mt-0 h-1.5 max-w-none" />
      </>}
      {warnings.map((warning) => <p key={warning} className="m-0 text-warning">{warning}</p>)}
    </div>;
  }
  const stages = item.extraction.stage_progress;
  const complete = item.extraction.pages_finished ?? item.extraction.pages_succeeded ?? 0;
  return <div className="space-y-2 text-workspace-caption text-muted">
    <p className="m-0">Pages {pageRanges(item.pages)} · {complete}/{item.pages.length} selected pages finished</p>
    {!item.extraction.run_id && <p className="m-0">{item.status === "RUNNING" ? "Preparing source pages automatically…" : "Waiting to start…"}</p>}
    <ProgressBar label="Selected pages finished" value={100 * complete / Math.max(item.pages.length, 1)} className="mt-0 h-1.5 max-w-none" />
    {!!stages?.length && <KeyValueList items={stages.map((stage) => [
      readableKey(stage.stage), `${stage.completed}/${stage.total}${stage.failed ? ` · ${stage.failed} failed` : ""}`,
    ])} />}
    {item.extraction.stage_outcomes.some((stage) => stage.outcome === "NO_ELIGIBLE_ATTRIBUTES") &&
      <p className="m-0">Attribute extraction skipped on {item.extraction.stage_outcomes.filter((stage) => stage.outcome === "NO_ELIGIBLE_ATTRIBUTES").length} pages with no eligible equipment.</p>}
  </div>;
}

export function OperationBudget({ budget }: { budget?: OperationDetail["budget"] }) {
  if (!budget) return null;
  return <p className="m-0 text-workspace-caption text-muted">
    Operation budget · {formatExtractionCost(budget.ceiling_usd)} authorized · {formatExtractionCost(budget.settled_usd)} recorded
    {` · ${formatExtractionCost(budget.reserved_usd)} reserved · ${formatExtractionCost(budget.remaining_usd)} remaining`}
    {budget.awaiting_reconciliation && " · Awaiting provider settlement"}
  </p>;
}

export function formatExtractionCost(amount: string) {
  const value = Number(amount);
  const precision = value !== 0 && Math.abs(value) < 1 ? 4 : 2;
  if (value > 0 && value < 0.0001) return "< US$0.0001";
  return `US$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: precision })}`;
}

export function OperationAction({ scope, operation, item, action, secondary = false }: {
  scope: RevisionScope; operation: OperationDetail; item?: OperationItem; action: "cancel" | "retry"; secondary?: boolean;
}) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [ack, setAck] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancel = action === "cancel";
  const label = cancel ? item ? "Cancel extraction" : "Cancel batch" : "Retry";
  const unknown = !cancel && !!item?.extraction.unknown_provider_outcome;

  async function submit() {
    if (busy || (unknown && !ack)) return;
    setBusy(true);
    setError(null);
    try {
      if (cancel) await cancelExtractionOperation(scope, operation.id, item?.revision_document_id);
      else if (item) await retryExtractionOperation(scope, operation.id, item.revision_document_id, "auto", 0, ack);
      setOpen(false);
      await client.invalidateQueries({ queryKey: keys.extraction(scope.projectId, scope.revisionId) });
    } catch (error) {
      setError(apiErrorOf(error).detail);
    } finally {
      setBusy(false);
    }
  }

  return <>
    <button type="button" className={docButtonClass(cancel || secondary ? "tiny" : "primary", "tiny")}
      onClick={() => { setAck(false); setError(null); setOpen(true); }}>{label}</button>
    {open && <ConfirmDialog presentation="workspace" title={`${label}?`} danger={cancel}
      message={cancel
        ? `Stop remaining work for ${item ? item.filename + " only" : "all documents in this batch"}? Published results remain accessible. Shared work can continue in another operation. Calls already sent may still incur charges.`
        : "Resume eligible unfinished work on the existing run or preparation operation. Successful work and pinned sources are retained."}
      confirmLabel={busy ? "Submitting…" : label} confirmDisabled={busy || (unknown && !ack)}
      onCancel={() => { if (!busy) setOpen(false); }} onConfirm={() => void submit()}
      controls={<>
        {unknown && <label className="mb-3 flex gap-2 text-workspace-caption">
          <input type="checkbox" checked={ack} onChange={(event) => setAck(event.target.checked)} />
          I acknowledge that an earlier provider outcome is unknown and another call may be charged.
        </label>}
        {error && <p role="alert" className="text-workspace-caption text-danger">{error}</p>}
      </>} />}
  </>;
}

export function BatchExtraction({ scope, canMutate }: { scope: RevisionScope; canMutate: boolean }) {
  const operations = useExtractionOperations(scope);
  return operations.items.filter((op) => operationActive(op.status) && op.items.length > 1).map((op) => {
    const active = op.items.filter(itemActive).length;
    const pages = op.items.reduce((sum, item) => sum + item.pages.length, 0);
    const finished = op.items.reduce((sum, item) => sum + (item.extraction.pages_succeeded ?? 0), 0);
    return <div key={op.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-soft px-5 py-3 text-workspace-caption">
      <div><strong className="text-workspace-label">Batch extraction</strong>{" "}
        <StatusChip tone="blue">{active} active</StatusChip>
        <p className="m-0 mt-1 text-muted">{op.items.length - active}/{op.items.length} documents finished
          {!op.budget && ` · ${finished}/${pages} pages succeeded`}</p>
        <OperationBudget budget={op.budget} />
      </div>
      {canMutate && op.can_cancel && <OperationAction scope={scope} operation={op} action="cancel" />}
    </div>;
  });
}
