import { request } from "@/lib/api";
import type { ReviewedClassification } from "@/lib/extraction-operations";
import type { CellState } from "@/lib/document-presentation";
import { documentViewerHref } from "@/lib/workspace-navigation";

export type RunStatus = "PENDING" | "RUNNING" | "COMPLETED" | "PARTIALLY_COMPLETED" | "FAILED" | "CANCELLED";
export type DocumentRunSummary = {
  outcome: Exclude<RunStatus, "PENDING" | "RUNNING"> | "BLOCKED" | null;
  recognition_status: RunStatus | null;
  eligible_equipment: number;
  review_equipment: number;
  excluded_equipment: number;
  unresolved_notes: number;
  extraction_requests: number;
  completed_requests: number;
  failed_requests: number;
  held_requests: number;
  operational_holds: number;
  partial_admission: boolean;
  rejected_assertions: number;
  issues: string[];
};
export type Normalization = "NORMALIZED" | "UNRESOLVED";
export type RegisterRun = {
  id: string;
  status: RunStatus;
  processing_run_id: string;
  created_at: string;
  profile_key: string;
  document_phase?: "recognizing" | "routing" | "extracting" | "blocked" | "empty" | "partial" | null;
  document_summary?: DocumentRunSummary | null;
  recognition_empty?: boolean;
  attributes_empty?: boolean;
  requested_pages?: number;
  pages_succeeded?: number;
  equipment_count?: number;
  attribute_count?: number;
};
export type ExtractionRuns = {
  latest_attempt: RegisterRun | null;
  active_runs: RegisterRun[];
  previous_populated_result: RegisterRun | null;
  effective_result: RegisterRun | null;
};
export type ExtractionStatus = {
  revision_document_id: string;
  processing_run_id: string | null;
  ineligible_reason: "REMOVED" | "READ_ONLY" | "PROCESSING_REQUIRED" | "NO_PAGE_ARTIFACTS" | "TOPOLOGY_DEFERRED" | null;
  extraction: ExtractionRuns;
  enrichment: RegisterRun | null;
  pre_admission_outcome?: "FAILED" | "BLOCKED" | "CANCELLED" | null;
  pending_operation?: { id: string; preparing: boolean } | null;
};
export type CursorPage<T> = { items: T[]; total: number; next_cursor: string | null; previous_cursor: string | null };
export type EvidenceGroup = {
  group_id: string;
  kind: "EQUIPMENT" | "UNASSIGNED";
  label: string;
  tag: string | null;
  registry_type: string | null;
  page_numbers: number[];
  matching_candidate_count: number;
  matching_attribute_count: number;
  matching_identification_count: number;
  confirmed?: boolean;
};
export type ExtractionDiscrepancy = { kind: string; detail: string };
export type Region = { x: string; y: string; width: string; height: string };
export type ValueSourceSupport = "TEXT_MATCH" | "TEXT_MISMATCH" | "UNVERIFIED";
export type ProposedValue = string | number | bigint | boolean | null;
type Proposal = { value: Exclude<ProposedValue, null>; unit: string | null };
type Origin = "EXTRACTED" | "CALCULATED" | "INFERRED";
export const valueSourceSupportLabel: Record<ValueSourceSupport, string> = {
  TEXT_MATCH: "Matches cited text",
  TEXT_MISMATCH: "Cited value differs",
  UNVERIFIED: "Not verified",
};
export type PinnedSourceImage = {
  page_image: { id: string; sha256: string; url: string; expires_seconds: number };
  page_image_width: number;
  page_image_height: number;
};
export type EvidenceDetail = PinnedSourceImage & {
  id: string;
  candidate_id: string;
  role: string;
  page_id: string;
  page_image_id: string;
  candidate_source_support: ValueSourceSupport | null;
  input_ordinal: number | null;
} & (
  | { localization: "VISUAL_REPORTED"; region: Region }
  | { localization: "PAGE_REPORTED"; page_basis: string }
  | { localization: "UNRESOLVED"; reason_code: string }
);
type CandidateBase = {
  id: string;
  page_id: string;
  attempt_id: string;
  evidence_ids: string[];
};
export type Candidate = CandidateBase & (
  | {
      kind: "EQUIPMENT"; display_name: string; registry_display_name: string; registry_type: string;
      tag: string | null;
      parent_equipment: { id: string; registry_display_name: string; tag: string | null } | null;
      parent_tag: string | null;
      parent_evidence_ids: string[];
    }
  | {
      kind: "ATTRIBUTE"; attribute_key: string; attribute_display_name: string;
      owner_mode: "INDIVIDUAL" | "SHARED" | "UNCERTAIN" | "UNASSIGNED";
      proposed_owners: {equipment_id: string; local_ref: string}[];
      origin: Origin;
      source: {kind: "LITERAL" | "DEPICTED"; expression: string} | null;
      proposal: Proposal | null;
      condition: string | null;
      disposition: string;
      rationale: string | null;
      inputs: (Proposal & {name: string; origin: Origin; uncertain: boolean})[];
      normalization: Normalization;
      canonical_value: (Proposal & {value_type: string}) | null;
      definition_compatibility: "APPLICABLE" | "UNRESOLVED";
      source_support: ValueSourceSupport;
      reconciliation_eligibility: "RECONCILIATION_ELIGIBLE" | "REVIEW_ONLY";
      review_reasons: string[];
      support_trace: {witnesses: {locator_ordinal: number; reading_refs: string[]}[]; competing_refs: string[]} | null;
      locator_count: number;
      locator_overflow: boolean;
    }
);
export type HistoryRun = Omit<RegisterRun, "profile_key"> & {
  selected_pages: number[];
  model: string;
  profile_version: string;
  profile_hash: string;
  error_code: string | null;
  pages_processed: number;
  started_at?: string | null;
  finished_at?: string | null;
};
export type RunAttempt = {
  id: string; stage: string; status: RunStatus; page_numbers: number[]; attempt_number: number;
  retryable: boolean; error_code: string | null; provider_calls: number; latency_ms: number | null;
  output_counts?: Record<string, number>;
  discrepancies?: ExtractionDiscrepancy[];
  stage_outcome: "RESULT" | "NO_ELIGIBLE_ATTRIBUTES" | null;
  result_sha256: string | null;
  usage: { input_tokens: number; output_tokens: number } | null;
  estimated_cost: { amount: string; currency: string; pricing_version: string } | null;
  validation_diagnostics: { category: string; error_type: string; path: (string | number)[] }[];
  input_capacity?: { kind: "image" | "encoded_request"; actual_bytes: number; limit_bytes: number } | null;
  assertion_validation?: {
    state: "VALIDATED" | "PARTIALLY_VALIDATED" | "REJECTED";
    counts: AssertionCounts | null;
    rejections: { category: string; error_type: string; path: (string | number)[] }[];
  } | null;
  stage_diagnostics: { code: string; ref?: string; citation?: number; omitted?: number }[];
};
export function currentRunAttempts(attempts: RunAttempt[]) {
  const latest = new Map<string, RunAttempt>();
  for (const attempt of attempts) {
    const key = `${attempt.stage}:${attempt.page_numbers.join(",")}`;
    if ((latest.get(key)?.attempt_number ?? 0) < attempt.attempt_number) latest.set(key, attempt);
  }
  return [...latest.values()];
}

export function failedRunPages(attempts: RunAttempt[]) {
  return [...new Set(attempts.filter((attempt) => attempt.status === "FAILED")
    .flatMap((attempt) => attempt.page_numbers))].sort((a, b) => a - b);
}

export type AssertionCounts = { received: number; accepted: number; quarantined: number };
export type RunDetail = {
  run: HistoryRun;
  operation_id?: string | null;
  settled_document_cost_usd?: string | null;
  document_cost_pending?: boolean;
  reviewed_classification?: ReviewedClassification | null;
  reviewed_reuse?: { operation_id: string; classification: ReviewedClassification } | null;
  confirmed_equipment?: {
    id: string;
    decision: Pick<ReviewedClassification, "registry_type" | "subtype" | "tag" | "source_prediction_id" | "decision_revision">;
  } | null;
  attempts: RunAttempt[];
  coverage: { required_units: number; completed_required_units: number };
  execution: { calls_admitted: number; provider_calls_started: number; unreported_provider_calls: number; call_budget: number; estimated_cost_usd?: string | null } | null;
  can_retry: boolean;
  can_cancel: boolean;
  can_browse_candidates: boolean;
};
export type SourceBinding = {
  page_id: string; page_number: number; page_image_id: string;
  prepared_result_id: string; spatial_result_id: string;
  prepared_manifest_hash: string; spatial_manifest_hash: string;
  layout_producer_run_id: string;
  page_context_hash: string | null;
  force_ocr?: boolean;
  assertion_counts?: AssertionCounts | null;
  extraction_state?: "EXTRACTED" | "NO_EQUIPMENT" | "FAILED" | "CANCELLED" | "NOT_COMPLETED";
};
export type SourceLayout = {
  manifest: {
    tables: { ref: string; method: string; structure_basis: string; header_basis: string;
      rows: number; columns: number;
      cells: { ref: string; row: number; column: number; row_span: number;
        column_span: number; readings: string[]; state: string }[] }[];
    unresolved: { ref: string; reason: string }[];
  };
};
export type EvidenceFilters = {
  search?: string; page_id?: string; equipment_type?: string;
  normalization?: Normalization; kind?: Candidate["kind"];
  origin?: string; owner_mode?: string; review_only?: boolean;
};
export type DocumentScope = { projectId: string; revisionId: string; documentId: string };

export const ineligibleLabel = {
  REMOVED: "Removed from this revision",
  READ_ONLY: "Revision is read-only",
  PROCESSING_REQUIRED: "Source processing must complete",
  NO_PAGE_ARTIFACTS: "No processed page images are available",
  TOPOLOGY_DEFERRED: "Standalone single-line diagram extraction is deferred",
};

const runStates: Record<RunStatus, CellState> = {
  PENDING: { label: "Queued", tone: "pending" },
  RUNNING: { label: "Running", tone: "running" },
  COMPLETED: { label: "Completed", tone: "ready" },
  PARTIALLY_COMPLETED: { label: "Partially completed", tone: "review" },
  FAILED: { label: "Failed", tone: "failed" },
  CANCELLED: { label: "Cancelled", tone: "neutral" },
};
const notExtracted: CellState = { label: "Not extracted", tone: "neutral" };

const blockedState: CellState = { label: "Blocked", tone: "review" };

export function runState(run?: Pick<RegisterRun, "status" | "document_phase" | "document_summary" | "recognition_empty" | "attributes_empty"> | null): CellState {
  if (!run) return notExtracted;
  const outcome = run.document_summary?.outcome;
  if (outcome) return outcome === "BLOCKED" ? blockedState : runStates[outcome];
  switch (run.document_phase) {
    case "recognizing": return { label: "Recognizing equipment", tone: "running" };
    case "routing": return { label: "Preparing extraction", tone: "running" };
    case "extracting": return { label: "Extracting attributes", tone: "running" };
    case "blocked": return blockedState;
    case "partial": return runStates.PARTIALLY_COMPLETED;
    case "empty": return { label: run.recognition_empty ? "No equipment recognized" : "No eligible equipment", tone: "neutral" };
  }
  const state = runStates[run.status];
  return run.attributes_empty ? { ...state, label: "No attributes extracted" }
    : run.recognition_empty ? { ...state, label: "No equipment recognized" } : state;
}

export function equipmentReviewMessage(summary?: DocumentRunSummary | null) {
  if (summary?.review_equipment) return summary.review_equipment === 1 ? "1 equipment item requires review"
    : `${summary.review_equipment} equipment items require review`;
  if (summary?.unresolved_notes) return "Unresolved equipment information requires review";
  return null;
}

export const extractionIssueText: Readonly<Record<string, string>> = {
  BUDGET_EXHAUSTED: "The authorized spending ceiling prevented further extraction.",
  INPUT_CAPACITY: "The selected source material exceeds the request limit.",
  image_count_capacity: "The associated pages exceed the request image limit.",
  image_pixel_capacity: "An associated image exceeds the request size limit.",
  encoded_body_capacity: "The associated source exceeds the request size limit.",
  source_blocks_unavailable: "Some associated source pages are unavailable.",
  SOURCE_UNAVAILABLE: "Some associated source pages are unavailable.",
  ROUTING_SOURCE_UNAVAILABLE: "The prepared source is unavailable for attribute extraction.",
  PROVIDER_RATE_CAPACITY: "The provider’s capacity limit prevented further extraction.",
  CALL_LIMIT: "The authorized request limit prevented further extraction.",
  PROVIDER_TIMEOUT: "The extraction provider timed out.",
  EXTRACTION_PROVIDER_OUTCOME_UNKNOWN: "A provider response could not be confirmed. The cost may still be pending.",
};

export function extractionRunMessages(run: Pick<RegisterRun, "document_summary" | "equipment_count"> | null | undefined) {
  const summary = run?.document_summary;
  if (!summary?.outcome) return [];
  const messages = summary.issues.flatMap((code) => extractionIssueText[code] ? [extractionIssueText[code]] : []);
  if (summary.outcome === "FAILED" && !messages.length) messages.push("Equipment recognition failed.");
  if (summary.outcome === "BLOCKED" && !messages.length) messages.push("An operational restriction prevented extraction.");
  if (summary.outcome === "PARTIALLY_COMPLETED" && !messages.length && (summary.held_requests || summary.operational_holds)) {
    messages.push("An operational restriction prevented extraction for some equipment.");
  }
  if (summary.failed_requests) messages.push(`${summary.failed_requests} attribute extraction ${summary.failed_requests === 1 ? "request" : "requests"} failed.`);
  if (summary.partial_admission) messages.push(summary.rejected_assertions
    ? `Partial response accepted. ${summary.rejected_assertions} attribute ${summary.rejected_assertions === 1 ? "assertion was" : "assertions were"} rejected.`
    : "Partial response accepted. Some evidence or equipment entries were rejected.");
  if (summary.recognition_status === "COMPLETED" && !summary.extraction_requests && summary.outcome !== "CANCELLED" && !messages.length) {
    messages.push(run?.equipment_count ? "No equipment qualified for attribute extraction." : "No equipment recognized.");
  }
  return [...new Set(messages)];
}

export function documentPageCoverage(selected: number, total?: number | null, selecting = false) {
  return total ? `${selected} of ${total} document pages${selecting ? " selected" : ""}`
    : `${selected} ${selected === 1 ? "page" : "pages"} selected`;
}

export function activeExtractionRuns(item?: ExtractionStatus): RegisterRun[] {
  return item?.extraction.active_runs ?? [];
}

export function extractionEligibility(item?: ExtractionStatus) {
  if (!item) return "Eligibility unavailable";
  if (item.ineligible_reason) return ineligibleLabel[item.ineligible_reason];
  if (item.pending_operation || activeExtractionRuns(item).length) return "Extraction already active";
  return null;
}

export function extractionCell(item?: ExtractionStatus): CellState {
  if (!item) return { label: "Unknown", tone: "neutral" };
  if (item.ineligible_reason === "REMOVED") return { label: "Unavailable", tone: "neutral", detail: ineligibleLabel.REMOVED };
  const active = activeExtractionRuns(item)[0];
  const run = active ?? item.extraction.latest_attempt;
  const result = item.extraction.effective_result;
  if (!item.pending_operation && !active && item.pre_admission_outcome) {
    const outcome = item.pre_admission_outcome;
    return outcome === "BLOCKED" ? blockedState : runStates[outcome];
  }
  if (!run && !item.pending_operation) {
    if (item.ineligible_reason === "NO_PAGE_ARTIFACTS" || item.ineligible_reason === "PROCESSING_REQUIRED" || item.ineligible_reason === "TOPOLOGY_DEFERRED") {
      return { label: "Unavailable", tone: "neutral", detail: ineligibleLabel[item.ineligible_reason] };
    }
    return notExtracted;
  }
  const earlier = run && run.processing_run_id !== item.processing_run_id;
  const resultType = (result?.document_summary?.outcome ?? result?.status) === "PARTIALLY_COMPLETED" ? "partial result" : "result";
  const available = result && result.id !== run?.id ? ` (previous ${resultType} available)` : "";
  const state = runState(run);
  const label = state.label;
  const detail = earlier || available ? `${label}${earlier ? " (earlier source)" : ""}${available}` : undefined;
  if (item.pending_operation) {
    return {
      ...runStates[item.pending_operation.preparing ? "RUNNING" : "PENDING"],
      label: item.pending_operation.preparing ? "Preparing sources" : "Queued",
      detail: `Waiting for exact source bindings${detail ? ` · ${detail}` : ""}`,
    };
  }
  return { ...state, detail };
}

export function extractionFilter(item?: ExtractionStatus) {
  if (!item || item.ineligible_reason === "REMOVED") return "";
  const run = item.extraction.latest_attempt;
  if (item.pending_operation || activeExtractionRuns(item).length) return "active";
  return item.pre_admission_outcome ?? run?.document_summary?.outcome ?? (run?.document_phase === "blocked" ? "BLOCKED" : run?.status) ?? "none";
}

function revisionPath(projectId: string, revisionId: string) {
  return `/api/projects/${encodeURIComponent(projectId)}/revisions/${encodeURIComponent(revisionId)}`;
}

function documentPath(scope: DocumentScope) {
  return `${revisionPath(scope.projectId, scope.revisionId)}/documents/${encodeURIComponent(scope.documentId)}/extraction`;
}

function queryString(parameters: Record<string, string | number | boolean | null | undefined>) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(parameters)) {
    if (value != null && value !== "") query.set(key, String(value));
  }
  return `?${query}`;
}

export async function getExtractionStatuses(projectId: string, revisionId: string, ids: string[], signal?: AbortSignal) {
  const items: ExtractionStatus[] = [];
  for (let i = 0; i < ids.length; i += 100) {
    const query = new URLSearchParams();
    for (const id of ids.slice(i, i + 100)) query.append("revision_document_ids", id);
    const batch = await request<{ items: ExtractionStatus[] }>(
      `${revisionPath(projectId, revisionId)}/extraction/status?${query}`,
      { signal },
    );
    items.push(...batch.items);
  }
  return Object.fromEntries(items.map((item) => [item.revision_document_id, item]));
}

function runPath(scope: DocumentScope, runId: string) {
  return `${documentPath(scope)}/runs/${encodeURIComponent(runId)}`;
}

export function getGroups(scope: DocumentScope, runId: string, filters: EvidenceFilters, cursor: string | null, signal?: AbortSignal) {
  return request<CursorPage<EvidenceGroup> & {
    equipment_total: number; matching_equipment_total: number; matching_attribute_total: number;
    matching_equipment_by_type?: Record<string, number>;
  }>(
    `${runPath(scope, runId)}/candidates${queryString({ view: "groups", ...filters, cursor })}`, { signal },
  );
}

export function getGroupCandidates(
  scope: DocumentScope, runId: string, groupId: string, filters: EvidenceFilters,
  cursor: string | null, signal?: AbortSignal, candidateId?: string,
) {
  return request<CursorPage<Candidate> & { group: EvidenceGroup; identification: Extract<Candidate, { kind: "EQUIPMENT" }> | null }>(
    `${runPath(scope, runId)}/candidates${queryString({ view: "members", group_id: groupId, ...filters, cursor, candidate_id: candidateId })}`,
    { signal },
    { read: readExtractionValues },
  );
}

export async function readExtractionValues(response: Response): Promise<unknown> {
  return JSON.parse(await response.text(), (key, value, context?: { source?: string }) => {
    if ((key !== "value" && key !== "canonical_value") || typeof value !== "number" || Number.isSafeInteger(value)) return value;
    // JSON integer proposals can exceed the limit of JavaScript's Number type.
    const literal = context?.source;
    return literal && /^-?\d+$/.test(literal) ? BigInt(literal) : "Integer precision unavailable";
  });
}

export function getEvidence(scope: DocumentScope, id: string, signal?: AbortSignal) {
  return request<EvidenceDetail>(`${documentPath(scope)}/evidence/${encodeURIComponent(id)}`, { signal });
}

export function getHistory(scope: DocumentScope, cursor: string | null, signal?: AbortSignal) {
  return request<CursorPage<HistoryRun>>(`${documentPath(scope)}/runs${queryString({ limit: 10, cursor })}`, { signal });
}

export function getRunDetail(scope: DocumentScope, runId: string, signal?: AbortSignal) {
  return request<RunDetail>(runPath(scope, runId), { signal });
}

export function runHistoryAction(scope: DocumentScope, runId: string, action: "retry" | "cancel", acknowledgeUnknownOutcome = false) {
  return request<RunDetail>(`${runPath(scope, runId)}/${action}`, {
    method: "POST",
    body: action === "retry" ? JSON.stringify({ acknowledge_unknown_outcome: acknowledgeUnknownOutcome }) : undefined,
  });
}

export function getRunSources(scope: DocumentScope, runId: string, signal?: AbortSignal) {
  return request<{ items: SourceBinding[]; route?: "DIRECT" | "STANDARD"; discrepancies?: (ExtractionDiscrepancy & { page_id: string; page_number: number })[] }>(`${runPath(scope, runId)}/sources`, { signal });
}

export function getPinnedRunPageImage(scope: DocumentScope, runId: string, pageId: string, signal?: AbortSignal) {
  return request<PinnedSourceImage>(`${runPath(scope, runId)}/sources/${encodeURIComponent(pageId)}/image`, { signal });
}

export function getSourceLayout(scope: DocumentScope, binding: SourceBinding, signal?: AbortSignal) {
  const root = `${revisionPath(scope.projectId, scope.revisionId)}/documents/${encodeURIComponent(scope.documentId)}/source-enrichment`;
  return request<SourceLayout>(`${root}/runs/${encodeURIComponent(binding.layout_producer_run_id)}/spatial-results/${encodeURIComponent(binding.spatial_result_id)}`, { signal });
}

export function extractionResultsHref(scope: DocumentScope, id: string) {
  return `${documentViewerHref(scope.projectId, scope.revisionId, scope.documentId, { mode: "evidence" })}&extractionRun=${encodeURIComponent(id)}`;
}

export function extractionHistoryHref(scope: DocumentScope, runId?: string) {
  const href = documentViewerHref(scope.projectId, scope.revisionId, scope.documentId, { mode: "evidence" });
  return `${href}&evidenceTab=history${runId ? `&extractionRun=${encodeURIComponent(runId)}` : ""}`;
}

export function evidenceArtifactUrl(value: string | null) {
  if (!value) return null;
  try {
    const url = new URL(value);
    // The API signs the exact artifact against the configured storage endpoint.
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}
