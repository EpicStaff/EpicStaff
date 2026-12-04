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

LIMITS = [
    pytest.param("seconds", 31_536_000, id="seconds"),
    pytest.param("minutes", 525_600, id="minutes"),
    pytest.param("hours", 8_760, id="hours"),
    pytest.param("days", 365, id="days"),
    pytest.param("weeks", 52, id="weeks"),
    pytest.param("months", 12, id="months"),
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
def test_every_at_the_unit_maximum_is_accepted(unit, limit):
    ScheduleTriggerValidator().validate(_repeat_state(limit, unit))


@pytest.mark.parametrize(("unit", "limit"), LIMITS)
def test_every_above_the_unit_maximum_is_rejected(unit, limit):
    with pytest.raises(ScheduleTriggerValidationError) as error:
        ScheduleTriggerValidator().validate(_repeat_state(limit + 1, unit))

    assert error.value.detail == {"every": f'Must be <= {limit} for unit="{unit}".'}


def test_every_above_maximum_is_rejected_on_an_inactive_node():
    state = _repeat_state(53, "weeks") | {"is_active": False}

    with pytest.raises(ScheduleTriggerValidationError) as error:
        ScheduleTriggerValidator().validate(state)

    assert "every" in error.value.detail


def _stored_node(every: int, unit: str) -> ScheduleTriggerNode:
    return ScheduleTriggerNode(run_mode="repeat", every=every, unit=unit)


def test_an_inactive_node_keeps_a_stored_every_above_the_maximum():
    # Saved before `every` was bounded: other edits must not be blocked by it.
    state = _repeat_state(13, "months") | {"is_active": False}

    ScheduleTriggerValidator().validate(state, _stored_node(13, "months"))


@pytest.mark.parametrize(
    ("is_active", "stored", "written"),
    [
        pytest.param(True, (13, "months"), (13, "months"), id="activating-the-stored-value"),
        pytest.param(False, (13, "months"), (14, "months"), id="changing-every"),
        pytest.param(False, (13, "days"), (13, "months"), id="changing-unit"),
        pytest.param(False, (12, "months"), (13, "months"), id="raising-a-valid-every"),
    ],
)
def test_every_above_the_maximum_on_a_stored_node_is_rejected(is_active, stored, written):
    state = _repeat_state(*written) | {"is_active": is_active}

    with pytest.raises(ScheduleTriggerValidationError) as error:
        ScheduleTriggerValidator().validate(state, _stored_node(*stored))

    assert error.value.detail == {"every": 'Must be <= 12 for unit="months".'}
