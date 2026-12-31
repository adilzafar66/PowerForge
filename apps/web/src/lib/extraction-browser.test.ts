import { describe, expect, it } from "vitest";

import type { Registry } from "@/lib/engineering-model";
import { documentEquipment, filterDocumentEquipment } from "@/lib/extraction-browser";
import type { ClaimMember, DocumentResults, ExtractionClaim, ExtractionSubject } from "@/lib/document-extraction";

const makeSubject = (id: string, tag: string, pageNumbers: number[]): ExtractionSubject => ({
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
const first: ExtractionClaim = {
  work_unit_id: "attempt", unit_id: "unit", ordinal: 1, canonical_value: "0.208", canonical_unit: "kV", members: [member],
  proposal: {
    attribute: "nominal_voltage", origin: "EXTRACTED", value: "208", unit: "V",
    conditions: "Normal duty", reason: "Nameplate rating",
  },
  citations: [{ input_ordinal: 0, locator_ordinal: 1, page_number: 1, anchor: "Nameplate" },
    { input_ordinal: 0, locator_ordinal: 2, page_number: 2, anchor: "Drawing schedule" }],
};
const second: ExtractionClaim = {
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

describe("document data in the equipment browser", () => {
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

  it("reads null reasons and conditions while preserving historical rationales", () => {
    const current = {
      ...first, proposal: { ...first.proposal, reason: null, conditions: null },
    };
    const equipment = documentEquipment({ ...results, claims: [current, second] }, registry).get("tx")!;
    expect(equipment.observations[0].rationale).toBeNull();
    expect(equipment.observations[0].condition).toBeNull();
    expect(equipment.observations[1].rationale).toBe(second.proposal.reason);
    expect(equipment.observations[1].condition).toBe("Alternate duty");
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

describe("equipment card summaries", () => {
  const subject = (ordinal: number, equipment_type: string, fields: Partial<ExtractionSubject> = {}) => ({
    ...makeSubject(`equipment-${ordinal}`, "", [1, 2]), ordinal, equipment_type, tag: null, ...fields,
  });
  const claim = (owner: ExtractionSubject, attribute: string, value: ExtractionClaim["canonical_value"], unit: string | null = null,
    conditions: string | null = null, changes: Partial<ExtractionClaim> = {}): ExtractionClaim => ({
    ...first, work_unit_id: `${owner.occurrence_id}:${attribute}`,
    canonical_value: value, canonical_unit: unit,
    members: [{ ...member, occurrence_id: owner.occurrence_id }],
    proposal: { ...first.proposal, attribute, value, unit, conditions, origin: value == null ? "UNRESOLVED" : "EXTRACTED" },
    ...changes,
  });

  it("uses supplied names and stable context without inventing equipment tags", () => {
    const tagged = subject(1, "LV_BREAKER", { tag: "CB-01", position: "Circuit 1 — Fire Pump Breaker" });
    const named = subject(2, "LV_BREAKER", { position: "Circuit 3 — Fire Pump Breaker" });
    const left = subject(3, "LV_BREAKER", { position: "Circuit 9", parent_assembly: "Panel A" });
    const right = subject(4, "LV_BREAKER", { position: "Circuit 9", parent_assembly: "Panel B" });
    const unknown = subject(5, "LV_BREAKER");
    const positionOnly = subject(6, "LV_BREAKER", { position: "Circuit 3" });
    const equipment = documentEquipment({ ...results, inventory: [tagged, named, left, right, unknown, positionOnly], claims: [
      claim(tagged, "manufacturer", "Schneider"), claim(tagged, "model", "JD"), claim(tagged, "pole_count", "3"),
      claim(tagged, "trip_rating", "200", "A"), claim(named, "trip_rating", "400", "A"), claim(named, "pole_count", "3"),
      claim(right, "model", "JD"), claim(right, "trip_rating", "200", "A"), claim(right, "pole_count", "3"),
      claim(positionOnly, "pole_count", "3"),
    ] });
    expect([...equipment.values()].map(({ group }) => [group.label, group.tag])).toEqual([
      ["CB-01", "CB-01"], ["Fire Pump Breaker", null], ["Circuit 9 · Panel A", null], ["Circuit 9 · Panel B", null],
      ["Lv breaker 5", null], ["Circuit 3", null],
    ]);
    expect([...equipment.values()].map(({ summary }) => summary)).toEqual([
      ["JD", "200 A", "3P"], ["Circuit 3", "400 A", "3P"], [], ["JD", "200 A", "3P"], [], ["3P"],
    ]);
    const match = filterDocumentEquipment(equipment, { search: "Panel B", kind: "EQUIPMENT" }, 2).get(right.occurrence_id);
    expect(match?.group.label).toBe("Circuit 9 · Panel B");
    expect(match?.observations).toEqual([]);
    expect(match?.summary).toEqual(["JD", "200 A", "3P"]);
  });

  it("summarizes independent engineering values and skips condition-dependent or competing ratings", () => {
    const generator = subject(1, "SYNCHRONOUS_GENERATOR");
    const transformer = subject(2, "TWO_WINDING_TRANSFORMER", { tag: "TX-01" });
    const bus = subject(3, "BUS", { tag: "Panel A" });
    const cable = subject(4, "CABLE", { position: "Feeder 7" });
    const motor = subject(5, "INDUCTION_MOTOR", { tag: "M-01" });
    const equipment = documentEquipment({ ...results, inventory: [generator, transformer, bus, cable, motor], claims: [
      claim(generator, "manufacturer", "Teksan"), claim(generator, "model", "TJUD800H"),
      claim(generator, "rated_apparent_power", "800", "kVA", "Standby"), claim(generator, "phase_count", "3"),
      claim(generator, "rated_voltage", "0.600", "kV", "Three-phase service"),
      claim(generator, "rated_voltage", "600", "V", "Line-to-line", { ordinal: 1 }),
      claim(transformer, "rated_apparent_power", "1500", "kVA"),
      claim(transformer, "primary_voltage", "13.8", "kV", "Wye"),
      claim(transformer, "primary_voltage", "24", "kV", "Delta", { ordinal: 1 }),
      claim(transformer, "secondary_voltage", "0.48", "kV"),
      claim(bus, "continuous_current_rating", "400", "A"), claim(bus, "nominal_voltage", null),
      claim(bus, "short_circuit_current_rating", "65", "kA", "At 480 V AC"),
      claim(cable, "conductor_size", "2/0 AWG"), claim(cable, "conductor_material", "COPPER"), claim(cable, "core_count_per_cable", "3"),
      claim(motor, "rated_active_power", "15", "kW", null, { members: [{ ...member, occurrence_id: motor.occurrence_id, effective_disposition: "withheld" }] }),
    ] });
    expect(equipment.get(generator.occurrence_id)?.group.label).toBe("Teksan TJUD800H");
    expect([...equipment.values()].map(({ summary }) => summary)).toEqual([
      ["600 V"],
      ["1500 kVA", "Secondary 480 V"],
      ["400 A"],
      ["2/0 AWG", "Copper", "3 cores"],
      [],
    ]);
  });

  it("summarizes the 800a MDB normalized ratings and preserves their original conditions in details", () => {
    const bus = subject(1, "BUS", { tag: "800a MDB" });
    const voltageCondition = "Three-phase, four-wire system; line-to-line voltage.";
    const interruptingCondition = "208Y/120 V, three-phase system; series rated with PG.";
    const equipment = documentEquipment({ ...results, inventory: [bus], claims: [
      claim(bus, "continuous_current_rating", "800", "A", "System ampacity."),
      claim(bus, "continuous_current_rating", "800.0", "A", "Physical bus rating.", { ordinal: 1 }),
      claim(bus, "nominal_voltage", "0.208", "kV", voltageCondition, {
        proposal: { ...first.proposal, attribute: "nominal_voltage", value: "0.2080", unit: "kV", conditions: voltageCondition },
      }),
      claim(bus, "phase_count", "3"),
      claim(bus, "short_circuit_current_rating", "30", "kA", interruptingCondition),
      claim(bus, "series_rating_applicable", true, null, "Series rated with PG."),
    ] }).get(bus.occurrence_id)!;
    expect(equipment.group.label).toBe("800a MDB");
    expect(equipment.summary).toEqual(["800 A", "208 V", "30 kA SCCR (Series Rated)"]);
    expect(equipment.observations.map(({ condition }) => condition)).toEqual(expect.arrayContaining([
      "System ampacity.", "Physical bus rating.", voltageCondition, interruptingCondition,
    ]));
  });

  it("requires consistent structured support before displaying a qualified BUS SCCR", () => {
    const bus = subject(1, "BUS", { tag: "MDB" });
    const rating = claim(bus, "short_circuit_current_rating", "30", "kA");
    const qualified = claim(bus, "short_circuit_current_rating", "30", "kA", "Series rated with PG.", { ordinal: 1 });
    const series = claim(bus, "series_rating_applicable", true);
    const nonSeries = claim(bus, "series_rating_applicable", false, null, null, { ordinal: 1 });
    const withheld = { ...series, members: [{ ...series.members[0], effective_disposition: "withheld" }] };
    const conflictingRating = claim(bus, "short_circuit_current_rating", "65", "kA", null, { ordinal: 2 });
    const summary = (claims: ExtractionClaim[]) =>
      documentEquipment({ ...results, inventory: [bus], claims }).get(bus.occurrence_id)?.summary;

    expect(summary([rating])).toEqual(["30 kA SCCR"]);
    expect(summary([rating, nonSeries])).toEqual(["30 kA SCCR"]);
    expect(summary([qualified])).toEqual([]);
    expect(summary([rating, qualified, nonSeries])).toEqual([]);
    expect(summary([qualified, withheld])).toEqual([]);
    expect(summary([qualified, series, nonSeries])).toEqual([]);
    expect(summary([qualified, series, conflictingRating])).toEqual([]);
  });

  it("uses canonical units and omits incompatible or conflicting quantities", () => {
    const generator = subject(1, "SYNCHRONOUS_GENERATOR", { tag: "G-1" });
    const breaker = subject(2, "HV_BREAKER", { tag: "CB-2" });
    const cable = subject(3, "CABLE", { tag: "C-1" });
    const equipment = documentEquipment({ ...results, inventory: [generator, breaker, cable], claims: [
      claim(generator, "rated_apparent_power", "800", "kVA", null, {
        proposal: { ...first.proposal, attribute: "rated_apparent_power", value: "0.8", unit: "MVA", conditions: null },
      }),
      claim(generator, "rated_voltage", "13.8", "kV"),
      claim(generator, "rated_voltage", "13800", "V", null, { ordinal: 1 }),
      claim(generator, "rated_power_factor", "0.8"),
      claim(breaker, "rated_voltage", "0.208", "kV"),
      claim(breaker, "rated_voltage", "208", "A", null, { ordinal: 1 }),
      claim(cable, "conductor_size", "2/0 AWG"),
      claim(cable, "conductor_material", "COPPER"),
      claim(cable, "conductor_material", null, null, null, { ordinal: 1 }),
    ] });
    expect([...equipment.values()].map(({ summary }) => summary)).toEqual([["13.8 kV", "800 kVA", "0.8 PF"], [], ["2/0 AWG"]]);
  });
});
