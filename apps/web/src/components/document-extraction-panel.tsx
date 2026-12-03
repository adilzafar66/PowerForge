"use client";

import { useQuery } from "@tanstack/react-query";

import { itemActive, itemLabel, OperationAction, OperationProgress, useExtractionOperations } from "@/components/extraction-lifecycle";
import { CellStateView } from "@/components/document-list";
import { docButtonClass, InspectorSection, StatusChip } from "@/components/documents-ui";
import { AsyncState } from "@/components/ui/async-state";
import { apiErrorOf } from "@/lib/api";
import {
  extractionCell,
  extractionHistoryHref,
  getExtractionStatuses,
  ineligibleLabel,
  extractionResultsHref,
  type DocumentScope,
} from "@/lib/extraction";
import { formatDateShort } from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";

export function useExtractionStatuses(projectId: string, revisionId: string, ids: string[]) {
  return useQuery({
    queryKey: keys.extractionStatus(projectId, revisionId, ids),
    queryFn: ({ signal }) => getExtractionStatuses(projectId, revisionId, ids, signal),
    enabled: ids.length > 0,
    retry: 1,
    refetchInterval: (query) => jobInterval(
      Object.values(query.state.data ?? {}).some((item) => !!item.pending_operation || [
        item.extraction.latest_attempt, item.enrichment,
      ].some((run) => isRunning(run?.status))),
      query.state.fetchFailureCount,
    ),
  });
}

export function DocumentExtractionPanel({ scope, canMutate, onNavigate, onStart }: {
  scope: DocumentScope; canMutate: boolean; onNavigate: (href: string) => void; onStart: () => void;
}) {
  const status = useExtractionStatuses(scope.projectId, scope.revisionId, [scope.documentId]);
  const data = status.data?.[scope.documentId];
  const operations = useExtractionOperations(scope, scope.documentId, data?.ineligible_reason !== "REMOVED");
  const entries = operations.items.flatMap((operation) => operation.items
    .filter((item) => item.revision_document_id === scope.documentId).map((item) => ({ operation, item })));
  const run = data?.extraction.latest_attempt;
  const result = data?.extraction.effective_result ?? (run?.recognition_empty ? run : null);
  const current = entries.find(({ item }) => itemActive(item)) ?? entries.find(({ operation, item }) =>
    !item.extraction.run_id && (!run || operation.created_at >= run.created_at)) ??
    entries.find(({ item }) => !!run && item.extraction.run_id === run.id);
  const active = !!current && itemActive(current.item);
  const canStart = canMutate && !data?.ineligible_reason && !active && !data?.pending_operation && !isRunning(run?.status);
  const retry = current && !active && (current.item.can_resume || current.item.layout.can_retry || current.item.extraction.can_retry);

  return <InspectorSection title="AI Extraction">
    <AsyncState pending={status.isPending} error={!data ? status.error : null} retry={status.refetch} />
    {data && <div className="space-y-3">
      {status.isRefetchError && <p role="alert" className="text-workspace-caption text-danger">
        Extraction status could not refresh. {apiErrorOf(status.error).detail}
      </p>}
      {current ? <StatusChip tone={active ? "blue" : "gray"}>{itemLabel(current.item)}</StatusChip> :
        <CellStateView state={extractionCell(data)} />}
      {current && active && <OperationProgress item={current.item} />}
      {current?.item.blocked_reason && !active && <p className="m-0 text-workspace-caption text-warning">
        {current.item.blocked_reason.toLowerCase().replaceAll("_", " ")}
      </p>}
      {result && <div className="text-workspace-caption text-muted">
        {active || result.id !== run?.id || (current && !current.item.extraction.run_id) ? "Previous results" : "Latest results"} · {formatDateShort(result.created_at)}
        <p className="m-0">{result.pages_succeeded}/{result.requested_pages} requested pages succeeded</p>
        <p className="m-0">{result.equipment_count} equipment · {result.attribute_count} attributes</p>
      </div>}
      {data.ineligible_reason && <p className="m-0 text-workspace-caption text-muted">{ineligibleLabel[data.ineligible_reason]}</p>}
      {data.ineligible_reason !== "REMOVED" && <div className="flex flex-wrap gap-2">
        {canStart && <button type="button" className={docButtonClass(result ? "tiny" : "primary")} onClick={onStart}>
          {result || run ? "Run extraction" : "Start extraction"}
        </button>}
        {result && <button type="button" className={docButtonClass("tiny")}
          onClick={() => onNavigate(extractionResultsHref(scope, result.id))}>View results</button>}
        {(run || current || data.pending_operation) && <button type="button" className={docButtonClass("tiny")}
          onClick={() => onNavigate(extractionHistoryHref(scope))}>Run Logs</button>}
        {canMutate && current && current.item.can_cancel && <OperationAction scope={scope} {...current} action="cancel" />}
        {canMutate && retry && <OperationAction scope={scope} {...current} action="retry" />}
      </div>}
    </div>}
  </InspectorSection>;
}
