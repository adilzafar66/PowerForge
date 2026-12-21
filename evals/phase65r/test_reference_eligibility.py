from types import SimpleNamespace

import pytest
from evals.phase65r.reference_eligibility import eligibility


@pytest.mark.parametrize(
    ("kind", "poles", "expected"),
    [
        ("LV_BREAKER", [1], "exclude"),
        ("LV_BREAKER", [2], "exclude"),
        ("LV_BREAKER", [3], "retain"),
        ("LV_BREAKER", [4], "exclude"),
        ("LV_BREAKER", [], "review"),
        ("LV_BREAKER", [2, 3], "review"),
        ("LV_BREAKER", ["3"], "review"),
        ("DOUBLE_THROW_SWITCH", [4], "retain"),
        ("SYNCHRONOUS_GENERATOR", [4], "retain"),
    ],
)
def test_reference_eligibility_is_equipment_specific(kind, poles, expected):
    occurrence = SimpleNamespace(
        equipment_type=kind,
        fields=[SimpleNamespace(key="pole_count", value=pole) for pole in poles],
    )
    assert eligibility(occurrence)[0] == expected
