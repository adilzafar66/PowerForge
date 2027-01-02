import {
  type DocumentOrigin,
  type DocumentType,
  type ProcessingRunStatus,
  type RevisionDocument,
} from "@/lib/documents";

/** UI-only state. Based on document processing and inclusion. */
export type DocumentPresentationState =
  | "removed"
  | "processing_failed"
  | "processing"
  | "not_started"
  | "ready";

export type DocumentQuickView = "all" | "issues" | "removed";

export type AdvancedDocumentFilters = {
  type: DocumentType | "";
  origin: DocumentOrigin | "";
  /** `NONE` matches a document that has never been processed. */
  processing: ProcessingRunStatus | "NONE" | "";
  extraction?: string;
};

export type QuickViewCounts = {
  all: number;
  issues: number;
  removed: number;
};

export const EMPTY_ADVANCED_FILTERS: AdvancedDocumentFilters = {
  type: "",
  origin: "",
  processing: "",
};

const STATE_LABELS: Record<DocumentPresentationState, string> = {
  removed: "Removed",
  processing_failed: "Failed",
  processing: "Processing",
  not_started: "Not started",
  ready: "Ready",
};

export function deriveDocumentPresentationState(row: RevisionDocument): DocumentPresentationState {
  if (row.status === "REMOVED") {
    return "removed";
  }
  const processing = row.processing?.status ?? null;
  if (processing === "FAILED") {
    return "processing_failed";
  }
  if (processing === "PENDING" || processing === "RUNNING") {
    return "processing";
  }
  if (processing === null) {
    return "not_started";
  }
  return "ready";
}

export function documentHasIssue(row: RevisionDocument): boolean {
  const state = deriveDocumentPresentationState(row);
  return state === "processing_failed";
}

export function matchesQuickView(row: RevisionDocument, view: DocumentQuickView): boolean {
  if (view === "all") {
    return row.status === "INCLUDED";
  }
  if (view === "issues") {
    return documentHasIssue(row);
  }
  return row.status === "REMOVED";
}

export function matchesAdvancedFilters(
  row: RevisionDocument,
  filters: AdvancedDocumentFilters,
): boolean {
  if (
    filters.type &&
    filters.type !== row.document_type
  ) {
    return false;
  }
  if (filters.origin && row.origin !== filters.origin) {
    return false;
  }
  if (filters.processing === "NONE") {
    if (row.processing !== null) {
      return false;
    }
  } else if (filters.processing && row.processing?.status !== filters.processing) {
    return false;
  }
  return true;
}

export function countQuickViews(rows: readonly RevisionDocument[]): QuickViewCounts {
  const counts: QuickViewCounts = { all: 0, issues: 0, removed: 0 };
  for (const row of rows) {
    if (matchesQuickView(row, "all")) {
      counts.all += 1;
    }
    if (matchesQuickView(row, "issues")) {
      counts.issues += 1;
    }
    if (matchesQuickView(row, "removed")) {
      counts.removed += 1;
    }
  }
  return counts;
}

/** Included documents with failed work. */
export function attentionCount(counts: QuickViewCounts): number {
  return counts.issues;
}

export type CellTone = "ready" | "running" | "failed" | "pending" | "review" | "neutral";

export type CellState = {
  tone: CellTone;
  label: string;
  detail?: string;
  /** 0–100 when the backend reports page progress. */
  progress?: number;
  /** Spoken label when the visible label is a dash. */
  srLabel?: string;
};

function pages(count: number): string {
  return `${count} ${count === 1 ? "page" : "pages"}`;
}

export function processingCell(row: RevisionDocument): CellState {
  const processing = row.processing;
  if (!processing) return { tone: "neutral", label: "Not started" };
  if (processing.status === "PENDING")
    return { tone: "pending", label: "Pending", detail: "Waiting to start" };
  if (processing.status === "RUNNING") {
    const total = processing.pages_total;
    return total != null && total > 0
      ? {
          tone: "running",
          label: "Processing",
          detail: `${processing.pages_processed} / ${total} pages`,
          progress: (processing.pages_processed / total) * 100,
        }
      : { tone: "running", label: "Processing" };
  }
  if (processing.status === "FAILED")
    return { tone: "failed", label: "Failed", detail: "Retry available" };
  return {
    tone: "ready",
    label: "Complete",
    detail: processing.pages_total != null ? pages(processing.pages_total) : undefined,
  };
}

export type StatusChipState = {
  tone: "green" | "yellow" | "red" | "gray";
  label: string;
};

export function documentStatusChip(row: RevisionDocument): StatusChipState {
  if (row.status === "REMOVED") return { tone: "gray", label: "Removed" };
  if (documentHasIssue(row)) return { tone: "red", label: "Issue" };
  return { tone: "green", label: "Included" };
}

export function presentationStateLabel(state: DocumentPresentationState): string {
  return STATE_LABELS[state];
}

/** Failure subtype for a tooltip or drawer. Null when the dominant label is enough. */
export function presentationFailureDetail(state: DocumentPresentationState): string | null {
  if (state === "processing_failed") {
    return "Processing failed";
  }
  return null;
}
