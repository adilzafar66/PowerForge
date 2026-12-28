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
  equipmentReviewMessage,
  extractionCell,
  extractionEligibility,
  extractionHistoryHref,
  extractionIssueText,
  extractionRunMessages,
  getExtractionStatuses,
  getRunDetail,
  currentRunAttempts,
  failedRunPages,
  ineligibleLabel,
  extractionResultsHref,
  type DocumentScope,
} from "@/lib/extraction";
import { pageRanges } from "@/lib/extraction-operations";
import { formatDateShort } from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { unifiedProfile } from "@/lib/unified-extraction";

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
  const current = entries.find(({ item }) => itemActive(item) && (!activeRun || !item.extraction.run_id || item.extraction.run_id === activeRun.id)) ?? entries.find(({ operation, item }) =>
    !item.extraction.run_id && (!run || operation.created_at >= run.created_at)) ??
    entries.find(({ item }) => !!run && item.extraction.run_id === run.id);
  const active = !!activeRun || (!!current && itemActive(current.item));
  const unifiedActive = active && (activeRun?.profile_key === unifiedProfile || !!current?.item.unified);
  const effectiveResult = data?.extraction.effective_result;
  const result = active && effectiveResult?.id === (activeRun?.id ?? current?.item.extraction.run_id) ? null : effectiveResult;
  const showingPrevious = active || result?.id !== run?.id || !!(current && !current.item.extraction.run_id);
  const operationState = current && (itemActive(current.item) || (!activeRun && !current.item.extraction.run_id));
  const canStart = canMutate && !status.error && extractionEligibility(data) === null && !active;
  const retry = current && !active && (current.item.can_resume || current.item.layout.can_retry || current.item.extraction.can_retry);

  const failedRunId = !active && run?.profile_key !== unifiedProfile &&
    (run?.status === "FAILED" || run?.status === "PARTIALLY_COMPLETED") ? run.id : null;
  const failedRun = useQuery({
    queryKey: [...keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId), "run", failedRunId],
    queryFn: ({ signal }) => getRunDetail(scope, failedRunId!, signal),
    enabled: !!failedRunId && data?.ineligible_reason !== "REMOVED",
  });
  const failedPages = failedRunPages(currentRunAttempts(failedRun.data?.attempts ?? []));
  const state = extractionCell(data);
  const latestUnified = !active && run?.profile_key === unifiedProfile && !data?.pre_admission_outcome ? run : null;
  const progressSource = current && itemActive(current.item) ? current.item.processing_run_id : activeRun?.processing_run_id;
  const currentPages = progressSource === data?.processing_run_id ? documentPages : null;
  const review = equipmentReviewMessage(latestUnified?.document_summary);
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
        <p className="m-0 text-workspace-caption text-muted">{activeRun.profile_key === unifiedProfile
          ? documentPageCoverage(activeRun.requested_pages ?? 0, currentPages, true)
          : `${activeRun.pages_succeeded}/${activeRun.requested_pages} selected pages succeeded`}</p>}
      {current?.item.blocked_reason && !active && <p className="m-0 text-workspace-caption text-warning">
        {extractionIssueText[current.item.blocked_reason] ?? current.item.blocked_reason.toLowerCase().replaceAll("_", " ")}
      </p>}
      {failedPages.length > 0 && <p className="m-0 text-workspace-caption text-warning">Failed pages {pageRanges(failedPages)}</p>}
      {!active && latestUnified && latestUnified.id !== result?.id && !!latestUnified.requested_pages &&
        <p className="m-0 text-workspace-caption text-muted">{documentPageCoverage(latestUnified.requested_pages,
          latestUnified.processing_run_id === data.processing_run_id ? documentPages : null, true)}</p>}
      {!unifiedActive && result && <div className="space-y-1 text-workspace-caption text-muted">
        {result.profile_key === unifiedProfile && !showingPrevious && !!result.requested_pages &&
          <p className="m-0">{documentPageCoverage(result.requested_pages, result.processing_run_id === data.processing_run_id ? documentPages : null,
            result.document_summary?.recognition_status !== "COMPLETED")}</p>}
        {result.profile_key !== unifiedProfile && documentPages && result.processing_run_id === data.processing_run_id &&
          <p className="m-0">{result.pages_succeeded} of {documentPages} document pages</p>}
        {result.profile_key !== unifiedProfile && <p className="m-0">{result.pages_succeeded}/{result.requested_pages} requested pages succeeded</p>}
        <p className="m-0 pt-1 text-workspace-label font-bold text-ink">
          {result.attributes_empty ? "Confirmed equipment · No attributes extracted" : result.recognition_empty && result.profile_key !== unifiedProfile
            ? "No equipment recognized" : result.profile_key === "phase-65-direct" ? `Confirmed equipment · ${result.attribute_count ?? 0} attributes`
            : `${result.equipment_count ?? 0} equipment observations · ${result.attribute_count ?? 0} attributes`}
        </p>
        <p className="m-0">{showingPrevious ? "Previous results" : "Latest results"} · <time dateTime={result.created_at}>{formatDateShort(result.created_at, true)}</time></p>
      </div>}
      {review && <p className="m-0 text-workspace-caption text-warning"><StatusChip tone="yellow">Review required</StatusChip>{" "}{review}.</p>}
      {extractionRunMessages(latestUnified).map((message) => <p key={message} className="m-0 text-workspace-caption text-muted">{message}</p>)}
      {run && result && run.id !== result.id && !active && <p className="m-0 text-workspace-caption text-muted">
        Latest attempt · <time dateTime={run.created_at}>{formatDateShort(run.created_at, true)}</time>
      </p>}
      {data.ineligible_reason && <p className="m-0 text-workspace-caption text-muted">{ineligibleLabel[data.ineligible_reason]}</p>}
      {data.ineligible_reason !== "REMOVED" && <>
        <div className="flex flex-wrap gap-2">
          {result && <button type="button" className={docButtonClass(active ? "tiny" : "primary", "tiny")}
            onClick={() => onNavigate(extractionResultsHref(scope, result.id))}>{showingPrevious ? "View previous results" : "View results"}</button>}
          {canMutate && retry && <OperationAction scope={scope} {...current} action="retry" secondary={!!result} />}
          {canStart && <button type="button" className={docButtonClass(result || retry ? "tiny" : "primary")} onClick={onStart}>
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
