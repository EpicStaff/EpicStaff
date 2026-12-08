import io

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from rbac.models import Organization, OrganizationUser


@pytest.mark.django_db
def test_creates_superadmin_in_the_named_default_org():
    call_command(
        "create_superadmin",
        "--email",
        "ops@example.com",
        "--password-stdin",
        "--org-name",
        "Acme Inc",
        stdin=io.StringIO("StrongPass123!\n"),
        stdout=io.StringIO(),
    )

    user = get_user_model().objects.get(email="ops@example.com")
    assert user.is_superadmin is True
    assert user.check_password("StrongPass123!")
    organization = Organization.objects.get(is_default=True)
    assert organization.name == "Acme Inc"
    assert list(OrganizationUser.objects.filter(user=user).values_list("org_id", flat=True)) == [
        organization.id
    ]


@pytest.mark.django_db
def test_is_idempotent_when_a_user_already_exists():
    get_user_model().objects.create_user(
        email="existing@example.com", password="StrongPass123!"
    )

    # No stdin supplied: proves the existence check runs before any prompt,
    # so an operator is never asked for a password that cannot be used.
    call_command("create_superadmin", "--email", "ops@example.com", stdout=io.StringIO())

    assert list(get_user_model().objects.values_list("email", flat=True)) == [
        "existing@example.com"
    ]


@pytest.mark.django_db
def test_org_name_does_not_rename_an_existing_default_org():
    Organization.objects.create(name="Renamed By Operator", is_default=True)

    call_command(
        "create_superadmin",
        "--email",
        "ops@example.com",
        "--password-stdin",
        "--org-name",
        "Acme Inc",
        stdin=io.StringIO("StrongPass123!\n"),
        stdout=io.StringIO(),
    )

    assert Organization.objects.get(is_default=True).name == "Renamed By Operator"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("password_stdin_flag", "stdin"),
    [
        (["--password-stdin"], "123\n"),
        (["--password-stdin"], "\n"),
        ([], ""),
    ],
    ids=["weak-password", "empty-stdin", "no-tty-without-password-stdin"],
)
def test_unusable_password_input_creates_no_user(password_stdin_flag, stdin):
    with pytest.raises(CommandError):
        call_command(
            "create_superadmin",
            "--email",
            "ops@example.com",
            *password_stdin_flag,
            stdin=io.StringIO(stdin),
            stdout=io.StringIO(),
        )

    assert get_user_model().objects.count() == 0
