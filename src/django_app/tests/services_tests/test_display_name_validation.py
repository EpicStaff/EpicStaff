"""Display-name rules the endpoint tests do not reach.

Trimming, null and a blank name on the creation endpoints are pinned through the API
(test_rbac_auth, test_reset_user_response, test_rbac_user_management); here are the
255-character column limit, non-string values, and the profile PATCH refusals.
"""

import pytest

from rbac.exceptions import FormValidationError
from rbac.validation.auth import AuthValidationService
from rbac.validation.user import UserValidationService

CREDENTIALS = {"email": "jane@example.com", "password": "StrongPass123!"}


@pytest.fixture(params=["first_setup", "reset_user", "create_user"])
def validate_creation(request):
    auth_validator, user_validator = AuthValidationService(), UserValidationService()
    return {
        "first_setup": auth_validator.validate_first_setup,
        "reset_user": auth_validator.validate_reset_user,
        "create_user": user_validator.validate_create_user,
    }[request.param]


def _refused_fields(validate, body):
    with pytest.raises(FormValidationError) as caught:
        validate(body)
    return [error["field"] for error in caught.value.errors]


@pytest.mark.parametrize("submitted", ["x" * 256, ["Jane"]], ids=["over-255", "list"])
def test_creation_refuses_an_over_long_or_non_string_display_name(validate_creation, submitted):
    assert _refused_fields(validate_creation, {**CREDENTIALS, "display_name": submitted}) == [
        "display_name"
    ]


def test_creation_applies_the_length_limit_after_trimming(validate_creation):
    cleaned = validate_creation({**CREDENTIALS, "display_name": "  " + "x" * 255 + " "})

    assert cleaned["display_name"] == "x" * 255


@pytest.mark.parametrize("submitted", ["", "   ", "x" * 256, 42], ids=["empty", "blank", "over-255", "int"])
def test_profile_patch_refuses_an_invalid_display_name(submitted):
    assert _refused_fields(
        UserValidationService().validate_profile_patch, {"display_name": submitted}
    ) == ["display_name"]
