import pytest
from django.test import override_settings
from django.urls import reverse

from tables.import_export.constants import IMPORT_VERSION
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

URL_NAME = "system_info"


@pytest.fixture
def member_client(client_as, member_only):
    return client_as(member_only)


@pytest.mark.django_db
@pytest.mark.parametrize("realtime_enabled", [True, False])
@override_settings(
    EPICSTAFF_VERSION="v1.6.0",
    EPICSTAFF_GIT_REF="main",
    EPICSTAFF_GIT_SHA="3f9c2a1e" + "0" * 32,
    EPICSTAFF_COMMIT_DATE="2026-11-24T14:02:00+02:00",
    CHAT_ENABLED=True,
    DASHBOARD_ENABLED=False,
    PLUGINS_ENABLED=False,
    SESSION_AUDIT_TRAIL_ENABLED=True,
    USER_AUDIT_TRAIL_ENABLED=False,
    TIME_ZONE="Europe/Kyiv",
)
def test_a_member_reads_build_identity_and_feature_flags(member_client, realtime_enabled):
    with override_settings(REALTIME_ENABLED=realtime_enabled):
        response = member_client.get(reverse(URL_NAME))

    assert response.status_code == 200
    assert response.json() == {
        "version": "v1.6.0",
        "git_ref": "main",
        "git_sha": "3f9c2a1e" + "0" * 32,
        "commit_date": "2026-11-24T14:02:00+02:00",
        "import_version": IMPORT_VERSION,
        "timezone": "Europe/Kyiv",
        "features": {
            "chats": True,
            "dashboard": False,
            "plugins": False,
            "realtime": realtime_enabled,
            "session_audit": True,
            "user_audit": False,
        },
    }


@pytest.mark.django_db
@override_settings(
    EPICSTAFF_VERSION="",
    EPICSTAFF_GIT_REF="",
    EPICSTAFF_GIT_SHA="",
    EPICSTAFF_COMMIT_DATE="",
)
def test_empty_build_values_are_null(member_client):
    body = member_client.get(reverse(URL_NAME)).json()

    assert (body["version"], body["git_ref"], body["git_sha"], body["commit_date"]) == (
        None,
        None,
        None,
        None,
    )
