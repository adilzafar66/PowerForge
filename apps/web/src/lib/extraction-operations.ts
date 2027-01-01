import { request } from "@/lib/api";
import type { RunStatus } from "@/lib/extraction";

const workflowVersion = "document-extraction-v1";
type ReadableWorkflowVersion = typeof workflowVersion | "unified-document-v1";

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
  workflow?: typeof workflowVersion;
  suggested_ceiling_usd?: string | null;
};

export type ExtractionSelection = {
  documents: { revision_document_id: string; pages: number[] | null }[];
  ceiling_usd: string;
};

export type StageModel = {
  provider: string;
  model: string;
  reasoning_effort: string;
  max_output_tokens: number;
  timeout_seconds: number;
  fingerprint: string;
  pricing: { input_per_million: string; cached_input_per_million: string; output_per_million: string };
};
export type StageModels = Record<"EQUIPMENT_RECOGNITION" | "ATTRIBUTE_EXTRACTION", StageModel>;

export type ExtractionPreview = {
  workflow: typeof workflowVersion;
  stages?: StageModels;
  review_hash: string;
  review_expires_at: string;
  profile: { key: string; provider: string; model: string };
  pricing: { input_per_million: string; cached_input_per_million: string; output_per_million: string; exact_count_usd: string };
  ceiling_usd: string;
  documents: { revision_document_id: string; filename: string; pages: number[]; original_page_count: number;
    partial_coverage: boolean; stage_1_maximum_usd?: string; hold_reason?: string }[];
};

export type OperationDetail = {
  id: string;
  created_at: string;
  status: OperationStatus;
  can_cancel: boolean;
  budget: { ceiling_usd: string; settled_usd: string; reserved_usd: string; remaining_usd: string; awaiting_reconciliation: boolean };
  items: (ExtractionOperationResponse["items"][number] & { status: OperationStatus; can_cancel: boolean })[];
};

type ExtractionProgress = {
  phase: "recognizing" | "routing" | "extracting" | "empty" | "blocked" | "completed" | "completed_with_warnings" | "partial" | "partially_completed" | "failed" | "cancelled";
  rejected_assertions?: number;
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
type ExtractionOperationResponse = {
  id: string; created_at: string; workflow: ReadableWorkflowVersion;
  phase: "active" | "settled" | "awaiting_reconciliation";
  ceiling_usd: string; settled_usd: string; reserved_usd: string; remaining_usd: string; cancel_requested: boolean;
  read_only?: boolean;
  items: (ExtractionProgress & { revision_document_id: string; filename: string; processing_run_id: string;
    run_id: string | null; selected_pages: number[]; blocked_reason: string | null; cancel_requested: boolean })[];
};

export function operationDetail(data: ExtractionOperationResponse): OperationDetail {
  const states: Record<ExtractionProgress["phase"], OperationStatus> = {
    recognizing: "RUNNING", routing: "RUNNING", extracting: "RUNNING",
    empty: "COMPLETED", completed: "COMPLETED", completed_with_warnings: "COMPLETED", partial: "PARTIAL", partially_completed: "PARTIAL",
    blocked: "BLOCKED", failed: "FAILED", cancelled: "CANCELLED",
  };
  const active = data.items.some((item) => states[item.phase] === "RUNNING");
  return {
    id: data.id, created_at: data.created_at,
    status: data.phase !== "settled" ? "RUNNING" : data.items.every((item) => states[item.phase] === "COMPLETED") ? "COMPLETED" : "PARTIAL",
    can_cancel: active && !data.read_only && !data.cancel_requested,
    budget: { ceiling_usd: data.ceiling_usd, settled_usd: data.settled_usd, reserved_usd: data.reserved_usd,
      remaining_usd: data.remaining_usd, awaiting_reconciliation: data.phase === "awaiting_reconciliation" },
    items: data.items.map((item) => ({
      ...item,
      status: states[item.phase],
      can_cancel: states[item.phase] === "RUNNING" && !data.read_only && !data.cancel_requested && !item.cancel_requested,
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

export function previewExtractionOperation(scope: RevisionScope, selection: ExtractionSelection, signal?: AbortSignal) {
  return readPost<ExtractionPreview>(`${path(scope)}/preview`, selection, signal);
}

export function startExtractionOperation(scope: RevisionScope, selection: ExtractionSelection, reviewHash: string, requestKey: string) {
  return request<{ id: string }>(path(scope), {
    method: "POST",
    body: JSON.stringify({
      selection, review_hash: reviewHash, request_key: requestKey,
      external_processing_consent: true,
    }),
  });
}

export function getExtractionOperation(scope: RevisionScope, id: string, signal?: AbortSignal) {
  return request<ExtractionOperationResponse>(`${path(scope)}/${encodeURIComponent(id)}`, { signal }).then(operationDetail);
}

export function recentExtractionOperations(scope: RevisionScope, documentId?: string, signal?: AbortSignal) {
  return request<{ items: OperationLink[] }>(
    documentId ? `${path(scope)}?revision_document_id=${encodeURIComponent(documentId)}` : path(scope), { signal },
  );
}

export function cancelExtractionOperation(scope: RevisionScope, id: string, documentId?: string) {
  const item = documentId ? `/items/${encodeURIComponent(documentId)}` : "";
  return request<ExtractionOperationResponse>(`${path(scope)}/${encodeURIComponent(id)}${item}/cancel`, { method: "POST" });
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
