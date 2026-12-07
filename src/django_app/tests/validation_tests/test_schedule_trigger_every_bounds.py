"""A repeat schedule's `every` is bounded per unit.

Invariant: `every` up to the unit's maximum is accepted; one more is rejected on `every`.
The maximum is one year in each unit, so every saved node runs at least once a year and
is one the Manager schedules. A stored node that already holds a larger value (saved before the
bound existed) stays editable while inactive, until its interval changes or it is activated.
"""

from datetime import UTC, datetime

import pytest

from tables.exceptions import ScheduleTriggerValidationError
from tables.models.graph_models import ScheduleTriggerNode
from tables.validators.schedule_trigger_validator import ScheduleTriggerValidator

# Days, weeks and months are pinned through the endpoint in
# tests/api_tests/test_schedule_trigger_interval_bounds.py.
LIMITS = [
    pytest.param("seconds", 31_536_000, id="seconds"),
    pytest.param("minutes", 525_600, id="minutes"),
    pytest.param("hours", 8_760, id="hours"),
]


def _repeat_state(every: int, unit: str) -> dict:
    return {
        "is_active": True,
        "run_mode": "repeat",
        "timezone": "UTC",
        "start_date_time": datetime(2030, 1, 1, 9, 0, tzinfo=UTC),
        "every": every,
        "unit": unit,
        "weekdays": None,
        "end_type": "never",
        "end_date_time": None,
        "max_runs": None,
    }


@pytest.mark.parametrize(("unit", "limit"), LIMITS)
def test_every_is_bounded_at_the_unit_maximum(unit, limit):
    ScheduleTriggerValidator().validate(_repeat_state(limit, unit))

    with pytest.raises(ScheduleTriggerValidationError) as error:
        ScheduleTriggerValidator().validate(_repeat_state(limit + 1, unit))

    assert set(error.value.detail) == {"every"}


def _stored_node(every: int, unit: str) -> ScheduleTriggerNode:
    return ScheduleTriggerNode(run_mode="repeat", every=every, unit=unit)


@pytest.mark.parametrize(
    ("stored", "written"),
    [
        pytest.param(None, (53, "weeks"), id="new-inactive-node"),
        pytest.param((13, "days"), (13, "months"), id="changing-unit"),
        pytest.param((12, "months"), (13, "months"), id="raising-a-valid-every"),
    ],
)
def test_an_inactive_node_is_rejected_unless_it_keeps_its_stored_every(stored, written):
    state = _repeat_state(*written) | {"is_active": False}
    instance = _stored_node(*stored) if stored else None

    with pytest.raises(ScheduleTriggerValidationError) as error:
        ScheduleTriggerValidator().validate(state, instance)

    assert set(error.value.detail) == {"every"}
