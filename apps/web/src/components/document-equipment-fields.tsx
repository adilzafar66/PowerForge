"use client";

import { Select } from "@/components/ui/select";
import { type EquipmentMetadata } from "@/lib/documents";

const equipmentLabels: Record<string, string> = {
  UTILITY_SOURCE: "Utility source", SYNCHRONOUS_GENERATOR: "Synchronous Generator",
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

const scopes = { SINGLE: "Single", MULTIPLE: "Multiple", UNKNOWN: "Unknown",
  NOT_APPLICABLE: "Not applicable" };

function equipmentKey(equipment: EquipmentMetadata["equipment"]) {
  return equipment.general ?? [equipment.registry_type, equipment.subtype].filter(Boolean).join("/");
}

function permitsTag(equipment: EquipmentMetadata["equipment"], scope: EquipmentMetadata["equipment_scope"]) {
  return scope !== "NOT_APPLICABLE" && equipment.general !== "MIXED_EQUIPMENT" && equipment.general !== "NOT_APPLICABLE";
}

export function equipmentMetadataFields(value: EquipmentMetadata, onChange: (value: EquipmentMetadata) => void, disabled: boolean) {
  const inputClass = "min-w-0 w-full rounded-[var(--pf-radius-control)] border border-border bg-panel px-2 py-1.5 text-workspace-label text-ink";
  return [
    <Select key="equipment" aria-label={"Equipment category"} disabled={disabled} value={equipmentKey(value.equipment)} onValueChange={(key) => {
      const [type, subtype] = key.split("/");
      const general = ["UNKNOWN", "NOT_APPLICABLE", "MIXED_EQUIPMENT", "OTHER_EQUIPMENT"].includes(type)
        ? type as EquipmentMetadata["equipment"]["general"] : null;
      const equipment = general ? { general } : { registry_type: type, subtype: subtype as EquipmentMetadata["equipment"]["subtype"] };
      const equipment_scope = general === "NOT_APPLICABLE" ? "NOT_APPLICABLE"
        : value.equipment_scope === "NOT_APPLICABLE" || (general === "MIXED_EQUIPMENT" && value.equipment_scope === "SINGLE")
          ? "UNKNOWN" : value.equipment_scope;
      onChange({ ...value, equipment, equipment_scope, equipment_tag: permitsTag(equipment, equipment_scope) ? value.equipment_tag : null });
    }}>
      {Object.entries(equipmentLabels).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
    </Select>,
    <Select key="scope" aria-label={"Equipment scope"} disabled={disabled} value={value.equipment_scope} onValueChange={(next) => {
      const equipment_scope = next as EquipmentMetadata["equipment_scope"];
      const equipment = equipment_scope === "NOT_APPLICABLE" ? { general: "NOT_APPLICABLE" as const }
        : value.equipment.general === "NOT_APPLICABLE" ? { general: "UNKNOWN" as const } : value.equipment;
      onChange({ ...value, equipment, equipment_scope, equipment_tag: permitsTag(equipment, equipment_scope) ? value.equipment_tag : null });
    }}>
      {Object.entries(scopes).map(([key, title]) => <option key={key} value={key} disabled={key === "SINGLE" && value.equipment.general === "MIXED_EQUIPMENT"}>{title}</option>)}
    </Select>,
    <input key="tag" aria-label={"Equipment tag"} className={inputClass} maxLength={200} disabled={disabled || !permitsTag(value.equipment, value.equipment_scope)}
      value={value.equipment_tag ?? ""} onChange={(event) => onChange({ ...value, equipment_tag: event.target.value || null })} />,
  ];
}

export const emptyEquipmentMetadata: EquipmentMetadata = {
  equipment: { general: "UNKNOWN" }, equipment_scope: "UNKNOWN", equipment_tag: null,
};
