"""The default virtual environment of an organization, set and removed through the gateway.

The mark lives only on the binding: the sandbox never learns which venv is a default.
The sandbox is the external boundary and the only thing replaced, by the in-memory
stand-in of `tests.sandbox_fake`.
"""

from unittest.mock import MagicMock

import pytest
from rest_framework import status
from src.shared.models import UserAction
from user_audit import recorder

from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sandbox_fake import patched_sandbox

VENVS_URL = "/api/venvs/"


@pytest.fixture
def sandbox():
    with patched_sandbox() as fake:
        yield fake


@pytest.fixture
def org_client(client_as, acme):
    """Make a client of a user, with Acme as the active organization."""

    def _make(user):
        client = client_as(user)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        return client

    return _make


@pytest.fixture
def admin_client(org_client, admin_acme):
    return org_client(admin_acme)


def _default_url(binding) -> str:
    return f"{VENVS_URL}{binding.pk}/default/"


def _defaults(client) -> dict[int, bool]:
    """Each listed venv's id and its `is_default`."""
    response = client.get(VENVS_URL)
    assert response.status_code == status.HTTP_200_OK
    return {venv["id"]: venv["is_default"] for venv in response.data["result"]}


@pytest.mark.django_db
def test_setting_a_default_takes_the_mark_off_the_previous_one(admin_client, acme, sandbox):
    first = sandbox.add_venv(acme, "first")
    second = sandbox.add_venv(acme, "second")

    assert admin_client.post(_default_url(first)).status_code == status.HTTP_200_OK
    assert _defaults(admin_client) == {first.pk: True, second.pk: False}

    assert admin_client.post(_default_url(second)).status_code == status.HTTP_200_OK
    # Setting the current default again changes nothing.
    assert admin_client.post(_default_url(second)).status_code == status.HTTP_200_OK

    assert _defaults(admin_client) == {first.pk: False, second.pk: True}
    assert admin_client.get(f"{VENVS_URL}{second.pk}/").data["is_default"] is True


@pytest.mark.django_db
def test_removing_the_default_leaves_the_organization_without_one(admin_client, acme, sandbox):
    default = sandbox.add_venv(acme, "default")
    other = sandbox.add_venv(acme, "other")
    admin_client.post(_default_url(default))

    # Removing the mark from a venv that does not carry it changes nothing.
    assert admin_client.delete(_default_url(other)).status_code == status.HTTP_200_OK
    assert _defaults(admin_client) == {default.pk: True, other.pk: False}

    assert admin_client.delete(_default_url(default)).status_code == status.HTTP_200_OK
    assert admin_client.delete(_default_url(default)).status_code == status.HTTP_200_OK

    assert _defaults(admin_client) == {default.pk: False, other.pk: False}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("build_status", "expected_status", "becomes_default"),
    [
        ("failed", status.HTTP_409_CONFLICT, False),
        ("processing", status.HTTP_200_OK, True),
        ("completed", status.HTTP_200_OK, True),
    ],
)
def test_only_a_venv_whose_build_did_not_fail_can_become_the_default(
    admin_client, acme, sandbox, build_status, expected_status, becomes_default
):
    binding = sandbox.add_venv(acme, "data", status=build_status)

    response = admin_client.post(_default_url(binding))

    assert response.status_code == expected_status
    if expected_status == status.HTTP_409_CONFLICT:
        assert error_codes(response.data) == ["venv_build_failed"]
    assert _defaults(admin_client) == {binding.pk: becomes_default}


@pytest.mark.django_db
def test_setting_the_default_again_after_its_build_failed_changes_nothing(admin_client, acme, sandbox):
    """A repeat is idempotent even once a rebuild of the default has failed."""
    binding = sandbox.add_venv(acme, "data")
    admin_client.post(_default_url(binding))
    sandbox.venvs[binding.resource_id]["status"] = "failed"

    assert admin_client.post(_default_url(binding)).status_code == status.HTTP_200_OK
    assert _defaults(admin_client) == {binding.pk: True}


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["post", "delete"])
def test_a_venv_of_another_organization_or_in_the_recycle_bin_is_not_found(
    admin_client, acme, beta, sandbox, method
):
    foreign = sandbox.add_venv(beta, "foreign")
    binned = sandbox.add_venv(acme, "binned")
    admin_client.delete(f"{VENVS_URL}{binned.pk}/")

    for binding in (foreign, binned):
        response = getattr(admin_client, method)(_default_url(binding))
        assert response.status_code == status.HTTP_404_NOT_FOUND

    foreign.refresh_from_db()
    assert foreign.is_default is False


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["post", "delete"])
def test_changing_the_default_needs_permission_to_update_venvs(
    org_client, member_only, viewer_only, acme, sandbox, method
):
    binding = sandbox.add_venv(acme, "data")

    viewer_response = getattr(org_client(viewer_only), method)(_default_url(binding))
    member_response = getattr(org_client(member_only), method)(_default_url(binding))

    assert viewer_response.status_code == status.HTTP_403_FORBIDDEN
    assert member_response.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_a_deleted_default_comes_back_from_the_recycle_bin_without_the_mark(
    admin_client, acme, sandbox
):
    binding = sandbox.add_venv(acme, "data")
    admin_client.post(_default_url(binding))

    assert admin_client.delete(f"{VENVS_URL}{binding.pk}/").status_code == status.HTTP_204_NO_CONTENT
    assert admin_client.post(f"{VENVS_URL}{binding.pk}/restore/").status_code == status.HTTP_200_OK

    assert _defaults(admin_client) == {binding.pk: False}


@pytest.mark.django_db
def test_only_changes_of_the_default_are_recorded_as_updates(
    admin_client, acme, sandbox, monkeypatch, settings, django_capture_on_commit_callbacks
):
    settings.USER_AUDIT_TRAIL_ENABLED = True
    sent_events = []
    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: MagicMock(send=sent_events.extend))
    binding = sandbox.add_venv(acme, "data")

    # The repeats change nothing, so they are not recorded.
    for request in (admin_client.post, admin_client.post, admin_client.delete, admin_client.delete):
        with django_capture_on_commit_callbacks(execute=True):
            request(_default_url(binding))

    assert [(event.action, event.target_id, event.target_name) for event in sent_events] == [
        (UserAction.UPDATED, str(binding.pk), "data"),
        (UserAction.UPDATED, str(binding.pk), "data"),
    ]


@pytest.mark.django_db
def test_removing_the_default_does_not_need_the_sandbox(admin_client, acme, sandbox):
    """The sandbox is asked only for the name that labels the user action."""
    binding = sandbox.add_venv(acme, "data")
    admin_client.post(_default_url(binding))
    sandbox.venv_client.retrieve.side_effect = RuntimeError("sandbox unreachable")

    assert admin_client.delete(_default_url(binding)).status_code == status.HTTP_200_OK

    binding.refresh_from_db()
    assert binding.is_default is False
