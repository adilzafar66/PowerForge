"use client";

import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { docButtonClass, ProgressBar, StatusChip } from "@/components/documents-ui";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { apiErrorOf } from "@/lib/api";
import { documentPageCoverage, extractionIssueText } from "@/lib/extraction";
import { keys } from "@/lib/query-keys";
import { jobInterval } from "@/lib/query-hooks";
import {
  cancelExtractionOperation, getExtractionOperation, pageRanges, recentExtractionOperations,
  type OperationDetail, type RevisionScope,
} from "@/lib/extraction-operations";

export type OperationItem = OperationDetail["items"][number];

export const operationActive = (status?: string) => status === "QUEUED" || status === "RUNNING";
export const itemActive = (item: OperationItem) => operationActive(item.status);
export const itemLabel = (item: OperationItem) =>
  ({
    recognizing: "Recognizing equipment", routing: "Preparing extraction", extracting: "Extracting attributes",
    empty: "Completed", blocked: "Blocked", completed: "Completed", partial: "Partially completed",
    completed_with_warnings: "Completed with warnings",
    partially_completed: "Partially completed", failed: "Failed", cancelled: "Cancelled",
  })[item.phase];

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
    const total = item.phase === "extracting" ? item.eligible_units : null;
    const subject = item.batched_extraction ? "equipment extraction unit" : "extraction request";
    const complete = item.extraction_completed ?? 0;
    const failed = item.extraction_failed ?? 0;
    const finished = item.extraction_settled ?? 0;
    const other = Math.max(0, finished - complete - failed);
    const warnings = [...new Set([...(item.errors ?? []), item.blocked_reason].flatMap((code) =>
      code && extractionIssueText[code] ? [extractionIssueText[code]] : []))];
    return <div className="space-y-1 text-workspace-caption text-muted">
      <p className="m-0">{documentPages ? documentPageCoverage(item.selected_pages.length, documentPages, true) : `Pages ${pageRanges(item.selected_pages)}`}</p>
      {!!total && <>
        <p className="m-0">{complete} of {total} {subject}{total === 1 ? "" : "s"} completed
          {failed > 0 && ` · ${failed} failed`}{other > 0 && ` · ${other} ${item.dispatch_holds?.includes("EXTRACTION_PROVIDER_OUTCOME_UNKNOWN") ? "unconfirmed" : "stopped"}`}</p>
        <ProgressBar label={item.batched_extraction ? "Extraction equipment units finished" : "Extraction requests finished"} value={100 * finished / total} className="mt-0 h-1.5 max-w-none" />
      </>}
      {warnings.map((warning) => <p key={warning} className="m-0 text-warning">{warning}</p>)}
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

export function OperationAction({ scope, operation, item }: {
  scope: RevisionScope; operation: OperationDetail; item?: OperationItem; action: "cancel";
}) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const label = item ? "Cancel extraction" : "Cancel batch";

  async function submit() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await cancelExtractionOperation(scope, operation.id, item?.revision_document_id);
      setOpen(false);
      await client.invalidateQueries({ queryKey: keys.extraction(scope.projectId, scope.revisionId) });
    } catch (error) {
      setError(apiErrorOf(error).detail);
    } finally {
      setBusy(false);
    }
  }

  return <>
    <button type="button" className={docButtonClass("tiny")}
      onClick={() => { setError(null); setOpen(true); }}>{label}</button>
    {open && <ConfirmDialog presentation="workspace" title={`${label}?`} danger
      message={`Stop remaining work for ${item ? item.filename + " only" : "all documents in this batch"}? Published results remain accessible. Calls already sent may still incur charges.`}
      confirmLabel={busy ? "Submitting…" : label} confirmDisabled={busy}
      onCancel={() => { if (!busy) setOpen(false); }} onConfirm={() => void submit()}
      controls={<>
        {error && <p role="alert" className="text-workspace-caption text-danger">{error}</p>}
      </>} />}
  </>;
}

export function BatchExtraction({ scope, canMutate }: { scope: RevisionScope; canMutate: boolean }) {
  const operations = useExtractionOperations(scope);
  return operations.items.filter((op) => operationActive(op.status) && op.items.length > 1).map((op) => {
    const active = op.items.filter(itemActive).length;
    const pages = op.items.reduce((sum, item) => sum + (item.eligible_units ?? 0), 0);
    const finished = op.items.reduce((sum, item) => sum + (item.extraction_settled ?? 0), 0);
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
