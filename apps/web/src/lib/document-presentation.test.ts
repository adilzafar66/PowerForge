import { describe, expect, it } from "vitest";
import {
  countQuickViews,
  deriveDocumentPresentationState,
  EMPTY_ADVANCED_FILTERS,
  matchesAdvancedFilters,
  matchesQuickView,
  presentationFailureDetail,
  processingCell,
} from "./document-presentation";
import type { RevisionDocument } from "./documents";

function row(overrides: Partial<RevisionDocument> = {}): RevisionDocument {
  return {
    id: "revision-document",
    revision_id: "revision",
    document: {
      id: "document", original_filename: "plan.pdf", mime_type: "application/pdf",
      file_extension: "pdf", size_bytes: 100, sha256: "a".repeat(64), uploaded_at: "",
    },
    origin: "UPLOADED",
    inherited_from_revision_id: null,
    inherited_from_revision_identifier: null,
    status: "INCLUDED",
    document_type: "UNKNOWN",
    document_number: null,
    description: null,
    notes: null,
    added_at: "",
    removed_at: null,
    processing: null,
    metadata_revision: 0,
    equipment_metadata: null,
    ...overrides,
  };
}

const processing = {
  status: "COMPLETED" as const, attempt_count: 1, pages_processed: 1, pages_total: 2,
  error_code: null, error_message: null,
};

describe("document presentation", () => {
  it.each([
    ["PENDING", "processing"], ["RUNNING", "processing"],
    ["FAILED", "processing_failed"], ["COMPLETED", "ready"],
  ] as const)("reports %s processing as %s", (status, expected) => {
    expect(deriveDocumentPresentationState(row({ processing: { ...processing, status } }))).toBe(expected);
  });

  it("keeps untyped documents ready and honors removal even after failure", () => {
    expect(deriveDocumentPresentationState(row())).toBe("not_started");
    expect(deriveDocumentPresentationState(row({ processing }))).toBe("ready");
    expect(deriveDocumentPresentationState(row({
      status: "REMOVED", processing: { ...processing, status: "FAILED" },
    }))).toBe("removed");
  });

  it("counts processing issues separately from the removed quick view", () => {
    const failed = row({ processing: { ...processing, status: "FAILED" } });
    expect(matchesQuickView(failed, "all")).toBe(true);
    expect(matchesQuickView(failed, "issues")).toBe(true);
    expect(countQuickViews([row(), failed, row({ status: "REMOVED" })]))
      .toEqual({ all: 2, issues: 1, removed: 1 });
    expect(presentationFailureDetail("processing_failed")).toBe("Processing failed");
  });

  it("filters on the exact saved type, origin and processing status", () => {
    const inherited = row({ origin: "INHERITED", document_type: "TRANSFORMER_SHOP_DRAWING", processing });
    const filters = { ...EMPTY_ADVANCED_FILTERS, origin: "INHERITED", processing: "COMPLETED" } as const;
    expect(matchesAdvancedFilters(inherited, { ...filters, type: "TRANSFORMER_SHOP_DRAWING" })).toBe(true);
    expect(matchesAdvancedFilters(inherited, { ...filters, type: "SHOP_DRAWING" })).toBe(false);
    expect(matchesAdvancedFilters(row(), { ...EMPTY_ADVANCED_FILTERS, processing: "NONE" })).toBe(true);
  });

  it("shows page-based processing progress", () => {
    expect(processingCell(row({ processing: { ...processing, status: "RUNNING" } })))
      .toMatchObject({ label: "Processing", progress: 50, detail: "1 / 2 pages" });
  });
});
