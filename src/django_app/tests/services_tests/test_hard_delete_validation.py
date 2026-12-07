import pytest

from rbac.exceptions import FormValidationError
from rbac.validation.hard_delete import HardDeleteValidationService


@pytest.mark.parametrize("value", [1, ["delete-a@x.com"]])
def test_non_string_phrase_is_refused_without_echoing_the_value(value):
    with pytest.raises(FormValidationError) as caught:
        HardDeleteValidationService().extract_verification_phrase({"verification_phrase": value})

    [error] = caught.value.errors
    assert (error["field"], error["value"]) == ("verification_phrase", "***")
