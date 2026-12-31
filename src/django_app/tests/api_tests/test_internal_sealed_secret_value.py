"""The internal endpoint the chat service reads a secret through: a user's token, an org and a
secret id in, the value sealed with the transport key out.

Presentation tests over HTTP, through the real authentication, with real access tokens.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from loguru import logger
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from rest_framework import status
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from tables.services.secrets import secret_service

from tests.entity_permission_fixtures import give_rule
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sealed_values import open_sealed

pytestmark = pytest.mark.django_db

URL = "/api/internal/secrets/sealed-value/"
SECRET_VALUE = "7654321098:plain-bot-token-from-the-secret"
UNKNOWN_ID = 2_000_000_000


@pytest.fixture
def system_client(api_client, env_api_key):
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key)
    return api_client


@pytest.fixture
def scene(acme, beta, custom_role_user, superadmin):
    """A member of Acme who may view and use secrets, a secret of Acme's, and who and what else a
    request may name."""
    return SimpleNamespace(
        org=acme,
        other_org=beta,
        user=custom_role_user(acme, "user@example.com", {ResourceType.SECRETS: Permission.READ | Permission.USE}),
        user_without_use=custom_role_user(
            acme,
            "without-use@example.com",
            {ResourceType.SECRETS: Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE},
        ),
        superadmin=superadmin,
        secret=secret_service.create(text=SECRET_VALUE, org=acme, name="BOT_TOKEN"),
    )


@pytest.fixture
def logged(caplog):
    """Everything logged while the test runs, at every level, as one text."""
    caplog.set_level("DEBUG")
    messages: list[str] = []
    sink_id = logger.add(messages.append, level="TRACE")
    yield lambda: "".join(messages) + caplog.text
    logger.remove(sink_id)


def _token(user) -> str:
    return str(AccessToken.for_user(user))


def _body(scene, **overrides) -> dict:
    return {
        "token": _token(scene.user),
        "org_id": scene.org.id,
        "secret_id": scene.secret.pk,
        **overrides,
    }


@pytest.mark.parametrize("caller", ["user", "superadmin"])
def test_answers_the_value_sealed_for_transport_and_never_in_plain_text(system_client, scene, logged, caller):
    """A superadmin may act in any active org without being its member."""
    response = system_client.post(URL, _body(scene, token=_token(getattr(scene, caller))), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(response.json()) == ["value"]
    assert open_sealed(response.json()["value"]) == SECRET_VALUE
    assert SECRET_VALUE not in response.content.decode()
    assert SECRET_VALUE not in logged()


@pytest.mark.parametrize(
    ("caller", "expected_status"),
    [
        ("anonymous", status.HTTP_401_UNAUTHORIZED),
        ("jwt-user", status.HTTP_403_FORBIDDEN),
        ("user-api-key", status.HTTP_403_FORBIDDEN),
    ],
)
def test_only_the_system_api_key_may_ask(api_client, issue_api_key, scene, caller, expected_status):
    if caller == "jwt-user":
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {_token(scene.user)}")
    elif caller == "user-api-key":
        raw_key, _ = issue_api_key(user=scene.user, org=scene.org)
        api_client.credentials(HTTP_X_API_KEY=raw_key)

    response = api_client.post(URL, _body(scene), format="json")

    assert response.status_code == expected_status, response.content


# Each case changes the scene where it has to and returns the body to send.


def _expired_token(scene):
    token = AccessToken.for_user(scene.user)
    token.set_exp(lifetime=-timedelta(minutes=5))
    return _body(scene, token=str(token))


def _token_of_a_previous_password(scene):
    body = _body(scene)
    scene.user.set_password("AnotherStrongPass123!")
    scene.user.save(update_fields=["password"])
    return body


def _token_of_a_deactivated_user(scene):
    body = _body(scene)
    scene.user.is_active = False
    scene.user.save(update_fields=["is_active"])
    return body


def _inactive_org(scene, *, caller):
    scene.org.is_active = False
    scene.org.save(update_fields=["is_active"])
    return _body(scene, token=_token(getattr(scene, caller)))


def _binned_secret(scene):
    scene.secret.delete()
    return _body(scene)


def _system_secret(scene):
    system_secret = secret_service.create(text=SECRET_VALUE, org=scene.org, name="STORAGE", system=True)
    return _body(scene, secret_id=system_secret.pk)


def _secret_of_another_org(scene):
    foreign = secret_service.create(text=SECRET_VALUE, org=scene.other_org, name="FOREIGN")
    return _body(scene, secret_id=foreign.pk)


def _secret_in_view_without_use(scene):
    give_rule(OrganizationUser.objects.get(user=scene.user).role, scene.secret, Permission.READ)
    return _body(scene)


@pytest.mark.parametrize(
    ("spoil", "expected_status"),
    [
        pytest.param(lambda scene: _body(scene, token=None), 400, id="no-token"),
        pytest.param(lambda scene: _body(scene, org_id=0), 400, id="org-id-below-1"),
        pytest.param(lambda scene: _body(scene, secret_id=0), 400, id="secret-id-below-1"),
        pytest.param(lambda scene: _body(scene, token="not-a-token"), 401, id="garbage-token"),
        pytest.param(lambda scene: _body(scene, token=str(RefreshToken.for_user(scene.user))), 401, id="refresh-token"),
        pytest.param(_expired_token, 401, id="expired-token"),
        pytest.param(_token_of_a_previous_password, 401, id="revoked-token"),
        pytest.param(_token_of_a_deactivated_user, 401, id="inactive-user"),
        pytest.param(lambda scene: _body(scene, org_id=scene.other_org.id), 404, id="not-a-member"),
        pytest.param(lambda scene: _body(scene, org_id=UNKNOWN_ID), 404, id="unknown-org"),
        pytest.param(lambda scene: _inactive_org(scene, caller="user"), 404, id="member-of-an-inactive-org"),
        pytest.param(lambda scene: _inactive_org(scene, caller="superadmin"), 404, id="superadmin-in-an-inactive-org"),
        pytest.param(lambda scene: _body(scene, token=_token(scene.user_without_use)), 403, id="without-use"),
        # The permission is checked first, so ids that exist cannot be told from ids that do not.
        pytest.param(
            lambda scene: _body(scene, token=_token(scene.user_without_use), secret_id=UNKNOWN_ID),
            403,
            id="without-use-asking-for-an-unknown-secret",
        ),
        pytest.param(_secret_in_view_without_use, 403, id="secret-in-view-without-use"),
        pytest.param(lambda scene: _body(scene, secret_id=UNKNOWN_ID), 404, id="unknown-secret"),
        pytest.param(_secret_of_another_org, 404, id="secret-of-another-org"),
        pytest.param(_binned_secret, 404, id="binned-secret"),
        pytest.param(_system_secret, 404, id="system-secret"),
    ],
)
def test_refusals_answer_no_value(system_client, scene, logged, spoil, expected_status):
    # The same request is answered before it is spoiled, so the refusal is the case's own.
    assert system_client.post(URL, _body(scene), format="json").status_code == status.HTTP_200_OK

    response = system_client.post(URL, spoil(scene), format="json")

    assert response.status_code == expected_status, response.content
    assert "value" not in response.json()
    assert SECRET_VALUE not in response.content.decode()
    assert SECRET_VALUE not in logged()


def test_a_secret_hidden_from_the_user_is_answered_like_an_unknown_one(system_client, scene):
    give_rule(OrganizationUser.objects.get(user=scene.user).role, scene.secret, 0)

    hidden = system_client.post(URL, _body(scene), format="json")
    unknown = system_client.post(URL, _body(scene, secret_id=UNKNOWN_ID), format="json")

    assert hidden.status_code == status.HTTP_404_NOT_FOUND, hidden.content
    assert hidden.json() == unknown.json()
