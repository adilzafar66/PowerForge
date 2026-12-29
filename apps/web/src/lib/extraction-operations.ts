import { request } from "@/lib/api";
import type { RunStatus } from "@/lib/extraction";

export type RevisionScope = { projectId: string; revisionId: string };
export type ExtractionMode = "ensure" | "reextract";
export type OperationStatus = "QUEUED" | "RUNNING" | "COMPLETED" | "PARTIAL" | "BLOCKED" | "FAILED" | "CANCELLED";
export type StepStatus = RunStatus | "REUSED" | "BLOCKED" | "WAITING";
export type OperationStep = "layout" | "extraction" | "resume" | "auto";

export type SourceOption = {
  revision_document_id: string;
  filename: string | null;
  processing_run_id: string | null;
  page_count: number | null;
  available_pages: number[];
  error: string | null;
};

export type OperationSources = {
  items: SourceOption[];
  max_pages_per_document?: number;
  max_documents: number;
  max_pages?: number;
  read_only: boolean;
  workflow?: "unified-document-v1";
  suggested_ceiling_usd?: string | null;
};

export type OperationSelection = {
  documents: {
    revision_document_id: string;
    processing_run_id: string;
    pages: number[];
    force_ocr_pages: number[];
  }[];
  mode: ExtractionMode;
};
export type UnifiedSelection = {
  documents: { revision_document_id: string; pages: number[] | null }[];
  ceiling_usd: string;
};
export type LaunchSelection = OperationSelection | UnifiedSelection;

export type RoutingReason = "CONFIRMED_SINGLE" | "UNCONFIRMED" | "MULTIPLE" | "UNKNOWN_SCOPE" | "INELIGIBLE" | "TOPOLOGY_DEFERRED";
export const routingReasons: Record<RoutingReason, string> = {
  CONFIRMED_SINGLE: "One confirmed equipment subject",
  UNCONFIRMED: "No confirmed equipment classification",
  MULTIPLE: "Multiple equipment occurrences",
  UNKNOWN_SCOPE: "Equipment scope is unknown",
  INELIGIBLE: "Classification is ineligible for Direct extraction",
  TOPOLOGY_DEFERRED: "Standalone system diagram extraction is deferred",
};
export type ReviewedClassification = {
  document_type: string;
  registry_type: string | null;
  equipment_choice: string | null;
  subtype: string | null;
  scope: string | null;
  tag: string | null;
  decision_revision: number;
  source_prediction_id: string | null;
  edited_fields: string[] | null;
  manually_confirmed: boolean;
  inherited_from_revision_id: string | null;
};

export type OperationPreview = {
  items: {
    revision_document_id: string;
    filename: string | null;
    processing_run_id: string;
    error: string | null;
    route?: "DIRECT" | "STANDARD" | "TOPOLOGY_DEFERRED";
    routing_reason?: RoutingReason | null;
    reviewed_classification?: ReviewedClassification | null;
    selected_page_count?: number;
    first_pass_calls?: number | null;
    maximum_provider_admissions?: number | null;
    confirmed_equipment?: { registry_type: string; subtype: string | null; tag: string | null } | null;
    pages: { page_number: number; force_ocr: boolean; reuse_preparation: boolean; reuse_layout: boolean }[];
  }[];
  profile: { key: string; provider: string; model: string; enabled: boolean };
  errors: string[];
  review_hash: string | null;
  review_expires_at: string | null;
  planned_runs: number;
  first_pass_calls?: number | null;
  provider_admissions: number | null;
  ocr_attempts: number | null;
  parallel_documents: number | null;
  consent_version: string;
};

export type UnifiedPreview = {
  workflow: "unified-document-v1";
  review_hash: string;
  review_expires_at: string;
  profile: { key: string; provider: string; model: string };
  pricing: { input_per_million: string; cached_input_per_million: string; output_per_million: string; exact_count_usd: string };
  ceiling_usd: string;
  documents: { revision_document_id: string; filename: string; pages: number[]; original_page_count: number;
    partial_coverage: boolean; stage_1_maximum_usd?: string; hold_reason?: string }[];
};

export type AIStage = "EQUIPMENT_RECOGNITION" | "ATTRIBUTE_EXTRACTION";
export type RetryTarget = {
  page_id: string;
  page_number: number;
  stage: AIStage;
  expected_attempt: number;
  unknown_provider_outcome: boolean;
};

export type OperationChild = {
  run_id: string | null;
  status: StepStatus;
  error_code: string | null;
  attempts: number;
  pages_succeeded: number;
  pages_finished?: number;
  retry_targets: RetryTarget[];
  stage_progress?: { stage: AIStage; completed: number; failed: number; active: number; total: number }[];
  stage_outcomes: { page_id: string; stage: AIStage; outcome: "RESULT" | "NO_ELIGIBLE_ATTRIBUTES" }[];
  unknown_provider_outcome: boolean;
  can_retry: boolean;
};

export type OperationDetail = {
  id: string;
  created_at: string;
  status: OperationStatus;
  cancel_requested: boolean;
  can_cancel: boolean;
  mode: ExtractionMode;
  provider_admissions: number;
  unavailable_sources: number;
  budget?: { ceiling_usd: string; settled_usd: string; reserved_usd: string; remaining_usd: string; awaiting_reconciliation: boolean };
  items: {
    revision_document_id: string;
    filename: string;
    processing_run_id: string;
    pages: number[];
    force_ocr_pages: number[];
    status: OperationStatus;
    blocked_reason: string | null;
    route?: "STANDARD" | "DIRECT";
    routing_reason?: RoutingReason | null;
    reviewed_classification?: ReviewedClassification | null;
    can_resume: boolean;
    can_cancel: boolean;
    layout: OperationChild;
    extraction: OperationChild;
    unified?: UnifiedProgress;
  }[];
};

type UnifiedProgress = {
  phase: "recognizing" | "routing" | "extracting" | "empty" | "blocked" | "completed" | "partial" | "partially_completed" | "failed" | "cancelled";
  recognition_status?: RunStatus;
  inventory_count?: number | null;
  individual_count?: number | null;
  group_quantities?: (number | null)[];
  eligible_units?: number | null;
  batched_extraction?: boolean;
  extraction_settled?: number;
  extraction_completed?: number;
  extraction_failed?: number;
  shared_units?: number | null;
  routing_holds?: number | null;
  dispatch_holds?: string[];
  errors?: string[];
};
type UnifiedOperation = {
  id: string; created_at: string; workflow: "unified-document-v1";
  phase: "active" | "settled" | "awaiting_reconciliation";
  ceiling_usd: string; settled_usd: string; reserved_usd: string; remaining_usd: string; cancel_requested: boolean;
  read_only?: boolean;
  items: (UnifiedProgress & { revision_document_id: string; filename: string; processing_run_id: string;
    run_id: string | null; selected_pages: number[]; blocked_reason: string | null; cancel_requested: boolean })[];
};

export function operationDetail(data: OperationDetail | UnifiedOperation): OperationDetail {
  if (!("workflow" in data)) return data;
  const states: Record<UnifiedProgress["phase"], OperationStatus> = {
    recognizing: "RUNNING", routing: "RUNNING", extracting: "RUNNING",
    empty: "COMPLETED", completed: "COMPLETED", partial: "PARTIAL", partially_completed: "PARTIAL",
    blocked: "BLOCKED", failed: "FAILED", cancelled: "CANCELLED",
  };
  const child = {
    status: "WAITING" as const, error_code: null, attempts: 0, pages_succeeded: 0,
    retry_targets: [], stage_outcomes: [], unknown_provider_outcome: false, can_retry: false,
  };
  const active = data.items.some((item) => states[item.phase] === "RUNNING");
  return {
    id: data.id, created_at: data.created_at, mode: "ensure", provider_admissions: 0,
    status: data.phase !== "settled" ? "RUNNING" : data.items.every((item) => states[item.phase] === "COMPLETED") ? "COMPLETED" : "PARTIAL",
    can_cancel: active && !data.read_only && !data.cancel_requested, cancel_requested: data.cancel_requested,
    unavailable_sources: 0,
    budget: { ceiling_usd: data.ceiling_usd, settled_usd: data.settled_usd, reserved_usd: data.reserved_usd,
      remaining_usd: data.remaining_usd, awaiting_reconciliation: data.phase === "awaiting_reconciliation" },
    items: data.items.map((item) => ({
      revision_document_id: item.revision_document_id, filename: item.filename, processing_run_id: item.processing_run_id,
      pages: item.selected_pages, force_ocr_pages: [], blocked_reason: item.blocked_reason,
      status: states[item.phase], can_resume: false,
      can_cancel: states[item.phase] === "RUNNING" && !data.read_only && !data.cancel_requested && !item.cancel_requested,
      layout: { ...child, run_id: null }, extraction: { ...child, run_id: item.run_id },
      unified: item,
    })),
  };
}

export type OperationLink = { id: string; created_at: string };
export type SkippedSource = { id: string; name: string; reason: string };

function path(scope: RevisionScope) {
  return `/api/projects/${encodeURIComponent(scope.projectId)}/revisions/${encodeURIComponent(scope.revisionId)}/extraction/operations`;
}

function readPost<T>(url: string, body: object, signal?: AbortSignal) {
  return request<T>(url, { method: "POST", body: JSON.stringify(body), signal }, { notifyWrite: false });
}

export function getOperationSources(scope: RevisionScope, ids: string[], signal?: AbortSignal) {
  return readPost<OperationSources>(`${path(scope)}/sources`, { revision_document_ids: ids }, signal);
}

export function previewExtractionOperation(scope: RevisionScope, selection: LaunchSelection, signal?: AbortSignal) {
  return readPost<OperationPreview | UnifiedPreview>(`${path(scope)}/preview`, selection, signal);
}

export function startExtractionOperation(scope: RevisionScope, selection: LaunchSelection, reviewHash: string, requestKey: string) {
  return request<{ id: string }>(path(scope), {
    method: "POST",
    body: JSON.stringify({
      selection, review_hash: reviewHash, request_key: requestKey,
      external_processing_consent: true,
    }),
  });
}

export function getExtractionOperation(scope: RevisionScope, id: string, signal?: AbortSignal) {
  return request<OperationDetail | UnifiedOperation>(`${path(scope)}/${encodeURIComponent(id)}`, { signal }).then(operationDetail);
}

export function recentExtractionOperations(scope: RevisionScope, documentId?: string, signal?: AbortSignal) {
  return request<{ items: OperationLink[] }>(
    documentId ? `${path(scope)}?revision_document_id=${encodeURIComponent(documentId)}` : path(scope), { signal },
  );
}

export function cancelExtractionOperation(scope: RevisionScope, id: string, documentId?: string) {
  const item = documentId ? `/items/${encodeURIComponent(documentId)}` : "";
  return request<OperationDetail>(`${path(scope)}/${encodeURIComponent(id)}${item}/cancel`, { method: "POST" });
}

export function retryExtractionOperation(
  scope: RevisionScope, id: string, documentId: string, step: OperationStep,
  expectedAttempts: number, acknowledgeUnknownOutcome: boolean, target?: RetryTarget,
) {
  return request<OperationDetail>(`${path(scope)}/${encodeURIComponent(id)}/retry`, {
    method: "POST",
    body: JSON.stringify({
      revision_document_id: documentId,
      ...(target
        ? { stage: target.stage, page_id: target.page_id, expected_attempt: target.expected_attempt }
        : { step, expected_attempts: expectedAttempts }),
      acknowledge_unknown_outcome: acknowledgeUnknownOutcome,
    }),
  });
}

export function parseExtractionPages(value: string, available: readonly number[], max: number) {
  const selected = new Set<number>();
  const allowed = new Set(available);
  for (const part of value.split(",")) {
    const match = /^(\d+)(?:\s*[-–]\s*(\d+))?$/.exec(part.trim());
    if (!match) return { error: "Enter page numbers or ranges, such as 1–3, 5." } as const;
    const first = Number(match[1]);
    const last = match[2] ? Number(match[2]) : first;
    if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last) || first < 1 || last < first) {
      return { error: "Use ascending ranges of positive page numbers." } as const;
    }
    if (last - first + 1 > max) return { error: `Select at most ${max} pages.` } as const;
    for (let page = first; page <= last; page++) {
      if (!allowed.has(page)) return { error: `Page ${page} is outside the available pages.` } as const;
      if (selected.has(page)) return { error: `Page ${page} is listed more than once.` } as const;
      selected.add(page);
      if (selected.size > max) return { error: `Select at most ${max} pages.` } as const;
    }
  }
  return { pages: [...selected].sort((a, b) => a - b) } as const;
}

export function pageRanges(pages: readonly number[]) {
  const ranges: [number, number][] = [];
  for (const page of pages) {
    const last = ranges.at(-1);
    if (last && last[1] + 1 === page) last[1] = page;
    else ranges.push([page, page]);
  }
  return ranges.map(([first, last]) => first === last ? String(first) : `${first}–${last}`).join(", ");
}
