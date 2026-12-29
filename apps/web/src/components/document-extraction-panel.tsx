"use client";

import { useQuery } from "@tanstack/react-query";

import { itemActive, itemLabel, OperationAction, OperationProgress, useExtractionOperations } from "@/components/extraction-lifecycle";
import { extractionChipTone } from "@/components/extraction-evidence-ui";
import { docButtonClass, InspectorSection, StatusChip } from "@/components/documents-ui";
import { AsyncState } from "@/components/ui/async-state";
import { apiErrorOf } from "@/lib/api";
import {
  activeExtractionRuns,
  documentPageCoverage,
  extractionCell,
  extractionEligibility,
  extractionHistoryHref,
  extractionIssueText,
  extractionRunMessages,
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
        ...activeExtractionRuns(item), item.enrichment,
      ].some((run) => isRunning(run?.status))),
      query.state.fetchFailureCount,
    ),
  });
}

export function DocumentExtractionPanel({ scope, canMutate, onNavigate, onStart, documentPages }: {
  scope: DocumentScope; canMutate: boolean; documentPages?: number | null; onNavigate: (href: string) => void; onStart: () => void;
}) {
  const status = useExtractionStatuses(scope.projectId, scope.revisionId, [scope.documentId]);
  const data = status.data?.[scope.documentId];
  const operations = useExtractionOperations(scope, scope.documentId, data?.ineligible_reason !== "REMOVED");
  const entries = operations.items.flatMap((operation) => operation.items
    .filter((item) => item.revision_document_id === scope.documentId).map((item) => ({ operation, item })));
  const run = data?.extraction.latest_attempt;
  const previous = data?.extraction.previous_populated_result;
  const activeRun = activeExtractionRuns(data)[0];
  const current = entries.find(({ item }) => itemActive(item) && (!activeRun || !item.run_id || item.run_id === activeRun.id)) ?? entries.find(({ operation, item }) =>
    !item.run_id && (!run || operation.created_at >= run.created_at)) ??
    entries.find(({ item }) => !!run && item.run_id === run.id);
  const active = !!activeRun || (!!current && itemActive(current.item));
  const effectiveResult = data?.extraction.effective_result;
  const result = active && effectiveResult?.id === (activeRun?.id ?? current?.item.run_id) ? null : effectiveResult;
  const showingPrevious = active || result?.id !== run?.id || !!(current && !current.item.run_id);
  const operationState = current && (itemActive(current.item) || (!activeRun && !current.item.run_id));
  const canStart = canMutate && !status.error && extractionEligibility(data) === null && !active;

  const state = extractionCell(data);
  const latestCompleted = !active && !data?.pre_admission_outcome ? run : null;
  const progressSource = current && itemActive(current.item) ? current.item.processing_run_id : activeRun?.processing_run_id;
  const currentPages = progressSource === data?.processing_run_id ? documentPages : null;
  const chip = operationState && current
    ? <StatusChip tone={active ? "blue" : extractionChipTone(state.tone)}>{itemLabel(current.item)}</StatusChip>
    : <StatusChip tone={extractionChipTone(state.tone)}>{state.label}</StatusChip>;

  return <InspectorSection title="AI Extraction" accessory={data ? chip : undefined}>
    <AsyncState pending={status.isPending} error={!data ? status.error : null} retry={status.refetch} />
    {data && <div className="space-y-3">
      {status.isRefetchError && <p role="alert" className="text-workspace-caption text-danger">
        Extraction status could not refresh. {apiErrorOf(status.error).detail}
      </p>}
      {current && itemActive(current.item) ? <OperationProgress item={current.item} documentPages={currentPages} /> : activeRun &&
        <p className="m-0 text-workspace-caption text-muted">{documentPageCoverage(activeRun.requested_pages ?? 0, currentPages, true)}</p>}
      {current?.item.blocked_reason && !active && <p className="m-0 text-workspace-caption text-warning">
        {extractionIssueText[current.item.blocked_reason] ?? current.item.blocked_reason.toLowerCase().replaceAll("_", " ")}
      </p>}
      {!active && latestCompleted && latestCompleted.id !== result?.id && !!latestCompleted.requested_pages &&
        <p className="m-0 text-workspace-caption text-muted">{documentPageCoverage(latestCompleted.requested_pages,
          latestCompleted.processing_run_id === data.processing_run_id ? documentPages : null, true)}</p>}
      {!active && result && <div className="space-y-1 text-workspace-caption text-muted">
        {!showingPrevious && !!result.requested_pages &&
          <p className="m-0">{documentPageCoverage(result.requested_pages, result.processing_run_id === data.processing_run_id ? documentPages : null,
            result.document_summary?.recognition_status !== "COMPLETED")}</p>}
        <p className="m-0 pt-1 text-workspace-label font-bold text-ink">
          {result.recognition_empty ? "No equipment recognized" :
            `${result.equipment_count ?? 0} equipment observations · ${result.attribute_count ?? 0} attributes`}
        </p>
        <p className="m-0">{showingPrevious ? "Previous results" : "Latest results"} · <time dateTime={result.created_at}>{formatDateShort(result.created_at, true)}</time></p>
      </div>}
      {extractionRunMessages(latestCompleted).map((message) => <p key={message} className="m-0 text-workspace-caption text-muted">{message}</p>)}
      {run && result && run.id !== result.id && !active && <p className="m-0 text-workspace-caption text-muted">
        Latest attempt · <time dateTime={run.created_at}>{formatDateShort(run.created_at, true)}</time>
      </p>}
      {data.ineligible_reason && <p className="m-0 text-workspace-caption text-muted">{ineligibleLabel[data.ineligible_reason]}</p>}
      {data.ineligible_reason !== "REMOVED" && <>
        <div className="flex flex-wrap gap-2">
          {result && <button type="button" className={docButtonClass(active ? "tiny" : "primary", "tiny")}
            onClick={() => onNavigate(extractionResultsHref(scope, result.id))}>{showingPrevious ? "View previous results" : "View results"}</button>}
          {canStart && <button type="button" className={docButtonClass(result ? "tiny" : "primary")} onClick={onStart}>
            {result || run ? "Run extraction" : "Start extraction"}
          </button>}
          {canMutate && current && current.item.can_cancel && <OperationAction scope={scope} {...current} action="cancel" />}
          {!active && previous && <button type="button" className={docButtonClass("ghost", "tiny")}
            onClick={() => onNavigate(extractionResultsHref(scope, previous.id))}>View previous populated results</button>}
        </div>
        {(run || current || data.pending_operation) && <button type="button" className="w-fit rounded-sm text-workspace-caption font-bold text-accent hover:underline focus-visible:outline-2 focus-visible:outline-accent"
          onClick={() => onNavigate(extractionHistoryHref(scope))}>Run Logs</button>}
      </>}
    </div>}
  </InspectorSection>;
}
