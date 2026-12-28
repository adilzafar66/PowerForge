/** @vitest-environment jsdom */
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { OperationProgress } from "@/components/extraction-lifecycle";
import { operationDetail } from "@/lib/extraction-operations";

it("keeps recognition and extraction progress separate and offers no unified retry", () => {
  const input = {
    id: "operation", workflow: "unified-document-v1", phase: "active", created_at: "",
    ceiling_usd: "1", settled_usd: "0.12", reserved_usd: "0.22", remaining_usd: "0.66",
    cancel_requested: false,
    items: [{
      revision_document_id: "document", run_id: "run", filename: "catalogue.pdf", processing_run_id: "processing",
      selected_pages: [1, 3, 8], cancel_requested: false, blocked_reason: null,
      phase: "routing", recognition_status: "COMPLETED", inventory_count: 4, individual_count: 2, group_quantities: [3],
      eligible_units: null as number | null, extraction_settled: 0, extraction_completed: 0, extraction_failed: 0,
    }],
  } as const;
  const routing = operationDetail({ ...input, items: [{ ...input.items[0], selected_pages: [1, 3, 8], group_quantities: [3] }] }).items[0];
  const view = render(<OperationProgress item={routing} />);
  expect(screen.getByText(/Stage 1 equipment recognition · Completed/)).toBeVisible();
  expect(screen.getByText(/Group quantities: 3/)).toBeVisible();
  expect(screen.queryByRole("progressbar")).toBeNull();
  const extracting = operationDetail({ ...input, items: [{
    ...input.items[0], selected_pages: [1, 3, 8], group_quantities: [3],
    phase: "extracting", eligible_units: 2, extraction_settled: 1, extraction_completed: 1,
  }] }).items[0];
  view.rerender(<OperationProgress item={extracting} />);
  expect(screen.getByRole("progressbar", { name: "Stage 2 extraction units settled" })).toHaveAttribute("aria-valuenow", "50");
  expect(screen.getByText(/1\/2 units settled/)).toBeVisible();
  expect(extracting.can_resume || extracting.extraction.can_retry).toBe(false);
});
