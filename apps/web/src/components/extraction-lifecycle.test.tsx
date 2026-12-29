/** @vitest-environment jsdom */
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { itemLabel, OperationProgress } from "@/components/extraction-lifecycle";
import { operationDetail } from "@/lib/extraction-operations";

it("keeps recognition and extraction progress separate and offers no unified retry", () => {
  const input = {
    id: "operation", workflow: "unified-document-v1", phase: "active", created_at: "",
    ceiling_usd: "1", settled_usd: "0.12", reserved_usd: "0.22", remaining_usd: "0.66",
    cancel_requested: false,
    items: [{
      revision_document_id: "document", run_id: "run", filename: "catalogue.pdf", processing_run_id: "processing",
      selected_pages: [1, 3, 8], cancel_requested: false, blocked_reason: null,
      phase: "recognizing", recognition_status: "RUNNING", eligible_units: null as number | null,
      extraction_settled: 0, extraction_completed: 0, extraction_failed: 0,
    }],
  } as const;
  const recognizing = operationDetail({ ...input, items: [{ ...input.items[0], selected_pages: [1, 3, 8] }] }).items[0];
  const view = render(<OperationProgress item={recognizing} documentPages={8} />);
  expect(itemLabel(recognizing)).toBe("Recognizing equipment");
  expect(screen.getByText("3 of 8 document pages selected")).toBeVisible();
  expect(screen.queryByText(/extraction requests/)).toBeNull();
  expect(screen.queryByRole("progressbar")).toBeNull();
  const extracting = operationDetail({ ...input, items: [{
    ...input.items[0], selected_pages: [1, 3, 8], phase: "extracting", eligible_units: 6,
    extraction_settled: 3, extraction_completed: 1, extraction_failed: 1, errors: ["BUDGET_EXHAUSTED"],
  }] }).items[0];
  view.rerender(<OperationProgress item={extracting} />);
  expect(itemLabel(extracting)).toBe("Extracting attributes");
  expect(screen.getByRole("progressbar", { name: "Extraction requests finished" })).toHaveAttribute("aria-valuenow", "50");
  expect(screen.getByText("1 of 6 extraction requests completed · 1 failed · 1 stopped")).toBeVisible();
  expect(screen.getByText(/authorized spending ceiling/)).toBeVisible();
  expect(extracting.can_resume || extracting.extraction.can_retry).toBe(false);
  const batched = operationDetail({ ...input, items: [{
    ...input.items[0], selected_pages: [1, 3, 8], phase: "extracting", eligible_units: 6,
    batched_extraction: true, extraction_settled: 4, extraction_completed: 3, extraction_failed: 1,
  }] }).items[0];
  view.rerender(<OperationProgress item={batched} />);
  expect(screen.getByText("3 of 6 equipment extraction units completed · 1 failed")).toBeVisible();
  expect(screen.getByRole("progressbar", { name: "Extraction equipment units finished" })).toBeVisible();
});
