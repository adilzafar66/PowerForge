// Synthetic document extraction API responses used by the visual harness.
const id = (prefix) => `${prefix}0000000-0000-4000-8000-000000000001`;
const created_at = "2026-01-19T10:00:00Z";
const summary = {
  outcome: "COMPLETED", recognition_status: "COMPLETED", eligible_equipment: 1,
  review_equipment: 0, excluded_equipment: 0, unresolved_notes: 0, extraction_requests: 1,
  completed_requests: 1, held_requests: 0, failed_requests: 0, operational_holds: 0,
  partial_admission: false, rejected_assertions: 0, issues: [],
};
const run = {
  id: id(2), status: "COMPLETED", processing_run_id: id(1), created_at,
  profile_key: "unified-terra-low-v1", profile_version: "unified-terra-low-v1",
  profile_hash: "fixture", model: "gpt-6.1-terra",
  selected_pages: [1, 2], requested_pages: 2, pages_processed: 2, pages_succeeded: 2,
  equipment_count: 1, attribute_count: 1, document_summary: summary,
};
const occurrence = {
  occurrence_id: "5".repeat(64), ordinal: 1, equipment_type: "TWO_WINDING_TRANSFORMER",
  kind: "individual", scope: "supplied", tag: "TX-001", position: null,
  parent_assembly: "SWBD-01", quantity: 1, uncertainties: [],
  sources: [{ page: 1, description: "Transformer shown in the project schedule" },
    { page: 2, description: "Rated capacity on transformer nameplate" }],
};
const unit_id = "6".repeat(64);
const results = {
  inventory: [occurrence], unresolved: [], selected_pages: [1, 2], can_review: false, admissions: [],
  plan: { manifest: { status: "ready",
    decisions: [{ ordinal: 1, disposition: "routed", reason: "", pages: [1, 2], unit_id }],
    units: [{ unit: { unit_id, kind: "individual", quantity: 1, member_ids: [occurrence.occurrence_id] }, pages: [1, 2] }],
  } },
  claims: [{ unit_id, work_unit_id: id(7), ordinal: 1,
    canonical_value: "750", canonical_unit: "kVA",
    proposal: { attribute: "rated_apparent_power", value: "750", unit: "kVA", conditions: "Self-cooled", origin: "EXTRACTED", reason: "Printed nameplate" },
    citations: [{ input_ordinal: 0, locator_ordinal: 1, page_number: 2, anchor: "Transformer nameplate · 750 kVA" }],
    members: [{ occurrence_id: occurrence.occurrence_id, disposition: "proposed", effective_disposition: null, review_id: null }],
  }],
};
const operationId = id(9);
let previewed = null;
let submitted = null;
export function resetOperationsFixture() {
  previewed = null;
  submitted = null;
}
export function extractionStatus(documents, params, revision) {
  return { items: params.getAll("revision_document_ids").flatMap((documentId) => {
    const row = documents.find(({ id }) => id === documentId);
    if (!row) return [];
    const current = row.id === "doc" ? run : null;
    return [{
      revision_document_id: documentId,
      processing_run_id: row.processing?.status === "COMPLETED" ? processingId(documentId) : null,
      ineligible_reason: row.status === "REMOVED" ? "REMOVED" : revision === "old" ? "READ_ONLY"
        : row.processing?.status !== "COMPLETED" ? "PROCESSING_REQUIRED" : null,
      extraction: { latest_attempt: current, effective_result: current, active_runs: [], previous_populated_result: null },
      enrichment: null,
    }];
  }) };
}
export function extractionResponse(url, tail) {
  if (tail === "/extraction/runs") {
    const items = url.pathname.includes("/documents/doc/") ? [run] : [];
    return { items, total: items.length, next_cursor: null, previous_cursor: null };
  }
  const path = `/extraction/runs/${run.id}`;
  if (tail === `${path}/document-results`) return results;
  if (tail.startsWith(`${path}/claims/`)) return { items: [] };
  if (tail === path) return {
    run, attempts: [], coverage: { required_units: 2, completed_required_units: 2, complete: true },
    settled_document_cost_usd: "0.0007",
  };
  return undefined;
}
const processingId = (doc) => doc === "doc" ? run.processing_run_id : id(3);
export function operationsFixture(url, body, documents, revision) {
  const tail = url.pathname.split("/extraction/operations")[1];
  const options = (documentId) => {
    const row = documents.find((doc) => doc.id === documentId);
    const page_count = row.processing.pages_total;
    return {
      revision_document_id: documentId, filename: row.document.original_filename,
      processing_run_id: processingId(documentId), page_count,
      available_pages: Array.from({ length: page_count }, (_, index) => index + 1),
    };
  };
  if (tail === "/sources") return {
    items: body.revision_document_ids.map(options), max_documents: 20,
    suggested_ceiling_usd: "1.00", read_only: revision === "old",
  };
  if (tail === "/preview") {
    previewed = body;
    return {
      workflow: "unified-document-v1", ceiling_usd: body.ceiling_usd, review_hash: "a".repeat(64),
      review_expires_at: "2026-01-20T13:00:00Z",
      profile: { key: run.profile_key, provider: "fake", model: run.model },
      pricing: { input_per_million: "5.00", cached_input_per_million: "0.50", output_per_million: "35.00" },
      documents: body.documents.map(({ revision_document_id, pages }) => {
        const doc = options(revision_document_id);
        return { ...doc, pages: pages ?? doc.available_pages, original_page_count: doc.page_count,
          partial_coverage: pages !== null && pages.length !== doc.page_count, stage_1_maximum_usd: "0.16" };
      }),
    };
  }
  if (!tail && body) {
    if (!body.external_processing_consent || body.review_hash !== "a".repeat(64)
      || JSON.stringify(body.selection) !== JSON.stringify(previewed)) return undefined;
    submitted = body.selection;
    return { id: operationId };
  }
  if (!tail) return { items: submitted ? [{ id: operationId, created_at }] : [] };
  if (tail === `/${operationId}` && submitted) return {
    id: operationId, created_at, workflow: "unified-document-v1", phase: "active",
    ceiling_usd: submitted.ceiling_usd, settled_usd: "0", reserved_usd: "0.16", remaining_usd: "0.84",
    items: submitted.documents.map(({ revision_document_id, pages }) => {
      const doc = options(revision_document_id);
      return { ...doc, run_id: id(8), phase: "recognizing", recognition_status: "RUNNING",
        cancel_requested: false, selected_pages: pages ?? doc.available_pages, settled: 0 };
    }),
  };
  return undefined;
}
