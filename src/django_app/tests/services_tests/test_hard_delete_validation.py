import pytest

from rbac.exceptions import FormValidationError
from rbac.validation.hard_delete import HardDeleteValidationService


@pytest.mark.parametrize("value", [1, ["delete-a@x.com"]])
def test_non_string_phrase_is_refused_without_echoing_the_value(value):
    with pytest.raises(FormValidationError) as caught:
        HardDeleteValidationService().extract_verification_phrase({"verification_phrase": value})

    field_errors = caught.value.field_errors
    assert list(field_errors) == ["verification_phrase"]
    assert str(value) not in str(field_errors)
