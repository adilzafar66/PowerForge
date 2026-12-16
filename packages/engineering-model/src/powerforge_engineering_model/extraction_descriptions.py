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

EQUIPMENT_EXTRACTION_GUIDANCE_VERSION = "equipment-extraction-guidance-v4"
ATTRIBUTE_NOTES_VERSION = "registry-attribute-notes-v4"

EQUIPMENT_EXTRACTION_GUIDANCE = MappingProxyType(
    {
        EquipmentType.UTILITY_SOURCE: (
            "Associate fault currents, X/R ratios and sequence impedances with the same "
            "utility supply point, voltage basis and operating scenario. Keep maximum and "
            "minimum fault conditions distinct. Derive equivalent impedance quantities only "
            "when the required network relationships, reference bases and input quantities are "
            "established."
        ),
        EquipmentType.SYNCHRONOUS_GENERATOR: (
            "Associate electrical ratings, reactance reference bases, winding configurations "
            "and test conditions with their respective rating columns. Do not combine values "
            "from incompatible configurations or operating conditions. When rated speed is not "
            "stated, it may be calculated using n = 120f/P when the rated electrical frequency "
            "and magnetic pole count of the synchronous machine are established."
        ),
        EquipmentType.TWO_WINDING_TRANSFORMER: (
            "Associate winding voltages, connections, grounding arrangements, tap positions, "
            "apparent-power ratings and impedance bases with the applicable transformer "
            "configuration. Use compatible winding and rating bases for calculations. When "
            "calculating an inrush current multiplier, use the rated current corresponding to "
            "the applicable winding and rating, preserving the stated peak or RMS convention."
        ),
        EquipmentType.BUS: (
            "Distinguish assembly-level ratings and construction details from those of "
            "individual compartments and installed devices. Do not transfer device ratings to "
            "the assembly or vice versa without established applicability. Interpret electrode "
            "configuration, electrode gap, enclosure dimensions and protective-device "
            "isolation for the same applicable arcing location. Bus bracing alone does not "
            "establish a timed withstand rating."
        ),
        EquipmentType.LV_BREAKER: (
            "Interpret breaker schedules, model-specific rating tables and trip-unit "
            "information together. Associate ratings and characteristics with the applicable "
            "breaker model and configuration. Distinguish breaker frame ratings from trip "
            "ratings. Where a reported current rating is not explicitly identified as either, "
            "use the equipment configuration, source context and established model-specific "
            "knowledge to determine its engineering role. A manufacturer's table of available "
            "ratings or configurations does not independently establish the supplied configuration."
        ),
        EquipmentType.CABLE: (
            "Interpret cable construction, conductor count, phase arrangement and parallel "
            "sets together. Distinguish individual cable characteristics from those of the "
            "complete installed circuit. Associate ampacity and sequence impedance with the "
            "applicable cable arrangement and installation conditions. Do not substitute "
            "cumulative conductor length or combined parallel-circuit impedance for individual "
            "route length or single-set impedance."
        ),
        EquipmentType.CT: (
            "Interpret current ratios, secondary taps, core designations, accuracy classes and "
            "rated burdens together. Associate each rating with its applicable core and ratio "
            "or tap configuration. Do not combine ratings from different cores or "
            "configurations or assume that an available ratio is the selected ratio."
        ),
        EquipmentType.INDUCTION_MOTOR: (
            "Associate shaft output power, terminal voltage, current, efficiency, power factor "
            "and speed with the same rated operating condition and winding configuration. Use "
            "the applicable electrical and mechanical power relationships for supported "
            "calculations. Distinguish synchronous speed from rated shaft speed and account "
            "for slip. Keep rated, starting, locked-rotor and overload conditions distinct."
        ),
        EquipmentType.VFD: (
            "Interpret ratings in the context of the applicable drive model, supply voltage, "
            "duty class and configuration. Distinguish line-side, converter output and bypass "
            "operating paths. Do not combine normal-duty and heavy-duty rating columns or "
            "attribute bypass-fed fault current to the power converter."
        ),
        EquipmentType.UPS: (
            "Interpret UPS ratings according to the normal input, inverter output, static "
            "bypass and applicable operating mode. Use equipment-specific diagrams to "
            "distinguish internal static bypass from external maintenance bypass arrangements. "
            "Distinguish individual UPS module ratings from complete parallel-system ratings. "
            "Associate fault-current magnitudes, durations and protection operating times with "
            "the applicable electrical path and fault condition."
        ),
    }
)
