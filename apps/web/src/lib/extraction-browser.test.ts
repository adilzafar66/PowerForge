import { describe, expect, it } from "vitest";

import type { Registry } from "@/lib/engineering-model";
import { documentEquipment, filterDocumentEquipment } from "@/lib/extraction-browser";
import type { ClaimMember, DocumentResults, UnifiedClaim, UnifiedSubject } from "@/lib/unified-extraction";

const makeSubject = (id: string, tag: string, pageNumbers: number[]): UnifiedSubject => ({
  occurrence_id: id, ordinal: 0, equipment_type: "BUS", tag,
  kind: "individual", scope: "supplied", quantity: null, position: null, parent_assembly: null, uncertainties: [],
  sources: pageNumbers.map((page) => ({ page, description: "Project drawing" })),
});
const tx = makeSubject("tx", "TX-1", [1, 2]);
const reference = { ...makeSubject("spare", "Spare", [2]), scope: "reference", ordinal: 1 };
const member: ClaimMember = {
  occurrence_id: tx.occurrence_id, disposition: "proposed", effective_disposition: null, review_id: null,
  reviewed_by: null, reviewed_at: null, review_rationale: null, reviewed_correction: null, review_evidence: null,
};
const first: UnifiedClaim = {
  work_unit_id: "attempt", unit_id: "unit", ordinal: 1, canonical_value: "0.208", canonical_unit: "kV", members: [member],
  proposal: {
    attribute: "nominal_voltage", origin: "EXTRACTED", value: "208", unit: "V",
    conditions: "Normal duty", reason: "Nameplate rating",
  },
  citations: [{ input_ordinal: 0, locator_ordinal: 1, page_number: 1, anchor: "Nameplate" },
    { input_ordinal: 0, locator_ordinal: 2, page_number: 2, anchor: "Drawing schedule" }],
};
const second: UnifiedClaim = {
  ...first, ordinal: 2, canonical_value: "0.480",
  proposal: { ...first.proposal, value: "480", conditions: "Alternate duty", origin: "CALCULATED",
    inputs: [{ name: "Final line voltage", value: "480", unit: "V" }] },
  citations: [
    { input_ordinal: 0, locator_ordinal: 1, page_number: 2, anchor: "Alternate winding" },
    { input_ordinal: 1, locator_ordinal: 1, page_number: 1, anchor: "Calculation reference" },
  ],
  members: [{ ...member, effective_disposition: "supported" }],
};
const results: DocumentResults = {
  selected_pages: [1, 2], can_review: true, inventory: [tx, reference], claims: [first, second],
  plan: { manifest: { status: "ready", units: [],
    decisions: [{ ordinal: 1, disposition: "excluded", reason: "reference_scope", pages: [2], unit_id: null }] } },
  admissions: [], unresolved: [],
};
const registry: Registry = {
  registry_version: "fixture", requirement_rules: [], unit_families: [], equipment_types: [{
    key: "BUS", display_name: "Assembly bus", requirements: [],
    attributes: [{
      key: "nominal_voltage", display_name: "Nominal system voltage", value_type: "NUMBER", canonical_unit: "kV",
      required: true, critical: true, allowed_values: [], notes: null, display_order: 1,
      requirement_group: null, requirement_condition: null, supported_input_units: ["V", "kV"],
    }],
  }],
};

describe("unified data in the common equipment browser", () => {
  it("keeps separate qualified values, registry labels, source units and all citation roles", () => {
    const equipment = documentEquipment(results, registry).get("tx")!;
    expect(equipment.equipmentName).toBe("Assembly bus");
    expect(equipment.observations.map((row) => [row.attribute_display_name, row.condition, row.canonical_value?.unit]))
      .toEqual([["Nominal system voltage", "Normal duty", "kV"], ["Nominal system voltage", "Alternate duty", "kV"]]);
    expect(equipment.observations[0].proposal).toEqual({ value: "208", unit: "V" });
    expect(equipment.observations[1].document?.locations).toEqual([
      { id: "citation:0:1", page: 2, anchor: "Alternate winding" },
      { id: "citation:1:1", page: 1, anchor: "Calculation reference", input: "Final line voltage" },
    ]);
  });

  it("filters equipment by recognition pages and attributes by their own citations without clipping evidence", () => {
    const equipment = documentEquipment(results, registry);
    const pageOne = filterDocumentEquipment(equipment, {}, 1);
    expect([...pageOne.keys()]).toEqual(["tx"]);
    expect(pageOne.get("tx")?.observations).toHaveLength(1);
    expect(pageOne.get("tx")?.observations[0].document?.locations.map((location) => location.page)).toEqual([1, 2]);
    const pageTwo = filterDocumentEquipment(equipment, {}, 2);
    expect(pageTwo.get("tx")?.observations).toHaveLength(2);
    expect(pageTwo.get("spare")?.availability?.label).toBe("Excluded");
    expect(pageTwo.get("spare")?.observations).toEqual([]);
  });

  it("searches labels and values and applies review, origin and equipment type filters", () => {
    const equipment = documentEquipment(results, registry);
    expect(filterDocumentEquipment(equipment, { search: "480 V", origin: "CALCULATED", equipment_type: "BUS" })
      .get("tx")?.observations.map((row) => row.id)).toEqual(["attempt:2"]);
    expect(filterDocumentEquipment(equipment, { search: "Nominal system voltage", review_only: true })
      .get("tx")?.observations.map((row) => row.id)).toEqual(["attempt:1"]);
    expect(filterDocumentEquipment(equipment, { search: "TX-1", origin: "INFERRED" }).size).toBe(0);
  });

  it("preserves quantity groups separately from individual and shared ownership", () => {
    const equipment = documentEquipment({ ...results, inventory: [{ ...tx, kind: "group", quantity: 4 }] }, registry);
    const group = filterDocumentEquipment(equipment, { owner_mode: "GROUP" }).get("tx");
    expect(group?.subject.quantity).toBe(4);
    expect(group?.observations.map((attribute) => attribute.owner_mode)).toEqual(["GROUP", "GROUP"]);
    expect(filterDocumentEquipment(equipment, { owner_mode: "INDIVIDUAL" }).size).toBe(0);
  });

  it("shows engineering review, exclusions and operational blocks with separate labels", () => {
    const plan = (reason: string) => ({ manifest: { status: "blocked", units: [],
      decisions: [{ ordinal: 0, disposition: "held", reason, pages: [1], unit_id: null }] } });
    const engineering = documentEquipment({ ...results, plan: plan("unresolved_supply") });
    expect(engineering.get("tx")?.availability).toMatchObject({ label: "Review required", tone: "yellow", reason: expect.stringContaining("supply scope") });
    const capacity = documentEquipment({ ...results, plan: plan("image_count_capacity") });
    expect(capacity.get("tx")?.availability).toMatchObject({ label: "Extraction blocked", reason: expect.stringContaining("image limit") });
    const normal = documentEquipment(results);
    expect(normal.get("tx")?.availability).toBeNull();
    expect(normal.get("spare")?.availability).toMatchObject({ label: "Excluded", tone: "gray" });
  });
});
