/** @vitest-environment jsdom */
import React from "react";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@/components/query-test-utils";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
  push: vi.fn(),
  replace: vi.fn(),
  refresh: vi.fn(),
  back: vi.fn(),
  search: "",
}));
vi.mock("next/navigation", () => ({
  useRouter: () => nav,
  usePathname: () => "/projects/p-1/revisions/r-2/documents/rd-a",
  useSearchParams: () => new URLSearchParams(nav.search),
}));

vi.mock("@/lib/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents")>()),
  getDocument: vi.fn(),
  listPages: vi.fn(),
  getPageArtifactUrl: vi.fn(),
  getProcessing: vi.fn(),
  listClassificationPages: vi.fn(),
  retryProcessing: vi.fn(),
  getDownloadUrl: vi.fn(),
}));

vi.mock("@/lib/extraction-operations", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/extraction-operations")>()),
  recentExtractionOperations: vi.fn().mockResolvedValue({ items: [] }),
  getOperationSources: vi.fn().mockResolvedValue({
    items: [{ revision_document_id: "rd-a", filename: "sld.pdf", processing_run_id: "processing",
      page_count: 2, available_pages: [1, 2], error: null }],
    max_pages_per_document: 50, max_pages: 150, max_documents: 10, read_only: false,
  }),
  previewExtractionOperation: vi.fn(),
}));

vi.mock("@/lib/extraction", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/extraction")>()),
  getExtractionStatuses: vi.fn(),
  getHistory: vi.fn(),
  getRunDetail: vi.fn(),
}));

vi.mock("@/lib/engineering-model", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/engineering-model")>()),
  getEngineeringRegistry: vi.fn().mockResolvedValue({ equipment_types: [] }),
}));

vi.mock("@/lib/document-extraction", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/document-extraction")>()),
  getDocumentResults: vi.fn(),
}));

import {
  getExtractionStatuses, getHistory,
  getRunDetail, type DocumentRunSummary,
} from "@/lib/extraction";
import { DocumentViewer, DocumentViewerPage } from "@/components/document-viewer";
import { getEngineeringRegistry, type AttributeDefinition } from "@/lib/engineering-model";
import {
  getDocument,
  getPageArtifactUrl,
  getProcessing,
  listClassificationPages,
  listPages,
  retryProcessing,
  type DocumentPage,
  type ProcessingSummary,
  type RevisionDocument,
} from "@/lib/documents";
import type { Project, Revision } from "@/lib/projects";
import { getDocumentResults, extractionProfile, type ClaimMember, type ExtractionClaim } from "@/lib/document-extraction";

const P = "p-1";
const R = "r-2";
const BASE = `/projects/${P}/revisions/${R}/documents/rd-a`;

const revision = {
  id: R,
  project_id: P,
  identifier: "B",
  description: null,
  status: "ACTIVE",
  created_at: "2026-10-01T10:00:00Z",
  updated_at: "2026-10-01T10:00:00Z",
  created_by: null,
  based_on_revision_id: null,
  based_on_identifier: null,
  system_frequency: null,
  system_phase_count: null,
} as Revision;

function processing(
  overrides: Partial<ProcessingSummary> & Pick<ProcessingSummary, "status">,
): ProcessingSummary {
  return {
    attempt_count: 1,
    pages_processed: 2,
    pages_total: 2,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

function makeRow(overrides: Partial<RevisionDocument> = {}): RevisionDocument {
  return {
    id: "rd-a",
    revision_id: R,
    document: {
      id: "d-a",
      original_filename: "sld.pdf",
      mime_type: "application/pdf",
      file_extension: "pdf",
      size_bytes: 2048,
      sha256: "a".repeat(64),
      uploaded_at: "2026-10-01T10:00:00Z",
    },
    origin: "UPLOADED",
    inherited_from_revision_id: null,
    inherited_from_revision_identifier: null,
    status: "INCLUDED",
    document_type: "SINGLE_LINE_DIAGRAM",
    document_number: "E-001",
    description: null,
    notes: null,
    added_at: "2026-10-01T10:00:00Z",
    removed_at: null,
    processing: processing({ status: "COMPLETED" }),
    classification: { enabled: true, suggestion: null, attempt: null },
    ...overrides,
  };
}

function page(number: number, text = 0): DocumentPage {
  return {
    id: `page-${number}`,
    page_number: number,
    source_width: "612",
    source_height: "792",
    source_unit: "POINTS",
    rotation_degrees: 0,
    native_text_char_count: text,
    artifacts: [
      {
        artifact_type: "ANALYSIS_IMAGE",
        mime_type: "image/png",
        width_px: 1275,
        height_px: 1650,
      },
      {
        artifact_type: "THUMBNAIL",
        mime_type: "image/webp",
        width_px: 200,
        height_px: 259,
      },
      ...(text
        ? [
            {
              artifact_type: "NATIVE_TEXT" as const,
              mime_type: "text/plain",
              width_px: null,
              height_px: null,
            },
          ]
        : []),
    ],
  };
}

const pages = vi.mocked(listPages);
const artifactUrl = vi.mocked(getPageArtifactUrl);
let urlVersion = 0;

function renderViewer(row = makeRow()) {
  return render(<DocumentViewer projectId={P} revision={revision} row={row} />);
}

function mockRegistryAttribute(equipmentType: string, attribute: Pick<AttributeDefinition, "key" | "display_name" | "canonical_unit" | "supported_input_units">) {
  vi.mocked(getEngineeringRegistry).mockResolvedValue({
    registry_version: "fixture", requirement_rules: [], unit_families: [],
    equipment_types: [{ key: equipmentType, display_name: equipmentType, requirements: [], attributes: [{
      value_type: "NUMBER", required: true, critical: false, allowed_values: [], notes: null, display_order: 0,
      requirement_group: null, requirement_condition: null, ...attribute,
    }] }],
  });
}

beforeEach(() => {
  vi.spyOn(window.history, "pushState").mockImplementation((_state, _title, url) => nav.push(url, { scroll: false }));
  vi.spyOn(window.history, "replaceState").mockImplementation((_state, _title, url) => nav.replace(url, { scroll: false }));
  nav.search = "";
  vi.mocked(getEngineeringRegistry).mockResolvedValue({ registry_version: "fixture", equipment_types: [], requirement_rules: [], unit_families: [] });
  vi.mocked(getExtractionStatuses).mockResolvedValue({
    "rd-a": {
      revision_document_id: "rd-a",
      processing_run_id: "processing",
      ineligible_reason: null,
      extraction: { latest_attempt: null, effective_result: null, active_runs: [], previous_populated_result: null },
      enrichment: null,
    },
  });
  urlVersion = 0;
  pages.mockResolvedValue([page(1, 120), page(2)]);
  artifactUrl.mockImplementation(async (_p, _r, _d, pageId, type) => ({
    url: `https://files.example/${type}/${pageId}?v=${++urlVersion}`,
    expires_at: "2026-10-10T00:00:00Z",
    filename: "artifact",
  }));
  vi.mocked(getProcessing).mockResolvedValue({
    processing: processing({ status: "COMPLETED" }),
    processor_version: "1.4.0",
    profile_version: "2026.1",
    profile_hash: null,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("DocumentViewer", () => {
  it("shows per-equipment batch outcomes and names the source of validation issues", async () => {
    const run = { id: "10000000-0000-4000-8000-000000000001", status: "PARTIALLY_COMPLETED" as const,
      processing_run_id: "processing", profile_key: extractionProfile, created_at: "2026-01-20T12:00:00Z" };
    const subjects = ["Partly accepted", "Valid empty", "Missing member", "Duplicate member"].map((tag, index) => ({
      occurrence_id: "abcd"[index].repeat(64), ordinal: index + 1, equipment_type: "BUS",
      kind: "individual" as const, scope: "supplied", tag, position: null, parent_assembly: null,
      quantity: null, uncertainties: [], sources: [{ page: 1, description: "Panel schedule" }],
    }));
    const unitKey = "ATTRIBUTE_EXTRACTION:batch:fixture";
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null, enrichment: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null },
    } });
    vi.mocked(getDocumentResults).mockResolvedValue({
      can_review: false, selected_pages: [1, 2], unresolved: [], inventory: subjects,
      plan: { manifest: { status: "ready",
        batches: [{ unit_key: unitKey, unit_ids: ["unit-1", "unit-2", "unit-3", "unit-4"] }],
        units: subjects.map((subject) => ({ pages: [1], unit: {
          unit_id: `unit-${subject.ordinal}`, kind: "individual", member_ids: [subject.occurrence_id], quantity: 1,
        } })),
        decisions: subjects.map((subject) => ({ ordinal: subject.ordinal, disposition: "routed",
          reason: "individual", pages: [1], unit_id: `unit-${subject.ordinal}` })),
      } },
      admissions: [
        { work_unit_id: "recognition", stage: "EQUIPMENT_RECOGNITION", status: "partial",
          diagnostics: [{ code: "invalid_source", ordinal: 4, source_ordinal: 1 }] },
        { work_unit_id: "attempt", unit_key: unitKey, stage: "ATTRIBUTE_EXTRACTION", status: "partial",
          equipment_results: [
            { unit_id: "unit-2", status: "completed", response_ordinal: 1 },
            { unit_id: "unit-1", status: "partial", response_ordinal: 2 },
            { unit_id: "unit-3", status: "invalid", response_ordinal: null },
            { unit_id: "unit-4", status: "invalid", response_ordinal: null },
          ],
          diagnostics: [
            { code: "missing_equipment_id", equipment_id: "E3", ordinal: null },
            { code: "duplicate_equipment_id", equipment_id: "E4", ordinal: 3 },
            { code: "duplicate_equipment_id", equipment_id: "E4", ordinal: 4 },
            { code: "evidence_outside_request", equipment_id: "E1", ordinal: 1, source_ordinal: null },
            { code: "unknown_or_invalid_equipment_id", equipment_id: null, ordinal: 5 },
          ],
        },
      ],
      claims: [{
        work_unit_id: "attempt", unit_id: "unit-1", ordinal: 2, canonical_value: "0.208", canonical_unit: "kV",
        proposal: { attribute: "nominal_voltage", value: "208", unit: "V", origin: "EXTRACTED",
          conditions: null, reason: "Nameplate rating" },
        citations: [{ page_number: 1, locator_ordinal: 1, input_ordinal: 0, anchor: "Panel nameplate" }],
        members: [{ occurrence_id: subjects[0].occurrence_id, disposition: "proposed", effective_disposition: null,
          review_id: null, reviewed_at: null, reviewed_by: null, reviewed_correction: null,
          review_rationale: null, review_evidence: null }],
      }],
    });
    mockRegistryAttribute("BUS", {
      key: "nominal_voltage", display_name: "Nominal voltage (kV)", canonical_unit: "kV", supported_input_units: ["V", "kV"],
    });
    nav.search = "mode=evidence";
    const view = renderViewer();
    const user = userEvent.setup();
    const follow = () => {
      nav.search = nav.push.mock.lastCall?.[0].split("?")[1] ?? "";
      view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
    };
    await user.click(await screen.findByText("Unresolved items and validation issues"));
    expect(screen.getByText(/Missing equipment id · Missing member/i)).toBeVisible();
    expect(screen.getByText(/Duplicate equipment id · Duplicate member · Response row 3/i)).toBeVisible();
    expect(screen.getByText(/Duplicate equipment id · Duplicate member · Response row 4/i)).toBeVisible();
    expect(screen.getByText(/Partly accepted · Response row 2 · Assertion 1/i)).toBeVisible();
    expect(screen.getByText(/Unknown or invalid equipment id · Response row 5/i)).toBeVisible();
    expect(screen.getByText(/Invalid source · Entry 4 · Source 1/i)).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Partly accepted/ }));
    follow();
    expect(await screen.findByText("Some attribute results could not be accepted.")).toBeVisible();
    expect(within(screen.getByRole("region", { name: "Equipment attributes" })).getByText("Nominal voltage")).toBeVisible();
    for (const tag of ["Valid empty", "Missing member", "Duplicate member"]) {
      await user.click(screen.getByRole("button", { name: "Back to equipment" }));
      follow();
      await user.click(await screen.findByRole("button", { name: tag }));
      follow();
      if (tag === "Valid empty") {
        expect(await screen.findByText("No attributes available for this equipment.")).toBeVisible();
        expect(screen.queryByText("Attribute extraction failed for this equipment.")).not.toBeInTheDocument();
      } else {
        expect(await screen.findByText("Attribute extraction failed for this equipment.")).toBeVisible();
        expect(screen.queryByText("No attributes available for this equipment.")).not.toBeInTheDocument();
      }
    }
  });

  it("uses the common browser for document equipment and keeps a scoped value selected across evidence pages", async () => {
    const run = { id: "10000000-0000-4000-8000-000000000001", status: "COMPLETED" as const,
      processing_run_id: "processing", profile_key: extractionProfile, created_at: "2026-01-20T12:00:00Z" };
    const occurrence = "a".repeat(64);
    const member: ClaimMember = {
      occurrence_id: occurrence, disposition: "proposed", effective_disposition: null,
      review_id: null, reviewed_at: null, reviewed_by: null, reviewed_correction: null,
      review_rationale: null, review_evidence: null,
    };
    const first: ExtractionClaim = {
      work_unit_id: "attempt", unit_id: "unit", ordinal: 0, canonical_value: "0.208", canonical_unit: "kV",
      proposal: { attribute: "nominal_voltage", value: "208", unit: "V", origin: "EXTRACTED",
        conditions: "Normal service", reason: "Nameplate rating" },
      citations: [{ page_number: 1, locator_ordinal: 1, input_ordinal: 0, anchor: "Panel nameplate" },
        { page_number: 2, locator_ordinal: 2, input_ordinal: 0, anchor: "Independent schedule reference" }],
      members: [member],
    };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null, enrichment: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null },
    } });
    vi.mocked(getDocumentResults).mockResolvedValue({
      can_review: false, selected_pages: [1, 2], unresolved: [], admissions: [], plan: null,
      inventory: [{ occurrence_id: occurrence, ordinal: 0, equipment_type: "BUS", kind: "group", scope: "supplied", tag: "PD-1",
        position: "North wall", parent_assembly: "Distribution section", quantity: 3,
        uncertainties: ["Final supply confirmation is not shown."],
        sources: [{ page: 1, description: "Panel schedule" }, { page: 2, description: "Panel elevations" }] },
        { occurrence_id: "b".repeat(64), ordinal: 1, equipment_type: "BUS", kind: "individual", scope: "supplied",
          tag: "Distribution section", position: null, parent_assembly: null, quantity: null, uncertainties: [], sources: [] }],
      claims: [first, { ...first, ordinal: 1, canonical_value: "0.480",
        proposal: { ...first.proposal, value: "480", conditions: "Alternate service" },
        citations: [{ page_number: 2, locator_ordinal: 1, input_ordinal: 0, anchor: "Alternate service selection" }],
      }],
    });
    mockRegistryAttribute("BUS", {
      key: "nominal_voltage", display_name: "Nominal voltage (kV)", canonical_unit: "kV", supported_input_units: ["V", "kV"],
    });
    const view = renderViewer();
    const user = userEvent.setup();
    const follow = (method: "push" | "replace") => {
      nav.search = nav[method].mock.lastCall?.[0].split("?")[1] ?? "";
      view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
    };
    expect(await screen.findByRole("heading", { name: "Equipment observations" })).toBeVisible();
    const card = await screen.findByRole("button", { name: /PD-1.*Group quantity 3/ });
    expect(card).not.toHaveTextContent(/Pages|attributes|0\.208|0\.480/);
    await user.click(card);
    follow("push");
    const region = within(await screen.findByRole("region", { name: "Equipment attributes" }));
    expect(region.getByText("Nominal voltage", { exact: true })).toBeVisible();
    expect(region.getByText("· 2 values")).toBeVisible();
    expect(region.getByText("0.480 kV")).toHaveClass("text-right");
    expect(region.getByText("Normal service", { exact: true })).toBeVisible();
    expect(region.getByText("Alternate service", { exact: true })).toBeVisible();
    const parent = within(screen.getByRole("region", { name: "Parent assembly" }));
    expect(parent.getByText("Distribution section", { exact: true })).toBeVisible();
    expect(parent.queryByRole("button", { name: "Distribution section" })).toBeNull();
    expect(screen.queryByText("Equipment details", { exact: true })).toBeNull();
    expect(screen.queryByText(/Observed tag:/)).toBeNull();
    expect(screen.getByText("North wall · Group quantity 3 · 2 attributes")).toBeVisible();
    expect(screen.getByText("Final supply confirmation is not shown.")).not.toBeVisible();
    await user.click(screen.getByText("Notes (1)", { exact: true }));
    expect(screen.getByText("Final supply confirmation is not shown.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Back to equipment" }));
    follow("push");
    await user.click(screen.getByRole("button", { name: "Distribution section" }));
    follow("push");
    expect(screen.getByRole("heading", { name: "Distribution section" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Parent assembly" })).toBeNull();
    expect(screen.queryByText("Notes (1)", { exact: true })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back to equipment" }));
    follow("push");
    await user.click(screen.getByRole("button", { name: "Current page" }));
    follow("replace");
    expect(screen.getByRole("button", { name: /PD-1.*Group quantity 3/ })).toHaveTextContent(card.textContent!);
    await user.click(screen.getByRole("button", { name: /PD-1.*Group quantity 3/ }));
    follow("push");
    const single = screen.getByRole("button", { name: /Nominal voltage.*Conditional.*0.208 kV/ });
    expect(single).not.toHaveTextContent("Normal service");
    await user.click(single);
    follow("push");
    await user.click(screen.getByText("Attribute details", { exact: true }));
    const condition = screen.getByText("Condition", { exact: true });
    expect(within(condition.parentElement!).getByText("Normal service")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Next evidence location" }));
    follow("push");
    expect(await screen.findByRole("img", { name: "Pinned source page 2" })).toBeVisible();
    expect(screen.getByText("Independent schedule reference")).toBeVisible();
    expect(screen.getByRole("button", { name: /Nominal voltage.*0.208 kV/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByText("0.480 kV")).not.toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Approximate visual region" })).not.toBeInTheDocument();
  });

  it("shows the document header, page 1 and its source facts", async () => {
    renderViewer();

    expect(
      screen.getByRole("heading", { level: 1, name: "E-001 — sld.pdf" }),
    ).toBeInTheDocument();
    expect(screen.getByText("2 pages · PDF · Processed")).toBeInTheDocument();
    expect(await screen.findByText("/ 2")).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Page 1" })).toHaveAttribute(
      "src",
      expect.stringContaining("ANALYSIS_IMAGE/page-1"),
    );
    expect(screen.getByText("Page 1 · Not extracted")).toBeInTheDocument();
    const sidebar = screen.getByRole("complementary", { name: "Extraction sidebar" });
    expect(await within(sidebar).findByText("Equipment observations")).toBeVisible();
    const launch = screen.getByRole("button", { name: "Run extraction" });
    await waitFor(() => expect(launch).toBeEnabled());
    await userEvent.setup().click(launch);
    expect(await screen.findByRole("dialog", { name: "Start extraction" })).toBeVisible();
    expect(nav.push).not.toHaveBeenCalled();

  });

  it("reads the page from the URL and writes page changes back", async () => {
    const user = userEvent.setup();
    nav.search = "page=2";
    renderViewer();

    expect(await screen.findByText("/ 2")).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Page 2" })).toBeInTheDocument();
    expect(screen.getByText("Page 2 · Not extracted")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Page 2" }),
    ).toHaveAttribute("aria-current", "page");

    await user.click(screen.getByRole("button", { name: "Previous page" }));
    expect(nav.replace).toHaveBeenLastCalledWith(BASE, { scroll: false });

    await user.click(screen.getByRole("button", { name: "Page 1" }));
    expect(nav.replace).toHaveBeenLastCalledWith(BASE, { scroll: false });
  });

  it("changes pages with the arrow keys, but not while typing", async () => {
    renderViewer();
    await screen.findByRole("img", { name: "Page 1" });

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(nav.replace).toHaveBeenLastCalledWith(`${BASE}?page=2`, {
      scroll: false,
    });

    nav.replace.mockClear();
    const input = document.createElement("input");
    document.body.append(input);
    fireEvent.keyDown(input, { key: "ArrowRight" });
    expect(nav.replace).not.toHaveBeenCalled();
    input.remove();
  });

  it("zooms in steps and fits the page or width", async () => {
    const user = userEvent.setup();
    renderViewer();
    await screen.findByRole("img", { name: "Page 1" });

    const level = screen.getByLabelText("Zoom level");
    expect(level).toHaveTextContent("34%");
    expect(screen.getByRole("button", { name: "Fit page" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(level).toHaveTextContent("49%");
    fireEvent.keyDown(window, { key: "+" });
    expect(level).toHaveTextContent("64%");
    expect(screen.getByRole("button", { name: "Fit page" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(level).toHaveTextContent("30%");
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Fit width" }));
    expect(screen.getByRole("button", { name: "Fit width" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("toggles thumbnails and the details panel", async () => {
    const user = userEvent.setup();
    renderViewer();
    await screen.findByText("/ 2");

    await user.click(screen.getByRole("button", { name: "Page thumbnails" }));
    expect(screen.getByRole("navigation", { name: "Pages" })).toHaveClass(
      "hidden",
    );
    await user.click(screen.getByRole("button", { name: "Toggle viewer sidebar" }));
    expect(
      screen.getByRole("complementary", { name: "Extraction sidebar" }),
    ).toHaveClass("hidden");
  });

  it("supports keyboard sidebar resizing and a validated page jump", async () => {
    const user = userEvent.setup();
    renderViewer();
    await screen.findByRole("img", { name: "Page 1" });
    const splitter = screen.getByRole("separator", { name: "Resize evidence sidebar" });
    splitter.focus();
    await user.keyboard("{ArrowLeft}");
    expect(splitter).toHaveAttribute("aria-valuenow", "387");
    expect(nav.replace).not.toHaveBeenCalled();
    const number = screen.getByRole("textbox", { name: "Page number" });
    await user.clear(number);
    await user.type(number, "8{Enter}");
    expect(number).toHaveAttribute("aria-invalid", "true");
    expect(nav.replace).not.toHaveBeenCalled();
    await user.clear(number);
    await user.type(number, "2{Enter}");
    expect(nav.replace).toHaveBeenLastCalledWith(`${BASE}?page=2`, { scroll: false });
  });

  it("requests a fresh image URL once when the signed URL has expired", async () => {
    renderViewer();
    const image = await screen.findByRole("img", { name: "Page 1" });
    const first = image.getAttribute("src");

    fireEvent.error(image);
    await waitFor(() =>
      expect(screen.getByRole("img", { name: "Page 1" })).not.toHaveAttribute(
        "src",
        first,
      ),
    );
    const imageCalls = () =>
      artifactUrl.mock.calls.filter(
        ([, , , pageId, type]) =>
          pageId === "page-1" && type === "ANALYSIS_IMAGE",
      ).length;
    expect(imageCalls()).toBe(2);

    fireEvent.error(screen.getByRole("img", { name: "Page 1" }));
    expect(
      await screen.findByText("The page image could not be loaded."),
    ).toBeInTheDocument();
    expect(imageCalls()).toBe(2);
  });

  it("reloads the image element even when the re-signed URL is identical", async () => {
    artifactUrl.mockImplementation(async (_p, _r, _d, pageId, type) => ({
      url: `https://files.example/${type}/${pageId}`,
      expires_at: "2026-10-10T00:00:00Z",
      filename: "artifact",
    }));
    renderViewer();
    const image = await screen.findByRole("img", { name: "Page 1" });
    fireEvent.error(image);
    await waitFor(() =>
      expect(screen.getByRole("img", { name: "Page 1" })).not.toBe(image),
    );
  });

  it("shows an honest unavailable state in evidence mode", async () => {
    const user = userEvent.setup();
    nav.search = "mode=evidence";
    renderViewer();

    const panel = screen.getByRole("complementary", {
      name: "Extraction sidebar",
    });
    expect(
      await within(panel).findByText("No published equipment observations. Check Run Logs for extraction progress."),
    ).toBeInTheDocument();
    expect(within(panel).queryByText(/confidence/i)).toBeNull();
    expect(
      screen.getByRole("tab", { name: "Equipment" }),
    ).toHaveAttribute("aria-selected", "true");

    await user.click(screen.getByRole("tab", { name: "Run Logs" }));
    expect(nav.push).toHaveBeenLastCalledWith(`${BASE}?mode=evidence&evidenceTab=history`, { scroll: false });
  });

  it.each([false, true])("shows completed Run Logs with assertion warnings enabled %s", async (warnings) => {
    const summary: DocumentRunSummary = {
      outcome: warnings ? "COMPLETED_WITH_WARNINGS" : "COMPLETED",
      recognition_status: "COMPLETED", eligible_equipment: 6, review_equipment: 5,
      excluded_equipment: 0, unresolved_notes: 1, extraction_requests: 6, completed_requests: 6, failed_requests: 0,
      held_requests: 0, operational_holds: 0, partial_admission: warnings, rejected_assertions: warnings ? 1 : 0, issues: [],
    };
    const id = "10000000-0000-4000-8000-000000000001";
    const latest = { id, status: "COMPLETED" as const, processing_run_id: "processing", profile_key: extractionProfile,
      created_at: "2026-01-20T12:00:00Z", model: "terra", profile_version: extractionProfile, profile_hash: "hash",
      selected_pages: [1, 2], pages_processed: 1, error_code: "ROUTING_ISSUES", equipment_count: 11, attribute_count: 64,
      started_at: "2026-01-20T12:00:01Z", finished_at: "2026-01-20T12:01:10Z", document_summary: summary,
    };
    const older = { ...latest, id: "20000000-0000-4000-8000-000000000002", created_at: "2026-01-19T05:00:00Z",
      status: "CANCELLED" as const, document_summary: { ...summary, outcome: "CANCELLED" as const, review_equipment: 0,
        unresolved_notes: 0, rejected_assertions: 0, partial_admission: false },
    };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: latest, effective_result: latest, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getHistory).mockResolvedValue({ items: [older, latest], total: 2, next_cursor: null, previous_cursor: null });
    vi.mocked(getRunDetail).mockResolvedValue({ run: latest, attempts: [], settled_document_cost_usd: "0.0245000000",
      assertion_rejections: warnings ? [{ attempt_id: "attempt", equipment: "H2", ordinal: 4,
        attribute: "nominal_voltage", rejected_value: "208Y/120", rejected_unit: "V", reason: "registry_proposal_value" }] : [],
      coverage: { required_units: 7, completed_required_units: 7 }, execution: null,
      can_browse_candidates: true, can_retry: false, can_cancel: false,
    });
    nav.search = "mode=evidence&evidenceTab=history";
    renderViewer();
    const history = within(await screen.findByRole("tabpanel", { name: "Run Logs" }));
    const card = (await history.findByText("Latest run")).closest("section")!;
    expect(card.nextElementSibling).toHaveTextContent("Previous run");
    expect(card.nextElementSibling).toHaveTextContent("Cancelled");
    expect(within(card).getByText(warnings ? "Completed with warnings" : "Completed", { exact: true })).toBeVisible();
    expect(card).toHaveTextContent("Pages 1–2");
    expect(card).toHaveTextContent("11 equipment · 64 attributes");
    expect(card).not.toHaveTextContent(/requires? review|review required|unresolved/i);
    expect(within(card).queryByRole("progressbar")).toBeNull();
    expect(within(card).queryByText(/cost|Routing issues|settled/i)).toBeNull();
    await userEvent.click(within(card).getByText("Run details"));
    expect(await within(card).findByText("US$0.0245")).toBeVisible();
    expect(within(card).getByText("1 min 9 s")).toBeVisible();
    if (warnings) {
      expect(within(card).getByText("1 attribute assertion was rejected.")).toBeVisible();
      await userEvent.click(within(card).getByText("Rejected assertions", { exact: true }));
      expect(within(card).getByText("H2")).toBeVisible();
      expect(within(card).getByText("Nominal voltage")).toBeVisible();
      expect(within(card).getByText("208Y/120 V")).toBeVisible();
      expect(within(card).getByText("The value does not match the registry type or allowed values.")).toBeVisible();
    } else {
      expect(within(card).queryByText("Rejected assertions", { exact: true })).toBeNull();
    }
    expect(card).not.toHaveTextContent(/equipment requiring review|unresolved recognition notes/i);
    await userEvent.click(within(card).getByText("Technical details"));
    expect(within(card).getByText("Run identifier")).toBeVisible();
  });

  it("explains running processing without requesting pages", async () => {
    renderViewer(
      makeRow({
        processing: processing({
          status: "RUNNING",
          pages_processed: 3,
          pages_total: 12,
        }),
      }),
    );
    expect(
      screen.getByText("Pages are still processing"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/3 of 12 pages processed/),
    ).toBeInTheDocument();
    expect(pages).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeDisabled();
  });

  it("offers retry when processing failed", async () => {
    const user = userEvent.setup();
    vi.mocked(retryProcessing).mockResolvedValue({
      processing: processing({ status: "PENDING" }),
      processor_version: null,
      profile_version: null,
      profile_hash: null,
    });
    renderViewer(
      makeRow({
        processing: processing({
          status: "FAILED",
          error_message: "The PDF could not be rendered.",
        }),
      }),
    );
    expect(
      screen.getByText("The PDF could not be rendered."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry processing" }));
    expect(retryProcessing).toHaveBeenCalledWith(P, R, "rd-a");
  });

  it("shows a not-ready state when pages return 409", async () => {
    pages.mockRejectedValue(
      Object.assign(new Error("Processing is not complete."), {
        apiError: {
          detail: "Processing is not complete.",
          code: "processing_not_complete",
        },
        status: 409,
      }),
    );
    renderViewer();
    expect(
      await screen.findByText("Pages are not ready yet"),
    ).toBeInTheDocument();
    expect(pages).toHaveBeenCalledTimes(1);
  });

  it("labels mixed-document pages with their page classification", async () => {
    vi.mocked(listClassificationPages).mockResolvedValue([
      { page_number: 1, predicted_type: "PANEL_SCHEDULE", confidence_band: "HIGH" },
    ]);
    renderViewer(makeRow({ document_type: "MIXED_DOCUMENT" }));
    expect(
      await screen.findByText("Page 1 · Panel Schedule · Not extracted"),
    ).toBeInTheDocument();
  });

  it("keeps removed documents viewable", async () => {
    renderViewer(makeRow({ status: "REMOVED" }));
    expect(screen.getByText("Removed from revision")).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Page 1" })).toBeInTheDocument();
  });
});

describe("DocumentViewerPage", () => {
  it("explains when the document is not part of the revision", async () => {
    vi.mocked(getDocument).mockRejectedValue(
      Object.assign(new Error("Not found"), {
        apiError: { detail: "Not found" },
        status: 404,
      }),
    );
    render(
      <DocumentViewerPage
        initialProject={{ id: P } as Project}
        initialRevision={revision}
        initialRevisions={[revision]}
        documentId="rd-a"
      />,
    );
    expect(await screen.findByText("Document not found")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to documents" }),
    ).toHaveAttribute("href", `/projects/${P}/revisions/${R}`);
  });
});
