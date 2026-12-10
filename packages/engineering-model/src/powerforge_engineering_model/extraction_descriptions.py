"""Registry-owned classification guidance for Phase 6R prompt projections."""

from types import MappingProxyType

from powerforge_engineering_model.enums import EquipmentType

DESCRIPTION_VERSION = "equipment-descriptions-v5"
ATTRIBUTE_DESCRIPTION_VERSION = "attribute-descriptions-v1"

EQUIPMENT_DESCRIPTIONS = MappingProxyType(
    {
        EquipmentType.UTILITY_SOURCE: (
            "Utility electrical supply or equivalent external power system at a point of supply. "
            "Includes utility fault level information, available short-circuit data and equivalent "
            "system impedances, even when no physical equipment is identified. A service label or "
            "external source reference alone does not establish a utility source occurrence."
        ),
        EquipmentType.SYNCHRONOUS_GENERATOR: "Synchronous rotating machine supplying power.",
        EquipmentType.TWO_WINDING_TRANSFORMER: "Transformer with primary and secondary windings.",
        EquipmentType.BUS: (
            "Identified bus, switchboard, panel, or switchgear section. An enclosure with "
            "ratings or breakers does not by itself establish a bus assembly."
        ),
        EquipmentType.LV_BREAKER: (
            "Circuit breaker explicitly identified for low-voltage service. "
            "A multi-pole circuit breaker is one physical equipment occurrence, even when it "
            "occupies multiple circuit positions."
        ),
        EquipmentType.HV_BREAKER: "Circuit breaker identified for medium- or high-voltage service.",
        EquipmentType.RECLOSER: "Protective interrupter that opens and automatically recloses.",
        EquipmentType.OVERCURRENT_RELAY: "Relay sensing overcurrent and issuing a protective trip.",
        EquipmentType.FUSE: "Overcurrent protective device with a fusible element.",
        EquipmentType.SINGLE_THROW_SWITCH: "Switch with one available connected position per pole.",
        EquipmentType.DOUBLE_THROW_SWITCH: "Switch selecting between two connected positions.",
        EquipmentType.CABLE: "Electrical cable or cable run described by its construction.",
        EquipmentType.CT: "Current transformer for measurement or protection.",
        EquipmentType.INDUCTION_MOTOR: "AC induction motor delivering mechanical shaft power.",
        EquipmentType.STATIC_LOAD: "Individual non-rotating electrical load or equivalent.",
        EquipmentType.LUMPED_LOAD: "Aggregate representation of multiple loads at a common point.",
        EquipmentType.CAPACITOR: "Capacitor or capacitor bank used as power-system equipment.",
        EquipmentType.REACTOR: "Inductive reactor identified as power-system equipment.",
        EquipmentType.VFD: "Drive that varies electrical frequency to control an AC motor.",
        EquipmentType.UPS: "Uninterruptible power supply that maintains power during input loss.",
    }
)

EQUIPMENT_EXTRACTION_GUIDANCE_VERSION = "equipment-extraction-guidance-v2"
ATTRIBUTE_NOTES_VERSION = "registry-attribute-notes-v2"

EQUIPMENT_EXTRACTION_GUIDANCE = MappingProxyType(
    {
        EquipmentType.LV_BREAKER: (
            "Keep frame, sensor, rating-plug, trip and long-time pickup currents distinct. "
            "An unlabeled ampere rating may be meaningful even when its "
            "specific function is unclear. "
            "Distinguish breaker series, ordering identifier, trip-unit model and protection "
            "functions. A specific model can support an inference about trip technology or "
            "breaker class. An absent designation cannot establish either. Use UL or CSA "
            "references as product-standard evidence unless the source independently establishes "
            "the ANSI/IEC classification."
        ),
        EquipmentType.BUS: (
            "Associate assembly ratings and enclosure data with the bus assembly. Associate "
            "branch-device ratings with their respective devices. "
            "Distinguish SC/SCCR, interrupting "
            "capacity, bus bracing, peak withstand, and timed withstand. Bracing alone does not "
            "establish a timed rating."
        ),
        EquipmentType.SYNCHRONOUS_GENERATOR: (
            "Keep direct and quadrature axes, transient and subtransient quantities, and "
            "open-circuit and short-circuit time constants distinct. Use the row, heading, "
            "and reference base to distinguish machine-base reactances from values reported "
            "on another base. Preserve test conditions and distinguish armature resistance "
            "from other winding resistances."
        ),
        EquipmentType.TWO_WINDING_TRANSFORMER: (
            "Keep primary and secondary values, nominal and tap voltages, base and fan-cooled "
            "capacity, and positive- and zero-sequence impedance distinct. Use nameplate headings "
            "and winding context to associate each value with the correct winding or rating. "
            "Preserve paired secondary voltages and impedance ranges as reported. Use comparable "
            "winding and rating bases for derivations. Do not infer zero-sequence impedance "
            "from an ordinary nameplate impedance."
        ),
    }
)
