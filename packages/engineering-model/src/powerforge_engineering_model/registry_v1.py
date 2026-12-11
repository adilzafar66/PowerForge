"""Approved registry-v1 metadata, transcribed from the reference JSON.

No runtime reference-file loading or English condition parsing.
Changes require review against the independent snapshot test.
"""

from decimal import Decimal

from powerforge_engineering_model.definitions import (
    AttributeDefinition,
    EquipmentDefinition,
    NumericConstraints,
    NumericSourceRepresentation,
    RegistryDefinition,
    RequirementCondition,
    RequirementNotice,
    RequirementRule,
    UnitFamilyDefinition,
)
from powerforge_engineering_model.enums import (
    AttributeValueType,
    ConditionType,
    EquipmentType,
    RequirementRuleType,
)

# Allow either signed or magnitude values within the physical ratio envelope.
# The registry does not infer a sign convention from leading/lagging wording.
_POWER_FACTOR_RATIO = NumericConstraints(
    minimum=Decimal("-1"),
    maximum=Decimal("1"),
    source_representations=(NumericSourceRepresentation("%", Decimal("0.01")),),
)

REQUIREMENT_ROWS = (
    RequirementRule(
        equipment_type=EquipmentType.UTILITY_SOURCE,
        rule_id="UTILITY_FAULT_DATA",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready utility short-circuit source.",
        alternative="A",
        attributes=("three_phase_fault_current", "slg_fault_current", "three_phase_x_r", "slg_x_r"),
        engineering_rationale="Direct fault-current + X/R representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.UTILITY_SOURCE,
        rule_id="UTILITY_FAULT_DATA",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready utility short-circuit source.",
        alternative="B",
        attributes=(
            "positive_sequence_resistance",
            "positive_sequence_reactance",
            "zero_sequence_resistance",
            "zero_sequence_reactance",
        ),
        engineering_rationale="Sequence-impedance representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.SYNCHRONOUS_GENERATOR,
        rule_id="GEN_REACTANCE_BASE_POWER",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description=(
            "Per-unit reactances are stated on a base power different from rated_apparent_power."
        ),
        alternative=None,
        attributes=("reactance_base_power",),
        engineering_rationale=(
            "Needed to convert per-unit reactances to the canonical machine base."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="GEN_REACTANCE_BASE_POWER"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.SYNCHRONOUS_GENERATOR,
        rule_id="GEN_REACTANCE_BASE_VOLTAGE",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description=(
            "Per-unit reactances are stated on a base voltage different from rated_voltage."
        ),
        alternative=None,
        attributes=("reactance_base_voltage",),
        engineering_rationale=(
            "Needed to convert per-unit reactances to the canonical machine base."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="GEN_REACTANCE_BASE_VOLTAGE"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.SYNCHRONOUS_GENERATOR,
        rule_id="GEN_GROUNDING_RESISTANCE",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="grounding_configuration = RESISTANCE",
        alternative=None,
        attributes=("grounding_resistance",),
        engineering_rationale="Resistance-grounded neutral requires the grounding resistance.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="grounding_configuration",
            values=("RESISTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.SYNCHRONOUS_GENERATOR,
        rule_id="GEN_GROUNDING_REACTANCE",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="grounding_configuration = REACTANCE",
        alternative=None,
        attributes=("grounding_reactance",),
        engineering_rationale="Reactance-grounded neutral requires the grounding reactance.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="grounding_configuration",
            values=("REACTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.TWO_WINDING_TRANSFORMER,
        rule_id="XFMR_PRIMARY_GROUND_R",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="primary_grounding_configuration = RESISTANCE",
        alternative=None,
        attributes=("primary_grounding_resistance",),
        engineering_rationale="Primary neutral resistance is required when resistance grounded.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="primary_grounding_configuration",
            values=("RESISTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.TWO_WINDING_TRANSFORMER,
        rule_id="XFMR_PRIMARY_GROUND_X",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="primary_grounding_configuration = REACTANCE",
        alternative=None,
        attributes=("primary_grounding_reactance",),
        engineering_rationale="Primary neutral reactance is required when reactance grounded.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="primary_grounding_configuration",
            values=("REACTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.TWO_WINDING_TRANSFORMER,
        rule_id="XFMR_SECONDARY_GROUND_R",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="secondary_grounding_configuration = RESISTANCE",
        alternative=None,
        attributes=("secondary_grounding_resistance",),
        engineering_rationale="Secondary neutral resistance is required when resistance grounded.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="secondary_grounding_configuration",
            values=("RESISTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.TWO_WINDING_TRANSFORMER,
        rule_id="XFMR_SECONDARY_GROUND_X",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="secondary_grounding_configuration = REACTANCE",
        alternative=None,
        attributes=("secondary_grounding_reactance",),
        engineering_rationale="Secondary neutral reactance is required when reactance grounded.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS,
            attribute="secondary_grounding_configuration",
            values=("REACTANCE",),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.TWO_WINDING_TRANSFORMER,
        rule_id="XFMR_INRUSH_POINT",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="A single-point inrush representation is supplied.",
        alternative=None,
        attributes=("inrush_current_multiplier", "inrush_current_duration"),
        engineering_rationale=(
            "The multiplier and its duration describe one inrush point and should be supplied "
            "together."
        ),
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("inrush_current_multiplier", "inrush_current_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.BUS,
        rule_id="BUS_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.BUS,
        rule_id="BUS_SERIES_RATING_ISOLATION",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="series_rating_applicable = TRUE",
        alternative=None,
        attributes=("main_protective_device_isolated",),
        engineering_rationale=(
            "Series-rated equipment evaluation needs the upstream/main protective-device "
            "relationship."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="series_rating_applicable", values=(True,)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.LV_BREAKER,
        rule_id="LV_BREAKER_THERMAL_TRIP",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="trip_unit_type = THERMAL_MAGNETIC",
        alternative=None,
        attributes=("trip_rating",),
        engineering_rationale=(
            "Thermal-magnetic breakers use the fixed trip rating as the long-time current basis."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="trip_unit_type", values=("THERMAL_MAGNETIC",)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.LV_BREAKER,
        rule_id="LV_BREAKER_ELECTRONIC_TRIP",
        rule_type=RequirementRuleType.ALL_OF,
        condition_description="trip_unit_type = ELECTRONIC",
        alternative=None,
        attributes=("sensor_rating", "long_time_pickup", "trip_unit_model"),
        engineering_rationale=(
            "Electronic-trip modeling needs the sensor basis, long-time pickup, and trip-unit "
            "model. rating_plug remains conditional on designs that use one."
        ),
        implementation_note=(
            "For ALL_OF: every listed attribute is required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="trip_unit_type", values=("ELECTRONIC",)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.HV_BREAKER,
        rule_id="HV_BREAKER_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.RECLOSER,
        rule_id="RECLOSER_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.SINGLE_THROW_SWITCH,
        rule_id="SWITCH_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.DOUBLE_THROW_SWITCH,
        rule_id="DTS_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.DOUBLE_THROW_SWITCH,
        rule_id="DTS_WITHSTAND_CLOSING_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either withstand-closing field is supplied.",
        alternative=None,
        attributes=("withstand_closing_current_rating", "withstand_closing_duration"),
        engineering_rationale=(
            "Withstand/closing current must be associated with its applicable duration."
        ),
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("withstand_closing_current_rating", "withstand_closing_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.CABLE,
        rule_id="CABLE_ELECTRICAL_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready cable model, in addition to length.",
        alternative="A",
        attributes=(
            "conductor_material",
            "conductor_size",
            "core_count_per_cable",
            "parallel_run_count",
        ),
        engineering_rationale=(
            "Physical-construction representation from which impedance can be calculated/selected."
        ),
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.CABLE,
        rule_id="CABLE_ELECTRICAL_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready cable model, in addition to length.",
        alternative="B",
        attributes=(
            "positive_sequence_resistance",
            "positive_sequence_reactance",
            "zero_sequence_resistance",
            "zero_sequence_reactance",
        ),
        engineering_rationale="Direct sequence-impedance representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.INDUCTION_MOTOR,
        rule_id="MOTOR_APPARENT_POWER_BASIS",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description=(
            "Apparent-power base is needed and is not otherwise imported/derived."
        ),
        alternative="A",
        attributes=("full_load_current",),
        engineering_rationale="Voltage + full-load current can establish the apparent-power base.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="MOTOR_APPARENT_POWER_BASIS"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.INDUCTION_MOTOR,
        rule_id="MOTOR_APPARENT_POWER_BASIS",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description=(
            "Apparent-power base is needed and is not otherwise imported/derived."
        ),
        alternative="B",
        attributes=("efficiency", "power_factor"),
        engineering_rationale=(
            "Rated active power + efficiency + power factor can establish the apparent-power base."
        ),
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="MOTOR_APPARENT_POWER_BASIS"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.STATIC_LOAD,
        rule_id="STATIC_LOAD_POWER_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready static load.",
        alternative="A",
        attributes=("rated_apparent_power", "power_factor"),
        engineering_rationale="Apparent-power + PF representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.STATIC_LOAD,
        rule_id="STATIC_LOAD_POWER_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always for a study-ready static load.",
        alternative="B",
        attributes=("rated_active_power", "rated_reactive_power"),
        engineering_rationale="Active/reactive-power representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.LUMPED_LOAD,
        rule_id="LUMPED_LOAD_POWER_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always, in addition to the required rated_active_power.",
        alternative="A",
        attributes=("rated_apparent_power",),
        engineering_rationale="Rated active + apparent power determines PF/reactive power.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.LUMPED_LOAD,
        rule_id="LUMPED_LOAD_POWER_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Always, in addition to the required rated_active_power.",
        alternative="B",
        attributes=("power_factor",),
        engineering_rationale="Rated active power + PF determines apparent/reactive power.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(ConditionType.ALWAYS),
    ),
    RequirementRule(
        equipment_type=EquipmentType.CAPACITOR,
        rule_id="CAPACITOR_WYE_GROUNDING",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="connection_type = WYE",
        alternative=None,
        attributes=("neutral_grounding_type",),
        engineering_rationale=(
            "A wye-connected bank must identify whether the neutral is solidly grounded, "
            "ungrounded, or otherwise not grounded."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="connection_type", values=("WYE",)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_SHUNT_RATING",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="reactor_type = SHUNT",
        alternative=None,
        attributes=("rated_reactive_power",),
        engineering_rationale=(
            "Shunt reactors are conventionally specified by reactive-power rating at rated voltage."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="reactor_type", values=("SHUNT",)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_SERIES_IMPEDANCE",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="reactor_type IN {SERIES, CURRENT_LIMITING, FILTER}",
        alternative="A",
        attributes=("positive_sequence_impedance",),
        engineering_rationale="Direct impedance representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_IN,
            attribute="reactor_type",
            values=("SERIES", "CURRENT_LIMITING", "FILTER"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_SERIES_IMPEDANCE",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="reactor_type IN {SERIES, CURRENT_LIMITING, FILTER}",
        alternative="B",
        attributes=("rated_inductance",),
        engineering_rationale=(
            "Inductance representation; impedance is frequency-dependent and can be derived "
            "when frequency is known."
        ),
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_IN,
            attribute="reactor_type",
            values=("SERIES", "CURRENT_LIMITING", "FILTER"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_NEUTRAL_GROUNDING",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="reactor_type = NEUTRAL_GROUNDING",
        alternative=None,
        attributes=("neutral_grounding_impedance",),
        engineering_rationale="Neutral-grounding reactors are defined by the grounding impedance.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="reactor_type", values=("NEUTRAL_GROUNDING",)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_CONNECTION",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="reactor_type IN {SHUNT, FILTER}",
        alternative=None,
        attributes=("connection_type",),
        engineering_rationale="Connection affects network and zero-sequence behavior.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_IN, attribute="reactor_type", values=("SHUNT", "FILTER")
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.REACTOR,
        rule_id="REACTOR_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either short-time withstand field is supplied.",
        alternative=None,
        attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        engineering_rationale="A short-time current rating is meaningful only with its duration.",
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=("short_time_withstand_current", "short_time_withstand_duration"),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.VFD,
        rule_id="VFD_OUTPUT_FAULT_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Output-side VFD short-circuit contribution is explicitly modeled.",
        alternative="A",
        attributes=("output_short_circuit_current",),
        engineering_rationale="Direct output fault-current representation.",
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="VFD_OUTPUT_FAULT_DEFINITION"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.VFD,
        rule_id="VFD_OUTPUT_FAULT_DEFINITION",
        rule_type=RequirementRuleType.ANY_OF,
        condition_description="Output-side VFD short-circuit contribution is explicitly modeled.",
        alternative="B",
        attributes=("output_short_circuit_current_multiplier",),
        engineering_rationale=(
            "Multiplier representation when vendor data is expressed relative to rated output "
            "current."
        ),
        implementation_note="For ANY_OF: one complete alternative must be satisfied.",
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="VFD_OUTPUT_FAULT_DEFINITION"
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.UPS,
        rule_id="UPS_STATIC_BYPASS_INPUT",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description="static_bypass_available = TRUE",
        alternative=None,
        attributes=("separate_bypass_input",),
        engineering_rationale=(
            "Defines whether the bypass shares the rectifier input or has a separate source."
        ),
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="static_bypass_available", values=(True,)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.UPS,
        rule_id="UPS_STATIC_BYPASS_RATING",
        rule_type=RequirementRuleType.ALL_OF,
        condition_description="static_bypass_available = TRUE",
        alternative=None,
        attributes=("rated_bypass_current", "bypass_short_circuit_current_rating"),
        engineering_rationale=(
            "Bypass-mode load capacity and short-circuit withstand/rating are needed when the "
            "bypass path exists."
        ),
        implementation_note=(
            "For ALL_OF: every listed attribute is required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.ATTRIBUTE_EQUALS, attribute="static_bypass_available", values=(True,)
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.UPS,
        rule_id="UPS_BYPASS_SHORT_TIME_PAIR",
        rule_type=RequirementRuleType.ALL_OR_NONE,
        condition_description="Either bypass short-time withstand field is supplied.",
        alternative=None,
        attributes=("bypass_short_time_withstand_current", "bypass_short_time_withstand_duration"),
        engineering_rationale=(
            "A bypass short-time current rating is meaningful only with its duration."
        ),
        implementation_note=(
            "For ALL_OR_NONE: if any listed attribute is supplied, all listed attributes must "
            "be supplied."
        ),
        condition=RequirementCondition(
            ConditionType.ANY_PRESENT,
            attributes=(
                "bypass_short_time_withstand_current",
                "bypass_short_time_withstand_duration",
            ),
        ),
    ),
    RequirementRule(
        equipment_type=EquipmentType.UPS,
        rule_id="UPS_INVERTER_FAULT_CURRENT",
        rule_type=RequirementRuleType.REQUIRED_IF,
        condition_description=(
            "UPS inverter-mode short-circuit contribution is explicitly modeled and cannot be "
            "inferred from manufacturer/model data."
        ),
        alternative=None,
        attributes=("output_short_circuit_current",),
        engineering_rationale="Needed to represent current-limited inverter contribution.",
        implementation_note=(
            "For REQUIRED_IF: the listed attribute(s) become required when the condition is true."
        ),
        condition=RequirementCondition(
            ConditionType.EXTERNAL_CONTEXT, context_key="UPS_INVERTER_FAULT_CURRENT"
        ),
    ),
    RequirementNotice(
        equipment_type=EquipmentType.OVERCURRENT_RELAY,
        condition_description=(
            "No equipment-configuration conditional requirements identified in registry-v1."
        ),
        engineering_rationale="Individual Required? flags apply directly.",
        implementation_note=None,
    ),
    RequirementNotice(
        equipment_type=EquipmentType.FUSE,
        condition_description=(
            "No equipment-configuration conditional requirements identified in registry-v1."
        ),
        engineering_rationale="Individual Required? flags apply directly.",
        implementation_note=None,
    ),
    RequirementNotice(
        equipment_type=EquipmentType.CT,
        condition_description=(
            "No equipment-configuration conditional requirements identified in registry-v1."
        ),
        engineering_rationale="Individual Required? flags apply directly.",
        implementation_note=None,
    ),
)

UNIT_FAMILIES = (
    UnitFamilyDefinition(
        family="Voltage",
        default_unit="kV",
        supported_input_units=("V", "kV", "MV"),
        notes=(
            "Attribute definition owns the canonical storage unit; this is only the family default."
        ),
    ),
    UnitFamilyDefinition(
        family="Current",
        default_unit="A",
        supported_input_units=("A", "kA"),
        notes=(
            "Attribute definition owns the canonical storage unit; this is only the family default."
        ),
    ),
    UnitFamilyDefinition(
        family="Fault current",
        default_unit="kA",
        supported_input_units=("A", "kA"),
        notes=(
            "Attribute definition owns the canonical storage unit; this is only the family default."
        ),
    ),
    UnitFamilyDefinition(
        family="Apparent power",
        default_unit="kVA",
        supported_input_units=("VA", "kVA", "MVA"),
        notes="VA is valid as an attribute canonical unit (e.g. CT/relay burden).",
    ),
    UnitFamilyDefinition(
        family="Active power",
        default_unit="kW",
        supported_input_units=("W", "kW", "MW", "hp"),
        notes="hp conversion is allowed only where semantically appropriate.",
    ),
    UnitFamilyDefinition(
        family="Reactive power",
        default_unit="kvar",
        supported_input_units=("var", "kvar", "Mvar"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Resistance / Reactance / Impedance",
        default_unit="Ω",
        supported_input_units=("mΩ", "Ω", "kΩ"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Impedance per length",
        default_unit="Ω/km",
        supported_input_units=("Ω/m", "Ω/km", "Ω/1000 ft"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Length",
        default_unit="m",
        supported_input_units=("mm", "cm", "m", "km", "in", "ft"),
        notes="An attribute may canonically store mm (e.g. electrode gap/enclosure dimensions).",
    ),
    UnitFamilyDefinition(
        family="Time",
        default_unit="s",
        supported_input_units=("ms", "s"),
        notes="An attribute may canonically store ms (e.g. trip/output operating time).",
    ),
    UnitFamilyDefinition(
        family="Frequency",
        default_unit="Hz",
        supported_input_units=("Hz",),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Speed",
        default_unit="rpm",
        supported_input_units=("rpm",),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Capacitance",
        default_unit="µF",
        supported_input_units=("nF", "µF", "mF"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Inductance",
        default_unit="mH",
        supported_input_units=("µH", "mH", "H"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Percentage",
        default_unit="%",
        supported_input_units=("%",),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Temperature",
        default_unit="°C",
        supported_input_units=("°C", "°F"),
        notes=None,
    ),
    UnitFamilyDefinition(
        family="Per unit",
        default_unit="p.u.",
        supported_input_units=("p.u.",),
        notes=(
            "Dimensionless per-unit quantity; base quantities are carried separately when needed."
        ),
    ),
)

EQUIPMENT_DEFINITIONS = (
    EquipmentDefinition(
        key=EquipmentType.UTILITY_SOURCE,
        display_name="Utility Source",
        source_sheet="Utility Source",
        attributes=(
            AttributeDefinition(
                key="nominal_voltage",
                display_name="Nominal Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Nominal voltage at the utility supply point, line-to-line for three-phase "
                    "and split-phase supplies, or the applicable terminal voltage for other "
                    "single-phase supplies."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=("Number of electrical phases of the utility supply."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="fault_data_basis",
                display_name="Source Data Basis",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("FAULT_CURRENT", "SEQUENCE_IMPEDANCE", "BOTH"),
                notes=(
                    "Representation of the provided utility short-circuit data, regardless of "
                    "whether the data is sufficient for a complete short-circuit model."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="three_phase_fault_current",
                display_name="3-Phase Fault Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Available three-phase bolted-fault current at the utility supply point; "
                    "preserve the applicable operating condition and current basis."
                ),
                requirement_group="UTILITY_FAULT_DATA:A",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=3,
            ),
            AttributeDefinition(
                key="slg_fault_current",
                display_name="Line-to-Ground Fault Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Available single-line-to-ground (SLG/LG) bolted-fault current at the utility "
                    "supply point; preserve the applicable operating condition and current basis."
                ),
                requirement_group="UTILITY_FAULT_DATA:A",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=4,
            ),
            AttributeDefinition(
                key="three_phase_x_r",
                display_name="3-Phase X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Reactance-to-resistance ratio (X1/R1) associated with the three-phase bolted "
                    "fault or positive-sequence utility source impedance."
                ),
                requirement_group="UTILITY_FAULT_DATA:A",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=5,
            ),
            AttributeDefinition(
                key="slg_x_r",
                display_name="Single Line-to-Ground X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Reactance-to-resistance (X/R) ratio associated with the "
                    "single-line-to-ground bolted-fault equivalent."
                ),
                requirement_group="UTILITY_FAULT_DATA:A",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=6,
            ),
            AttributeDefinition(
                key="positive_sequence_resistance",
                display_name="Positive Sequence Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence resistance (R1) of the utility Thevenin equivalent at the "
                    "specified supply point."
                ),
                requirement_group="UTILITY_FAULT_DATA:B",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=7,
            ),
            AttributeDefinition(
                key="positive_sequence_reactance",
                display_name="Positive Sequence Reactance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence reactance (X1) of the utility Thevenin equivalent at the "
                    "specified supply point."
                ),
                requirement_group="UTILITY_FAULT_DATA:B",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=8,
            ),
            AttributeDefinition(
                key="zero_sequence_resistance",
                display_name="Zero Sequence Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence resistance (R0) of the utility Thevenin equivalent at the "
                    "specified supply point."
                ),
                requirement_group="UTILITY_FAULT_DATA:B",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=9,
            ),
            AttributeDefinition(
                key="zero_sequence_reactance",
                display_name="Zero Sequence Reactance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence reactance (X0) of the utility Thevenin equivalent at the "
                    "specified supply point."
                ),
                requirement_group="UTILITY_FAULT_DATA:B",
                requirement_condition="Always for a study-ready utility short-circuit source.",
                display_order=10,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.UTILITY_SOURCE
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.SYNCHRONOUS_GENERATOR,
        display_name="Synchronous Generator",
        source_sheet="Synchronous Generator",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of this equipment, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete manufacturer model or series identifier, including meaningful "
                    "suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Number of electrical phases of this equipment."),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_apparent_power",
                display_name="Rated Apparent Power (kVA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated electrical apparent power of the generator at the stated duty; "
                    "distinguish from the alternator reactance base."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated generator terminal voltage for the stated winding configuration, "
                    "line-to-line for three-phase generators."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_power_factor",
                numeric_constraints=_POWER_FACTOR_RATIO,
                display_name="Rated Power Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated power factor of the generator; preserve the leading or lagging "
                    "designation and any stated sign convention."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_speed",
                display_name="Rated Speed (rpm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="rpm",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated shaft speed of the synchronous machine; distinguish from overspeed "
                    "limits."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of magnetic poles of the machine, not the number of pole pairs.",
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="reactance_base_power",
                display_name="Alternator Base Power (kVA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Apparent-power reference base for the reported per-unit alternator "
                    "reactances, not necessarily rated generator output; preserve connection, "
                    "rating column and base."
                ),
                requirement_group="GEN_REACTANCE_BASE_POWER",
                requirement_condition=(
                    "Per-unit reactances are stated on a base power different from "
                    "rated_apparent_power."
                ),
                display_order=8,
            ),
            AttributeDefinition(
                key="reactance_base_voltage",
                display_name="Alternator Base Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Voltage reference base for reported per-unit reactances, line-to-line for "
                    "three-phase machines; distinguish from nominal terminal voltage."
                ),
                requirement_group="GEN_REACTANCE_BASE_VOLTAGE",
                requirement_condition=(
                    "Per-unit reactances are stated on a base voltage different from rated_voltage."
                ),
                display_order=9,
            ),
            AttributeDefinition(
                key="xd",
                display_name="Direct-axis Synchronous Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Direct-axis synchronous reactance Xd on the stated machine base; preserve "
                    "saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="xq",
                display_name="Quadrature-axis Synchronous Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Quadrature-axis synchronous reactance Xq on the stated machine base; "
                    "preserve saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="xd_transient",
                display_name="Direct-axis Transient Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Direct-axis transient reactance X'd on the stated machine base; preserve "
                    "saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="xq_transient",
                display_name="Quadrature-axis Transient Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Quadrature-axis transient reactance X'q on the stated machine base; preserve "
                    "saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="xd_subtransient",
                display_name="Direct-axis Subtransient Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Direct-axis subtransient reactance X''d on the stated machine base; preserve "
                    "saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="xq_subtransient",
                display_name="Quadrature-axis Subtransient Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Quadrature-axis subtransient reactance X''q on the machine stated base; "
                    "preserve saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
            AttributeDefinition(
                key="negative_sequence_reactance",
                display_name="Negative Sequence Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Negative-sequence reactance X2 on the stated machine base; preserve "
                    "saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=16,
            ),
            AttributeDefinition(
                key="zero_sequence_reactance",
                display_name="Zero Sequence Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence reactance X0 on the stated machine base and connection; "
                    "preserve saturation condition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=17,
            ),
            AttributeDefinition(
                key="tdo_transient",
                display_name="Direct-axis Transient Open-circuit Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Direct-axis transient open-circuit field time constant T'do (T'd0).",
                requirement_group=None,
                requirement_condition=None,
                display_order=18,
            ),
            AttributeDefinition(
                key="tdo_subtransient",
                display_name="Direct-axis Subtransient Open-circuit Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Direct-axis subtransient open-circuit time constant T''do (T''d0).",
                requirement_group=None,
                requirement_condition=None,
                display_order=19,
            ),
            AttributeDefinition(
                key="tqo_transient",
                display_name="Quadrature-axis Transient Open-circuit Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Quadrature-axis transient open-circuit time constant T'qo (T'q0).",
                requirement_group=None,
                requirement_condition=None,
                display_order=20,
            ),
            AttributeDefinition(
                key="tqo_subtransient",
                display_name="Quadrature-axis Subtransient Open-circuit Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Quadrature-axis subtransient open-circuit time constant T''qo (T''q0).",
                requirement_group=None,
                requirement_condition=None,
                display_order=21,
            ),
            AttributeDefinition(
                key="armature_time_constant",
                display_name="Armature Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Armature/stator DC decay time constant Ta.",
                requirement_group=None,
                requirement_condition=None,
                display_order=22,
            ),
            AttributeDefinition(
                key="armature_resistance",
                display_name="Armature Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Armature/stator winding resistance Ra per stated phase/connection and "
                    "temperature."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=23,
            ),
            AttributeDefinition(
                key="negative_sequence_resistance",
                display_name="Negative-sequence Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Negative-sequence resistance R2 on the reported machine basis.",
                requirement_group=None,
                requirement_condition=None,
                display_order=24,
            ),
            AttributeDefinition(
                key="zero_sequence_resistance",
                display_name="Zero-sequence Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Zero-sequence resistance R0 on the reported machine and connection basis.",
                requirement_group=None,
                requirement_condition=None,
                display_order=25,
            ),
            AttributeDefinition(
                key="grounding_configuration",
                display_name="Grounding Configuration",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("SOLID", "RESISTANCE", "REACTANCE", "UNGROUNDED", "UNKNOWN"),
                notes=(
                    "Neutral grounding method of the identified winding or machine. Distinguish "
                    "actual grounding from winding connection and neutral availability."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=26,
            ),
            AttributeDefinition(
                key="grounding_resistance",
                display_name="Grounding Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Resistance of the specified neutral grounding path/device, not winding or "
                    "sequence resistance; preserve grounding arrangement and current/time duty."
                ),
                requirement_group="GEN_GROUNDING_RESISTANCE",
                requirement_condition="grounding_configuration = RESISTANCE",
                display_order=27,
            ),
            AttributeDefinition(
                key="grounding_reactance",
                display_name="Grounding Reactance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Reactance of the specified neutral grounding path/device, not winding or "
                    "sequence reactance; preserve the applicable frequency and grounding "
                    "arrangement."
                ),
                requirement_group="GEN_GROUNDING_REACTANCE",
                requirement_condition="grounding_configuration = REACTANCE",
                display_order=28,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.SYNCHRONOUS_GENERATOR
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.TWO_WINDING_TRANSFORMER,
        display_name="2-Winding Transformer",
        source_sheet="2-Winding Transformer",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of this transformer, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete manufacturer model or series identifier, including meaningful "
                    "suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_apparent_power",
                display_name="Rated Apparent Power (kVA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Base rated apparent power of the transformer; distinguish forced-air capacity."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="fan_cooled_apparent_power",
                display_name="Fan-Cooled Apparent Power (kVA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated apparent power with the specified forced-air cooling stage (e.g. "
                    "ONAF/FA)."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="primary_voltage",
                display_name="Primary Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Nominal primary winding voltage, line-to-line for three-phase transformers; "
                    "distinguish from tap voltages."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="secondary_voltage",
                display_name="Secondary Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Nominal secondary winding voltage, line-to-line for three-phase "
                    "transformers; distinguish from tap voltages."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="positive_sequence_impedance",
                display_name="Positive Sequence Impedance (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence or conventional short-circuit impedance of the transformer "
                    "on the stated reference base."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="zero_sequence_impedance",
                display_name="Zero Sequence Impedance (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence impedance of the transformer on the stated reference base and "
                    "winding configuration; distinguish from conventional short-circuit impedance."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="positive_sequence_x_r",
                display_name="Positive Sequence X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Reactance-to-resistance (X/R) ratio associated with the positive-sequence or "
                    "conventional short-circuit impedance of the transformer."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="zero_sequence_x_r",
                display_name="Zero Sequence X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Reactance-to-resistance (X/R) ratio associated with the zero-sequence "
                    "impedance of the transformer."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="primary_connection",
                display_name="Primary Connection",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=("DELTA", "WYE", "ZIGZAG"),
                notes="Electrical connection of the transformer's primary winding.",
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="secondary_connection",
                display_name="Secondary Connection",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=("DELTA", "WYE", "ZIGZAG"),
                notes="Electrical connection of the transformer's secondary winding.",
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="vector_group",
                display_name="Vector Group",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete transformer vector group designation, preserving letter case. "
                    "Winding connections alone do not establish clock number."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="cooling_class",
                display_name="Cooling Class",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Cooling designation(s) of the transformer, including all specified cooling "
                    "stages."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="temperature_rise",
                display_name="Temperature Rise C",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="°C",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Rated average winding temperature rise above ambient.",
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="inrush_current_multiplier",
                display_name="Inrush Current Multiplier",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Single-point transformer inrush current expressed as a multiple of the "
                    "corresponding winding's rated current; preserve the RMS/peak basis and "
                    "associated duration."
                ),
                requirement_group="XFMR_INRUSH_POINT",
                requirement_condition="A single-point inrush representation is supplied.",
                display_order=15,
            ),
            AttributeDefinition(
                key="inrush_current_duration",
                display_name="Inrush Current Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Duration associated with the single-point transformer inrush current "
                    "multiplier."
                ),
                requirement_group="XFMR_INRUSH_POINT",
                requirement_condition="A single-point inrush representation is supplied.",
                display_order=16,
            ),
            AttributeDefinition(
                key="primary_grounding_configuration",
                display_name="Primary Grounding Configuration",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("SOLID", "RESISTANCE", "REACTANCE", "UNGROUNDED", "UNKNOWN"),
                notes=(
                    "Actual primary neutral grounding arrangement; distinguish from winding "
                    "connection and neutral terminal availability."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=17,
            ),
            AttributeDefinition(
                key="primary_grounding_resistance",
                display_name="Primary Grounding Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Resistance of the primary neutral grounding path.",
                requirement_group="XFMR_PRIMARY_GROUND_R",
                requirement_condition="primary_grounding_configuration = RESISTANCE",
                display_order=18,
            ),
            AttributeDefinition(
                key="primary_grounding_reactance",
                display_name="Primary Grounding Reactance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Reactance of the primary neutral grounding path.",
                requirement_group="XFMR_PRIMARY_GROUND_X",
                requirement_condition="primary_grounding_configuration = REACTANCE",
                display_order=19,
            ),
            AttributeDefinition(
                key="secondary_grounding_configuration",
                display_name="Secondary Grounding Configuration",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("SOLID", "RESISTANCE", "REACTANCE", "UNGROUNDED", "UNKNOWN"),
                notes=(
                    "Actual secondary neutral grounding arrangement; distinguish from winding "
                    "connection and neutral terminal availability."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=20,
            ),
            AttributeDefinition(
                key="secondary_grounding_resistance",
                display_name="Secondary Grounding Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Resistance of the secondary neutral grounding path.",
                requirement_group="XFMR_SECONDARY_GROUND_R",
                requirement_condition="secondary_grounding_configuration = RESISTANCE",
                display_order=21,
            ),
            AttributeDefinition(
                key="secondary_grounding_reactance",
                display_name="Secondary Grounding Reactance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Reactance of the secondary neutral grounding path.",
                requirement_group="XFMR_SECONDARY_GROUND_X",
                requirement_condition="secondary_grounding_configuration = REACTANCE",
                display_order=22,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.TWO_WINDING_TRANSFORMER
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.BUS,
        display_name="Bus",
        source_sheet="Bus",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of this equipment, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete manufacturer model or series identifier, including meaningful "
                    "suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="bus_type",
                display_name="Bus Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(
                    "SWITCHGEAR",
                    "SWITCHBOARD",
                    "PANELBOARD",
                    "MCC",
                    "JUNCTION_BOX",
                    "OTHER",
                ),
                notes=(
                    "Type of electrical assembly, based on its designation, construction and "
                    "function."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="nominal_voltage",
                display_name="Nominal Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=("Nominal system voltage of the bus, line-to-line for three-phase systems."),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A) ",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated continuous current of the bus or assembly, not necessarily the main "
                    "breaker trip or frame rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Number of electrical phases of the equipment."),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="short_circuit_current_rating",
                display_name="Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Equipment short-circuit current rating (SCCR), normally RMS symmetrical, not "
                    "necessarily the interrupting rating of its protective devices. Preserve "
                    "applicable voltage and protective-device conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-Time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve the "
                    "associated withstand duration."
                ),
                requirement_group="BUS_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=7,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-Time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated duration associated with the short-time withstand current.",
                requirement_group="BUS_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=8,
            ),
            AttributeDefinition(
                key="peak_withstand_current",
                display_name="Peak Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated peak withstand current (Ipk or equivalent).",
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="series_rating_applicable",
                display_name="Series Rating Applicable",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether a series-rated combination applies to the assembly, rather than "
                    "merely being available as an option; preserve upstream device/branch "
                    "combination and conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="main_protective_device_isolated",
                display_name="Main Protective Device Isolated",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether the main protective device is adequately isolated from the assembly "
                    "bus or compartment to prevent escalation of a load-side arcing fault to a "
                    "line-side fault."
                ),
                requirement_group="BUS_SERIES_RATING_ISOLATION",
                requirement_condition="series_rating_applicable = TRUE",
                display_order=11,
            ),
            AttributeDefinition(
                key="electrode_configuration",
                display_name="Electrode Configuration",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("VCB", "VCBB", "HCB", "VOA", "HOA"),
                notes=(
                    "Arc-flash electrode configuration at the prospective arcing location, based "
                    "on electrode orientation, enclosure and insulating barrier arrangement; do "
                    "not infer from equipment type alone."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="electrode_gap",
                display_name="Electrode Gap (mm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mm",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Gap between electrodes at the prospective arcing location for the applicable "
                    "arc-flash electrode configuration."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="enclosure_type",
                display_name="Enclosure Type",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Enclosure type or designation of the assembly, including applicable NEMA or "
                    "IP ratings."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="enclosure_height",
                display_name="Enclosure Height (mm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mm",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Physical height of the applicable enclosure or assembly section.",
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
            AttributeDefinition(
                key="enclosure_width",
                display_name="Enclosure Width (mm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mm",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Physical width of the applicable enclosure or assembly section.",
                requirement_group=None,
                requirement_condition=None,
                display_order=16,
            ),
            AttributeDefinition(
                key="enclosure_depth",
                display_name="Enclosure Depth (mm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mm",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Physical depth of the applicable enclosure or assembly section.",
                requirement_group=None,
                requirement_condition=None,
                display_order=17,
            ),
            AttributeDefinition(
                key="bus_material",
                display_name="Bus Material",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("COPPER", "ALUMINUM", "OTHER"),
                notes="Base conductor material of the busbars, irrespective of surface plating.",
                requirement_group=None,
                requirement_condition=None,
                display_order=18,
            ),
            AttributeDefinition(
                key="working_distance",
                display_name="Working Distance (mm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mm",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Arc-flash working distance between the prospective arc source and the worker."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=19,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.BUS
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.LV_BREAKER,
        display_name="LV Breaker",
        source_sheet="LV Breaker",
        attributes=(
            AttributeDefinition(
                key="standard",
                display_name="Standard (ANSI/IEC)",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("ANSI", "IEC"),
                notes=(
                    "Applicable breaker design standard (ANSI or IEC). UL/CSA certification alone "
                    "does not establish the design standard."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes="Manufacturer of this breaker, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete breaker model or series identifier, including meaningful suffixes; "
                    "distinguish from the trip unit model."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="catalog_number",
                display_name="Catalog Number",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete breaker catalog number or ordering identifier, including meaningful "
                    "suffixes; distinguish from the trip unit catalog number."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="breaker_type",
                display_name="Breaker Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("MCB", "MCCB", "ICCB", "ACB", "LVPCB", "OTHER"),
                notes="Breaker type based on its design and construction, not ampere rating alone.",
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of poles of the breaker.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated operating voltage of the breaker, not necessarily the connected system "
                    "voltage; preserve the applicable AC/DC designation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="frame_rating",
                display_name="Frame Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Maximum rated current of the breaker frame (AF), not necessarily the sensor, "
                    "rating plug or trip rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="sensor_rating",
                display_name="Sensor Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated current of the breaker's trip unit sensor or sensor plug, not "
                    "necessarily the frame, rating plug or long-time pickup rating."
                ),
                requirement_group="LV_BREAKER_ELECTRONIC_TRIP",
                requirement_condition="trip_unit_type = ELECTRONIC",
                display_order=8,
            ),
            AttributeDefinition(
                key="rating_plug",
                display_name="Rating Plug (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated current of the trip unit's rating plug. If expressed as a multiplier, "
                    "use the established reference current to calculate its ampere rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="trip_rating",
                display_name="Trip Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated trip current of the breaker (AT), typically applicable to "
                    "thermal-magnetic breakers; distinguish from adjustable long-time pickup."
                ),
                requirement_group="LV_BREAKER_THERMAL_TRIP",
                requirement_condition="trip_unit_type = THERMAL_MAGNETIC",
                display_order=10,
            ),
            AttributeDefinition(
                key="long_time_pickup",
                display_name="Long-Time Pickup (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Configured long-time pickup current. If expressed as a multiplier, use the "
                    "established reference current. An adjustment range alone does not establish "
                    "the configured setting."
                ),
                requirement_group="LV_BREAKER_ELECTRONIC_TRIP",
                requirement_condition="trip_unit_type = ELECTRONIC",
                display_order=11,
            ),
            AttributeDefinition(
                key="interrupting_rating",
                display_name="Interrupting Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit interrupting capacity of the breaker (UL interrupting "
                    "rating or IEC Icu); distinguish from IEC Ics. Preserve applicable voltage "
                    "and AC/DC conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="trip_unit_type",
                display_name="Trip Unit Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=("THERMAL_MAGNETIC", "ELECTRONIC", "NONE"),
                notes=(
                    "Protection technology of the breaker's trip unit. Select NONE only when the "
                    "absence of a trip unit is established."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="trip_unit_model",
                display_name="Trip Unit Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete trip unit model or series identifier, including meaningful "
                    "suffixes; distinguish from the breaker model."
                ),
                requirement_group="LV_BREAKER_ELECTRONIC_TRIP",
                requirement_condition="trip_unit_type = ELECTRONIC",
                display_order=14,
            ),
            AttributeDefinition(
                key="normally_closed",
                display_name="Normally Closed",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether the circuit breaker is normally closed, not necessarily its depicted "
                    "contact state."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.LV_BREAKER
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.HV_BREAKER,
        display_name="HV Breaker",
        source_sheet="HV Breaker",
        attributes=(
            AttributeDefinition(
                key="standard",
                display_name="Standard (ANSI/IEC)",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("ANSI", "IEC"),
                notes=(
                    "Applicable breaker design standard (ANSI or IEC). UL/CSA certification alone "
                    "does not establish the design standard."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Manufacturer of this breaker, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete breaker model or series identifier, including meaningful suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="catalog_number",
                display_name="Catalog Number",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete breaker catalog number or ordering identifier, including meaningful "
                    "suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="breaker_type",
                display_name="Breaker Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("VCB", "SF6", "ACB", "BOCB", "MOCB", "OTHER"),
                notes=(
                    "Breaker type based on its interrupting technology and construction, not "
                    "voltage rating alone."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of poles of the breaker.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated maximum voltage of the breaker, not necessarily the nominal system "
                    "voltage."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated continuous current of the breaker.",
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="short_circuit_breaking_current",
                display_name="Short-Circuit Breaking Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit breaking current of the breaker, normally RMS "
                    "symmetrical; preserve applicable voltage and current basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="short_circuit_making_current",
                display_name="Short-Circuit Making Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit making current of the breaker (ANSI closing-and-latching "
                    "current or IEC Icm); preserve the stated RMS or peak basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve the "
                    "associated withstand duration."
                ),
                requirement_group="HV_BREAKER_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=10,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Rated duration associated with the short-time withstand current."),
                requirement_group="HV_BREAKER_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=11,
            ),
            AttributeDefinition(
                key="rated_interrupting_time",
                display_name="Rated Interrupting Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated breaker interrupting time (ANSI interrupting time or IEC break time), "
                    "including opening and arcing time but excluding relay operating time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="opening_time",
                display_name="Opening Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Breaker opening time, measured from initiation of the opening operation to "
                    "arcing contact separation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="closing_time",
                display_name="Closing Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Breaker closing time, measured from initiation of the closing operation to "
                    "contact touch in all poles."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="normally_closed",
                display_name="Normally Closed",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether the breaker is normally closed, not necessarily its depicted contact "
                    "state."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.HV_BREAKER
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.RECLOSER,
        display_name="Recloser",
        source_sheet="Recloser",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes="Manufacturer of this recloser not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete recloser model or series identifier, including meaningful suffixes; "
                    "distinguish from the recloser controller model."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="controller",
                display_name="Controller",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Complete recloser catalog number or ordering identifier, including "
                    "meaningful suffixes; distinguish from the recloser controller catalog number."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of poles of the recloser.",
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated maximum voltage of the recloser, not necessarily the nominal system "
                    "voltage."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated continuous current of the recloser.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="short_circuit_breaking_current",
                display_name="Short-Circuit Breaking Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit breaking current of the recloser, normally RMS "
                    "symmetrical; preserve applicable voltage and current basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="short_circuit_making_current",
                display_name="Short-Circuit Making Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit making current of the recloser (ANSI "
                    "closing-and-latching current or IEC Icm); preserve the stated RMS or peak "
                    "basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve the "
                    "associated withstand duration."
                ),
                requirement_group="RECLOSER_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=8,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated duration associated with the short-time withstand current.",
                requirement_group="RECLOSER_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=9,
            ),
            AttributeDefinition(
                key="rated_interrupting_time",
                display_name="Rated Interrupting Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated interrupting time of the recloser, including opening and arcing time "
                    "but excluding controller operating time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="opening_time",
                display_name="Opening Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Recloser opening time, measured from initiation of the opening operation to "
                    "arcing contact separation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="closing_time",
                display_name="Closing Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Recloser closing time, measured from initiation of the closing operation to "
                    "contact touch in all poles."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="normally_closed",
                display_name="Normally Closed",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether the recloser is normally closed, not necessarily its depicted "
                    "contact state."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.RECLOSER
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.OVERCURRENT_RELAY,
        display_name="Overcurrent Relay",
        source_sheet="Overcurrent Relay (OCR)",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes="Manufacturer of this relay not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=("Complete relay model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="firmware_version",
                display_name="Firmware Version",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Firmware version of the relay, including any revision or build identifiers.",
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="nominal_current_input",
                display_name="Nominal Current Input (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Nominal current rating of the relay's current-sensing input."),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="current_input_burden",
                display_name="Current Input Burden (VA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="VA",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Current-input burden of the relay in VA at the stated input current and "
                    "frequency."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="minimum_relay_operating_time",
                display_name="Minimum Relay Operating Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Minimum operating time of the relay for the applicable protection element.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="trip_output_operating_time",
                display_name="Trip Output Operating Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Operating time of the relay's trip output contact or solid-state output.",
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.OVERCURRENT_RELAY
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.FUSE,
        display_name="Fuse",
        source_sheet="Fuse",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes="Manufacturer of this fuse, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes=("Complete fuse model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="catalog_number",
                display_name="Catalog Number",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete fuse catalog number or ordering identifier, including meaningful "
                    "suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated voltage of the fuse, not necessarily the connected system voltage; "
                    "preserve the applicable AC/DC designation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="current_rating",
                display_name="Current Rating A",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated continuous current of the fuse, not necessarily the fuse holder rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="interrupting_rating",
                display_name="Interrupting Rating kA",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated short-circuit interrupting capacity of the fuse, normally RMS "
                    "symmetrical for AC; preserve applicable voltage and AC/DC conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="fuse_class",
                display_name="Fuse Class",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Fuse class or utilization category according to the applicable standard (UL "
                    "or IEC)."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="fuse_speed",
                display_name="Fuse Speed",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(
                    "VERY_FAST",
                    "FAST",
                    "QUICK",
                    "STANDARD",
                    "TIME_DELAY",
                    "LONG_TIME_DELAY",
                    "OTHER",
                ),
                notes="Time-current response category of the fuse.",
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="current_limiting",
                display_name="Current Limiting",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Whether the fuse is current-limiting.",
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.FUSE
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.SINGLE_THROW_SWITCH,
        display_name="Single-Throw Switch",
        source_sheet="Single-Throw Switch",
        attributes=(
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated voltage of the switch, not necessarily the connected system voltage; "
                    "preserve the applicable AC/DC designation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Rated continuous current of the switch.",
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve the "
                    "associated withstand duration."
                ),
                requirement_group="SWITCH_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=2,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated duration associated with the short-time withstand current.",
                requirement_group="SWITCH_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=3,
            ),
            AttributeDefinition(
                key="peak_withstand_current",
                display_name="Peak Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Rated peak withstand current (Ipk or equivalent)."),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="short_circuit_current_rating",
                display_name="Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Short-circuit current rating (SCCR) of the switch, normally RMS symmetrical, "
                    "not necessarily the interrupting rating of its associated protective "
                    "devices. Preserve applicable voltage and protective-device conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="load_break_capable",
                display_name="Load Break Capable",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Whether the switch is rated to interrupt load current under the applicable "
                    "utilization conditions, rather than merely providing isolation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="normally_closed",
                display_name="Normally Closed",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether the switch is normally closed, not necessarily its depicted contact "
                    "state."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.SINGLE_THROW_SWITCH
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.DOUBLE_THROW_SWITCH,
        display_name="Double-Throw Switch",
        source_sheet="Double-Throw Switch",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of this switch, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete switch model or series identifier, including meaningful suffixes."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated voltage of the switch, not necessarily the connected system voltage; "
                    "preserve the applicable AC/DC designation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Rated continuous current of the switch.",
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of poles of the switch, including the neutral only if switched.",
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="neutral_pole_type",
                display_name="Neutral Pole Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("SOLID", "SWITCHED", "OVERLAPPING", "NONE"),
                notes="Neutral arrangement of the switch.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="operation_type",
                display_name="Operation Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=("MANUAL", "AUTOMATIC"),
                notes="Operating method of the transfer switch.",
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="transition_type",
                display_name="Transition Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(
                    "OPEN_TRANSITION",
                    "CLOSED_TRANSITION",
                    "DELAYED_TRANSITION",
                    "SOFT_LOAD_TRANSITION",
                ),
                notes=(
                    "Transfer transition type of the switch. A programmed transfer delay alone "
                    "does not establish delayed transition."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve the "
                    "associated withstand duration."
                ),
                requirement_group="DTS_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=8,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated duration associated with the short-time withstand current.",
                requirement_group="DTS_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=9,
            ),
            AttributeDefinition(
                key="peak_withstand_current",
                display_name="Peak Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Rated peak withstand current (Ipk or equivalent)."),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="short_circuit_current_rating",
                display_name="Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Short-circuit current rating (SCCR) of the switch, normally RMS symmetrical, "
                    "not necessarily the interrupting rating of its associated protective "
                    "devices. Preserve applicable voltage and protective-device conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="withstand_closing_current_rating",
                display_name="Withstand Closing Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Withstand-and-closing rating (WCR) of the transfer switch; preserve "
                    "applicable voltage, withstand duration and protective-device conditions."
                ),
                requirement_group="DTS_WITHSTAND_CLOSING_PAIR",
                requirement_condition="Either withstand-closing field is supplied.",
                display_order=12,
            ),
            AttributeDefinition(
                key="withstand_closing_duration",
                display_name="Withstand Closing Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated duration associated with the withstand-and-closing rating (WCR). A "
                    "device-specific WCR does not necessarily establish a withstand duration."
                ),
                requirement_group="DTS_WITHSTAND_CLOSING_PAIR",
                requirement_condition="Either withstand-closing field is supplied.",
                display_order=13,
            ),
            AttributeDefinition(
                key="rated_transfer_time",
                display_name="Transfer Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated transfer time of the switch. Preserve the applicable transfer "
                    "direction, transition type and timing definition. Distinguish from "
                    "programmed transfer delays."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="load_break_capable",
                display_name="Load Break Capable",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Whether the switch is rated to interrupt load current under the applicable "
                    "utilization conditions, rather than merely providing isolation."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.DOUBLE_THROW_SWITCH
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.CABLE,
        display_name="Cable",
        source_sheet="Cable",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of the cable not supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=("Complete cable model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Voltage Rating (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated voltage of the cable, not necessarily the connected system voltage. "
                    "Select U from U0/U (Um) designations."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Continuous current-carrying capacity of an individual cable under the stated "
                    "installation conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="length",
                display_name="Length (m)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="m",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "One-way installed route length of the cable run, not the cumulative length "
                    "of parallel conductors."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="conductor_material",
                display_name="Conductor Material (Al or Cu)",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("COPPER", "ALUMINUM"),
                notes="Material of the current-carrying conductor.",
                requirement_group="CABLE_ELECTRICAL_DEFINITION:A",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=5,
            ),
            AttributeDefinition(
                key="conductor_size",
                display_name="Conductor Size",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Standardized size (AWG or kcmil) or cross-sectional area of an individual "
                    "current-carrying conductor."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:A",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=6,
            ),
            AttributeDefinition(
                key="core_count_per_cable",
                display_name="Core Count Per Cable",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Number of cores per individual cable, preserving any separately specified "
                    "neutral or grounding conductors."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:A",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=7,
            ),
            AttributeDefinition(
                key="parallel_run_count",
                display_name="Parallel Run Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Number of parallel cable runs or sets.",
                requirement_group="CABLE_ELECTRICAL_DEFINITION:A",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=8,
            ),
            AttributeDefinition(
                key="insulation_material",
                display_name="Insulation Material",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Electrical insulation material of the cable conductors.",
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="positive_sequence_resistance",
                display_name="Positive Sequence Resistance (Ω/km)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω/km",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence AC resistance (R1) per unit length of a single cable set "
                    "at the stated conductor temperature and cable arrangement."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:B",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=10,
            ),
            AttributeDefinition(
                key="positive_sequence_reactance",
                display_name="Positive Sequence Reactance (Ω/km)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω/km",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence series reactance (X1) per unit length of a single cable "
                    "set at the stated frequency and cable arrangement."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:B",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=11,
            ),
            AttributeDefinition(
                key="zero_sequence_resistance",
                display_name="Zero Sequence Resistance (Ω/km)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω/km",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence AC resistance (R0) per unit length of a single cable set at "
                    "the stated conductor temperature and cable arrangement."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:B",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=12,
            ),
            AttributeDefinition(
                key="zero_sequence_reactance",
                display_name="Zero Sequence Reactance (Ω/km)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω/km",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence series reactance (X0) per unit length of a single cable set at "
                    "the stated frequency and cable arrangement."
                ),
                requirement_group="CABLE_ELECTRICAL_DEFINITION:B",
                requirement_condition=(
                    "Always for a study-ready cable model, in addition to length."
                ),
                display_order=13,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.CABLE
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.CT,
        display_name="CT",
        source_sheet="CT",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of the CT, not the consultant or supplier.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=("Complete CT model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="primary_current",
                display_name="Primary Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated primary current of the CT for the selected ratio or tap.",
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="secondary_current",
                display_name="Secondary Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated secondary current of the CT for the selected ratio or core.",
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="accuracy_class",
                display_name="Accuracy Class",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Complete metering or protection accuracy class of the CT for the applicable "
                    "core and burden."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_burden",
                display_name="Rated Burden (VA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="VA",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated secondary burden of the CT in VA at the applicable secondary current "
                    "and accuracy class."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.CT
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.INDUCTION_MOTOR,
        display_name="Induction Motor",
        source_sheet="Induction Motor",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of the motor, not the supplier or consultant.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=("Complete motor model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_active_power",
                display_name="Rated Active Power (kW)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kW",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated mechanical shaft output power of the motor at the stated duty.",
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated motor terminal voltage for the stated winding configuration, "
                    "line-to-line for three-phase motors."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="full_load_current",
                display_name="Full Load Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Motor full-load current (FLA) at the rated shaft output, voltage and "
                    "frequency."
                ),
                requirement_group="MOTOR_APPARENT_POWER_BASIS:A",
                requirement_condition=(
                    "Apparent-power base is needed and is not otherwise imported/derived."
                ),
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_speed",
                display_name="Rated Speed (rpm)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="rpm",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated shaft speed of the motor at full load, not necessarily its synchronous "
                    "speed."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_slip",
                display_name="Slip (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Slip of the motor at the rated operating point.",
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=("Number of electrical phases of the equipment."),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="pole_count",
                display_name="Pole Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Number of magnetic poles of the motor, not the number of pole pairs.",
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="efficiency",
                display_name="Efficiency (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Motor efficiency at the rated operating point; preserve alternative load "
                    "points when specified."
                ),
                requirement_group="MOTOR_APPARENT_POWER_BASIS:B",
                requirement_condition=(
                    "Apparent-power base is needed and is not otherwise imported/derived."
                ),
                display_order=9,
            ),
            AttributeDefinition(
                key="power_factor",
                numeric_constraints=_POWER_FACTOR_RATIO,
                display_name="Power Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated power factor of the motor; preserve the leading or lagging designation "
                    "and any stated sign convention."
                ),
                requirement_group="MOTOR_APPARENT_POWER_BASIS:B",
                requirement_condition=(
                    "Apparent-power base is needed and is not otherwise imported/derived."
                ),
                display_order=10,
            ),
            AttributeDefinition(
                key="service_factor",
                display_name="Service Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Rated service factor of the motor.",
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="starting_time",
                display_name="Starting Time (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Motor acceleration time for the stated supply conditions, starting method "
                    "and driven load; distinguish from locked-rotor withstand time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="locked_rotor_current",
                display_name="Locked Rotor Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Motor locked-rotor current (LRA) at the stated voltage and frequency.",
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="locked_rotor_power_factor",
                numeric_constraints=_POWER_FACTOR_RATIO,
                display_name="Locked Rotor Power Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Motor power factor under locked-rotor conditions at the stated voltage and "
                    "frequency."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="subtransient_reactance",
                display_name="Subtransient Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Motor subtransient reactance (X″) on the stated reference/machine base.",
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
            AttributeDefinition(
                key="subtransient_x_r",
                display_name="Subtransient X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Ratio of the motor's subtransient reactance to stator resistance (X″/R); "
                    "distinguish from locked-rotor X/R."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=16,
            ),
            AttributeDefinition(
                key="subtransient_time_constant",
                display_name="Subtransient Time Constant (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Subtransient time constant (T″) governing the decay of the AC component of "
                    "the motor's short-circuit current contribution."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=17,
            ),
            AttributeDefinition(
                key="negative_sequence_reactance",
                display_name="Negative Sequence Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Negative-sequence reactance (X2) of the motor on the stated "
                    "reference/machine base."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=18,
            ),
            AttributeDefinition(
                key="zero_sequence_reactance",
                display_name="Zero Sequence Reactance (p.u.)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="p.u.",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence reactance (X0) of the motor on the stated reference/machine "
                    "base and winding configuration."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=19,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule)
            and row.equipment_type == EquipmentType.INDUCTION_MOTOR
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.STATIC_LOAD,
        display_name="Static Load",
        source_sheet="Static Load",
        attributes=(
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated load terminal voltage for applicable connection; distinguish upstream "
                    "supply rating and preserve line-to-line/line-to-neutral basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="rated_active_power",
                display_name="Rated Active Power (kW)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kW",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated electrical real power P consumed by this load; distinguish "
                    "apparent/reactive power, measured demand and mechanical output."
                ),
                requirement_group="STATIC_LOAD_POWER_DEFINITION:B",
                requirement_condition="Always for a study-ready static load.",
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_reactive_power",
                display_name="Rated Reactive Power (kvar)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kvar",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated reactive power Q at the same load operating point; retain "
                    "inductive/capacitive and stated sign convention, not apparent power."
                ),
                requirement_group="STATIC_LOAD_POWER_DEFINITION:B",
                requirement_condition="Always for a study-ready static load.",
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_apparent_power",
                display_name="Rated Apparent Power (kVA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated apparent power S of this load, not real power; derive only from "
                    "compatible electrical quantities and applicable power relationships."
                ),
                requirement_group="STATIC_LOAD_POWER_DEFINITION:A",
                requirement_condition="Always for a study-ready static load.",
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_current",
                display_name="Rated Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated load line current at the stated voltage, phases and operating point; "
                    "distinguish protective-device rating and starting/peak current."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="power_factor",
                numeric_constraints=_POWER_FACTOR_RATIO,
                display_name="Power Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Power factor at the specified rated operating point; distinguish "
                    "leading/lagging, true and displacement power factor when reported. Preserve "
                    "stated sign convention."
                ),
                requirement_group="STATIC_LOAD_POWER_DEFINITION:A",
                requirement_condition="Always for a study-ready static load.",
                display_order=5,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Number of electrical phases of this equipment; 3PH or 3Φ establishes three. "
                    "Do not equate phases with poles, cores or terminals."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.STATIC_LOAD
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.LUMPED_LOAD,
        display_name="Lumped Load",
        source_sheet="Lumped Load",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Identify the manufacturer of this equipment, not the supplier, consultant, "
                    "assembly brand or manufacturer of a different component."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Preserve the complete equipment model or series identifier, including "
                    "meaningful suffixes; distinguish ordering codes, tags and accessory "
                    "identifiers."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Nominal/rated terminal voltage of the represented aggregate load; "
                    "distinguish upstream equipment voltage and constituent loads at other "
                    "voltages."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_current",
                display_name="Rated Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated current of the represented aggregate at its common connection point; "
                    "distinguish constituent motor current, feeder ampacity and protective-device "
                    "rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_active_power",
                display_name="Rated Active Power (kW)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kW",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Total rated electrical active power of the represented aggregate, on a "
                    "consistent basis; do not substitute a constituent rating, mechanical power "
                    "or unrelated demand."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_apparent_power",
                display_name="Rated Apparent Power (kVA) ",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Total rated apparent power of the aggregate at the stated operating point; "
                    "distinguish individual loads and arithmetic sums that ignore differing "
                    "PF/phase relationships."
                ),
                requirement_group="LUMPED_LOAD_POWER_DEFINITION:A",
                requirement_condition="Always, in addition to the required rated_active_power.",
                display_order=5,
            ),
            AttributeDefinition(
                key="power_factor",
                numeric_constraints=_POWER_FACTOR_RATIO,
                display_name="Power Factor",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Aggregate power factor at the represented operating point, not an individual "
                    "motor PF or arithmetic average. Preserve sign/convention."
                ),
                requirement_group="LUMPED_LOAD_POWER_DEFINITION:B",
                requirement_condition="Always, in addition to the required rated_active_power.",
                display_order=6,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Number of electrical phases of this equipment; 3PH or 3Φ establishes three. "
                    "Do not equate phases with poles, cores or terminals."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="motor_load_percent",
                display_name="Motor Load Percent (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Percentage of the aggregate load attributable to motors on the stated "
                    "load-power basis; distinguish motor efficiency, service factor, duty and "
                    "demand factors. Do not mix kW and kVA bases."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.LUMPED_LOAD
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.CAPACITOR,
        display_name="Capacitor",
        source_sheet="Capacitor",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Identify the manufacturer of this equipment, not the supplier, consultant, "
                    "assembly brand or manufacturer of a different component."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Preserve the complete equipment model or series identifier, including "
                    "meaningful suffixes; distinguish ordering codes, tags and accessory "
                    "identifiers."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="bank_count",
                display_name="Bank Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Number of supplied capacitor banks represented by this occurrence; "
                    "distinguish switched steps, phases and individual capacitor units. Do not "
                    "count unpopulated provisions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="capacitors_per_bank",
                display_name="Capacitors Per Bank",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Number of physical capacitor units per identified bank; distinguish internal "
                    "elements, series/parallel groups, phases and number of banks."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated terminal voltage of the identified capacitor unit or bank; distinguish "
                    "unit voltage from bank/system line voltage and preserve configuration."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_reactive_power",
                display_name="Rated Reactive Power (kvar)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kvar",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated capacitive reactive power at stated voltage and frequency for the "
                    "identified unit/bank; distinguish total bank kvar, per-phase/unit kvar and "
                    "operating output."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_current",
                display_name="Rated Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated current of the identified capacitor unit or bank at the stated "
                    "voltage/frequency; distinguish overload allowance, inrush and protection "
                    "ratings."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="rated_capacitance",
                display_name="Rated Capacitance (µF)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="µF",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated capacitance of the identified unit or equivalent bank as stated; "
                    "distinguish per-phase/per-unit capacitance and series/parallel equivalent. "
                    "Preserve frequency and connection where relevant."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Number of electrical phases of this equipment; 3PH or 3Φ establishes three. "
                    "Do not equate phases with poles, cores or terminals."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="connection_type",
                display_name="Connection Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("DELTA", "WYE"),
                notes=(
                    "Electrical connection of the identified capacitor bank/unit arrangement "
                    "(e.g. wye or delta) as established by the source; distinguish connection "
                    "from neutral grounding."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="neutral_grounding_type",
                display_name="Neutral Grounding Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("SOLID", "UNGROUNDED", "NONE"),
                notes=(
                    "Actual capacitor-bank neutral grounding arrangement; wye connection alone "
                    "does not establish grounding or its method."
                ),
                requirement_group="CAPACITOR_WYE_GROUNDING",
                requirement_condition="connection_type = WYE",
                display_order=10,
            ),
            AttributeDefinition(
                key="discharge_resistance",
                display_name="Discharge Resistance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Resistance of the specified capacitor discharge resistor/path; distinguish "
                    "ESR, damping/series resistor and an inferred resistance based on discharge "
                    "time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="short_circuit_current_rating",
                display_name="Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Equipment short-circuit current rating (SCCR), normally RMS symmetrical; "
                    "distinguish available fault current, interrupting and withstand ratings. "
                    "Preserve voltage and required protective-device conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.CAPACITOR
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.REACTOR,
        display_name="Reactor",
        source_sheet="Reactor",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Identify the manufacturer of this equipment, not the supplier, consultant, "
                    "assembly brand or manufacturer of a different component."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Preserve the complete equipment model or series identifier, including "
                    "meaningful suffixes; distinguish ordering codes, tags and accessory "
                    "identifiers."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="reactor_type",
                display_name="Reactor Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(
                    "SERIES",
                    "SHUNT",
                    "CURRENT_LIMITING",
                    "NEUTRAL_GROUNDING",
                    "FILTER",
                    "OTHER",
                ),
                notes=(
                    "Engineering function of the reactor (e.g. series, shunt or "
                    "neutral-grounding) established by designation or circuit arrangement; "
                    "distinguish construction technology from function."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="phase_count",
                display_name="Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Number of electrical phases of this equipment; 3PH or 3Φ establishes three. "
                    "Do not equate phases with poles, cores or terminals."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_voltage",
                display_name="Rated Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated reactor terminal voltage on the stated connection/basis; distinguish "
                    "system class, voltage drop across a series reactor and insulation test levels."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="continuous_current_rating",
                display_name="Continuous Current Rating (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated continuous current of the identified equipment, not a protective "
                    "pickup, temporary overload or short-circuit rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_reactive_power",
                display_name="Rated Reactive Power (kvar)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kvar",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated inductive reactive power of the reactor at stated voltage/frequency "
                    "and configuration; distinguish capacitor-bank kvar and short-circuit duty."
                ),
                requirement_group="REACTOR_SHUNT_RATING",
                requirement_condition="reactor_type = SHUNT",
                display_order=6,
            ),
            AttributeDefinition(
                key="positive_sequence_impedance",
                display_name="Positive Sequence Impedance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Positive-sequence reactor impedance on its stated basis; distinguish "
                    "impedance magnitude, resistance, reactance and percentage impedance. Retain "
                    "a reactance literal if equivalence to the intended impedance is unresolved."
                ),
                requirement_group="REACTOR_SERIES_IMPEDANCE:A",
                requirement_condition="reactor_type IN {SERIES, CURRENT_LIMITING, FILTER}",
                display_order=7,
            ),
            AttributeDefinition(
                key="zero_sequence_impedance",
                display_name="Zero Sequence Impedance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Zero-sequence impedance on the stated connection/return-path basis; "
                    "distinguish positive-sequence impedance and separate neutral-grounding "
                    "reactor impedance."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="neutral_grounding_impedance",
                display_name="Neutral Grounding Impedance (Ω)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="Ω",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Impedance of the reactor in the neutral-to-ground path as reported; "
                    "distinguish impedance magnitude, reactance, system zero-sequence equivalent "
                    "and per-phase reactor impedance."
                ),
                requirement_group="REACTOR_NEUTRAL_GROUNDING",
                requirement_condition="reactor_type = NEUTRAL_GROUNDING",
                display_order=9,
            ),
            AttributeDefinition(
                key="positive_sequence_x_r",
                display_name="Positive Sequence X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "X/R ratio corresponding to the positive-sequence reactor impedance on a "
                    "common basis; distinguish inverse R/X and other sequence ratios."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="zero_sequence_x_r",
                display_name="Zero Sequence X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "X/R ratio corresponding to the reactor zero-sequence impedance; do not "
                    "substitute positive-sequence ratio."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="neutral_grounding_x_r",
                display_name="Neutral Grounding X/R Ratio",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "X/R ratio of the specified neutral-grounding impedance, not the system "
                    "zero-sequence X/R unless explicitly equivalent."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=12,
            ),
            AttributeDefinition(
                key="impedance_tolerance",
                display_name="Impedance Tolerance (%)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="%",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Specified permitted impedance deviation from the stated nominal value; "
                    "preserve signs/asymmetric limits and do not turn ± tolerance into a measured "
                    "impedance."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="rated_inductance",
                display_name="Rated Inductance (mH)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="mH",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated inductance of the identified winding/phase or reactor at stated "
                    "frequency/current; distinguish reactance in ohms. Derive L=X/(2πf) only with "
                    "established compatible inductive reactance and frequency."
                ),
                requirement_group="REACTOR_SERIES_IMPEDANCE:B",
                requirement_condition="reactor_type IN {SERIES, CURRENT_LIMITING, FILTER}",
                display_order=14,
            ),
            AttributeDefinition(
                key="short_time_withstand_current",
                display_name="Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current (Icw or equivalent); preserve "
                    "associated duration and conditions. Do not substitute peak, breaking or "
                    "making current."
                ),
                requirement_group="REACTOR_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=15,
            ),
            AttributeDefinition(
                key="short_time_withstand_duration",
                display_name="Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Duration associated with the reported short-time withstand current; "
                    "distinguish from opening, clearing or transfer time."
                ),
                requirement_group="REACTOR_SHORT_TIME_PAIR",
                requirement_condition="Either short-time withstand field is supplied.",
                display_order=16,
            ),
            AttributeDefinition(
                key="peak_withstand_current",
                display_name="Peak Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated instantaneous peak withstand current; do not substitute an RMS "
                    "withstand, making or interrupting rating without established equivalence."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=17,
            ),
            AttributeDefinition(
                key="connection_type",
                display_name="Connection Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=("DELTA", "WYE"),
                notes=(
                    "Electrical winding/phase connection of the reactor (as supported by "
                    "registry), not physical mounting or function. Preserve applicable winding "
                    "and grounding context."
                ),
                requirement_group="REACTOR_CONNECTION",
                requirement_condition="reactor_type IN {SHUNT, FILTER}",
                display_order=18,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.REACTOR
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.VFD,
        display_name="VFD",
        source_sheet="VFD",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Identify the manufacturer of this equipment, not the supplier, consultant, "
                    "assembly brand or manufacturer of a different component."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Preserve the complete equipment model or series identifier, including "
                    "meaningful suffixes; distinguish ordering codes, tags and accessory "
                    "identifiers."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="rated_active_power",
                display_name="Rated Active Power (kW)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kW",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated drive power capacity for the stated duty/operating condition; "
                    "distinguish electrical input power and associated motor rating. Preserve "
                    "normal/heavy-duty alternatives; do not treat motor rating alone as drive "
                    "output."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_input_voltage",
                display_name="Rated Input Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated supply-terminal voltage of the drive; distinguish allowed operating "
                    "range, maximum voltage and output voltage. Preserve phase and L-L/L-N basis."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_output_voltage",
                display_name="Rated Output Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated motor-side output voltage for the specified drive configuration; do "
                    "not copy the input rating or select an arbitrary scalar from the variable "
                    "output range."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="rated_input_current",
                display_name="Rated Input Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated supply-side current under the specified input voltage and duty; "
                    "distinguish maximum, overload, harmonic or motor-side current."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="rated_output_current",
                display_name="Rated Output Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated motor-side continuous output current for the specified "
                    "normal/heavy-duty condition; distinguish peak/overload limits and input "
                    "current."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="short_circuit_current_rating",
                display_name="Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Declared drive SCCR or established conditional short-circuit suitability "
                    "rating; preserve voltage, RMS basis and specified protective devices. A "
                    "prospective line fault-current limit alone is not the equipment rating."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="bypass_available",
                display_name="Bypass Available",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Whether a bypass function is included in the identified drive configuration; "
                    "distinguish optional bypass, external unrelated bypass and ordinary "
                    "disconnect/contactor."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="front_end_type",
                display_name="Front-End Type",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(
                    "DIODE_RECTIFIER",
                    "THYRISTOR_RECTIFIER",
                    "ACTIVE_FRONT_END",
                    "OTHER",
                ),
                notes=(
                    "Topology of the input converter (diode rectifier, thyristor rectifier, "
                    "active front end or other supported type); require specific configuration "
                    "evidence or defensible model knowledge, not generic VFD identity."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="regenerative_capable",
                display_name="Regenerative Capable",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Whether the selected drive can return energy to the electrical supply; "
                    "dynamic braking resistor or DC-bus energy handling alone does not establish "
                    "line regeneration."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="output_short_circuit_current",
                display_name="Output Short-Circuit Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Current delivered by the drive output into a short circuit under the stated "
                    "mode and duration; distinguish normal overload/current limit and upstream "
                    "available fault current."
                ),
                requirement_group="VFD_OUTPUT_FAULT_DEFINITION:A",
                requirement_condition=(
                    "Output-side VFD short-circuit contribution is explicitly modeled."
                ),
                display_order=11,
            ),
            AttributeDefinition(
                key="output_short_circuit_current_multiplier",
                display_name="Output Short-Circuit Current Multiplier",
                value_type=AttributeValueType.NUMBER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Output fault-current multiple of the stated rated/reference current; "
                    "distinguish normal overload multiplier and instantaneous protective pickup. "
                    "Derive only with compatible reference and fault-current basis."
                ),
                requirement_group="VFD_OUTPUT_FAULT_DEFINITION:B",
                requirement_condition=(
                    "Output-side VFD short-circuit contribution is explicitly modeled."
                ),
                display_order=12,
            ),
            AttributeDefinition(
                key="output_short_circuit_duration",
                display_name="Output Short-Circuit Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Duration for which the stated output fault current is delivered; distinguish "
                    "normal overload duration, trip delay and upstream withstand time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="output_short_circuit_trip_time",
                display_name="Output Short-Circuit Trip Time (ms)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="ms",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Time for drive protection to trip on an output short circuit under specified "
                    "conditions; distinguish duration of fault contribution and upstream breaker "
                    "clearing time."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="upstream_short_circuit_contribution",
                display_name="Upstream Short-Circuit Contribution (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Fault current supplied by the drive toward a fault on its upstream side "
                    "under the stated mode; distinguish available supply fault current and input "
                    "SCCR."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.VFD
        ),
    ),
    EquipmentDefinition(
        key=EquipmentType.UPS,
        display_name="UPS",
        source_sheet="UPS",
        attributes=(
            AttributeDefinition(
                key="manufacturer",
                display_name="Manufacturer",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes="Manufacturer of the UPS, not the consultant or supplier.",
                requirement_group=None,
                requirement_condition=None,
                display_order=0,
            ),
            AttributeDefinition(
                key="model",
                display_name="Model",
                value_type=AttributeValueType.TEXT,
                canonical_unit=None,
                required=False,
                critical=False,
                allowed_values=(),
                notes=("Complete UPS model or series identifier, including meaningful suffixes."),
                requirement_group=None,
                requirement_condition=None,
                display_order=1,
            ),
            AttributeDefinition(
                key="ups_topology",
                display_name="UPS Topology",
                value_type=AttributeValueType.ENUM,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(
                    "ONLINE_DOUBLE_CONVERSION",
                    "LINE_INTERACTIVE",
                    "OFFLINE_STANDBY",
                    "OTHER",
                ),
                notes="Conversion topology of the UPS, distinct from its operating mode.",
                requirement_group=None,
                requirement_condition=None,
                display_order=2,
            ),
            AttributeDefinition(
                key="rated_input_voltage",
                display_name="Rated Input Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated normal AC input voltage of the UPS, line-to-line for three-phase inputs."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=3,
            ),
            AttributeDefinition(
                key="rated_output_voltage",
                display_name="Rated Output Voltage (kV)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kV",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated AC output voltage of the UPS, line-to-line for three-phase outputs.",
                requirement_group=None,
                requirement_condition=None,
                display_order=4,
            ),
            AttributeDefinition(
                key="input_phase_count",
                display_name="Input Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Number of electrical phases at the normal AC input.",
                requirement_group=None,
                requirement_condition=None,
                display_order=5,
            ),
            AttributeDefinition(
                key="output_phase_count",
                display_name="Output Phase Count",
                value_type=AttributeValueType.INTEGER,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Number of electrical phases at the AC output.",
                requirement_group=None,
                requirement_condition=None,
                display_order=6,
            ),
            AttributeDefinition(
                key="rated_output_apparent_power",
                display_name="Rated Output Apparent Power",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kVA",
                required=True,
                critical=True,
                allowed_values=(),
                notes="Rated AC output apparent power of the UPS for the specified configuration.",
                requirement_group=None,
                requirement_condition=None,
                display_order=7,
            ),
            AttributeDefinition(
                key="rated_input_current",
                display_name="Rated Input Current",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Rated current at the normal AC input under the stated voltage and loading "
                    "conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=8,
            ),
            AttributeDefinition(
                key="maximum_input_current",
                display_name="Maximum Input Current",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes=(
                    "Maximum current at the normal AC input under the stated supply, loading and "
                    "battery recharge conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=9,
            ),
            AttributeDefinition(
                key="rated_output_current",
                display_name="Rated Output Current",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=False,
                allowed_values=(),
                notes="Rated continuous AC output current of the UPS.",
                requirement_group=None,
                requirement_condition=None,
                display_order=10,
            ),
            AttributeDefinition(
                key="input_short_circuit_current_rating",
                display_name="Input Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Short-circuit current rating (SCCR or IEC Icc) of the normal AC input; "
                    "preserve applicable voltage and protective-device conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=11,
            ),
            AttributeDefinition(
                key="output_short_circuit_current",
                display_name="Output Short-Circuit Current (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Fault-current contribution from the UPS at its AC output. Preserve the "
                    "applicable operating mode, fault type, current basis and associated "
                    "duration. Distinguish from bypass-fed fault current."
                ),
                requirement_group="UPS_INVERTER_FAULT_CURRENT",
                requirement_condition=(
                    "UPS inverter-mode short-circuit contribution is explicitly modeled and "
                    "cannot be inferred from manufacturer/model data."
                ),
                display_order=12,
            ),
            AttributeDefinition(
                key="output_short_circuit_duration",
                display_name="Output Short-Circuit Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Duration associated with the output fault-current contribution.",
                requirement_group=None,
                requirement_condition=None,
                display_order=13,
            ),
            AttributeDefinition(
                key="output_short_circuit_trip_time",
                display_name="Output Short-Circuit Trip Time (ms)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="ms",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Operating time of the UPS output short-circuit protection under the stated "
                    "fault conditions and operating mode."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=14,
            ),
            AttributeDefinition(
                key="upstream_short_circuit_contribution",
                display_name="Upstream Short-Circuit Contribution (A)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Fault-current contribution from the UPS toward an upstream fault under the "
                    "stated operating mode."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=15,
            ),
            AttributeDefinition(
                key="static_bypass_available",
                display_name="Static Bypass Available",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=True,
                critical=True,
                allowed_values=(),
                notes="Whether the UPS includes an internal static bypass path.",
                requirement_group=None,
                requirement_condition=None,
                display_order=16,
            ),
            AttributeDefinition(
                key="separate_bypass_input",
                display_name="Separate Bypass Input",
                value_type=AttributeValueType.BOOLEAN,
                canonical_unit=None,
                required=False,
                critical=True,
                allowed_values=(),
                notes="Whether the UPS is configured with a separate AC bypass input.",
                requirement_group="UPS_STATIC_BYPASS_INPUT",
                requirement_condition="static_bypass_available = TRUE",
                display_order=17,
            ),
            AttributeDefinition(
                key="rated_bypass_current",
                display_name="Rated Bypass Current",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="A",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated continuous current of the UPS bypass path.",
                requirement_group="UPS_STATIC_BYPASS_RATING",
                requirement_condition="static_bypass_available = TRUE",
                display_order=18,
            ),
            AttributeDefinition(
                key="bypass_short_circuit_current_rating",
                display_name="Bypass Short-Circuit Current Rating (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Short-circuit current rating of the UPS bypass input or path; preserve "
                    "applicable voltage and protective-device conditions."
                ),
                requirement_group="UPS_STATIC_BYPASS_RATING",
                requirement_condition="static_bypass_available = TRUE",
                display_order=19,
            ),
            AttributeDefinition(
                key="bypass_short_time_withstand_current",
                display_name="Bypass Short-time Withstand Current (kA)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="kA",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Rated RMS short-time withstand current of the static bypass path (Icw or "
                    "equivalent); preserve the associated withstand duration and "
                    "protective-device conditions."
                ),
                requirement_group="UPS_BYPASS_SHORT_TIME_PAIR",
                requirement_condition="Either bypass short-time withstand field is supplied.",
                display_order=20,
            ),
            AttributeDefinition(
                key="bypass_short_time_withstand_duration",
                display_name="Bypass Short-time Withstand Duration (s)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="s",
                required=False,
                critical=True,
                allowed_values=(),
                notes="Rated duration associated with the bypass short-time withstand current.",
                requirement_group="UPS_BYPASS_SHORT_TIME_PAIR",
                requirement_condition="Either bypass short-time withstand field is supplied.",
                display_order=21,
            ),
            AttributeDefinition(
                key="fault_transfer_to_bypass_time",
                display_name="Fault Transfer To Bypass Time (ms)",
                value_type=AttributeValueType.NUMBER,
                canonical_unit="ms",
                required=False,
                critical=True,
                allowed_values=(),
                notes=(
                    "Transfer time from inverter to bypass in response to a fault under the "
                    "stated conditions."
                ),
                requirement_group=None,
                requirement_condition=None,
                display_order=22,
            ),
        ),
        requirements=tuple(
            row
            for row in REQUIREMENT_ROWS
            if isinstance(row, RequirementRule) and row.equipment_type == EquipmentType.UPS
        ),
    ),
)

REGISTRY = RegistryDefinition("registry-v1", EQUIPMENT_DEFINITIONS, UNIT_FAMILIES, REQUIREMENT_ROWS)
