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
  getGroups: vi.fn(),
  getGroupCandidates: vi.fn(),
  getEvidence: vi.fn(),
  getHistory: vi.fn(),
  getRunDetail: vi.fn(),
  getRunSources: vi.fn(),
  getPinnedRunPageImage: vi.fn().mockResolvedValue(null),
}));

vi.mock("@/lib/engineering-model", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/engineering-model")>()),
  getEngineeringRegistry: vi.fn().mockResolvedValue({ equipment_types: [] }),
}));

vi.mock("@/lib/unified-extraction", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/unified-extraction")>()),
  getDocumentResults: vi.fn(),
}));

import {
  getEvidence, getExtractionStatuses, getGroupCandidates, getGroups, getHistory,
  getRunDetail, getRunSources, type Candidate, type DocumentRunSummary, type EvidenceDetail, type ExtractionStatus,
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
import { getDocumentResults, unifiedProfile, type ClaimMember, type UnifiedClaim } from "@/lib/unified-extraction";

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
  vi.mocked(getGroups).mockResolvedValue({
    items: [], total: 0, next_cursor: null, previous_cursor: null,
    equipment_total: 0, matching_equipment_total: 0, matching_attribute_total: 0,
  });
  vi.mocked(getRunSources).mockResolvedValue({ items: [] });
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
      processing_run_id: "processing", profile_key: unifiedProfile, created_at: "2026-01-20T12:00:00Z" };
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
      processing_run_id: "processing", profile_key: unifiedProfile, created_at: "2026-01-20T12:00:00Z" };
    const occurrence = "a".repeat(64);
    const member: ClaimMember = {
      occurrence_id: occurrence, disposition: "proposed", effective_disposition: null,
      review_id: null, reviewed_at: null, reviewed_by: null, reviewed_correction: null,
      review_rationale: null, review_evidence: null,
    };
    const first: UnifiedClaim = {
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
    expect(getGroupCandidates).not.toHaveBeenCalled();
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

  it("shows a successful Direct result without implying recognition and surfaces a discrepancy", async () => {
    const run = { id: "10000000-0000-4000-8000-000000000001", status: "COMPLETED" as const,
      processing_run_id: "processing", profile_key: "phase-65-direct",
      created_at: "2026-10-21T12:00:00Z", attributes_empty: true };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null },
      enrichment: null,
    } });
    vi.mocked(getRunSources).mockResolvedValue({ items: [], route: "DIRECT", discrepancies: [{
      kind: "SECONDARY_EQUIPMENT", detail: "Separate auxiliary transformer in the schedule.",
      page_number: 2, page_id: "page-2",
    }] });
    nav.search = "mode=evidence";
    renderViewer();
    const panel = within(screen.getByRole("complementary", { name: "Extraction sidebar" }));
    expect(await panel.findByText("No attributes extracted for the confirmed equipment on the selected pages.")).toBeVisible();
    expect(panel.queryByText("No equipment recognized on the selected pages.")).toBeNull();
    await userEvent.click(await panel.findByText("Equipment scope review · 1"));
    await userEvent.click(panel.getByRole("button", { name: "Page 2" }));
    expect(nav.push.mock.lastCall?.[0]).toContain("page=2");
  });

  it("defaults to a successful empty result and keeps the earlier result accessible", async () => {
    const user = userEvent.setup();
    const earlier = { id: "10000000-0000-4000-8000-000000000001", status: "COMPLETED" as const,
      processing_run_id: "processing", profile_key: "recognition", created_at: "2026-01-20T12:00:00Z" };
    const latest = { ...earlier, id: "20000000-0000-4000-8000-000000000002",
      created_at: "2026-01-21T12:00:00Z", recognition_empty: true };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: latest, effective_result: latest, active_runs: [], previous_populated_result: earlier }, enrichment: null,
    } });
    const earlierGroups = {
      equipment_total: 1, matching_equipment_total: 1, matching_attribute_total: 0, total: 1, next_cursor: null, previous_cursor: null, items: [{
        group_id: "30000000-0000-4000-8000-000000000003", kind: "EQUIPMENT", label: "Earlier breaker",
        tag: null, registry_type: "LV_BREAKER", page_numbers: [1],
        matching_candidate_count: 1, matching_attribute_count: 0, matching_identification_count: 1,
      }],
    } as const;
    vi.mocked(getGroups).mockImplementation(async (_scope, runId) => runId === earlier.id
      ? { ...earlierGroups, items: [...earlierGroups.items].map((item) => ({ ...item, page_numbers: [...item.page_numbers] })) }
      : { items: [], total: 0, next_cursor: null, previous_cursor: null, equipment_total: 0,
        matching_equipment_total: 0, matching_attribute_total: 0 });
    vi.mocked(getRunDetail).mockResolvedValue({
      run: { ...earlier, profile_version: "v1", profile_hash: "hash", model: "fake",
        selected_pages: [1], pages_processed: 1, error_code: null },
      attempts: [], coverage: { required_units: 1, completed_required_units: 1 },
      can_browse_candidates: true, can_retry: false, can_cancel: false, execution: null,
    });
    nav.search = "mode=evidence";
    const view = renderViewer();
    const panel = within(screen.getByRole("complementary", { name: "Extraction sidebar" }));
    const previous = await panel.findByRole("button", { name: /previous/i });
    expect(panel.getByText("No equipment recognized on the selected pages.")).toBeVisible();
    expect(panel.queryByText("Earlier breaker")).toBeNull();
    await user.click(previous);
    nav.search = new URL(String(nav.push.mock.lastCall?.[0]), "http://localhost").search;
    view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
    expect(await panel.findByText("Earlier breaker")).toBeVisible();
    expect(panel.getByText(/Previous results/)).toBeVisible();
    expect(panel.getByRole("button", { name: "View latest" })).toBeVisible();
    expect(vi.mocked(getGroups).mock.calls.map(([, runId]) => runId)).toEqual([latest.id, earlier.id]);
  });

  it.each([
    { localization: "PAGE_REPORTED", label: "Printed schedule identifies this breaker.", support: "UNVERIFIED", inferred: false },
    { localization: "VISUAL_REPORTED", label: "Single equipment region", support: "UNVERIFIED", inferred: false },
    { localization: "VISUAL_REPORTED", label: "Cited value differs from the reported value.", support: "TEXT_MISMATCH", inferred: false },
    { localization: "UNRESOLVED", label: "No citation", support: "UNVERIFIED", inferred: false },
    { localization: "UNRESOLVED", label: "Inferred without a direct citation", support: "UNVERIFIED", inferred: true },
  ] as const)("shows $label with the appropriate source context", async ({ localization, label, support, inferred }) => {
    const user = userEvent.setup();
    const runId = "10000000-0000-4000-8000-000000000001";
    const groupId = "30000000-0000-4000-8000-000000000003";
    const candidateId = "40000000-0000-4000-8000-000000000004";
    const evidenceId = "50000000-0000-4000-8000-000000000005";
    const run = { id: runId, status: "COMPLETED" as const, processing_run_id: "processing", profile_key: "phase-6r", created_at: "2026-01-20T12:00:00Z" };
    const status: ExtractionStatus = {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null }, enrichment: null,
    };
    const equipment = localization === "PAGE_REPORTED" || label === "Single equipment region";
    const candidate: Candidate = equipment ? {
      id: candidateId, page_id: "page-two", attempt_id: "attempt", kind: "EQUIPMENT",
      display_name: "TX-009", registry_display_name: "LV Breaker", registry_type: "LV_BREAKER",
      tag: "TX-009", evidence_ids: [evidenceId],
      parent_equipment: null, parent_tag: null, parent_evidence_ids: [],
    } : {
      id: candidateId, page_id: "page-two", attempt_id: "attempt", kind: "ATTRIBUTE",
      owner_mode: "UNCERTAIN", proposed_owners: [{ equipment_id: groupId, local_ref: "equipment-1" }],
      origin: inferred ? "INFERRED" : "EXTRACTED", attribute_display_name: "Percent Impedance",
      source: inferred ? null : { kind: "LITERAL", expression: "Z: 5.750 pct" },
      proposal: { value: "5.75", unit: "%" },
      rationale: inferred ? "Example proposal from equipment context." : null,
      condition: null, disposition: "SPECIFIED", inputs: [],
      attribute_key: "percent_impedance", normalization: "NORMALIZED",
      canonical_value: { value_type: "NUMBER", value: "5.75", unit: "%" },
      definition_compatibility: "APPLICABLE", source_support: support,
      reconciliation_eligibility: "RECONCILIATION_ELIGIBLE", review_reasons: ["UNRESOLVED_OWNER"],
      support_trace: null, locator_count: inferred ? 0 : 1, locator_overflow: false,
      evidence_ids: inferred ? [] : [evidenceId],
    };
    const region = localization === "VISUAL_REPORTED" && !equipment
      ? { x: "0.9999999999999999", y: "0.3", width: "0.0000000000000001", height: "0.02" }
      : { x: "0.25", y: "0.3", width: "0.15", height: "0.02" };
    const detail: EvidenceDetail = {
      id: evidenceId, candidate_id: candidateId, page_id: "page-two", page_image_id: "pinned-image",
      role: equipment ? "EQUIPMENT" : "ATTRIBUTE", input_ordinal: null, candidate_source_support: equipment ? null : support, page_image_width: 1200, page_image_height: 800,
      page_image: { id: "pinned-image", url: "https://files.example/pinned-page.png", sha256: "digest", expires_seconds: 90 },
      ...(localization === "VISUAL_REPORTED"
        ? { localization, region }
        : localization === "PAGE_REPORTED"
          ? { localization, page_basis: label, role: "EQUIPMENT", candidate_source_support: null }
          : { localization, reason_code: "NO_CITATION" }),
    };
    const group = { group_id: groupId, kind: "EQUIPMENT" as const, label: "TX-009", tag: "TX-009",
      registry_type: null, page_numbers: [2], matching_candidate_count: 1,
      matching_attribute_count: candidate.kind === "ATTRIBUTE" ? 1 : 0, matching_identification_count: candidate.kind === "EQUIPMENT" ? 1 : 0 };
    const paging = { total: 1, next_cursor: null, previous_cursor: null };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": status });
    vi.mocked(getGroups).mockResolvedValue({ ...paging, equipment_total: 1, matching_equipment_total: 1, matching_attribute_total: candidate.kind === "ATTRIBUTE" ? 1 : 0, items: [group] });
    vi.mocked(getGroupCandidates).mockResolvedValue({ ...paging, items: [candidate], group, identification: candidate.kind === "EQUIPMENT" ? candidate : null });
    vi.mocked(getRunSources).mockResolvedValue({ items: [{
      page_id: "page-two", page_number: 2, page_image_id: "pinned-image", prepared_result_id: "prep",
      spatial_result_id: "layout", layout_producer_run_id: "producer", prepared_manifest_hash: "hash", spatial_manifest_hash: "hash", page_context_hash: "page-hash",
    }] });
    vi.mocked(getEvidence).mockResolvedValue(detail);
    nav.search = "mode=evidence&search=TX-009";
    const view = renderViewer();
    function followLastPush() {
      nav.search = nav.push.mock.lastCall?.[0].split("?")[1] ?? "";
      view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
    }
    await user.click(await screen.findByRole("button", { name: /TX-009/ }));
    expect(getGroups).toHaveBeenCalledWith(expect.anything(), runId, expect.objectContaining({ search: "TX-009" }), null, expect.anything());
    followLastPush();
    const valueLabel = inferred ? /Percent Impedance.*Inferred.*5.75 %/ : /Percent Impedance.*5.75 %/;
    await user.click(await screen.findByRole("button", { name: equipment ? /Locate equipment/ : valueLabel }));
    followLastPush();
    if (!equipment) await user.click(await screen.findByText("Attribute details"));
    if (equipment && localization === "VISUAL_REPORTED") {
      fireEvent.load(await screen.findByRole("img", { name: "Pinned source page 2" }));
      expect(await screen.findByRole("img", { name: "Approximate visual region" })).toBeVisible();
      expect(screen.queryByRole("region", { name: "Equipment identification" })).toBeNull();
      return;
    }
    if (inferred) {
      expect(await screen.findByText("Example proposal from equipment context.")).toBeVisible();
      expect(screen.queryByText("Original PDF label")).toBeNull();
      expect(screen.queryByRole("list", { name: "Inference context references" })).toBeNull();
      expect(getEvidence).not.toHaveBeenCalled();
      return;
    }
    if (localization === "PAGE_REPORTED") {
      expect(await screen.findByText(`Reported page context. ${label}`)).toBeVisible();
      const pinned = await screen.findByRole("img", { name: "Pinned source page 2" });
      fireEvent.load(pinned);
      expect(screen.queryByRole("img", { name: "Grounded source region" })).toBeNull();
      expect(screen.queryByRole("img", { name: "Approximate visual region" })).toBeNull();
      return;
    }
    expect(await screen.findByText("Original source expression")).toBeVisible();
    expect(screen.getByText("Z: 5.750 pct", { exact: true })).toBeVisible();
    expect(screen.getByText("Region 1 of 1")).toBeVisible();
    expect(screen.getByText("Normalized proposal")).toBeVisible();
    expect(screen.queryByText("Reconciliation")).toBeNull();
    expect(screen.queryByText("Source corroboration")).toBeNull();
    expect(screen.queryByText("Definition compatibility")).toBeNull();
    const image = await screen.findByRole("img", { name: "Pinned source page 2" });
    expect(image).toHaveAttribute("src", detail.page_image.url);
    expect(screen.queryByRole("img", { name: "Grounded source region" })).toBeNull();
    fireEvent.load(image);
    expect(screen.getByText(label, { exact: true })).toBeVisible();
    expect(screen.getByText("Uncertain", { exact: true })).toBeVisible();
    expect(screen.queryAllByRole("img", { name: "Grounded source region" })).toHaveLength(0);
    expect(screen.queryAllByRole("img", { name: "Approximate visual region" })).toHaveLength(localization === "VISUAL_REPORTED" ? 1 : 0);
    await user.click(screen.getByRole("button", { name: "Back to equipment" }));
    followLastPush();
    expect(await screen.findByRole("searchbox", { name: "Search tag, attribute or value" })).toHaveValue("TX-009");
  });

  it.each([false, true])("keeps conditions, calculations and owners with grouped=%s", async (grouped) => {
    const runId = "10000000-0000-4000-8000-000000000001";
    const groupId = "30000000-0000-4000-8000-000000000003";
    const secondId = "30000000-0000-4000-8000-000000000008";
    const candidateId = "40000000-0000-4000-8000-000000000004";
    const run = { id: runId, status: "COMPLETED" as const, processing_run_id: "processing",
      profile_key: "phase-6r", created_at: "2026-01-20T12:00:00Z" };
    const candidate: Candidate = {
      id: candidateId, page_id: "page-two", attempt_id: "attempt", kind: "ATTRIBUTE",
      attribute_key: "rated_speed", attribute_display_name: "Rated Speed (rpm)", origin: "CALCULATED",
      owner_mode: "SHARED", proposed_owners: [
        { equipment_id: groupId, local_ref: "equipment-1" },
        { equipment_id: secondId, local_ref: "equipment-2" },
      ],
      source: null, proposal: { value: "1800", unit: "rpm" }, condition: "At 60 Hz",
      disposition: "PROVISIONAL", rationale: "Calculated from frequency and pole count.",
      inputs: [{ name: "Frequency", value: "60", unit: "Hz", origin: "INFERRED", uncertain: true }],
      normalization: "NORMALIZED", canonical_value: { value_type: "NUMBER", value: "1800", unit: "rpm" },
      definition_compatibility: "APPLICABLE", source_support: "UNVERIFIED",
      reconciliation_eligibility: "RECONCILIATION_ELIGIBLE", review_reasons: ["UNCERTAIN_DERIVATION"],
      support_trace: { witnesses: [], competing_refs: ["attribute-4"] }, locator_count: 13, locator_overflow: true, evidence_ids: [],
    };
    const group = { group_id: groupId, kind: "EQUIPMENT" as const, label: "Assembly",
      tag: null, registry_type: "SYNCHRONOUS_GENERATOR", page_numbers: [2],
      matching_candidate_count: 1, matching_attribute_count: 1, matching_identification_count: 0 };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getRunSources).mockResolvedValue({ items: [] });
    const secondAssertion = { ...candidate, id: "40000000-0000-4000-8000-000000000009",
      condition: "At 50 Hz under the alternate operating configuration indicated in the source schedule" };
    const thirdAssertion = { ...candidate, id: "40000000-0000-4000-8000-000000000010",
      condition: "In bypass mode", canonical_value: { value_type: "NUMBER", value: "1900", unit: "rpm" } } as const;
    const items = grouped ? [candidate, secondAssertion, thirdAssertion] : [candidate];
    mockRegistryAttribute("SYNCHRONOUS_GENERATOR", {
      key: "rated_speed", display_name: "Rated Speed (rpm)", canonical_unit: "rpm", supported_input_units: ["rpm"],
    });
    vi.mocked(getGroupCandidates).mockImplementation(async (_scope, _run, _group, _filters, _cursor, _signal, selected) => ({
      total: items.length, next_cursor: null, previous_cursor: null, group,
      items: selected ? items.filter(({ id }) => id === selected) : items, identification: null,
    }));
    nav.search = `mode=evidence&extractionRun=${runId}&equipmentGroup=${groupId}&candidate=${candidateId}`;
    const view = renderViewer();
    const registry = within(await screen.findByRole("region", { name: "Equipment attributes" }));
    expect(screen.getByRole("heading", { name: "Equipment observations" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Back to equipment" })).toBeVisible();
    if (grouped) {
      expect(registry.getByText("Rated Speed")).toBeVisible();
      expect(registry.getByText("· 3 values")).toBeVisible();
      expect(registry.getAllByRole("button", { name: /^1800 rpm/ })).toHaveLength(2);
      expect(registry.getByRole("button", { name: /1900 rpm.*In bypass mode/ })).toBeVisible();
      const peer = registry.getByRole("button", { name: /1800 rpm.*alternate operating/ });
      await userEvent.click(peer);
      expect(nav.push.mock.lastCall?.[0]).toContain(`candidate=${secondAssertion.id}`);
      nav.search = nav.push.mock.lastCall?.[0].split("?")[1] ?? "";
      view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
      expect(peer).toHaveAttribute("aria-expanded", "true");
    } else {
      const single = registry.getByRole("button", { name: /Rated Speed.*Calculated.*Provisional.*Conditional.*1800 rpm/ });
      expect(single).not.toHaveTextContent("At 60 Hz");
      expect(single).not.toHaveTextContent("(rpm)");
    }
    await userEvent.click(registry.getByText("Attribute details"));
    expect(registry.getByRole("list", { name: "Calculation inputs" })).toHaveTextContent("Inferred · Uncertain");
    expect(registry.getByText("Condition", { exact: true })).toBeVisible();
    expect(registry.getByText("Possible competing assertions attribute-4")).toBeVisible();
    expect(registry.getByText("The calculation uses uncertain inputs.")).toBeVisible();
    expect(registry.getByText("13 reported locations exceeded the evidence limit.")).toBeVisible();
    await userEvent.click(registry.getByRole("button", { name: "equipment-2" }));
    expect(nav.push.mock.lastCall?.[0]).toContain(`equipmentGroup=${secondId}`);
  });

  it("keeps a selected run fixed with quarantined assertions", async () => {
    const historical = "10000000-0000-4000-8000-000000000001";
    const latest = "20000000-0000-4000-8000-000000000002";
    const run = { id: latest, status: "COMPLETED" as const, processing_run_id: "processing", profile_key: "phase-6r", created_at: "2026-01-20T12:00:00Z" };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getGroups).mockResolvedValue({ items: [], equipment_total: 0, matching_equipment_total: 0, matching_attribute_total: 0, total: 0, next_cursor: null, previous_cursor: null });
    vi.mocked(getRunSources).mockResolvedValue({ items: [{
      page_id: "page-one", page_number: 1, page_image_id: "pinned-image",
      prepared_result_id: "prep", spatial_result_id: "layout", layout_producer_run_id: "producer",
      prepared_manifest_hash: "hash", spatial_manifest_hash: "hash", page_context_hash: "page-hash",
      assertion_counts: { received: 5, accepted: 3, quarantined: 2 },
    }] });
    nav.search = `mode=evidence&extractionRun=${historical}`;
    renderViewer();
    expect(await screen.findByText("No observations match these filters.")).toBeVisible();
    expect(getGroups).toHaveBeenCalledWith(expect.anything(), historical, expect.anything(), null, expect.anything());
    const summary = /3 of 5 assertions passed schema validation/;
    expect(await screen.findByText(summary)).toHaveTextContent("2 quarantined");
  });

  it("shows an older retried run as active even off the current history page", async () => {
    const run = {
      id: "running-older", status: "RUNNING" as const, processing_run_id: "processing",
      profile_key: "recognition", created_at: "2026-01-19T10:00:00Z", model: "fake", profile_version: "v1",
      profile_hash: "hash", selected_pages: [1], pages_processed: 0, error_code: null,
    };
    const latest = { ...run, id: "latest-failed", status: "FAILED" as const, created_at: "2026-01-20T10:00:00Z" };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: latest, effective_result: null, active_runs: [run], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getHistory).mockResolvedValue({ items: [latest], total: 2, next_cursor: "next", previous_cursor: null });
    vi.mocked(getRunDetail).mockImplementation(async (_scope, id) => ({
      run: id === run.id ? run : latest, attempts: [], coverage: { required_units: 1, completed_required_units: 0 },
      can_browse_candidates: false, can_retry: false, can_cancel: id === run.id, execution: null,
    }));
    nav.search = "mode=evidence&evidenceTab=history";
    renderViewer();
    expect(await screen.findByText("1 active · 1 previous run")).toBeVisible();
    expect(await screen.findByText("Current operation")).toBeVisible();
    expect(screen.getByText("Latest run")).toBeVisible();
    expect(getRunDetail).toHaveBeenCalledWith(expect.anything(), run.id, expect.anything());
    expect(screen.getByRole("button", { name: "Run extraction" })).toBeDisabled();
  });

  it("shows completed unified Run Logs without engineering review notices or counts", async () => {
    const summary: DocumentRunSummary = {
      outcome: "COMPLETED", recognition_status: "COMPLETED", eligible_equipment: 6, review_equipment: 5,
      excluded_equipment: 0, unresolved_notes: 1, extraction_requests: 6, completed_requests: 6, failed_requests: 0,
      held_requests: 0, operational_holds: 0, partial_admission: false, rejected_assertions: 0, issues: [],
    };
    const id = "10000000-0000-4000-8000-000000000001";
    const latest = { id, status: "COMPLETED" as const, processing_run_id: "processing", profile_key: unifiedProfile,
      created_at: "2026-01-20T12:00:00Z", model: "terra", profile_version: unifiedProfile, profile_hash: "hash",
      selected_pages: [1, 2], pages_processed: 1, error_code: "ROUTING_ISSUES", equipment_count: 11, attribute_count: 64,
      started_at: "2026-01-20T12:00:01Z", finished_at: "2026-01-20T12:01:10Z", document_summary: summary,
    };
    const older = { ...latest, id: "20000000-0000-4000-8000-000000000002", created_at: "2026-01-19T05:00:00Z",
      status: "CANCELLED" as const, document_summary: { ...summary, outcome: "CANCELLED" as const, review_equipment: 0, unresolved_notes: 0 },
    };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: latest, effective_result: latest, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getHistory).mockResolvedValue({ items: [older, latest], total: 2, next_cursor: null, previous_cursor: null });
    vi.mocked(getRunDetail).mockResolvedValue({ run: latest, attempts: [], settled_document_cost_usd: "0.0245000000",
      coverage: { required_units: 7, completed_required_units: 7 }, execution: null,
      can_browse_candidates: true, can_retry: false, can_cancel: false,
    });
    nav.search = "mode=evidence&evidenceTab=history";
    renderViewer();
    const history = within(await screen.findByRole("tabpanel", { name: "Run Logs" }));
    const card = (await history.findByText("Latest run")).closest("section")!;
    expect(card.nextElementSibling).toHaveTextContent("Previous run");
    expect(card.nextElementSibling).toHaveTextContent("Cancelled");
    expect(card).toHaveTextContent("Completed");
    expect(card).toHaveTextContent("Pages 1–2");
    expect(card).toHaveTextContent("11 equipment · 64 attributes");
    expect(card).not.toHaveTextContent(/requires? review|review required|unresolved/i);
    expect(within(card).queryByRole("progressbar")).toBeNull();
    expect(within(card).queryByText(/cost|Routing issues|settled/i)).toBeNull();
    await userEvent.click(within(card).getByText("Run details"));
    expect(await within(card).findByText("US$0.0245")).toBeVisible();
    expect(within(card).getByText("1 min 9 s")).toBeVisible();
    expect(card).not.toHaveTextContent(/equipment requiring review|unresolved recognition notes/i);
    await userEvent.click(within(card).getByText("Technical details"));
    expect(within(card).getByText("Run identifier")).toBeVisible();
  });

  it("shows the pinned owner and copied confirmation provenance in Run Logs", async () => {
    const id = "10000000-0000-4000-8000-000000000001";
    const run = { id, status: "COMPLETED" as const, processing_run_id: "processing",
      profile_key: "phase-65-direct", created_at: "2026-01-19T10:00:00Z", model: "fake",
      profile_version: "phase-65-direct-v1", profile_hash: "hash", selected_pages: [1],
      pages_processed: 1, error_code: null };
    const classification = {
      document_type: "SHOP_DRAWING", registry_type: "TWO_WINDING_TRANSFORMER",
      equipment_choice: null, subtype: null, scope: "SINGLE", tag: "TX-Original",
      decision_revision: 0, source_prediction_id: "original-prediction", edited_fields: ["equipment_tag"],
      manually_confirmed: false, inherited_from_revision_id: "original-revision",
    };
    vi.mocked(getHistory).mockResolvedValue({ items: [run], total: 1, next_cursor: null, previous_cursor: null });
    vi.mocked(getRunDetail).mockResolvedValue({ run, reviewed_classification: classification,
      confirmed_equipment: { id: "pinned-owner", decision: classification },
      attempts: [{ id: "attempt", stage: "ATTRIBUTE_EXTRACTION", status: "COMPLETED", page_numbers: [1],
        attempt_number: 1, retryable: false, error_code: null, provider_calls: 1, latency_ms: null,
        stage_outcome: "RESULT", result_sha256: null, usage: null, estimated_cost: null,
        validation_diagnostics: [], stage_diagnostics: [],
        discrepancies: [{ kind: "SECONDARY_EQUIPMENT", detail: "Separate auxiliary transformer in the schedule." }],
      }], coverage: { required_units: 1, completed_required_units: 1 },
      execution: null, can_browse_candidates: true, can_retry: false, can_cancel: false,
    });
    nav.search = "mode=evidence&evidenceTab=history";
    renderViewer();
    await userEvent.click(await screen.findByText("Run details"));
    expect(await screen.findByText("Two-winding transformer · TX-Original", { exact: true })).toBeVisible();
    expect(screen.getByText("Accepted AI suggestion with edits")).toBeVisible();
    expect(screen.getByText("original-revision")).toBeVisible();
    expect(screen.getByText("original-prediction")).toBeVisible();
    expect(screen.getByText("pinned-owner")).toBeVisible();
    expect(screen.queryByText(/Equipment scope review|Separate auxiliary transformer/)).toBeNull();
  });

  it("shows recorded run aggregates and keeps attempt telemetry out of Technical details", async () => {
    const user = userEvent.setup();
    const historical = "10000000-0000-4000-8000-000000000001";
    const run = {
      id: historical, status: "COMPLETED" as const, processing_run_id: "historic-processing",
      profile_key: "phase-6r", created_at: "2026-01-19T10:00:00Z", model: "fake", profile_version: "v1",
      started_at: "2026-01-19T10:00:01Z", finished_at: "2026-01-19T10:01:24Z",
      profile_hash: "hash", selected_pages: [1], pages_processed: 1, error_code: null,
    };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "current-processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: null, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getHistory).mockResolvedValue({ items: [run], total: 1, next_cursor: null, previous_cursor: null });
    vi.mocked(getRunDetail).mockResolvedValue({
      run, operation_id: "op-11111111-1111-1111-1111-111111111111", attempts: [{
        id: "attempt", stage: "ATTRIBUTE_EXTRACTION", status: "COMPLETED", page_numbers: [1],
        attempt_number: 1, retryable: false, error_code: null, provider_calls: 1,
        latency_ms: 2000, stage_outcome: "RESULT", result_sha256: "hash", usage: null,
        estimated_cost: null, validation_diagnostics: [], stage_diagnostics: [],
        assertion_validation: {
          state: "PARTIALLY_VALIDATED", counts: { received: 2, accepted: 1, quarantined: 1 },
          rejections: [{ category: "FIELD_CONSTRAINT", error_type: "string_too_short", path: ["assertions", 0, "source"] }],
        },
      }, ...([
        { id: "empty", status: "COMPLETED", stage_outcome: "RESULT", output_counts: { candidates: 0 } },
        { id: "partial", status: "COMPLETED", stage_outcome: "RESULT", output_counts: { candidates: 1, recognition_ineligible_locations: 1 } },
        { id: "failed", status: "FAILED", stage_outcome: null, output_counts: {}, attempt_number: 2, error_code: "PROVIDER_TIMEOUT",
          input_capacity: { kind: "encoded_request", actual_bytes: 23, limit_bytes: 20 } },
      ] as const).map(item => ({
        stage: "EQUIPMENT_RECOGNITION", page_numbers: [1], attempt_number: 1, retryable: false,
        error_code: null, provider_calls: 1, latency_ms: 100, result_sha256: null, usage: { input_tokens: 70, output_tokens: 22 },
        estimated_cost: null, validation_diagnostics: [], stage_diagnostics: [], ...item,
      }))], coverage: { required_units: 1, completed_required_units: 1 },
      can_browse_candidates: false, can_retry: false, can_cancel: false, execution: {
        calls_admitted: 3, provider_calls_started: 3, unreported_provider_calls: 0, call_budget: 4, estimated_cost_usd: "0.0123",
      },
    });
    vi.mocked(getRunSources).mockResolvedValue({ items: [] });
    nav.search = "mode=evidence&evidenceTab=history";
    renderViewer();
    expect(await screen.findByText("Latest run")).toBeVisible();
    expect(screen.queryByText("Assertions quarantined")).toBeNull();
    await user.click(screen.getByText("Run details"));
    expect(await screen.findByText("Assertions quarantined")).toBeVisible();
    expect(screen.getByText("1 min 23 s")).toBeVisible();
    expect(screen.getByText("US$0.0123")).toBeVisible();
    expect(screen.getByText("UTC", { exact: false })).toBeVisible();
    expect(screen.getByText("The extraction provider timed out.")).toBeVisible();
    expect(screen.getByText("Encoded extraction request is 23 bytes. The limit is 20 bytes.")).toBeVisible();
    const technical = screen.getByText("Technical details");
    expect(technical.closest("details")).not.toHaveAttribute("open");
    await user.click(technical);
    expect(screen.getByText(historical)).toBeVisible();
    expect(screen.getByText("op-11111111-1111-1111-1111-111111111111")).toBeVisible();
    for (const text of [/assertions.0.source/, /Tokens|Attempt 1|Processing source/]) {
      expect(screen.queryByText(text)).toBeNull();
    }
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

describe("assembly relationships", () => {
  it.each(["resolved", "resolved multiple", "reported", "resolved without evidence", "reported without evidence", "none"])("presents %s parent information independently of identification", async (state) => {
    const runId = "10000000-0000-4000-8000-000000000001";
    const childId = "30000000-0000-4000-8000-000000000003";
    const parentId = "30000000-0000-4000-8000-000000000004";
    const identityId = "50000000-0000-4000-8000-000000000004";
    const evidenceId = "50000000-0000-4000-8000-000000000005";
    const run = { id: runId, status: "COMPLETED" as const, processing_run_id: "processing", profile_key: "phase-6r", created_at: "2026-01-20T12:00:00Z" };
    const multiple = state === "resolved multiple";
    const hasEvidence = state === "resolved" || multiple || state === "reported";
    const evidenceIds = hasEvidence ? [evidenceId, ...(multiple ? ["second-evidence"] : [])] : [];
    const child: Candidate = {
      id: childId, page_id: "page-two", attempt_id: "attempt", kind: "EQUIPMENT",
      display_name: "LV Breaker 1", registry_display_name: "LV Breaker", registry_type: "LV_BREAKER",
      tag: null, parent_equipment: state.startsWith("resolved") ? {
        id: parentId, registry_display_name: "Bus", tag: "PANEL-A",
      } : null, parent_tag: state.startsWith("reported") ? "PANEL-B" : null,
      evidence_ids: [identityId, ...evidenceIds],
      parent_evidence_ids: evidenceIds,
    };
    const group = { group_id: childId, kind: "EQUIPMENT" as const, label: child.display_name,
      tag: null, registry_type: "LV_BREAKER", page_numbers: [2], matching_candidate_count: 1,
      matching_attribute_count: 0, matching_identification_count: 1 };
    const pinned = { id: "pinned-image", url: "https://files.example/pinned-page.png", sha256: "digest", expires_seconds: 90 };
    vi.mocked(getExtractionStatuses).mockResolvedValue({ "rd-a": {
      revision_document_id: "rd-a", processing_run_id: "processing", ineligible_reason: null,
      extraction: { latest_attempt: run, effective_result: run, active_runs: [], previous_populated_result: null }, enrichment: null,
    } });
    vi.mocked(getGroupCandidates).mockResolvedValue({ total: 1, next_cursor: null, previous_cursor: null, items: [child], group, identification: child });
    vi.mocked(getRunSources).mockResolvedValue({ items: [{
      page_id: "page-two", page_number: 2, page_image_id: pinned.id, prepared_result_id: "prep",
      spatial_result_id: "layout", layout_producer_run_id: "producer", prepared_manifest_hash: "hash", spatial_manifest_hash: "hash", page_context_hash: "page-hash",
    }] });
    vi.mocked(getEvidence).mockResolvedValue({
      id: evidenceId, candidate_id: childId, role: "PARENT", input_ordinal: null,
      page_id: "page-two", page_image_id: pinned.id, page_image: pinned,
      page_image_width: 1200, page_image_height: 800, candidate_source_support: null,
      localization: "PAGE_REPORTED", page_basis: "Schedule identifies the parent assembly.",
    });
    nav.search = `mode=evidence&extractionRun=${runId}&equipmentGroup=${childId}&search=breaker`;
    const view = renderViewer();
    await screen.findByRole("heading", { name: child.display_name });
    if (state === "none") {
      expect(screen.queryByRole("region", { name: "Parent assembly" })).toBeNull();
      return;
    }
    const panel = within(screen.getByRole("region", { name: "Parent assembly" }));
    if (state.startsWith("reported")) {
      expect(panel.getByText("PANEL-B")).toBeVisible();
      expect(panel.queryByRole("button", { name: /PANEL-B/ })).toBeNull();
    }
    if (!hasEvidence) {
      expect(panel.queryByRole("button", { name: "Locate relationship evidence" })).toBeNull();
      if (state.startsWith("resolved")) expect(panel.getByRole("button", { name: "PANEL-A Bus" })).toBeVisible();
      return;
    }
    expect(panel.getByRole("button", { name: "About this assembly relationship" })).toHaveAccessibleDescription(/AI-reported/);
    expect(panel.queryByRole("button", { name: "Next evidence region" })).toBeNull();
    await userEvent.click(panel.getByRole("button", { name: "Locate relationship evidence" }));
    nav.search = nav.push.mock.lastCall?.[0].split("?")[1] ?? "";
    expect(nav.search).toContain(`fragment=${evidenceId}`);
    view.rerender(<DocumentViewer projectId={P} revision={revision} row={makeRow()} />);
    expect(await panel.findByText(/Schedule identifies the parent assembly/)).toBeVisible();
    expect(screen.queryByRole("region", { name: "Equipment identification" })).toBeNull();
    expect(panel.queryByRole("button", { name: /^Locate$/ })).toBeNull();
    if (multiple) {
      expect(panel.getByText("Region 1 of 2")).toBeVisible();
      await userEvent.click(panel.getByRole("button", { name: "Next evidence region" }));
      expect(nav.push.mock.lastCall?.[0]).toContain("fragment=second-evidence");
    } else {
      expect(panel.queryByText("Region 1 of 1")).toBeNull();
      expect(panel.queryByRole("button", { name: "Next evidence region" })).toBeNull();
    }
    if (state === "resolved") {
      await userEvent.click(panel.getByRole("button", { name: "PANEL-A Bus" }));
      const target = nav.push.mock.lastCall?.[0];
      expect(target).toContain(`equipmentGroup=${parentId}`);
      expect(target).toContain(`extractionRun=${runId}`);
      expect(target).toContain("search=breaker");
      expect(target).not.toContain("fragment=");
    }
  });
});
