// Synthetic Documents API fixtures for the browser harness.
const id = (prefix, value) => `${prefix}0000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
const created_at = "2026-01-19T10:00:00Z";
const processing_run_id = id(1, 1);
const run = {
  id: id(2, 1), status: "COMPLETED", processing_run_id, created_at, profile_key: "phase-6r",
  selected_pages: [1, 2], pages_processed: 2, model: "Synthetic extraction", profile_version: "phase-6r-profile-v1",
  profile_hash: "digest", error_code: null, requested_pages: 2, pages_succeeded: 2, equipment_count: 29, attribute_count: 32,
};
const failed = {
  ...run, id: id(2, 2), status: "FAILED", created_at: "2026-01-22T14:08:00Z", pages_processed: 0,
  error_code: "UNSUCCESSFUL_WORK_UNITS", equipment_count: 0, attribute_count: 0,
};
const partial = {
  ...run, id: id(2, 3), status: "PARTIALLY_COMPLETED", created_at: "2026-01-21T11:14:00Z", pages_processed: 1,
  equipment_count: 1, attribute_count: 1,
};
let additionalHistory = false;
export function showExtractionHistoryVariants() { additionalHistory = true; }
const enrichment = { ...run, id: id(4, 1), profile_key: "source-layout-v1" };
const groups = Array.from({ length: 30 }, (_, index) => ({
  group_id: index === 3 ? "unassigned" : id(5, index + 1),
  kind: index === 3 ? "UNASSIGNED" : "EQUIPMENT", label: index === 3 ? "Ungrouped observations" : `TX-${String(index + 1).padStart(3, "0")}`,
  tag: index === 3 ? null : `TX-${String(index + 1).padStart(3, "0")}`,
  registry_type: index === 3 ? null : "TWO_WINDING_TRANSFORMER",
  page_numbers: [index === 3 ? 2 : 1], matching_candidate_count: index === 3 ? 1 : index === 2 ? 4 : 2,
  matching_attribute_count: index === 2 ? 3 : 1, matching_identification_count: index === 3 ? 0 : 1,
}));
const numberOf = (group) => group.group_id === "unassigned" ? 4 : Number(group.group_id.slice(-12));
groups[4] = { ...groups[4], label: "SWBD-01", tag: "SWBD-01", registry_type: "BUS" };
const identificationFor = (group) => {
  if (group.kind === "UNASSIGNED") return null;
  const number = numberOf(group);
  const parentEvidence = number === 1 ? [id(7, 301), id(7, 311)] : number === 2 ? [id(7, 302)] : [];
  return {
    id: group.group_id, page_id: id(1, group.page_numbers[0] + 10), attempt_id: id(8, 0),
    kind: "EQUIPMENT", display_name: group.label, registry_display_name: number === 5 ? "Bus" : "Transformer",
    registry_type: group.registry_type, tag: group.tag,
    evidence_ids: parentEvidence, parent_evidence_ids: parentEvidence,
    parent_equipment: [1, 3].includes(number) ? { id: groups[4].group_id, registry_display_name: "Bus", tag: "SWBD-01" } : null,
    parent_tag: number === 2 ? "External Assembly A" : null,
  };
};
const candidateFor = (group) => {
  const number = numberOf(group);
  const variants = number === 2 ? {
    origin: "INFERRED", source: null, rationale: "Proposed from the named configuration.",
    evidence_ids: [], locator_count: 0, source_support: "UNVERIFIED",
  } : number === 3 ? {
    origin: "CALCULATED", source: null, rationale: "Calculated from the stated nameplate quantities.",
    condition: "At 480 V AC", owner_mode: "UNCERTAIN", disposition: "PROVISIONAL",
    review_reasons: ["UNRESOLVED_OWNER"], proposed_owners: [{ equipment_id: group.group_id, local_ref: "equipment-3" }],
    inputs: [{ name: "Rated current", value: "902", unit: "A", origin: "EXTRACTED", uncertain: false }],
    evidence_ids: [id(7, 3), id(7, 103)], locator_count: 2, source_support: "UNVERIFIED",
  } : {};
  return {
    id: id(6, number), page_id: id(1, group.page_numbers[0] + 10), attempt_id: id(8, (group.page_numbers[0] - 1) * 2 + 1),
    kind: "ATTRIBUTE", attribute_key: "rated_apparent_power", attribute_display_name: "Rated Apparent Power (kVA)",
    owner_mode: number === 4 ? "UNASSIGNED" : "INDIVIDUAL",
    proposed_owners: number === 4 ? [] : [{ equipment_id: group.group_id, local_ref: "equipment-1" }],
    origin: "EXTRACTED", source: { kind: "LITERAL", expression: "750 kVA" },
    proposal: { value: "750", unit: "kVA" },
    canonical_value: number === 4 ? null : { value_type: "NUMBER", value: "750", unit: "kVA" },
    normalization: number === 4 ? "UNRESOLVED" : "NORMALIZED",
    source_support: number === 4 ? "UNVERIFIED" : number === 2 ? "TEXT_MISMATCH" : "TEXT_MATCH",
    disposition: "SPECIFIED", definition_compatibility: "APPLICABLE",
    condition: null, rationale: null, inputs: [], review_reasons: number === 4 ? ["UNRESOLVED_OWNER"] : [],
    reconciliation_eligibility: "RECONCILIATION_ELIGIBLE", support_trace: null,
    locator_count: 1, locator_overflow: false,
    evidence_ids: [id(7, number)],
    ...variants,
  };
};
const candidatesFor = (group) => {
  const base = candidateFor(group);
  if (numberOf(group) !== 3) return [base];
  return [
    base,
    { ...base, id: id(6, 103), condition: "With forced-air cooling when connected for the alternate operating configuration",
      origin: "EXTRACTED", source: { kind: "LITERAL", expression: "750 kVA" }, rationale: null, inputs: [],
      evidence_ids: [id(7, 203)], locator_count: 1, source_support: "TEXT_MISMATCH", review_reasons: ["SOURCE_MISMATCH"] },
    { ...base, id: id(6, 203), condition: "When operating in bypass mode",
      canonical_value: null, proposal: { value: "1196.123456789123456789123456789123456", unit: "kVA" },
      normalization: "UNRESOLVED", evidence_ids: [], locator_count: 0 },
  ];
};
function page(items, params, defaultLimit) {
  const limit = Number(params.get("limit") || defaultLimit);
  const cursor = Number(params.get("cursor") || 0);
  return { items: items.slice(cursor, cursor + limit), total: items.length,
    next_cursor: cursor + limit < items.length ? String(cursor + limit) : null,
    previous_cursor: cursor ? String(Math.max(0, cursor - limit)) : null };
}
export function extractionStatus(documents, params, revision) {
  return { items: params.getAll("revision_document_ids").flatMap((documentId) => {
    const row = documents.find((document) => document.id === documentId);
    if (!row) return [];
    const current = documentId === "doc";
    return [{
      revision_document_id: documentId,
      processing_run_id: row.processing?.status === "COMPLETED" ? processing_run_id : null,
      ineligible_reason: row.status === "REMOVED" ? "REMOVED" : revision === "old" ? "READ_ONLY"
        : row.processing?.status !== "COMPLETED" ? "PROCESSING_REQUIRED" : null,
      extraction: { latest_attempt: current ? (additionalHistory ? failed : run) : null, effective_result: current ? (additionalHistory ? partial : run) : null, active_runs: [], previous_populated_result: null },
      enrichment: current ? enrichment : null,
    }];
  }) };
}
export function extractionResponse(url, tail) {
  const params = url.searchParams;
  if (tail === "/extraction/runs") {
    const runs = url.pathname.includes("/documents/doc/") ? (additionalHistory ? [failed, partial, run] : [run]) : [];
    return page(runs, params, 10);
  }
  const evidenceMatch = tail.match(/^\/extraction\/evidence\/([^/]+)$/);
  if (evidenceMatch) {
    const parentGroup = groups.find((group) => identificationFor(group)?.parent_evidence_ids.includes(evidenceMatch[1]));
    if (parentGroup) {
      const page = parentGroup.page_numbers[0], image = id(9, page);
      return {
        id: evidenceMatch[1], candidate_id: parentGroup.group_id, role: "PARENT",
        page_id: id(1, page + 10), page_image_id: image,
        page_image: { id: image, url: `${url.origin}/fixture-assets/page-${page}.svg`, expires_seconds: 90, sha256: "digest" },
        page_image_width: 1200, page_image_height: 840, candidate_source_support: null, input_ordinal: null,
        localization: "VISUAL_REPORTED", region: { x: "0.18", y: evidenceMatch[1] === id(7, 311) ? "0.55" : "0.32", width: "0.45", height: "0.11" },
      };
    }
    const group = groups.find((group) => candidatesFor(group).some((candidate) => candidate.evidence_ids.includes(evidenceMatch[1])));
    if (!group) return { __status: 404, detail: "Evidence unavailable" };
    const candidate = candidatesFor(group).find((candidate) => candidate.evidence_ids.includes(evidenceMatch[1]));
    const number = numberOf(group);
    const pageNumber = group.page_numbers[0];
    const image = id(9, pageNumber);
    const region = { x: "0.57", y: "0.371", width: "0.12", height: "0.04" };
    return {
      id: evidenceMatch[1], candidate_id: candidate.id, role: "ATTRIBUTE", page_id: candidate.page_id,
      page_image_id: image, page_image: { id: image, url: `${url.origin}/fixture-assets/page-${pageNumber}.svg`, expires_seconds: 90, sha256: "digest" },
      page_image_width: 1200, page_image_height: 840, candidate_source_support: candidate.source_support, input_ordinal: null,
      ...(number === 4 ? { localization: "UNRESOLVED", reason_code: "invalid_attribute_locator" }
        : number === 3 ? { localization: "VISUAL_REPORTED", region }
          : { localization: "PAGE_REPORTED", page_basis: "The rating appears in the source schedule." }),
    };
  }
  const selectedRun = [run, failed, partial].find((item) => tail.startsWith(`/extraction/runs/${item.id}`));
  if (!selectedRun) return undefined;
  const pinned = tail.match(/\/sources\/([^/]+)\/image$/);
  if (pinned) {
    const pageNumber = [1, 2].find((number) => pinned[1] === id(1, number + 10));
    if (!pageNumber) return { __status: 404, detail: "Source unavailable" };
    return {
      page_image: { id: id(9, pageNumber), url: `${url.origin}/fixture-assets/page-${pageNumber}.svg`, expires_seconds: 90, sha256: "digest" },
      page_image_width: 1200, page_image_height: 840,
    };
  }
  if (tail.endsWith("/sources")) return { items: [1, 2].map((page_number) => ({
    page_number, page_id: id(1, page_number + 10), page_image_id: id(9, page_number), extraction_state: "EXTRACTED",
    prepared_result_id: id(4, page_number), spatial_result_id: id(4, page_number + 10),
    prepared_manifest_hash: "digest", spatial_manifest_hash: "digest", layout_producer_run_id: enrichment.id,
  })) };
  if (tail.endsWith("/candidates")) {
    const match = groups.filter((group) => {
      const item = candidateFor(group);
      return (!params.has("search") || `${group.tag} ${group.label} ${item.attribute_display_name}`.toLowerCase().includes(params.get("search").toLowerCase()))
        && (!params.has("page_id") || params.get("page_id") === item.page_id)
        && (!params.has("normalization") || params.get("normalization") === item.normalization);
    });
    if (params.get("view") === "groups") return {
      ...page(match, params, 25), equipment_total: groups.filter((group) => group.kind === "EQUIPMENT").length,
      matching_equipment_total: match.filter((group) => group.kind === "EQUIPMENT").length,
      matching_attribute_total: match.reduce((sum, group) => sum + group.matching_attribute_count, 0),
      matching_equipment_by_type: Object.fromEntries(["TWO_WINDING_TRANSFORMER", "BUS"].map((type) =>
        [type, match.filter((group) => group.registry_type === type).length])),
    };
    const group = groups.find((item) => item.group_id === params.get("group_id"));
    if (!group) return { __status: 404, detail: "Group unavailable" };
    const candidateId = params.get("candidate_id");
    const identification = identificationFor(group);
    const items = candidateId === identification?.id ? [identification] : match.includes(group) ? candidatesFor(group) : [];
    return { ...page(candidateId ? items.filter((candidate) => candidate.id === candidateId) : items, params, 20), group, identification };
  }
  return {
    run: { ...selectedRun, started_at: selectedRun.created_at, finished_at: new Date(Date.parse(selectedRun.created_at) + 73000).toISOString() },
    operation_id: operationId, attempts: selectedRun.selected_pages.flatMap((pageNumber) => [
      "EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION",
    ].map((stage, index) => ({
      id: id(8, (pageNumber - 1) * 2 + index), stage, page_numbers: [pageNumber], attempt_number: 1, status: selectedRun === failed || (selectedRun === partial && pageNumber === 2) ? "FAILED" : "COMPLETED",
      error_code: selectedRun === failed ? "PROVIDER_TIMEOUT" : null,
      ...(stage === "ATTRIBUTE_EXTRACTION" && selectedRun !== failed && {
        assertion_validation: { counts: { received: 3, accepted: 2, quarantined: 1 } },
      }),
      provider_calls: 1, usage: { input_tokens: 200, output_tokens: 60 }, estimated_cost: null,
      validation_diagnostics: [], stage_diagnostics: [],
    }))), coverage: { required_units: 4, completed_required_units: selectedRun.pages_processed * 2 },
    execution: { estimated_cost_usd: "0.0123" },
    can_retry: selectedRun !== run, can_cancel: false, can_browse_candidates: selectedRun !== failed,
  };
}

const operationId = id(9, 1);
let reviewedSelection = null;
let submittedSelection = null;

export function resetOperationsFixture() {
  reviewedSelection = null;
  additionalHistory = false;
  submittedSelection = null;
}

export function operationsFixture(url, body, documents, revision) {
  const tail = url.pathname.split("/extraction/operations")[1];
  const byId = (id) => documents.find((row) => row.id === id);
  const processingId = (doc) => doc === "doc" ? processing_run_id : id(1, 2);

  if (tail === "/sources") {
    return {
      items: body.revision_document_ids.map((documentId) => {
        const row = byId(documentId);
        return {
          revision_document_id: documentId,
          filename: row.document.original_filename,
          processing_run_id: processingId(documentId),
          page_count: row.processing.pages_total,
          available_pages: Array.from({ length: row.processing.pages_total }, (_, index) => index + 1),
          error: null,
        };
      }),
      max_documents: 20, max_pages_per_document: 50, max_pages: 150, read_only: revision === "old",
    };
  }
  if (tail === "/preview") {
    reviewedSelection = body;
    return {
      items: body.documents.map((item) => ({
        revision_document_id: item.revision_document_id,
        filename: byId(item.revision_document_id).document.original_filename,
        processing_run_id: item.processing_run_id,
        error: null,
        pages: item.pages.map((page_number) => {
          const force_ocr = item.force_ocr_pages.includes(page_number);
          const ready = item.revision_document_id === "doc" && !force_ocr;
          return { page_number, force_ocr, reuse_preparation: ready, reuse_layout: ready };
        }),
      })),
      profile: { key: run.profile_key, provider: "openai", model: "Fixture model", enabled: true },
      errors: [], review_hash: "a".repeat(64), consent_version: "external-openai-v1", review_expires_at: "2026-01-20T12:10:00Z",
      planned_runs: body.documents.length,
      provider_admissions: body.documents.reduce((total, item) => total + item.pages.length, 0) * 6,
      ocr_attempts: 84, parallel_documents: 2,
    };
  }
  if (tail === "" && body) {
    if (body.external_processing_consent !== true
      || body.review_hash !== "a".repeat(64)
      || JSON.stringify(body.selection) !== JSON.stringify(reviewedSelection)) return undefined;
    submittedSelection = body.selection;
    return { id: operationId };
  }
  if (tail === "") {
    const documentId = url.searchParams.get("revision_document_id");
    return { items: submittedSelection?.documents.some((item) => !documentId || item.revision_document_id === documentId)
      ? [{ id: operationId, created_at }] : [] };
  }
  if (tail === `/${operationId}` && submittedSelection) {
    const step = (status, run_id = null) => ({
      run_id, status, error_code: null, attempts: run_id ? 2 : 0, pages_succeeded: status === "COMPLETED" ? 2 : 0,
      unknown_provider_outcome: false, can_retry: false, retry_targets: [], stage_outcomes: [],
    });
    return {
      id: operationId, created_at, status: "RUNNING", cancel_requested: false, can_cancel: true,
      mode: submittedSelection.mode, provider_admissions: 120, unavailable_sources: 0,
      items: submittedSelection.documents.map((item) => {
        const ready = item.revision_document_id === "doc";
        return {
          ...item, filename: byId(item.revision_document_id).document.original_filename,
          status: ready ? "COMPLETED" : "RUNNING", blocked_reason: null, can_resume: false, can_cancel: !ready,
          layout: ready ? step("REUSED") : step("RUNNING", enrichment.id),
          extraction: ready ? step("COMPLETED", run.id) : step("WAITING"),
        };
      }),
    };
  }
  return undefined;
}
