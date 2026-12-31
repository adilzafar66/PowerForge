import type { EquipmentDefinition, Registry } from "@/lib/engineering-model";
import type { Candidate, EvidenceFilters, EvidenceGroup } from "@/lib/extraction";
import { claimKey, type ClaimMember, type DocumentAdmission, type DocumentResults, type ExtractionClaim, type ExtractionSubject } from "@/lib/document-extraction";

type PageCandidate = Extract<Candidate, { kind: "ATTRIBUTE" }>;
type DisplayValue = { value: ExtractionClaim["canonical_value"]; unit: string | null; value_type?: string };
export type TextLocation = { id: string; page: number; anchor: string; input?: string };

export type BrowserAttribute = Pick<PageCandidate,
  "kind" | "id" | "attribute_key" | "attribute_display_name" | "condition" | "normalization" | "rationale"
> & Partial<Pick<PageCandidate,
  "page_id" | "evidence_ids" | "source" | "source_support" | "disposition" | "review_reasons" |
  "proposed_owners" | "support_trace" | "locator_count" | "locator_overflow"
>> & {
  origin: PageCandidate["origin"] | "UNRESOLVED";
  owner_mode: PageCandidate["owner_mode"] | "GROUP";
  proposal: DisplayValue | null;
  canonical_value: DisplayValue | null;
  inputs: (DisplayValue & { name: string; origin?: PageCandidate["origin"]; uncertain?: boolean })[];
  document?: { claim: ExtractionClaim; member: ClaimMember; locations: TextLocation[] };
};

export type DocumentEquipment = {
  group: EvidenceGroup;
  subject: ExtractionSubject;
  equipmentName: string;
  observations: BrowserAttribute[];
  summary: string[];
  locations: TextLocation[];
  availability: { disposition: "held" | "excluded"; label: string; reason: string; tone: "yellow" | "gray" } | null;
  extractionOutcome: "completed" | "partial" | "invalid" | null;
  unitPages: number[];
};

const title = (key: string) => key.toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase());
const numberOrder = (a: number, b: number) => a - b;
const displayValue = (value: DisplayValue | null) => value && [value.value, value.unit].filter((part) => part != null).join(" ");

const availabilityReasons: Record<string, string> = {
  reference_scope: "This equipment was identified for reference only.",
  auxiliary_scope: "This equipment was identified as auxiliary equipment and excluded from attribute extraction.",
  unresolved_supply: "Attribute extraction was skipped because the equipment’s supply scope could not be established.",
  unresolved_equipment_type: "Attribute extraction was skipped because the equipment type could not be established.",
  context_only: "This equipment was identified for context only.",
  no_usable_sources: "Attribute extraction was skipped because no usable source pages were associated with this equipment.",
  missing_group_quantity: "Attribute extraction was skipped because the group quantity could not be established.",
  source_blocks_unavailable: "Attribute extraction could not proceed because one or more associated source pages are unavailable.",
  image_count_capacity: "Attribute extraction could not proceed because the associated pages exceed the request image limit.",
  image_pixel_capacity: "Attribute extraction could not proceed because an associated image exceeds the request size limit.",
  encoded_body_capacity: "Attribute extraction could not proceed because the associated source exceeds the request size limit.",
};
const engineeringHolds = new Set(["unresolved_supply", "unresolved_equipment_type", "no_usable_sources", "missing_group_quantity"]);

const cardFields: Readonly<Record<string, readonly string[]>> = {
  UTILITY_SOURCE: ["nominal_voltage", "three_phase_fault_current", "slg_fault_current"],
  SYNCHRONOUS_GENERATOR: ["rated_voltage", "rated_apparent_power", "rated_power_factor"],
  TWO_WINDING_TRANSFORMER: ["rated_apparent_power", "primary_voltage", "secondary_voltage"],
  BUS: ["continuous_current_rating", "nominal_voltage", "short_circuit_current_rating"],
  LV_BREAKER: ["model", "trip_rating", "pole_count"],
  HV_BREAKER: ["model", "continuous_current_rating", "rated_voltage"],
  RECLOSER: ["model", "continuous_current_rating", "rated_voltage"],
  OVERCURRENT_RELAY: ["model", "nominal_current_input", "firmware_version"],
  FUSE: ["model", "current_rating", "fuse_class"],
  SINGLE_THROW_SWITCH: ["continuous_current_rating", "rated_voltage", "short_circuit_current_rating"],
  DOUBLE_THROW_SWITCH: ["continuous_current_rating", "rated_voltage", "pole_count"],
  CABLE: ["conductor_size", "conductor_material", "core_count_per_cable"],
  CT: ["primary_current", "secondary_current", "accuracy_class"],
  INDUCTION_MOTOR: ["rated_active_power", "rated_voltage", "full_load_current"],
  STATIC_LOAD: ["rated_active_power", "rated_voltage", "phase_count"],
  LUMPED_LOAD: ["rated_active_power", "rated_voltage", "phase_count"],
  CAPACITOR: ["rated_reactive_power", "rated_voltage", "phase_count"],
  REACTOR: ["reactor_type", "continuous_current_rating", "rated_voltage"],
  VFD: ["rated_active_power", "rated_input_voltage", "rated_output_voltage"],
  UPS: ["rated_output_apparent_power", "rated_output_voltage", "rated_input_voltage"],
};

const cardPrefixes: Readonly<Record<string, string>> = {
  primary_voltage: "Primary", secondary_voltage: "Secondary",
  primary_current: "Primary", secondary_current: "Secondary",
  rated_input_voltage: "Input", rated_output_voltage: "Output",
  three_phase_fault_current: "3Φ fault", slg_fault_current: "SLG fault", short_circuit_current_rating: "Short-circuit",
  fuse_class: "Class", accuracy_class: "Class", firmware_version: "Firmware",
};

// Duty, protection and fault ratings can depend on operating conditions or upstream equipment.
const conditionSensitiveRatings = new Set([
  "rated_active_power", "rated_apparent_power", "rated_output_apparent_power", "rated_reactive_power",
  "full_load_current", "trip_rating", "three_phase_fault_current", "slg_fault_current", "short_circuit_current_rating",
]);

function cardAttribute(observations: BrowserAttribute[], key: string, hasDisplayQualifier = false) {
  const values = observations.filter((item) => item.attribute_key === key);
  const [first] = values;
  if (!first?.canonical_value || values.some((item) => !item.canonical_value || item.normalization !== "NORMALIZED" || item.origin === "UNRESOLVED"
    || item.document?.member.effective_disposition === "withheld" || item.document?.member.effective_disposition === "unresolved"
    || !!item.document?.member.reviewed_correction)) return null;
  if (conditionSensitiveRatings.has(key) && !hasDisplayQualifier && values.every((item) => item.condition?.trim())) return null;

  const canonical = cardValue(first.canonical_value);
  if (!canonical || values.some((item) => cardValue(item.canonical_value) !== canonical)) return null;
  return canonical;
}

function busSccr(observations: BrowserAttribute[]) {
  const seriesClaims = observations.filter((item) => item.attribute_key === "series_rating_applicable");
  const series = cardAttribute(seriesClaims, "series_rating_applicable");
  if (seriesClaims.length && (!series || seriesClaims.some((item) =>
    typeof item.canonical_value?.value !== "boolean" || item.canonical_value.unit !== null))) return null;

  const seriesRated = series === "true";
  // A duplicate without conditions must not hide a qualification on a BUS SCCR.
  if (!seriesRated && observations.some((item) => item.attribute_key === "short_circuit_current_rating" && item.condition?.trim())) return null;
  const rating = cardAttribute(observations, "short_circuit_current_rating", seriesRated);
  return rating ? `${rating} SCCR${seriesRated ? " (Series Rated)" : ""}` : null;
}

function cardValue(value: DisplayValue | null) {
  if (!value?.unit) return displayValue(value)?.trim() || null;
  const decimal = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value.value));
  if (!decimal) return null;
  const [, sign, integer, decimals = ""] = decimal;
  let whole = integer.replace(/^0+(?=\d)/, "");
  let fraction = decimals;
  let unit = value.unit;
  // Shift the decimal exactly so equivalent V and kV claims compare identically.
  if (unit === "kV" && whole === "0") {
    whole = fraction.slice(0, 3).padEnd(3, "0").replace(/^0+(?=\d)/, "");
    fraction = fraction.slice(3);
    unit = "V";
  } else if (unit === "V" && whole.length > 3) {
    fraction = whole.slice(-3) + fraction;
    whole = whole.slice(0, -3);
    unit = "kV";
  }
  fraction = fraction.replace(/0+$/, "");
  return `${whole === "0" && !fraction ? "" : sign}${whole}${fraction ? `.${fraction}` : ""} ${unit}`;
}

const fold = (value: string) => value.trim().toLowerCase();
const containsText = (text: string, value: string) => ` ${fold(text)} `.includes(` ${fold(value)} `);

function cardName(row: DocumentEquipment) {
  const position = row.subject.position?.trim() || null;
  // Recognition has no name field. Use the supplied designation when it explicitly pairs a location with a name.
  const namedPosition = position?.match(/^((?:circuits?|positions?|bays?|slots?)\s+[\w./#-]+)(?::\s*|\s+[–—-]\s+)(.+)$/i);
  const model = cardAttribute(row.observations, "model") ?? cardAttribute(row.observations, "catalog_number");
  const manufacturer = cardAttribute(row.observations, "manufacturer");
  const separateManufacturer = manufacturer && model && containsText(model, manufacturer) ? null : manufacturer;
  const makeAndModel = (label: string) => [separateManufacturer, model].flatMap((part) =>
    part && !containsText(label, part) ? [part] : []).join(" ");
  const tag = row.subject.tag?.trim();
  const name = tag || namedPosition?.[2] || position || (model && makeAndModel(""))
    || `${row.equipmentName} ${row.subject.ordinal}`;
  return { name, position: namedPosition?.[1] ?? position, namedPosition: !tag && !!namedPosition, model, makeAndModel };
}

function addCardSummaries(equipment: Map<string, DocumentEquipment>) {
  const rows = [...equipment.values()].map((row) => ({ row, ...cardName(row) }));
  const repeated = (names: string[]) => {
    const counts = new Map<string, number>();
    for (const name of names) counts.set(fold(name), (counts.get(fold(name)) ?? 0) + 1);
    return counts;
  };
  const names = repeated(rows.map(({ name }) => name));
  for (const item of rows) {
    if (names.get(fold(item.name)) === 1) continue;
    const context = [item.row.subject.parent_assembly?.trim(), item.position].filter((value): value is string =>
      !!value && !containsText(item.name, value));
    if (context.length) item.name += ` · ${[...new Set(context)].join(" · ")}`;
  }
  const contextualNames = repeated(rows.map(({ name }) => name));
  for (const { row, name, position, namedPosition, model, makeAndModel } of rows) {
    const type = row.subject.equipment_type;
    const breaker = type === "LV_BREAKER" || type === "HV_BREAKER";
    row.group.label = contextualNames.get(fold(name)) === 1 ? name : `${name} · ${row.subject.ordinal}`;
    const summary = namedPosition && position && !containsText(row.group.label, position) ? [position] : [];
    for (const key of cardFields[type] ?? []) {
      const busRating = row.subject.equipment_type === "BUS" && key === "short_circuit_current_rating";
      const fact = key === "model" ? model : busRating ? busSccr(row.observations) : cardAttribute(row.observations, key);
      if (!fact || (key === "model" && containsText(row.group.label, fact))) continue;
      const prefix = busRating ? undefined : cardPrefixes[key];
      const value = key === "model" && !breaker ? makeAndModel(row.group.label)
        : key === "pole_count" ? `${fact}P`
        : key === "phase_count" ? `${fact}Φ`
        : key === "rated_power_factor" ? `${fact} PF`
        : key === "conductor_material" || key === "reactor_type" ? title(fact)
        : key === "core_count_per_cable" ? `${fact} ${fact === "1" ? "core" : "cores"}`
        : prefix && !containsText(fact, prefix) ? `${prefix} ${fact}` : fact;
      if (!value || containsText(row.group.label, value)) continue;
      if (!summary.includes(value)) summary.push(value);
      if (summary.length === 3) break;
    }
    row.summary = summary;
  }
}

function browserAttribute(
  claim: ExtractionClaim, member: ClaimMember, subject: ExtractionSubject, definition?: EquipmentDefinition,
): BrowserAttribute {
  const { proposal } = claim;
  return {
    id: claimKey(claim),
    kind: "ATTRIBUTE",
    attribute_key: proposal.attribute,
    attribute_display_name: definition?.attributes.find((attribute) => attribute.key === proposal.attribute)?.display_name ?? title(proposal.attribute),
    condition: proposal.conditions,
    origin: proposal.origin,
    owner_mode: subject.kind === "group" ? "GROUP" : claim.members.length > 1 ? "SHARED" : "INDIVIDUAL",
    normalization: claim.canonical_value == null ? "UNRESOLVED" : "NORMALIZED",
    rationale: proposal.reason,
    proposal: proposal.value == null ? null : { value: proposal.value, unit: proposal.unit },
    canonical_value: claim.canonical_value == null ? null : { value: claim.canonical_value, unit: claim.canonical_unit },
    inputs: proposal.inputs ?? [],
    document: {
      claim, member,
      locations: claim.citations.map((citation) => ({
        id: `citation:${citation.input_ordinal}:${citation.locator_ordinal}`,
        page: citation.page_number,
        anchor: citation.anchor,
        input: citation.input_ordinal > 0 ? proposal.inputs?.[citation.input_ordinal - 1]?.name : undefined,
      })),
    },
  };
}

export function documentEquipment(data: DocumentResults, registry?: Registry) {
  const definitions = new Map(registry?.equipment_types.map((definition) => [definition.key, definition]));
  const decisions = new Map(data.plan?.manifest.decisions.map((decision) => [decision.ordinal, decision]));
  const units = new Map(data.plan?.manifest.units.map((unit) => [unit.unit.unit_id, unit.pages]));
  const outcomes = new Map(data.admissions.flatMap((result) =>
    result.equipment_results?.map((owner) => [owner.unit_id, owner.status] as const) ?? []));
  const equipment = new Map<string, DocumentEquipment>();

  for (const subject of data.inventory) {
    const definition = definitions.get(subject.equipment_type);
    const equipmentName = definition?.display_name ?? title(subject.equipment_type);
    const decision = decisions.get(subject.ordinal);
    const disposition = decision?.disposition;
    const unitId = decision?.unit_id;
    equipment.set(subject.occurrence_id, {
      group: {
        group_id: subject.occurrence_id, kind: "EQUIPMENT", registry_type: subject.equipment_type,
        label: "",
        tag: subject.tag,
        page_numbers: [...new Set(subject.sources.map((source) => source.page))].sort(numberOrder),
        matching_attribute_count: 0, matching_candidate_count: 0, matching_identification_count: 1,
      },
      subject, equipmentName,
      observations: [],
      summary: [],
      locations: subject.sources.map((source, index) => ({
        id: `equipment:${index}`, page: source.page, anchor: source.description,
      })),
      availability: decision && (disposition === "held" || disposition === "excluded") ? {
        disposition,
        label: disposition === "excluded" ? "Excluded" : engineeringHolds.has(decision.reason) ? "Review required" : "Extraction blocked",
        reason: availabilityReasons[decision.reason] ?? "Attribute extraction was unavailable for this equipment. See Run Logs for details.",
        tone: disposition === "excluded" ? "gray" : "yellow",
      } : null,
      extractionOutcome: disposition === "routed" && unitId ? outcomes.get(unitId) ?? null : null,
      unitPages: (unitId ? units.get(unitId) : undefined) ?? [],
    });
  }

  for (const claim of data.claims) {
    for (const member of claim.members) {
      const row = equipment.get(member.occurrence_id);
      if (row) row.observations.push(browserAttribute(claim, member, row.subject, definitions.get(row.subject.equipment_type)));
    }
  }

  for (const row of equipment.values()) {
    const order = new Map(definitions.get(row.subject.equipment_type)?.attributes.map((a) => [a.key, a.display_order]));
    row.observations.sort((a, b) =>
      (order.get(a.attribute_key) ?? Infinity) - (order.get(b.attribute_key) ?? Infinity)
      || a.attribute_display_name.localeCompare(b.attribute_display_name));
  }
  addCardSummaries(equipment);
  return equipment;
}

const batchRowIssues = new Set([
  "unknown_or_invalid_equipment_id", "duplicate_equipment_id", "invalid_equipment_result", "missing_equipment_id",
]);

export function documentDiagnosticLocations(
  result: DocumentAdmission, plan: DocumentResults["plan"], equipment: ReadonlyMap<string, DocumentEquipment>,
) {
  const units = plan?.manifest.units ?? [];
  const batch = plan?.manifest.batches?.find((entry) => entry.unit_key === result.unit_key);
  const owners = new Map(batch?.unit_ids.map((id, index) => {
    const occurrence = units.find(({ unit }) => unit.unit_id === id)?.unit.member_ids[0];
    const admitted = result.equipment_results?.find((owner) => owner.unit_id === id);
    return [`E${index + 1}`, {
      name: occurrence ? equipment.get(occurrence)?.group.label : undefined,
      responseRow: admitted?.response_ordinal,
    }];
  }));
  return result.diagnostics.map((issue) => {
    if (!batch) {
      return [issue.ordinal != null ? `Entry ${issue.ordinal}` : null,
        issue.source_ordinal != null ? `Source ${issue.source_ordinal}` : null].filter(Boolean);
    }
    const owner = issue.equipment_id ? owners.get(issue.equipment_id) : undefined;
    const rowIssue = batchRowIssues.has(issue.code);
    const responseRow = rowIssue ? issue.ordinal : owner?.responseRow;
    return [
      owner?.name ?? (issue.equipment_id && responseRow == null ? "Batch member" : null),
      responseRow != null ? `Response row ${responseRow}` : null,
      !rowIssue && issue.ordinal != null ? `Assertion ${issue.ordinal}` : null,
    ].filter(Boolean);
  });
}

export function filterDocumentEquipment(equipment: ReadonlyMap<string, DocumentEquipment>, filters: EvidenceFilters, page?: number) {
  const matches = new Map<string, DocumentEquipment>();
  const search = filters.search?.toLowerCase();
  const contains = (values: unknown[]) => !search || values.some((value) =>
    value != null && String(value).toLowerCase().includes(search));
  const requiresAttribute = filters.kind === "ATTRIBUTE" || filters.normalization || filters.origin
    || filters.owner_mode || filters.review_only;

  for (const row of equipment.values()) {
    const group = row.group;
    if (filters.equipment_type && group.registry_type !== filters.equipment_type) continue;
    if (page != null && !group.page_numbers.includes(page)) continue;
    const identificationMatches = contains([group.label, row.equipmentName, row.subject.position, row.subject.parent_assembly]);
    const observations = filters.kind === "EQUIPMENT" ? [] : row.observations.filter((attribute) => {
      if (page != null && !attribute.document?.claim.citations.some((citation) =>
        citation.input_ordinal === 0 && citation.page_number === page)) return false;
      if (filters.normalization && attribute.normalization !== filters.normalization) return false;
      if (filters.origin && attribute.origin !== filters.origin) return false;
      if (filters.owner_mode && attribute.owner_mode !== filters.owner_mode) return false;
      if (filters.review_only && attribute.document?.member.effective_disposition === "supported") return false;
      return identificationMatches || contains([attribute.attribute_display_name, attribute.attribute_key,
        displayValue(attribute.proposal), displayValue(attribute.canonical_value), attribute.condition]);
    });
    if (!observations.length && (!identificationMatches || requiresAttribute)) continue;
    matches.set(group.group_id, {
      ...row, observations, group: {
        ...group,
        matching_attribute_count: observations.length,
        matching_candidate_count: observations.length + Number(identificationMatches),
        matching_identification_count: Number(identificationMatches),
      },
    });
  }
  return matches;
}
