// Synthetic, revision-scoped API responses for the Milestone E browser scenario.
const owner = "70000000-0000-4000-8000-000000000001";
const pageId = (page) => `10000000-0000-4000-8000-0000000000${10 + page}`;
const imageId = (page) => `90000000-0000-4000-8000-00000000000${page}`;
const key = (n) => String(n).padStart(64, "0");
const location = (y) => ({ x: "0.52", y: String((y - 23) / 1100), width: "0.27", height: "0.028" });
const invalid = { ordinal: 2, locator: null, issue: { category: "FIELD_CONSTRAINT", error_type: "region_out_of_bounds", path: ["region"] } };
const located = (y) => ({ ordinal: 1, locator: { region: location(y), whole_page_basis: null }, issue: null });
const processing = "10000000-0000-4000-8000-000000000001";
export const directRun = {
  id: "20000000-0000-4000-8000-000000000030", profile_key: "phase-65-direct", profile_version: "phase-65-direct-v1",
  created_at: "2026-01-19T10:00:00Z", status: "COMPLETED", processing_run_id: processing, selected_pages: [1, 2],
  model: "Synthetic extraction", profile_hash: "fixture", error_code: null, equipment_count: 0, attribute_count: 5,
  pages_processed: 2, requested_pages: 2, pages_succeeded: 2,
};
const approved = {
  document_type: "SHOP_DRAWING", registry_type: "TWO_WINDING_TRANSFORMER", equipment_choice: null, subtype: null,
  tag: "TX-01", scope: "SINGLE", decision_revision: 1, manually_confirmed: true, source_prediction_id: null,
  edited_fields: null, inherited_from_revision_id: null,
};
const current = { ...approved, registry_type: null, equipment_choice: "MIXED_EQUIPMENT", tag: null, scope: "MULTIPLE" };
const binding = (page_number) => ({
  page_number, page_id: pageId(page_number), page_image_id: imageId(page_number), extraction_state: "EXTRACTED",
  prepared_result_id: "prepared", spatial_result_id: "spatial", layout_producer_run_id: "producer",
  prepared_manifest_hash: "digest", spatial_manifest_hash: "digest",
});
const canonical = (value) => ({ value_type: "NUMBER", value, unit: "kVA" });
const observations = [
  [1, "750000", "VA", "750", "Self-cooled (ONAN)", "SPECIFIED"],
  [2, "750", "kVA", "750", "Self-cooled (ONAN)", "SPECIFIED"],
  [2, "800", "kVA", "800", "Self-cooled (ONAN)", "SPECIFIED"],
  [2, "1000", "kVA", "1000", "Forced-air cooling (ONAF)", "SPECIFIED"],
  [2, "1250", "kVA", "1250", "Alternate fan package", "ALTERNATIVE"],
].map(([page, value, unit, normalized, condition, disposition], index) => ({
  id: `30000000-0000-4000-8000-00000000000${index + 1}`, page_id: pageId(page), page_number: page,
  attempt_id: pageId(page), evidence_ids: [`40000000-0000-4000-8000-00000000000${index + 1}`],
  kind: "ATTRIBUTE", attribute_key: "rated_apparent_power", attribute_display_name: "Rated apparent power",
  owner_mode: "INDIVIDUAL", proposed_owners: [{ equipment_id: owner, local_ref: "TX-01" }],
  origin: "EXTRACTED", disposition, condition, proposal: { value, unit }, source: { kind: "LITERAL", expression: `${value} ${unit}` },
  rationale: null, inputs: [], normalization: "NORMALIZED", canonical_value: canonical(normalized),
  definition_compatibility: "APPLICABLE", source_support: "UNVERIFIED", reconciliation_eligibility: "RECONCILIATION_ELIGIBLE",
  review_reasons: [], support_trace: null, locator_count: 1, locator_overflow: false,
  locators: [located(index === 0 ? 390 : 320 + (index - 1) * 55)],
  calculation_input_locators: [],
}));
const grouped = [[0, 1], [2], [3], [4]];
const issues = [
  { id: key(21), owner_id: owner, category: "ATTRIBUTE_CONFLICT", attribute_key: "rated_apparent_power",
    condition: "Self-cooled (ONAN)", disposition: "SPECIFIED", context: "MATCHING_CONDITION", assertion_count: 3, page_numbers: [1, 2] },
  { id: key(22), owner_id: owner, category: "SECONDARY_EQUIPMENT", detail: "The schedule also shows a separately supplied auxiliary switch.",
    page_id: pageId(2), page_number: 2, evidence: [located(540), invalid] },
];
const list = (items, params, limit) => {
  const start = Number(params.get("cursor") ?? "0");
  return { items: items.slice(start, start + limit), total: items.length,
    next_cursor: start + limit < items.length ? String(start + limit) : null,
    previous_cursor: start ? String(Math.max(0, start - limit)) : null };
};
const image = (url, page) => ({
  page_image: { id: imageId(page), url: `${url.origin}/fixture-assets/direct-page-${page}.svg`, expires_seconds: 90, sha256: "fixture" },
  page_image_width: 850, page_image_height: 1100,
});
export function directReviewResponse(url, tail) {
  const params = url.searchParams;
  if (tail === "/extraction/runs") return list([directRun], params, 10);
  if (tail.startsWith("/extraction/evidence/")) {
    const item = observations.find((entry) => entry.evidence_ids[0] === tail.split("/").at(-1));
    if (!item) return undefined;
    return { ...image(url, item.page_number), id: item.evidence_ids[0], candidate_id: item.id, page_id: item.page_id,
      page_image_id: imageId(item.page_number), role: "ATTRIBUTE", input_ordinal: null, candidate_source_support: item.source_support,
      localization: "VISUAL_REPORTED", region: item.locators[0].locator.region };
  }
  const suffix = tail.split(`/extraction/runs/${directRun.id}`)[1];
  if (suffix === undefined) return undefined;
  if (suffix === "/sources") return { route: "DIRECT", items: [binding(1), binding(2)] };
  const pinned = suffix.match(/^\/sources\/([^/]+)\/image$/);
  if (pinned) return image(url, pinned[1] === pageId(1) ? 1 : 2);
  if (suffix === "/candidates") {
    const item = observations.find((candidate) => candidate.id === params.get("candidate_id"));
    return { ...list(item ? [item] : [], params, 20), identification: null,
      group: { group_id: owner, confirmed: true, kind: "EQUIPMENT", tag: "TX-01", label: "TX-01",
        registry_type: approved.registry_type, page_numbers: [1, 2], matching_candidate_count: 5,
        matching_attribute_count: 5, matching_identification_count: 0 } };
  }
  const matches = (item) => (!params.get("page_id") || item.page_id === params.get("page_id")) &&
    (!params.get("search") || `${item.attribute_display_name} ${item.condition} ${item.source.expression} TX-01`
      .toLowerCase().includes(params.get("search").toLowerCase())) &&
    (!params.get("origin") || item.origin === params.get("origin")) && !params.get("review_only");
  if (suffix === "/attribute-groups") {
    const items = grouped.flatMap((members, index) => {
      const filtered = members.map((n) => observations[n]).filter(matches);
      if (!filtered.length) return [];
      const { attribute_key, canonical_value, condition, origin, disposition } = filtered[0];
      return [{ id: key(index + 1), owner_id: owner, attribute_key, canonical_value, condition, origin, disposition,
        assertion_count: filtered.length, page_numbers: [...new Set(filtered.map((item) => item.page_number))] }];
    });
    return { ...list(items, params, 10), assertion_count: items.reduce((count, item) => count + item.assertion_count, 0) };
  }
  if (suffix === "/review-issues") return list(issues, params, 10);
  const expansion = suffix.match(/^\/attribute-groups\/(\d+)\/observations$/);
  if (expansion) return list(grouped[Number(expansion[1]) - 1].map((index) => observations[index]).filter(matches), params, 10);
  if (suffix === `/review-issues/${issues[0].id}/observations`) return list(observations.slice(0, 3), params, 10);
  if (suffix === "") return {
    run: directRun, operation_id: "direct-operation", confirmed_equipment: { id: owner, decision: approved },
    reviewed_classification: approved, reviewed_reuse: null,
    classification_review: { severity: "WARNING", original: approved, current, original_route: "DIRECT",
      current_route: "STANDARD", changed_fields: ["equipment_choice", "registry_type", "scope", "tag", "route"],
      explanation: "The extraction route or applicable equipment scope changed after submission." },
    attempts: [], coverage: { required_units: 2, completed_required_units: 2 }, execution: null,
    can_retry: false, can_cancel: false, can_browse_candidates: true,
  };
  return undefined;
}
