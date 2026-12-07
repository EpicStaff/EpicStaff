import pytest

from rbac.exceptions import FormValidationError
from rbac.validation.auth import AuthValidationService
from rbac.validation.user import UserValidationService

PASSWORD = "StrongPass123!"

ACCEPTED_EMAILS = [
    "john.smith@gmail.com",
    "john+newsletter@gmail.com",
    "x" * 64 + "@gmail.com",
]

REJECTED_EMAILS = [
    "---@gmail.com",
    "john smith@gmail.com",
    "john%smith@gmail.com",
    "john@localhost",
    "john..smith@gmail.com",
    "x" * 65 + "@gmail.com",
    # Kelvin sign: Django's case-insensitive regex lets it through as "K".
    "Kate@x.com",
    "john@bücher.de",
]


@pytest.fixture(params=["first_setup", "reset_user", "create_user"])
def validate_creation(request):
    return {
        "first_setup": AuthValidationService().validate_first_setup,
        "reset_user": AuthValidationService().validate_reset_user,
        "create_user": UserValidationService().validate_create_user,
    }[request.param]


@pytest.mark.parametrize("email", ACCEPTED_EMAILS)
def test_creation_accepts_common_email(validate_creation, email):
    assert validate_creation({"email": email, "password": PASSWORD})["email"] == email


@pytest.mark.parametrize("email", REJECTED_EMAILS)
def test_creation_rejects_unusual_email(validate_creation, email):
    with pytest.raises(FormValidationError) as caught:
        validate_creation({"email": email, "password": PASSWORD})

    assert "email" in {error["field"] for error in caught.value.errors}


@pytest.mark.parametrize(
    "validate",
    [
        lambda email: AuthValidationService().validate_password_reset_request({"email": email}),
        lambda email: UserValidationService().validate_add_member(
            {"org_id": 1, "role_id": 3, "email": email}
        ),
    ],
    ids=["password-reset-request", "add-member"],
)
def test_existing_accounts_with_unusual_emails_stay_reachable(validate):
    assert validate("---@gmail.com")["email"] == "---@gmail.com"
