"use client";

import { Select } from "@/components/ui/select";
import { DOCUMENT_TYPE_LABELS, type ClassificationDecision, type DocumentType } from "@/lib/documents";

const equipmentLabels: Record<string, string> = {
  UTILITY_SOURCE: "Utility source", SYNCHRONOUS_GENERATOR: "Generator",
  TWO_WINDING_TRANSFORMER: "Two-winding transformer", UPS: "UPS", VFD: "VFD",
  BUS: "Bus", "BUS/SWITCHGEAR": "Switchgear", "BUS/SWITCHBOARD": "Switchboard",
  "BUS/PANELBOARD": "Panelboard", "BUS/MCC": "Motor control centre",
  "BUS/JUNCTION_BOX": "Junction box", LV_BREAKER: "LV circuit breaker",
  HV_BREAKER: "MV/HV circuit breaker", RECLOSER: "Recloser",
  OVERCURRENT_RELAY: "Overcurrent relay", FUSE: "Fuse", SINGLE_THROW_SWITCH: "Single-throw switch",
  DOUBLE_THROW_SWITCH: "Double-throw switch", CT: "Current transformer", CABLE: "Cable",
  INDUCTION_MOTOR: "Induction motor", STATIC_LOAD: "Static load", LUMPED_LOAD: "Lumped load",
  CAPACITOR: "Capacitor", REACTOR: "Reactor", MIXED_EQUIPMENT: "Mixed equipment",
  OTHER_EQUIPMENT: "Other equipment", UNKNOWN: "Unknown", NOT_APPLICABLE: "Not applicable",
};

const types: DocumentType[] = [
  "SHOP_DRAWING", "TECHNICAL_DATASHEET", "PRODUCT_CATALOGUE", "NAMEPLATE",
  "EQUIPMENT_PHOTOGRAPH", "TEST_REPORT", "PROTECTION_SETTINGS", "EQUIPMENT_SCHEDULE",
  "PANEL_SCHEDULE", "CABLE_SCHEDULE", "LOAD_SCHEDULE", "BILL_OF_MATERIALS", "SINGLE_LINE_DIAGRAM",
  "ELECTRICAL_LAYOUT", "UTILITY_FAULT_DATA", "STUDY_REPORT", "MIXED_DOCUMENT", "OTHER", "UNKNOWN",
];

export const emptyClassification: ClassificationDecision = {
  document_type: "UNKNOWN", equipment: { general: "UNKNOWN" },
  equipment_scope: "UNKNOWN", equipment_tag: null,
};

const scopes = { SINGLE: "Single", MULTIPLE: "Multiple", UNKNOWN: "Unknown",
  NOT_APPLICABLE: "Not applicable" };

function equipmentKey(equipment: ClassificationDecision["equipment"]) {
  return equipment.general ?? [equipment.registry_type, equipment.subtype].filter(Boolean).join("/");
}

export function classificationLabels(value: ClassificationDecision) {
  return [DOCUMENT_TYPE_LABELS[value.document_type], equipmentLabels[equipmentKey(value.equipment)],
    scopes[value.equipment_scope], value.equipment_tag].filter(Boolean);
}

export function classificationFields(value: ClassificationDecision, onChange: (value: ClassificationDecision) => void, suffix = "") {
  const label = (name: string) => suffix ? `${name} for ${suffix}` : name;
  const fixed = value.document_type === "SINGLE_LINE_DIAGRAM";
  const inputClass = "min-w-0 w-full rounded-[var(--pf-radius-control)] border border-border bg-panel px-2 py-1.5 text-workspace-label text-ink";
  return [
    <Select key="type" aria-label={label("Document type")} value={value.document_type} onValueChange={(next) => {
      const document_type = next as DocumentType;
      onChange(document_type === "SINGLE_LINE_DIAGRAM"
        ? { ...emptyClassification, document_type, equipment: { general: "NOT_APPLICABLE" }, equipment_scope: "NOT_APPLICABLE" }
        : { ...value, document_type });
    }}>
      {types.map((key) => <option key={key} value={key}>{DOCUMENT_TYPE_LABELS[key]}</option>)}
    </Select>,
    <Select key="equipment" aria-label={label("Equipment classification")} disabled={fixed} value={equipmentKey(value.equipment)} onValueChange={(key) => {
      const [type, subtype] = key.split("/");
      const general = ["UNKNOWN", "NOT_APPLICABLE", "MIXED_EQUIPMENT", "OTHER_EQUIPMENT"].includes(type)
        ? type as ClassificationDecision["equipment"]["general"] : null;
      const equipment = general ? { general } : { registry_type: type, subtype: subtype as ClassificationDecision["equipment"]["subtype"] };
      const equipment_scope = general === "NOT_APPLICABLE" ? "NOT_APPLICABLE"
        : value.equipment_scope === "NOT_APPLICABLE" || (general === "MIXED_EQUIPMENT" && value.equipment_scope === "SINGLE")
          ? "UNKNOWN" : value.equipment_scope;
      onChange({ ...value, equipment, equipment_scope, equipment_tag: equipment_scope === "SINGLE" ? value.equipment_tag : null });
    }}>
      {Object.entries(equipmentLabels).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
    </Select>,
    <Select key="scope" aria-label={label("Equipment scope")} disabled={fixed} value={value.equipment_scope} onValueChange={(next) => {
      const equipment_scope = next as ClassificationDecision["equipment_scope"];
      const equipment = equipment_scope === "NOT_APPLICABLE" ? { general: "NOT_APPLICABLE" as const }
        : value.equipment.general === "NOT_APPLICABLE" ? { general: "UNKNOWN" as const } : value.equipment;
      onChange({ ...value, equipment, equipment_scope, equipment_tag: equipment_scope === "SINGLE" ? value.equipment_tag : null });
    }}>
      {Object.entries(scopes).map(([key, title]) => <option key={key} value={key} disabled={key === "SINGLE" && value.equipment.general === "MIXED_EQUIPMENT"}>{title}</option>)}
    </Select>,
    <input key="tag" aria-label={label("Equipment tag")} className={inputClass} maxLength={200} disabled={value.equipment_scope !== "SINGLE"}
      value={value.equipment_tag ?? ""} onChange={(event) => onChange({ ...value, equipment_tag: event.target.value || null })} />,
  ];
}
