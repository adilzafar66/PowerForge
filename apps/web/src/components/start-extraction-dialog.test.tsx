/** @vitest-environment jsdom */
import { render, screen, waitFor, within } from "@/components/query-test-utils";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

vi.mock("@/lib/extraction-operations", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/extraction-operations")>()),
  getOperationSources: vi.fn(),
  previewExtractionOperation: vi.fn(),
  startExtractionOperation: vi.fn(),
}));

import { StartExtractionDialog } from "@/components/start-extraction-dialog";
import {
  getOperationSources, previewExtractionOperation, startExtractionOperation,
  type OperationPreview, type LaunchSelection,
} from "@/lib/extraction-operations";

const scope = { projectId: "project", revisionId: "revision" };
const source = {
  revision_document_id: "source", filename: "schedule.pdf", processing_run_id: "processing-version",
  page_count: 3, available_pages: [1, 2, 3], error: null,
};
const admissionError = "The maximum provider admissions exceed the operation limit. Select fewer pages.";

function makePreview(selection: LaunchSelection): OperationPreview {
  if (!("mode" in selection)) throw new Error("Expected the historical launch selection.");
  return {
    items: selection.documents.map((item) => ({
      revision_document_id: item.revision_document_id, filename: source.filename,
      processing_run_id: item.processing_run_id, error: null,
      pages: item.pages.map((page_number) => ({
        page_number, force_ocr: item.force_ocr_pages.includes(page_number),
        reuse_preparation: false, reuse_layout: false,
      })),
    })),
    errors: [],
    profile: { key: "phase-6r", provider: "openai", model: "fixture", enabled: true },
    review_hash: "reviewed",
    review_expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
    planned_runs: selection.documents.length,
    provider_admissions: 12, ocr_attempts: 3, parallel_documents: 2,
    consent_version: "external-openai-v1",
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getOperationSources).mockResolvedValue({
    items: [source], max_pages_per_document: 50, max_documents: 20, max_pages: 150, read_only: false,
  });
  vi.mocked(previewExtractionOperation).mockImplementation(async (_scope, selection) => makePreview(selection));
  vi.mocked(startExtractionOperation).mockResolvedValue({ id: "operation" });
});

it("starts unified extraction with whole-document recognition and a reviewed budget", async () => {
  const user = userEvent.setup();
  const started = vi.fn();
  const available = Array.from({ length: 65 }, (_, index) => index + 1);
  vi.mocked(getOperationSources).mockResolvedValue({
    workflow: "unified-document-v1", suggested_ceiling_usd: "0.59", read_only: false,
    max_documents: 20, max_pages: 150, max_pages_per_document: 50,
    items: [{ ...source, available_pages: available, page_count: 65 }],
  });
  vi.mocked(previewExtractionOperation).mockImplementation(async (_scope, selection) => {
    if ("mode" in selection) throw new Error("Expected unified selection.");
    return {
      workflow: "unified-document-v1", profile: { key: "unified-terra-low-v1", model: "gpt-6.1-terra", provider: "fake" },
      pricing: { input_per_million: "1", cached_input_per_million: "0.05", output_per_million: "5", exact_count_usd: "0" },
      ceiling_usd: selection.ceiling_usd, review_hash: `review-${selection.ceiling_usd}`,
      review_expires_at: new Date(Date.now() + 60_000).toISOString(),
      documents: [{
        revision_document_id: source.revision_document_id, filename: source.filename,
        pages: selection.documents[0].pages ?? available, original_page_count: 65,
        partial_coverage: selection.documents[0].pages !== null, stage_1_maximum_usd: "0.36384",
      }],
    };
  });
  const modal = launch(started);
  await modal.findByText(/All 65 pages/);
  expect(modal.queryByRole("radio")).toBeNull();
  const budget = modal.getByLabelText("Spending ceiling (USD)");
  const start = modal.getByRole("button", { name: "Start extraction" });
  await user.click(modal.getByRole("checkbox"));
  expect(start).toBeEnabled();
  await user.clear(budget);
  await user.type(budget, "1.05");
  await modal.findByText("USD 1.05");
  expect(start).toBeDisabled();
  await user.click(modal.getByRole("checkbox"));
  await user.click(start);
  await waitFor(() => expect(started).toHaveBeenCalledWith("operation", "source"));
  expect(startExtractionOperation).toHaveBeenCalledWith(scope, {
    ceiling_usd: "1.05", documents: [{ revision_document_id: "source", pages: null }],
  }, "review-1.05", expect.any(String));
});

function launch(onStarted = vi.fn()) {
  render(<StartExtractionDialog scope={scope} launch={{ documentIds: ["source"] }} onClose={vi.fn()} onStarted={onStarted} />);
  return within(screen.getByRole("dialog", { name: "Start extraction" }));
}

it("reviews explicit page ranges and starts only after consent", async () => {
  const user = userEvent.setup();
  const started = vi.fn();
  const modal = launch(started);
  const pages = await modal.findByRole("textbox", { name: "Pages for schedule.pdf" });
  await user.clear(pages);
  await user.type(pages, "1, 1");
  expect(modal.getByText("Page 1 is listed more than once.")).toBeVisible();
  const start = modal.getByRole("button", { name: "Start extraction" });
  expect(start).toBeDisabled();
  await user.clear(pages);
  await user.type(pages, "1–2");
  const consent = modal.getByRole("checkbox", { name: /I authorize/ });
  await waitFor(() => expect(consent).toBeEnabled());
  expect(start).toBeDisabled();
  await user.click(consent);
  await user.click(start);
  expect(startExtractionOperation).toHaveBeenCalledWith(scope, {
    documents: [{ revision_document_id: "source", processing_run_id: "processing-version", pages: [1, 2], force_ocr_pages: [] }],
    mode: "ensure",
  }, "reviewed", expect.any(String));
  expect(started).toHaveBeenCalledWith("operation", "source");
});

it("shows the server limit after an explicit All pages selection", async () => {
  vi.mocked(getOperationSources).mockResolvedValue({
    items: [source], max_pages_per_document: 2, max_documents: 20, max_pages: 150, read_only: false,
  });
  const modal = launch();
  expect(await modal.findByText("Initially limited to 2 pages.")).toBeVisible();
  await userEvent.click(modal.getByRole("button", { name: "All pages" }));
  expect(modal.getByRole("textbox", { name: "Pages for schedule.pdf" })).toHaveValue("1–3");
  expect(modal.getByRole("alert")).toHaveTextContent("Select at most 2 pages.");
  expect(modal.getByRole("button", { name: "Start extraction" })).toBeDisabled();
});

it.each([
  { reason: "an operation-wide validation error", errors: [admissionError] },
  { reason: "no review hash", errors: [] },
])("blocks submission when the preview has $reason", async ({ errors }) => {
  vi.mocked(previewExtractionOperation).mockImplementationOnce(async (_scope, selection) => ({
    ...makePreview(selection), errors, review_hash: null,
  }));
  const modal = launch();
  await modal.findByText("Extraction summary");
  if (errors.length) expect(modal.getByRole("alert")).toHaveTextContent(admissionError);
  expect(modal.getByRole("button", { name: "Start extraction" })).toBeDisabled();
  expect(startExtractionOperation).not.toHaveBeenCalled();
});

it("clears consent when refreshing a stale review returns a blocked plan", async () => {
  const conflict = "The reviewed extraction plan changed. Review it before submitting.";
  vi.mocked(startExtractionOperation).mockRejectedValueOnce(Object.assign(new Error(conflict), {
    status: 409, apiError: { detail: conflict },
  }));
  const user = userEvent.setup();
  const started = vi.fn();
  const modal = launch(started);
  const consent = await modal.findByRole("checkbox", { name: /I authorize/ });
  await waitFor(() => expect(consent).toBeEnabled());
  vi.mocked(previewExtractionOperation).mockImplementationOnce(async (_scope, selection) => ({
    ...makePreview(selection), errors: [admissionError], review_hash: null,
  }));
  await user.click(consent);
  await user.click(modal.getByRole("button", { name: "Start extraction" }));
  expect(await modal.findByText(admissionError)).toBeVisible();
  expect(modal.getByText(conflict)).toBeVisible();
  expect(consent).not.toBeChecked();
  expect(consent).toBeDisabled();
  expect(startExtractionOperation).toHaveBeenCalledTimes(1);
  expect(started).not.toHaveBeenCalled();
});

it("checks an ambiguous submission with the original reviewed request key", async () => {
  vi.mocked(startExtractionOperation).mockRejectedValueOnce(new TypeError("Network failure"));
  const user = userEvent.setup();
  const started = vi.fn();
  const modal = launch(started);
  const consent = await modal.findByRole("checkbox", { name: /I authorize/ });
  await waitFor(() => expect(consent).toBeEnabled());
  await user.click(consent);
  await user.click(modal.getByRole("button", { name: "Start extraction" }));
  await user.click(await modal.findByRole("button", { name: "Check submission" }));
  expect(startExtractionOperation).toHaveBeenCalledTimes(2);
  expect(vi.mocked(startExtractionOperation).mock.calls[1]).toEqual(vi.mocked(startExtractionOperation).mock.calls[0]);
  expect(started).toHaveBeenCalledWith("operation", "source");
});

it("shows the server-confirmed Direct equipment before consent", async () => {
  vi.mocked(previewExtractionOperation).mockImplementationOnce(async (_scope, selection) => {
    const preview = makePreview(selection);
    return { ...preview, first_pass_calls: 3, provider_admissions: 6, items: preview.items.map((item) => ({
      ...item, route: "DIRECT", routing_reason: "CONFIRMED_SINGLE",
      first_pass_calls: 3, maximum_provider_admissions: 6, confirmed_equipment: {
        registry_type: "TWO_WINDING_TRANSFORMER", subtype: null, tag: "TX-1",
      },
    })) };
  });
  const modal = launch();
  expect(await modal.findByText("schedule.pdf · Direct · TX-1 · Two-winding transformer")).toBeVisible();
  expect(modal.getByText("One confirmed equipment subject")).toBeVisible();
  expect(modal.getByText("3 pages · 3 first-pass AI calls · Maximum 6 with retries")).toBeVisible();
  expect(modal.getByText("First-pass AI calls (up to)")).toBeVisible();
  expect(modal.getByText("Maximum AI calls with retries")).toBeVisible();
  expect(modal.getByRole("button", { name: "Start extraction" })).toBeDisabled();
  expect(startExtractionOperation).not.toHaveBeenCalled();
});
