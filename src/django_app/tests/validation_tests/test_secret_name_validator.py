import pytest
from django.core.exceptions import ValidationError

from tables.validators.secret_name_validator import validate_secret_name


@pytest.mark.parametrize(
    "name",
    ["OPENAI_KEY", "Ключ_2 prod-key.v1", "²"],
    ids=["ascii", "unicode-letters-and-separators", "unicode-number"],
)
def test_accepts_letters_digits_space_underscore_dash_and_dot(name):
    validate_secret_name(name)


@pytest.mark.parametrize(
    "name",
    ["a{b", "a)b", 'a"b', "a:b", "a\nb", "a\x00b", "", "a\u0301"],
    ids=["brace", "paren", "quote", "colon", "newline", "nul", "empty", "combining-mark"],
)
def test_rejects_any_other_character(name):
    with pytest.raises(ValidationError) as error:
        validate_secret_name(name)

    assert error.value.code == "invalid_secret_name"
