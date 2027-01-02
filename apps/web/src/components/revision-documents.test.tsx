import { selectOption } from "@/components/ui/control-test-helpers";
/** @vitest-environment jsdom */
import React from "react";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@/components/query-test-utils";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { focusManager } from "@tanstack/react-query";
import { keys } from "@/lib/query-keys";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const nav = vi.hoisted(() => ({
  refresh: vi.fn(),
  push: vi.fn(),
  back: vi.fn(),
  replace: vi.fn(),
  search: "",
}));
const refresh = nav.refresh;
vi.mock("next/navigation", () => ({
  useRouter: () => nav,
  usePathname: () => "/projects/p-1/revisions/r-2",
  useSearchParams: () => new URLSearchParams(nav.search),
}));

vi.mock("@/lib/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents")>()),
  listDocuments: vi.fn(),
  getDownloadUrl: vi.fn(),
  uploadDocument: vi.fn(),
  removeDocument: vi.fn(),
  restoreDocument: vi.fn(),
  updateDocument: vi.fn(),
  retryProcessing: vi.fn(),
  listPages: vi.fn(),
  getPageArtifactUrl: vi.fn(),
}));

vi.mock("@/lib/projects", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/projects")>()),
  listRevisions: vi.fn(),
}));

vi.mock("@/lib/extraction", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/extraction")>()),
  getExtractionStatuses: vi.fn(),
  getRunDetail: vi.fn().mockRejectedValue(new Error("Run details not in fixture")),
}));

vi.mock("@/lib/extraction-operations", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/extraction-operations")>()),
  recentExtractionOperations: vi.fn(),
  getExtractionOperation: vi.fn(),
  cancelExtractionOperation: vi.fn(),
  getOperationSources: vi.fn(),
  previewExtractionOperation: vi.fn(),
}));

import {
  cancelExtractionOperation, getExtractionOperation, recentExtractionOperations,
  getOperationSources, operationDetail, previewExtractionOperation,
  type OperationDetail,
} from "@/lib/extraction-operations";
import { getExtractionStatuses, type DocumentRunSummary, type ExtractionStatus, type RegisterRun } from "@/lib/extraction";
import { extractionProfile } from "@/lib/document-extraction";
import { RevisionDocuments } from "@/components/revision-documents";
import { listRevisions } from "@/lib/projects";
import {
  getDownloadUrl,
  getPageArtifactUrl,
  listDocuments,
  listPages,
  removeDocument,
  restoreDocument,
  retryProcessing,
  updateDocument,
  uploadDocument,
  type ProcessingSummary,
  type RevisionDocument,
} from "@/lib/documents";

const P = "p-1";
const R = "r-2";

function makeRow(
  overrides: Partial<RevisionDocument> & { name?: string; mime?: string },
) {
  const {
    name = "SLD_RevA.pdf",
    mime = "application/pdf",
    ...rest
  } = overrides;
  return {
    id: `rd-${name}`,
    revision_id: R,
    document: {
      id: `d-${name}`,
      original_filename: name,
      mime_type: mime,
      file_extension: name.split(".").pop() ?? "",
      size_bytes: 2048,
      sha256: "a".repeat(64),
      uploaded_at: "2026-10-01T10:00:00Z",
    },
    origin: "UPLOADED",
    inherited_from_revision_id: null,
    inherited_from_revision_identifier: null,
    status: "INCLUDED",
    document_type: "SINGLE_LINE_DIAGRAM",
    document_number: null,
    description: null,
    notes: null,
    added_at: "2026-10-01T10:00:00Z",
    removed_at: null,
    processing: null,
    metadata_revision: 0,
    equipment_metadata: null,
    ...rest,
  } as RevisionDocument;
}

function apiError(status: number, detail: string) {
  return Object.assign(new Error(detail), { apiError: { detail }, status });
}

const list = vi.mocked(listDocuments);
const download = vi.mocked(getDownloadUrl);

function renderWorkspace(canMutate = false) {
  return render(
    <RevisionDocuments projectId={P} revisionId={R} canMutate={canMutate} />,
  );
}

function quickView(name: string) {
  return within(screen.getByRole("group", { name: "Quick views" })).getByRole(
    "button",
    {
      name: new RegExp(`^${name}\\b`),
    },
  );
}

function findInspector(name: string) {
  return screen.findByRole("dialog", { name });
}

function getInspector(name: string) {
  return screen.getByRole("dialog", { name });
}

/** The overlay renders as the inspector's previous sibling in the portal. */
function clickBackdrop(user: ReturnType<typeof userEvent.setup>, name: string) {
  return user.click(getInspector(name).previousElementSibling as HTMLElement);
}

function queryInspector(name?: string) {
  if (name) return screen.queryByRole("dialog", { name });
  return (
    screen
      .queryAllByRole("dialog")
      .find((dialog) =>
        within(dialog).queryByRole("button", { name: "Close details" }),
      ) ?? null
  );
}

async function openAddMenu(user: ReturnType<typeof userEvent.setup>) {
  const [button] = await screen.findAllByRole("button", {
    name: "Add documents",
  });
  await user.click(button);
}

const extractionStatus = vi.mocked(getExtractionStatuses);

function extractionFor(id: string, changes: Partial<ExtractionStatus> = {}): ExtractionStatus {
  return {
    revision_document_id: id,
    processing_run_id: "processing-1",
    ineligible_reason: null,
    extraction: { latest_attempt: null, effective_result: null, active_runs: [], previous_populated_result: null },
    enrichment: null,
    ...changes,
  };
}

beforeEach(() => {
  nav.search = "";
  vi.mocked(recentExtractionOperations).mockResolvedValue({ items: [] });
  list.mockResolvedValue([]);
  extractionStatus.mockImplementation(async (_project, _revision, ids) => Object.fromEntries(ids.map((id) => [id, extractionFor(id)])));
});

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("RevisionDocuments rows", () => {
  it("renders document, type, and state, with quiet secondary facts", async () => {
    list.mockResolvedValue([
      makeRow({ name: "SLD_RevB.pdf" }),
      makeRow({
        name: "Scan.pdf",
        origin: "INHERITED",
        inherited_from_revision_id: "r-1",
        inherited_from_revision_identifier: "1",
        document_type: "UNKNOWN",
        document_number: "E-101",
      }),
      makeRow({
        name: "notes.pdf",
        document_type: "ELECTRICAL_DRAWING",
      }),
    ]);
    renderWorkspace();

    expect(
      await screen.findByRole("columnheader", { name: "Document" }),
    ).toBeInTheDocument();
    for (const name of [
      "Document type",
      "Processing",
      "Origin",
    ]) {
      expect(screen.getByRole("columnheader", { name })).toBeInTheDocument();
    }

    const uploaded = await screen.findByRole("row", { name: /SLD_RevB.pdf/ });
    expect(
      within(uploaded).getByText("Single Line Diagram"),
    ).toBeInTheDocument();
    expect(within(uploaded).getByText("Uploaded")).toBeInTheDocument();
    expect(within(uploaded).getByText("Oct 1, 2026")).toBeInTheDocument();
    expect(within(uploaded).getByText("Not started")).toBeInTheDocument();
    expect(within(uploaded).queryByText("Included")).toBeNull();

    const inherited = screen.getByRole("row", { name: /Scan.pdf/ });
    expect(within(inherited).getByText("Unclassified")).toBeInTheDocument();
    expect(within(inherited).getByText(/^E-101 · /)).toBeInTheDocument();
    expect(within(inherited).getByText("Inherited")).toBeInTheDocument();
    const differs = screen.getByRole("row", { name: /notes.pdf/ });
    expect(within(differs).getByText("Electrical Drawing")).toBeInTheDocument();
  });

  it("shows the empty state, and a filtered empty state with Clear filters", async () => {
    const user = userEvent.setup();
    renderWorkspace();
    expect(
      await screen.findByText("No documents in this revision"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Clear filters")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Filters" }));
    await selectOption(screen.getByLabelText("Origin"), "INHERITED");
    expect(
      await screen.findByText("No documents match your filters."),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(
      await screen.findByText("No documents in this revision"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Filters" }));
    expect(screen.getByLabelText("Origin")).toHaveValue("");
  });

  it("offers Download for a TIFF and Open original for a PDF in the inspector", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "plan.tif", mime: "image/tiff" }),
      makeRow({ name: "plan.pdf" }),
    ]);
    renderWorkspace();

    const tiff = await openDrawer(user, "plan.tif");
    expect(within(tiff).getByRole("button", { name: "Download" })).toBeInTheDocument();
    expect(within(tiff).queryByRole("button", { name: "Open original" })).toBeNull();
    await user.keyboard("{Escape}");

    const pdf = await openDrawer(user, "plan.pdf");
    expect(within(pdf).getByRole("button", { name: "Open original" })).toBeInTheDocument();
    expect(within(pdf).getByRole("button", { name: "Download" })).toBeInTheDocument();
  });

  it("opens the drawer from the row and keeps extraction selection independent", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "a.pdf" }),
      makeRow({ name: "b.pdf" }),
    ]);
    renderWorkspace(true);

    const first = await screen.findByRole("row", { name: /a.pdf/ });
    await user.click(first);
    expect(nav.push).toHaveBeenCalledWith(
      "/projects/p-1/revisions/r-2?document=rd-a.pdf",
    );
    const drawer = await findInspector("a.pdf");
    expect(
      within(drawer).getByText("Uploaded in this revision"),
    ).toBeInTheDocument();
    expect(first).toHaveAttribute("aria-selected", "true");

    await user.click(within(drawer).getByRole("button", { name: "Close details" }));
    await user.click(screen.getByRole("row", { name: /b.pdf/ }));
    expect(
      await findInspector("b.pdf"),
    ).toBeInTheDocument();
    expect(queryInspector("a.pdf")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Close details" }));
    expect(queryInspector()).toBeNull();

    const reopened = screen.getByRole("row", { name: /a.pdf/ });
    reopened.focus();
    await user.keyboard("{Enter}");
    expect(
      await findInspector("a.pdf"),
    ).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(queryInspector()).toBeNull();

    const checkbox = screen.getByRole("checkbox", { name: "Select a.pdf for extraction" });
    await waitFor(() => expect(checkbox).toBeEnabled());
    checkbox.focus();
    await user.keyboard(" ");
    expect(checkbox).toBeChecked();
    expect(queryInspector()).toBeNull();
    expect(screen.getByRole("button", { name: "Start extraction" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Actions for a.pdf" })).toBeNull();
  });

  it("refreshes extraction eligibility when processing completes", async () => {
    const pending = makeRow({ name: "new.pdf", processing: summary({ status: "RUNNING" }) });
    const completed = { ...pending, processing: summary({ status: "COMPLETED" }) };
    let ready = false;
    list.mockImplementation(async () => [ready ? completed : pending]);
    extractionStatus.mockImplementation(async (_project, _revision, ids) => Object.fromEntries(ids.map((id) => [
      id, extractionFor(id, { ineligible_reason: ready ? null : "PROCESSING_REQUIRED" }),
    ])));
    const { queryClient } = renderWorkspace(true);
    const checkbox = await screen.findByRole("checkbox", { name: "Select new.pdf for extraction" });
    await waitFor(() => expect(checkbox).toBeDisabled());
    await waitFor(() => expect(extractionStatus).toHaveBeenCalled());
    ready = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: keys.documents(P, R) });
    });
    await waitFor(() => expect(checkbox).toBeEnabled());
  });

  it("reports extraction status and selects every eligible document", async () => {
    const user = userEvent.setup();
    const confirmed = makeRow({ name: "confirmed.pdf", document_type: "SINGLE_LINE_DIAGRAM" });
    const suggested = makeRow({
      name: "suggested.pdf",
      document_type: "UNKNOWN",
    });
    const removed = makeRow({ name: "removed.pdf", status: "REMOVED", document_type: "SINGLE_LINE_DIAGRAM" });
    const completed = { id: "run", status: "COMPLETED" as const, processing_run_id: "processing-1", profile_key: "engineering-openai-enriched-v1", created_at: "2026-01-20T12:00:00Z" };
    list.mockResolvedValue([confirmed, suggested, removed]);
    extractionStatus.mockImplementation(async (_project, _revision, ids) => Object.fromEntries(ids.map((id) => [
      id, extractionFor(id, id === confirmed.id ? { extraction: { latest_attempt: completed, effective_result: completed, active_runs: [], previous_populated_result: null } }
        : id === removed.id ? { ineligible_reason: "REMOVED" } : {}),
    ])));
    renderWorkspace(true);

    const register = await screen.findByRole("table", { name: "Documents register" });
    const headers = within(register).getAllByRole("columnheader").map((item) => item.textContent?.trim());
    expect(headers.slice(4)).toEqual(["AI Extraction", "Origin"]);
    const row = await screen.findByRole("row", { name: /confirmed\.pdf/ });
    expect(await within(row).findByText("Completed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Select all eligible" }));
    expect(await screen.findByText("2 selected")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select confirmed.pdf for extraction" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select suggested.pdf for extraction" })).toBeChecked();
    await user.click(screen.getByText("1 skipped"));
    expect(screen.getByText("removed.pdf · Removed from this revision")).toBeVisible();
  });

  it("rechecks hidden selections and excludes an unknown document from preview and consent", async () => {
    const user = userEvent.setup();
    const visible = makeRow({ name: "visible.pdf" });
    const hidden = makeRow({ name: "hidden.pdf" });
    let available = true;
    list.mockImplementation(async (_project, _revision, filters) =>
      filters?.search ? [visible] : [visible, hidden]);
    extractionStatus.mockImplementation(async (_project, _revision, ids) => Object.fromEntries(
      ids.filter((id) => available || id !== hidden.id).map((id) => [id, extractionFor(id)]),
    ));
    vi.mocked(getOperationSources).mockResolvedValue({
      items: [{ revision_document_id: visible.id, filename: "visible.pdf", processing_run_id: "processing-1",
        page_count: 1, available_pages: [1], error: null }],
      max_pages_per_document: 50, max_pages: 150, max_documents: 10, read_only: false, suggested_ceiling_usd: "1",
    });
    vi.mocked(previewExtractionOperation).mockRejectedValue(new Error("Preview unavailable"));
    renderWorkspace(true);

    for (const name of ["visible.pdf", "hidden.pdf"]) {
      const checkbox = await screen.findByRole("checkbox", { name: `Select ${name} for extraction` });
      await waitFor(() => expect(checkbox).toBeEnabled());
      await user.click(checkbox);
    }
    await user.type(screen.getByLabelText("Search"), "visible");
    expect(await screen.findByText("2 selected · 1 hidden")).toBeVisible();
    available = false;
    await user.click(screen.getByRole("button", { name: "Start extraction" }));
    const exclusions = await screen.findByText("1 document excluded");
    expect(within(exclusions.parentElement!).getByText(/hidden.pdf.*Eligibility unavailable/)).toBeVisible();
    expect(extractionStatus).toHaveBeenLastCalledWith(P, R, [hidden.id, visible.id]);
    expect(getOperationSources).toHaveBeenCalledWith({ projectId: P, revisionId: R }, [visible.id], expect.anything());
    await waitFor(() => expect(previewExtractionOperation).toHaveBeenCalledWith(
      expect.anything(), expect.objectContaining({ documents: [
        { revision_document_id: visible.id, pages: null },
      ] }), expect.anything(),
    ));
    expect(screen.getByRole("checkbox", { name: /I authorize/i })).toBeDisabled();
  });

  it("keeps a compatible extraction result visible after a later attempt fails", async () => {
    const user = userEvent.setup();
    const row = makeRow({ name: "retained.pdf" });
    const completed = {
      id: "completed-run",
      status: "COMPLETED" as const,
      processing_run_id: "processing-1",
      profile_key: "engineering-openai-enriched-v1",
      created_at: "2026-01-20T12:00:00Z",
    };
    list.mockResolvedValue([row]);
    extractionStatus.mockResolvedValue({
      [row.id]: extractionFor(row.id, {
        extraction: {
          latest_attempt: {
            ...completed,
            id: "failed-run",
            status: "FAILED",
            created_at: "2026-01-21T12:00:00Z",
          },
          effective_result: completed,
          active_runs: [],
          previous_populated_result: null,
        },
      }),
    });
    renderWorkspace();

    const registerRow = await screen.findByRole("row", { name: /retained\.pdf/ });
    expect(
      await within(registerRow).findByText(/Failed \(previous result available\)/),
    ).toBeVisible();
    const drawer = await openDrawer(user, "retained.pdf");
    await user.click(await within(drawer).findByRole("button", { name: "View previous results" }));
    expect(nav.push).toHaveBeenLastCalledWith(
      `/projects/${P}/revisions/${R}/documents/${row.id}?mode=evidence&extractionRun=completed-run`,
    );
  });


  it("shows an older active run separately from the latest attempt and usable result", async () => {
    const user = userEvent.setup();
    const row = makeRow({ name: "active-retry.pdf" });
    const active = {
      id: "active-retry", status: "RUNNING" as const, processing_run_id: "processing-1",
      profile_key: "recognition", created_at: "2026-01-19T10:00:00Z", requested_pages: 2, pages_succeeded: 1,
    };
    const latest = { ...active, id: "newer-failure", status: "FAILED" as const, created_at: "2026-01-21T10:00:00Z" };
    const effective = {
      ...active, id: "completed-empty", status: "COMPLETED" as const, recognition_empty: true,
      created_at: "2026-01-20T10:00:00Z", requested_pages: 1,
    };
    list.mockResolvedValue([row]);
    extractionStatus.mockResolvedValue({ [row.id]: extractionFor(row.id, {
      extraction: { latest_attempt: latest, effective_result: effective, active_runs: [active], previous_populated_result: null },
    }) });
    renderWorkspace(true);
    const register = within(await screen.findByRole("row", { name: /active-retry.pdf/ }));
    expect(await register.findByText(/Running.*previous result available/)).toBeVisible();
    expect(register.getByText("2 pages selected")).toBeVisible();
    expect(register.getByRole("checkbox")).toBeDisabled();
    const drawer = within(await openDrawer(user, "active-retry.pdf"));
    expect(drawer.queryByRole("button", { name: /^(Start|Run) extraction$/ })).toBeNull();
    await user.click(drawer.getByRole("button", { name: "View previous results" }));
    expect(nav.push.mock.lastCall?.[0]).toContain("extractionRun=completed-empty");
  });

  it.each([false, true])("shows finished extraction with assertion warnings enabled %s", async (warnings) => {
    const user = userEvent.setup();
    const row = makeRow({ name: "completed-extraction.pdf", processing: {
      status: "COMPLETED", attempt_count: 1, pages_processed: 17, pages_total: 17, error_code: null, error_message: null,
    } });
    const summary: DocumentRunSummary = {
      outcome: warnings ? "COMPLETED_WITH_WARNINGS" : "COMPLETED",
      recognition_status: "COMPLETED", eligible_equipment: 8, review_equipment: 3,
      excluded_equipment: 1, unresolved_notes: 2, extraction_requests: 8, completed_requests: 8, failed_requests: 0,
      held_requests: 0, operational_holds: 0, partial_admission: warnings, rejected_assertions: warnings ? 1 : 0, issues: [],
    };
    const completed: RegisterRun = { id: "extraction-run", status: "COMPLETED", document_phase: "partial",
      profile_key: extractionProfile, created_at: "2026-01-20T12:00:00Z", processing_run_id: "processing-1",
      requested_pages: 17, pages_succeeded: 9, equipment_count: 12, attribute_count: 86, document_summary: summary,
    };
    list.mockResolvedValue([row]);
    extractionStatus.mockResolvedValue({ [row.id]: extractionFor(row.id, {
      extraction: { latest_attempt: completed, effective_result: completed, active_runs: [], previous_populated_result: null },
    }) });
    renderWorkspace(true);
    const register = within(await screen.findByRole("row", { name: /completed-extraction\.pdf/ }));
    const label = warnings ? "Completed with warnings" : "Completed";
    expect(await register.findByText(label, { exact: true })).toBeVisible();
    expect(register.queryByText(/requires? review|review required|unresolved/i)).toBeNull();
    expect(register.queryByText("Partially completed")).toBeNull();
    const drawer = within(await openDrawer(user, "completed-extraction.pdf"));
    expect(await drawer.findByText("12 equipment observations · 86 attributes")).toBeVisible();
    expect(drawer.getByText("17 of 17 document pages")).toBeVisible();
    const extraction = within(drawer.getByText("AI Extraction", { exact: true }).closest("section")!);
    expect(extraction.getByText(label, { exact: true })).toBeVisible();
    expect(extraction.queryByText(/requires? review|review required|unresolved/i)).toBeNull();
    expect(drawer.getByText(/Latest results/)).toBeVisible();
    expect(drawer.getByRole("button", { name: "View results" })).toBeVisible();
    expect(drawer.queryByText(/reserved|settled|authorized/i)).toBeNull();
  });

  it("shows re-extraction progress without statistics or a timestamp from previous results", async () => {
    const user = userEvent.setup();
    const row = makeRow({ name: "active-extraction.pdf" });
    const completed: RegisterRun = { id: "completed-extraction", status: "COMPLETED", profile_key: extractionProfile,
      processing_run_id: "processing-1", created_at: "2026-01-20T12:00:00Z", equipment_count: 15, attribute_count: 45,
    };
    const active: RegisterRun = { ...completed, id: "active-extraction", status: "RUNNING", document_phase: "extracting", requested_pages: 3 };
    const operation = operationDetail({ id: "operation", created_at: "2026-01-21T12:00:00Z", workflow: "document-extraction-v1",
      phase: "active", ceiling_usd: "1", settled_usd: "0.12", reserved_usd: "0.22", remaining_usd: "0.66", cancel_requested: false,
      items: [{ revision_document_id: row.id, filename: "active-extraction.pdf", processing_run_id: "processing-1",
        run_id: active.id, selected_pages: [1, 2, 3], blocked_reason: null, cancel_requested: false, phase: "extracting",
        eligible_units: 12, extraction_completed: 8, extraction_settled: 9, extraction_failed: 1 }],
    });
    vi.mocked(recentExtractionOperations).mockResolvedValue({ items: [{ id: operation.id, created_at: operation.created_at }] });
    vi.mocked(getExtractionOperation).mockResolvedValue(operation);
    list.mockResolvedValue([row]);
    extractionStatus.mockResolvedValue({ [row.id]: extractionFor(row.id, {
      extraction: { latest_attempt: active, effective_result: completed, active_runs: [active], previous_populated_result: null },
    }) });
    renderWorkspace(true);
    const drawer = within(await openDrawer(user, "active-extraction.pdf"));
    expect(await drawer.findByText("8 of 12 extraction requests completed · 1 failed")).toBeVisible();
    expect(drawer.getByRole("button", { name: "View previous results" })).toBeVisible();
    expect(drawer.getByRole("button", { name: "Cancel extraction" })).toBeVisible();
    expect(drawer.queryByText(/15 equipment|45 attributes|Latest results|Previous results ·|reserved/)).toBeNull();
  });

  it("cancels only the queued document from the inspector", async () => {
    const user = userEvent.setup();
    const row = makeRow({ name: "resumed.pdf" });
    const operationId = "10000000-0000-4000-8000-000000000001";
    nav.search = new URLSearchParams({ document: row.id }).toString();
    list.mockResolvedValue([row]);
    const detail: OperationDetail = {
      id: operationId, created_at: "2026-01-20T12:00:00Z", status: "RUNNING", can_cancel: true,
      budget: { ceiling_usd: "1", settled_usd: "0", reserved_usd: "0", remaining_usd: "1", awaiting_reconciliation: false },
      items: [{
        revision_document_id: row.id, filename: "resumed.pdf", processing_run_id: "processing-1",
        selected_pages: [1], status: "RUNNING", phase: "recognizing",
        blocked_reason: null, can_cancel: true, cancel_requested: false, run_id: "run-id",
      }],
    };
    vi.mocked(recentExtractionOperations).mockResolvedValue({ items: [{ id: operationId, created_at: detail.created_at }] });
    vi.mocked(getExtractionOperation).mockResolvedValue(detail);
    renderWorkspace(true);
    const drawer = await findInspector("resumed.pdf");
    expect(await within(drawer).findByText("Recognizing equipment")).toBeVisible();
    await user.click(within(drawer).getByRole("button", { name: "Cancel extraction" }));
    expect(cancelExtractionOperation).not.toHaveBeenCalled();
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel extraction" }));
    expect(cancelExtractionOperation).toHaveBeenCalledWith(expect.objectContaining({ revisionId: R }), operationId, row.id);

  });

});

describe("RevisionDocuments filters", () => {
  it("loads every document once and leaves type and origin to the client", async () => {
    renderWorkspace();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    expect(list).toHaveBeenCalledWith(P, R, { status: "ALL", search: "" });
  });

  it("filters type, origin, and processing without another request", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "local.pdf" }),
      makeRow({
        name: "shop.pdf",
        origin: "INHERITED",
        document_type: "CABLE_SCHEDULE",
        processing: {
          status: "COMPLETED",
          attempt_count: 1,
          pages_processed: 2,
          pages_total: 2,
          error_code: null,
          error_message: null,
        },
      }),
    ]);
    renderWorkspace();
    expect(await screen.findByText("local.pdf")).toBeInTheDocument();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole("button", { name: "Filters" }));
    await selectOption(
      screen.getByLabelText("Document type"),
      "CABLE_SCHEDULE",
    );
    await selectOption(screen.getByLabelText("Origin"), "INHERITED");
    await selectOption(screen.getByLabelText("Processing"), "COMPLETED");

    expect(
      screen.getByRole("button", { name: "Filters (3)" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("local.pdf")).toBeNull();
    expect(screen.getByText("shop.pdf")).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Clear all" }));
    expect(screen.getByRole("button", { name: "Filters" })).toBeInTheDocument();
    expect(screen.getByText("local.pdf")).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("debounces search and sends a single request for the final text", async () => {
    renderWorkspace();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    const input = screen.getByLabelText("Search");

    fireEvent.change(input, { target: { value: "s" } });
    fireEvent.change(input, { target: { value: "sl" } });
    fireEvent.change(input, { target: { value: "sld" } });
    expect(list).toHaveBeenCalledTimes(1);

    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith(P, R, {
        status: "ALL",
        search: "sld",
      }),
    );
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("ignores a slow earlier response that finishes after a newer one", async () => {
    let resolveFirst: (rows: RevisionDocument[]) => void = () => {};
    list.mockImplementationOnce(
      () =>
        new Promise<RevisionDocument[]>((resolve) => (resolveFirst = resolve)),
    );
    list.mockResolvedValueOnce([makeRow({ name: "fresh.pdf" })]);
    renderWorkspace();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("Search"), {
      target: { value: "fresh" },
    });
    expect(await screen.findByText("fresh.pdf")).toBeInTheDocument();

    await act(async () => {
      resolveFirst([makeRow({ name: "stale.pdf" })]);
    });
    expect(screen.getByText("fresh.pdf")).toBeInTheDocument();
    expect(screen.queryByText("stale.pdf")).toBeNull();
  });

});

describe("RevisionDocuments errors", () => {
  it("keeps rows visible when a later refresh fails and permits recovery", async () => {
    list.mockResolvedValue([makeRow({ name: "kept.pdf" })]);
    const view = renderWorkspace();
    await screen.findByText("kept.pdf");
    list.mockRejectedValue(apiError(500, "Refresh unavailable"));
    await act(() =>
      view.queryClient.invalidateQueries({ queryKey: keys.documents(P, R) }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Refresh unavailable",
    );
    expect(screen.getByText("kept.pdf")).toBeInTheDocument();
    list.mockResolvedValue([makeRow({ name: "fresh.pdf" })]);
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("fresh.pdf");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("preserves metadata drafts when document summaries refresh", async () => {
    const row = makeRow({ name: "draft.pdf", notes: "Original" });
    list.mockResolvedValue([row]);
    const view = renderWorkspace(true);
    await userEvent
      .setup()
      .click(await screen.findByRole("row", { name: /draft.pdf/ }));
    const notes = await screen.findByLabelText("Notes");
    fireEvent.change(notes, { target: { value: "My unsaved notes" } });
    list.mockResolvedValue([{ ...row, notes: "Changed elsewhere" }]);
    await act(() =>
      view.queryClient.invalidateQueries({
        queryKey: keys.documentList(P, R, ""),
      }),
    );
    expect(screen.getByLabelText("Notes")).toHaveValue("My unsaved notes");
  });

  it("polls real running jobs, pauses in the background, and stops on completion", async () => {
    vi.useFakeTimers();
    focusManager.setFocused(true);
    try {
      const running = makeRow({
        name: "job.pdf",
        processing: {
          status: "RUNNING",
          pages_total: 2,
          pages_processed: 1,
          error_message: null,
          attempt_count: 1,
          error_code: null,
        },
      });
      list.mockResolvedValue([running]);
      const view = renderWorkspace();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20);
      });
      expect(list).toHaveBeenCalledTimes(1);
      focusManager.setFocused(false);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(list).toHaveBeenCalledTimes(1);
      focusManager.setFocused(true);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      expect(list.mock.calls.length).toBeGreaterThan(1);
      list.mockResolvedValue([
        {
          ...running,
          processing: {
            ...running.processing!,
            status: "COMPLETED",
            pages_processed: 2,
          },
        },
      ]);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      const completedCalls = list.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(12_000);
      });
      expect(list).toHaveBeenCalledTimes(completedCalls);
      view.unmount();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(list).toHaveBeenCalledTimes(completedCalls);
    } finally {
      focusManager.setFocused(undefined);
      vi.useRealTimers();
    }
  });

  it("refreshes once and tells the user when the list returns 409", async () => {
    list.mockRejectedValueOnce(apiError(409, "Revision state changed."));
    list.mockResolvedValueOnce([makeRow({ name: "after.pdf" })]);
    renderWorkspace();

    expect(await screen.findByText("after.pdf")).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Revision state changed.",
    );
  });

  it("shows other errors with Retry", async () => {
    const user = userEvent.setup();
    list.mockRejectedValueOnce(apiError(500, "Server exploded"));
    renderWorkspace();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Server exploded",
    );
    list.mockResolvedValueOnce([makeRow({ name: "ok.pdf" })]);
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("ok.pdf")).toBeInTheDocument();
  });
});

describe("RevisionDocuments download actions", () => {
  const url = "http://localhost:9000/bucket/key?sig=1";

  it("Open requests an inline URL and navigates the pre-opened tab", async () => {
    const user = userEvent.setup();
    const tab = { opener: "x", location: { href: "" }, close: vi.fn() };
    const open = vi
      .spyOn(window, "open")
      .mockReturnValue(tab as unknown as Window);
    download.mockResolvedValue({
      url,
      expires_at: "2026-10-01T10:05:00Z",
      filename: "a.pdf",
    });
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    renderWorkspace();

    await openDrawer(user, "a.pdf");
    await user.click(screen.getByRole("button", { name: "Open original" }));

    await waitFor(() => expect(tab.location.href).toBe(url));
    expect(open).toHaveBeenCalledWith("", "_blank");
    expect(download).toHaveBeenCalledWith(P, R, "rd-a.pdf", "inline");
    expect(tab.opener).toBeNull();
    expect(tab.close).not.toHaveBeenCalled();
  });

  it("Download requests an attachment URL and assigns the location", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    download.mockResolvedValue({
      url,
      expires_at: "2026-10-01T10:05:00Z",
      filename: "a.tif",
    });
    list.mockResolvedValue([makeRow({ name: "a.tif", mime: "image/tiff" })]);
    renderWorkspace();

    await openDrawer(user, "a.tif");
    await user.click(
      screen.getByRole("button", { name: "Download" }),
    );

    await waitFor(() => expect(assign).toHaveBeenCalledWith(url));
    expect(download).toHaveBeenCalledWith(P, R, "rd-a.tif", "attachment");
  });

  it("closes the pre-opened tab and shows the error when the URL request fails", async () => {
    const user = userEvent.setup();
    const tab = { opener: "x", location: { href: "" }, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    download.mockRejectedValue(apiError(502, "Storage unavailable"));
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    renderWorkspace();

    await openDrawer(user, "a.pdf");
    await user.click(screen.getByRole("button", { name: "Open original" }));

    expect(await screen.findByText("Storage unavailable")).toBeInTheDocument();
    expect(tab.close).toHaveBeenCalled();
    expect(tab.location.href).toBe("");
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("refreshes the list when a download reports the state changed (404)", async () => {
    const user = userEvent.setup();
    vi.spyOn(window, "open").mockReturnValue(null);
    download.mockRejectedValue(apiError(404, "Document not found"));
    list.mockResolvedValueOnce([makeRow({ name: "a.pdf" })]);
    list.mockResolvedValueOnce([]);
    renderWorkspace();

    await openDrawer(user, "a.pdf");
    await user.click(screen.getByRole("button", { name: "Open original" }));

    expect(
      await screen.findByText("No documents in this revision"),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Document not found");
    expect(list).toHaveBeenCalledTimes(2);
  });
});

describe("RevisionDocuments upload area", () => {
  const upload = vi.mocked(uploadDocument);

  function choose(file: File) {
    fireEvent.change(screen.getByLabelText("Choose files"), {
      target: { files: [file] },
    });
  }
  const pdf = () =>
    new File([new Uint8Array(10)], "new.pdf", { type: "application/pdf" });

  it("is absent when the revision cannot be changed and opens from Add Documents when it can", async () => {
    const user = userEvent.setup();
    const first = renderWorkspace(false);
    await waitFor(() => expect(list).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Add documents" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Choose files" }),
    ).toBeNull();
    first.unmount();

    renderWorkspace(true);
    expect(
      screen.queryByRole("button", { name: "Choose files" }),
    ).toBeNull();
    await openAddMenu(user);
    expect(
      screen.getByRole("menuitem", { name: "Upload files" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("menuitem", { name: "Add from another revision" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Upload files" }));
    expect(
      await screen.findByRole("button", { name: "Choose files" }),
    ).toBeInTheDocument();
  });

  it("reloads the list when an upload completes", async () => {
    const user = userEvent.setup();
    upload.mockResolvedValue({
      duplicate_detected: false,
      duplicate_document_ids: [],
    } as never);
    renderWorkspace(true);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    list.mockResolvedValue([makeRow({ name: "new.pdf" })]);

    await openAddMenu(user);
    await user.click(screen.getByRole("menuitem", { name: "Upload files" }));
    choose(pdf());

    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(
      await screen.findByRole("row", { name: /new\.pdf/ }),
    ).toBeInTheDocument();
  });

  it("keeps uploading after the dialog closes", async () => {
    const user = userEvent.setup();
    let finish: (value: unknown) => void = () => {};
    upload.mockReturnValue(
      new Promise((resolve) => (finish = resolve)) as never,
    );
    renderWorkspace(true);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));

    await openAddMenu(user);
    await user.click(screen.getByRole("menuitem", { name: "Upload files" }));
    choose(pdf());
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    list.mockResolvedValue([makeRow({ name: "new.pdf" })]);
    await act(async () => {
      finish({ duplicate_detected: false, duplicate_document_ids: [] });
    });
    expect(
      await screen.findByRole("row", { name: /new\.pdf/ }),
    ).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("shows a notice, refreshes the page and reloads the list on a read-only 409", async () => {
    const user = userEvent.setup();
    upload.mockRejectedValue(
      Object.assign(new Error("Revision is superseded."), {
        apiError: {
          detail: "Revision is superseded.",
          code: "revision_read_only",
        },
        status: 409,
      }),
    );
    renderWorkspace(true);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));

    await openAddMenu(user);
    await user.click(screen.getByRole("menuitem", { name: "Upload files" }));
    choose(pdf());

    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Revision is superseded.",
    );
    expect(refresh).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });
});

describe("RevisionDocuments quick views", () => {

  const failedProcessing = {
    status: "FAILED" as const,
    attempt_count: 1,
    pages_processed: 0,
    pages_total: 4,
    error_code: "RENDER_FAILED",
    error_message: "Could not read the file",
  };

  function loadMixed() {
    list.mockResolvedValue([
      makeRow({ name: "ready.pdf" }),
      makeRow({
        name: "review.pdf",
        document_type: "UNKNOWN",
      }),
      makeRow({ name: "bad.pdf", processing: failedProcessing }),
      makeRow({ name: "gone.pdf", status: "REMOVED" }),
    ]);
  }

  it("counts Issues inside All, and Removed outside it", async () => {
    loadMixed();
    renderWorkspace();

    expect(await screen.findByText("ready.pdf")).toBeInTheDocument();
    expect(quickView("All")).toHaveTextContent("3");
    expect(quickView("Issues")).toHaveTextContent("1");
    expect(quickView("Removed")).toHaveTextContent("1");
    expect(
      screen.getByText("Showing 3 of 3 active documents"),
    ).toBeInTheDocument();
    expect(screen.queryByText("gone.pdf")).toBeNull();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("filters All, Issues, and Removed in the client", async () => {
    const user = userEvent.setup();
    loadMixed();
    renderWorkspace();
    expect(await screen.findByText("ready.pdf")).toBeInTheDocument();
    expect(screen.getByText("review.pdf")).toBeInTheDocument();
    expect(screen.getByText("bad.pdf")).toBeInTheDocument();

    await user.click(quickView("Issues"));
    expect(screen.getByText("bad.pdf")).toBeInTheDocument();
    expect(screen.queryByText("review.pdf")).toBeNull();

    await user.click(quickView("Removed"));
    expect(screen.getByText("gone.pdf")).toBeInTheDocument();
    expect(screen.queryByText("bad.pdf")).toBeNull();

    await user.click(quickView("All"));
    expect(screen.getByText("ready.pdf")).toBeInTheDocument();
    expect(screen.queryByText("gone.pdf")).toBeNull();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("uses a distinct empty message for each quick view", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "ready.pdf" })]);
    renderWorkspace();
    expect(await screen.findByText("ready.pdf")).toBeInTheDocument();

    await user.click(quickView("Issues"));
    expect(screen.getByText("No document issues")).toBeInTheDocument();
    await user.click(quickView("Removed"));
    expect(screen.getByText("No removed documents")).toBeInTheDocument();
  });

  it("says when search matches nothing", async () => {
    list.mockImplementation(async (_project, _revision, filters) =>
      filters?.search ? [] : [makeRow({ name: "sld.pdf" })],
    );
    renderWorkspace();
    expect(await screen.findByText("sld.pdf")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search"), {
      target: { value: "missing" },
    });
    expect(
      await screen.findByText("No documents match your search"),
    ).toBeInTheDocument();
  });

  it("treats a revision that only has removed documents as empty in All", async () => {
    list.mockResolvedValue([makeRow({ name: "gone.pdf", status: "REMOVED" })]);
    renderWorkspace();

    expect(
      await screen.findByText("No documents in this revision"),
    ).toBeInTheDocument();
    expect(screen.queryByText("gone.pdf")).toBeNull();
  });
});

function summary(
  overrides: Partial<ProcessingSummary> & Pick<ProcessingSummary, "status">,
): ProcessingSummary {
  return {
    attempt_count: 1,
    pages_processed: 0,
    pages_total: null,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

async function openDrawer(
  user: ReturnType<typeof userEvent.setup>,
  name: string,
) {
  await user.click(await screen.findByRole("row", { name: new RegExp(name) }));
  return findInspector(name);
}

describe("RevisionDocuments inspector actions", () => {
  const remove = vi.mocked(removeDocument);
  const restore = vi.mocked(restoreDocument);
  const update = vi.mocked(updateDocument);

  it("shows download on a read-only row and hides mutations", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({
        name: "a.pdf",
        processing: summary({
          status: "COMPLETED",
          pages_processed: 1,
          pages_total: 1,
        }),
      }),
    ]);
    renderWorkspace(false);

    const drawer = await openDrawer(user, "a.pdf");
    expect(within(drawer).getByRole("button", { name: "Download" })).toBeEnabled();
    expect(within(drawer).getByRole("button", { name: "Open original" })).toBeEnabled();
    expect(within(drawer).queryByRole("button", { name: "Remove" })).toBeNull();
    expect(within(drawer).getByLabelText("Document type")).toBeDisabled();
    expect(
      within(drawer).queryByRole("button", { name: "Retry processing" }),
    ).toBeNull();
    expect(
      within(drawer).getByRole("button", { name: "View pages / evidence" }),
    ).toBeInTheDocument();
  });

  it("follows state for included, removed, and failed rows", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "a.pdf" }),
      makeRow({
        name: "bad.pdf",
        processing: summary({ status: "FAILED", error_message: "Corrupt" }),
      }),
      makeRow({ name: "b.pdf", status: "REMOVED" }),
    ]);
    renderWorkspace(true);

    const included = within(await openDrawer(user, "a.pdf"));
    expect(included.getByLabelText("Document number")).toBeEnabled();
    expect(included.getByRole("button", { name: "Remove" })).toBeEnabled();
    expect(included.queryByRole("button", { name: "Restore" })).toBeNull();
    expect(included.getByRole("button", { name: "View pages / evidence" })).toBeEnabled();
    await user.keyboard("{Escape}");

    const failed = within(await openDrawer(user, "bad.pdf"));
    expect(failed.getByRole("button", { name: "Retry processing" })).toBeEnabled();
    expect(failed.getByRole("button", { name: "View pages / evidence" })).toBeEnabled();
    await user.keyboard("{Escape}");

    await user.click(quickView("Removed"));
    const removed = within(await openDrawer(user, "b.pdf"));
    expect(removed.getByRole("button", { name: "Restore" })).toBeEnabled();
    expect(removed.getByRole("button", { name: "Download" })).toBeEnabled();
    expect(removed.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(removed.getByLabelText("Document number")).toBeDisabled();
  });

  it("removes only after confirmation and reloads the list", async () => {
    const user = userEvent.setup();
    list.mockResolvedValueOnce([makeRow({ name: "a.pdf" })]);
    remove.mockResolvedValue({} as never);
    renderWorkspace(true);

    const drawer = await openDrawer(user, "a.pdf");
    await user.click(within(drawer).getByRole("button", { name: "Remove" }));
    expect(remove).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Remove document from this revision?" })).toBeInTheDocument();

    list.mockResolvedValueOnce([]);
    await user.click(within(screen.getByRole("dialog", { name: "Remove document from this revision?" })).getByRole("button", { name: "Remove" }));

    expect(remove).toHaveBeenCalledWith(P, R, "rd-a.pdf");
    expect(
      await screen.findByText("No documents in this revision"),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Removed a.pdf from this revision.",
    );
  });

  it("does nothing when the confirmation is cancelled", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    renderWorkspace(true);

    const drawer = await openDrawer(user, "a.pdf");
    await user.click(within(drawer).getByRole("button", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(remove).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Remove document from this revision?" })).toBeNull();
    expect(drawer).toBeInTheDocument();
  });

  it("restores a removed row without confirmation", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "b.pdf", status: "REMOVED" })]);
    restore.mockResolvedValue({} as never);
    renderWorkspace(true);
    await user.click(quickView("Removed"));

    const drawer = await openDrawer(user, "b.pdf");
    await user.click(within(drawer).getByRole("button", { name: "Restore" }));

    expect(restore).toHaveBeenCalledWith(P, R, "rd-b.pdf");
    await waitFor(() => expect(screen.getAllByText("Restored b.pdf.").length).toBeGreaterThan(0));
    expect(screen.queryByRole("dialog", { name: "Restore document?" })).toBeNull();
  });

  it("explains a 409 on remove and refreshes the list", async () => {
    const user = userEvent.setup();
    list.mockResolvedValueOnce([makeRow({ name: "a.pdf" })]);
    remove.mockRejectedValue(
      Object.assign(new Error("Document state changed."), {
        status: 409,
        apiError: {
          code: "document_removed",
          detail: "Document state changed.",
        },
      }),
    );
    renderWorkspace(true);

    const drawer = await openDrawer(user, "a.pdf");
    await user.click(within(drawer).getByRole("button", { name: "Remove" }));
    list.mockResolvedValueOnce([makeRow({ name: "a.pdf", status: "REMOVED" })]);
    await user.click(within(screen.getByRole("dialog", { name: "Remove document from this revision?" })).getByRole("button", { name: "Remove" }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Document state changed.",
    );
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("saves edited metadata from the drawer and reloads the list", async () => {
    const user = userEvent.setup();
    list.mockResolvedValueOnce([makeRow({ name: "a.pdf" })]);
    update.mockResolvedValue(
      makeRow({ name: "a.pdf", document_number: "E-7" }),
    );
    renderWorkspace(true);

    const drawer = await openDrawer(user, "a.pdf");
    await user.type(within(drawer).getByLabelText("Document number"), "E-7");
    list.mockResolvedValueOnce([
      makeRow({ name: "a.pdf", document_number: "E-7" }),
    ]);
    await user.click(
      within(drawer).getByRole("button", { name: "Save changes" }),
    );

    expect(update).toHaveBeenCalledWith(P, R, "rd-a.pdf", {
      document_number: "E-7",
      metadata_revision: 0,
    });
    expect(await within(drawer).findByDisplayValue("E-7")).toBeInTheDocument();
    expect(within(drawer).getByRole("status")).toHaveTextContent(
      "Saved changes to a.pdf.",
    );
    expect(getInspector("a.pdf")).toBeInTheDocument();

    await user.click(within(drawer).getByRole("button", { name: "Close details" }));
    expect(screen.getByRole("status")).toHaveTextContent(
      "Saved changes to a.pdf.",
    );
  });

  it("changes document type without submitting equipment metadata and keeps the edit fence", async () => {
    const user = userEvent.setup();
    const equipment = {
      equipment: { registry_type: "BUS", subtype: "PANELBOARD" },
      equipment_scope: "SINGLE",
      equipment_tag: "MAIN",
    } as const;
    const row = makeRow({
      name: "panel.pdf", document_type: "SHOP_DRAWING", equipment_metadata: equipment,
      metadata_revision: 7,
    });
    const saved = { ...row, document_type: "PANEL_SCHEDULE" as const, metadata_revision: 8 };
    list.mockResolvedValueOnce([row]).mockResolvedValue([saved]);
    update.mockResolvedValueOnce(saved).mockRejectedValueOnce(apiError(409, "Document metadata changed. Reload before saving."));
    renderWorkspace(true);
    const drawer = within(await openDrawer(user, "panel.pdf"));
    await selectOption(drawer.getByLabelText("Document type"), "PANEL_SCHEDULE");
    await user.click(drawer.getByRole("button", { name: "Save changes" }));
    expect(update).toHaveBeenNthCalledWith(1, P, R, row.id, {
      metadata_revision: 7, document_type: "PANEL_SCHEDULE",
    });
    expect(drawer.getByLabelText("Equipment tag")).toHaveValue("MAIN");
    await user.type(drawer.getByLabelText("Notes"), "Keep draft");
    await user.click(drawer.getByRole("button", { name: "Save changes" }));
    expect(update).toHaveBeenNthCalledWith(2, P, R, row.id, {
      metadata_revision: 8, notes: "Keep draft",
    });
    expect(await drawer.findByText("Document metadata changed. Reload before saving.")).toBeInTheDocument();
    expect(drawer.getByLabelText("Notes")).toHaveValue("Keep draft");
  });

  it("opens the reuse dialog from Add from another revision", async () => {
    const user = userEvent.setup();
    vi.mocked(listRevisions).mockResolvedValue([]);
    renderWorkspace(true);

    await openAddMenu(user);
    await user.click(
      screen.getByRole("menuitem", { name: "Add from another revision" }),
    );
    expect(
      await screen.findByText("This project has no other revisions."),
    ).toBeInTheDocument();
  });
});

describe("processing and page viewer", () => {
  const retry = vi.mocked(retryProcessing);
  const pages = vi.mocked(listPages);
  const artifactUrl = vi.mocked(getPageArtifactUrl);

  it("renders state from the list and the failure detail in the drawer", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "none.pdf" }),
      makeRow({ name: "wait.pdf", processing: summary({ status: "PENDING" }) }),
      makeRow({
        name: "run.pdf",
        processing: summary({
          status: "RUNNING",
          pages_processed: 1,
          pages_total: 4,
        }),
      }),
      makeRow({
        name: "done.pdf",
        processing: summary({
          status: "COMPLETED",
          pages_processed: 4,
          pages_total: 4,
        }),
      }),
      makeRow({
        name: "bad.pdf",
        processing: summary({
          status: "FAILED",
          error_message: "Could not read the file",
        }),
      }),
    ]);
    renderWorkspace(true);

    expect(await screen.findByText("Not started")).toBeInTheDocument();
    const running = screen.getByRole("row", { name: /run.pdf/ });
    expect(within(running).getByText("Processing")).toBeInTheDocument();
    expect(within(running).getByText("1 / 4 pages")).toBeInTheDocument();
    expect(
      within(running).getByRole("progressbar", {
        name: "Processing progress for run.pdf",
      }),
    ).toHaveAttribute("aria-valuenow", "25");
    expect(
      within(screen.getByRole("row", { name: /done.pdf/ })).getByText(
        "Complete",
      ),
    ).toBeInTheDocument();
    const failed = screen.getByRole("row", { name: /bad.pdf/ });
    expect(within(failed).getByText("Failed")).toBeInTheDocument();
    expect(within(failed).getByText("Retry available")).toBeInTheDocument();
    expect(within(failed).queryByText("Could not read the file")).toBeNull();
    expect(pages).not.toHaveBeenCalled();
    expect(retry).not.toHaveBeenCalled();
    expect(artifactUrl).not.toHaveBeenCalled();

    const drawer = await openDrawer(user, "bad.pdf");
    expect(within(drawer).getAllByText("Failed").length).toBeGreaterThan(0);
    expect(
      within(drawer).getByText("Could not read the file"),
    ).toBeInTheDocument();
    await user.click(
      within(drawer).getByRole("button", { name: "Retry processing" }),
    );
    expect(retry).toHaveBeenCalledWith(P, R, "rd-bad.pdf");
  });

  it("still offers retry processing when the revision cannot be changed", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({
        name: "bad.pdf",
        processing: summary({ status: "FAILED", error_message: "Corrupt" }),
      }),
    ]);
    renderWorkspace(false);
    const drawer = await openDrawer(user, "bad.pdf");
    expect(
      within(drawer).getByRole("button", { name: "Retry processing" }),
    ).toBeInTheDocument();
    expect(
      within(drawer).queryByRole("button", { name: "Change type" }),
    ).toBeNull();
  });

  it("opens the viewer route from the drawer and leaves that document selected", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({
        name: "done.pdf",
        processing: summary({
          status: "COMPLETED",
          pages_processed: 2,
          pages_total: 2,
        }),
      }),
    ]);
    renderWorkspace(false);

    const drawer = await openDrawer(user, "done.pdf");
    await user.click(
      within(drawer).getByRole("button", { name: "View pages / evidence" }),
    );

    expect(nav.push).toHaveBeenCalledWith(
      `/projects/${P}/revisions/${R}/documents/rd-done.pdf`,
    );
    expect(pages).not.toHaveBeenCalled();
    expect(getInspector("done.pdf")).toBeInTheDocument();
  });
});

describe("Document drawer route", () => {
  it("reopens the drawer from the document query", async () => {
    nav.search = "document=rd-a.pdf";
    list.mockResolvedValue([
      makeRow({ name: "a.pdf", document_number: "E-1" }),
    ]);
    renderWorkspace();
    const drawer = await findInspector("a.pdf");
    expect(drawer).toHaveTextContent("E-1");
  });

  it("strips a deep-linked document query without leaving the revision", async () => {
    const user = userEvent.setup();
    nav.search = "other=1&document=rd-a.pdf";
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    const view = renderWorkspace();
    expect(
      await findInspector("a.pdf"),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close details" }));
    expect(queryInspector()).toBeNull();
    expect(nav.back).not.toHaveBeenCalled();
    expect(nav.replace).toHaveBeenCalledWith(
      "/projects/p-1/revisions/r-2?other=1",
    );
    view.unmount();

    nav.replace.mockClear();
    nav.search = "document=rd-a.pdf";
    renderWorkspace();
    expect(
      await findInspector("a.pdf"),
    ).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(queryInspector()).toBeNull();
    expect(nav.back).not.toHaveBeenCalled();
    expect(nav.replace).toHaveBeenCalledWith("/projects/p-1/revisions/r-2");
  });
});

describe("document inspector", () => {
  const update = vi.mocked(updateDocument);

  it("overlays the register as a modal and closes from the backdrop", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "a.pdf" }), makeRow({ name: "b.pdf" })]);
    renderWorkspace(true);

    await openDrawer(user, "a.pdf");
    expect(nav.push).toHaveBeenLastCalledWith(
      `/projects/${P}/revisions/${R}?document=rd-a.pdf`,
    );
    expect(screen.queryByRole("row", { name: /b.pdf/ })).toBeNull();

    await clickBackdrop(user, "a.pdf");
    await waitFor(() => expect(queryInspector()).toBeNull());
    expect(screen.getByRole("row", { name: /b.pdf/ })).toBeInTheDocument();
  });

  it("closes on Escape and strips the document query", async () => {
    const user = userEvent.setup();
    nav.search = "document=rd-a.pdf";
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    renderWorkspace(true);
    await findInspector("a.pdf");

    await user.keyboard("{Escape}");
    await waitFor(() => expect(queryInspector()).toBeNull());
    expect(nav.replace).toHaveBeenCalledWith(`/projects/${P}/revisions/${R}`);
  });

  it("asks before discarding unsaved metadata from the backdrop, Escape, or Close", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    renderWorkspace(true);
    const drawer = await openDrawer(user, "a.pdf");
    await user.type(within(drawer).getByLabelText("Description"), "Draft");

    const keepEditing = async () => {
      const dialog = await screen.findByRole("dialog", {
        name: "Discard unsaved changes?",
      });
      await user.click(
        within(dialog).getByRole("button", { name: "Keep editing" }),
      );
      expect(
        within(getInspector("a.pdf")).getByLabelText("Description"),
      ).toHaveValue("Draft");
    };

    await clickBackdrop(user, "a.pdf");
    await keepEditing();
    await user.keyboard("{Escape}");
    await keepEditing();

    await user.click(screen.getByRole("button", { name: "Close details" }));
    await user.click(
      within(
        await screen.findByRole("dialog", { name: "Discard unsaved changes?" }),
      ).getByRole("button", { name: "Discard changes" }),
    );
    await waitFor(() => expect(queryInspector()).toBeNull());
    expect(update).not.toHaveBeenCalled();
  });

  it("guards links and the viewer while metadata is unsaved", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({
        name: "a.pdf",
        processing: summary({
          status: "COMPLETED",
          pages_processed: 1,
          pages_total: 1,
        }),
      }),
    ]);
    renderWorkspace(true);
    const drawer = await openDrawer(user, "a.pdf");
    await user.type(within(drawer).getByLabelText("Notes"), "Draft");
    nav.push.mockClear();

    await user.click(
      within(drawer).getByRole("button", { name: "View pages / evidence" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Discard unsaved changes?",
    });
    expect(dialog).toHaveTextContent(
      "Your changes will be lost if you leave this page.",
    );
    expect(nav.push).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Discard changes" }));
    expect(nav.push).toHaveBeenCalledWith(
      `/projects/${P}/revisions/${R}/documents/rd-a.pdf`,
    );
  });
});

describe("attention and read-only", () => {
  it("summarises documents that need attention and jumps to Issues", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([
      makeRow({ name: "ok.pdf" }),
      makeRow({
        name: "review.pdf",
        document_type: "UNKNOWN",
      }),
      makeRow({
        name: "bad.pdf",
        processing: summary({ status: "FAILED", error_message: "Corrupt" }),
      }),
    ]);
    renderWorkspace(true);

    expect(
      await screen.findByText("1 document needs attention."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View issues" }));
    expect(quickView("Issues")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("bad.pdf")).toBeInTheDocument();
    expect(screen.queryByText("ok.pdf")).toBeNull();
  });

  it("hides the attention summary when nothing needs attention", async () => {
    list.mockResolvedValue([makeRow({ name: "ok.pdf" })]);
    renderWorkspace(true);
    expect(await screen.findByText("ok.pdf")).toBeInTheDocument();
    expect(screen.queryByText(/need attention/)).toBeNull();
    expect(screen.queryByText(/needs attention/)).toBeNull();
  });

  it("keeps viewing and downloads on a read-only revision but blocks changes", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([makeRow({ name: "a.pdf" })]);
    render(
      <RevisionDocuments
        projectId={P}
        revisionId={R}
        canMutate={false}
        revisionLabel="B"
        readOnlyReason="This revision has been superseded."
        activeRevisionId="r-3"
      />,
    );
    expect(await screen.findByText("Read-only.")).toBeInTheDocument();
    expect(
      screen.getByText(/This revision has been superseded\./),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "View active revision" }),
    ).toHaveAttribute("href", `/projects/${P}/revisions/r-3`);
    expect(screen.queryByRole("button", { name: "Add documents" })).toBeNull();

    const drawer = await openDrawer(user, "a.pdf");
    expect(within(drawer).getByRole("button", { name: "Download" })).toBeEnabled();
    expect(within(drawer).getByText("Read-only")).toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: "Remove" })).toBeNull();
    expect(within(drawer).queryByRole("button", { name: "Change type" })).toBeNull();
    expect(within(drawer).getByLabelText("Description")).toBeDisabled();
  });
});
