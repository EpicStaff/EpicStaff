from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from rbac.access.builtin_roles import BuiltInRoleSeeder
from rbac.models import ApiKey, Organization, OrganizationUser, Role
from rbac.identity.api_keys.generator import ApiKeyGenerator
from rbac.identity.passwords import reset_dispatcher
from utils.throttling import FixedWindowRateThrottle

from .helpers import InlineExecutor
from .knowledge_content import InMemoryKnowledgeBucket

# Import shared fixtures (graph, agent, session_data, etc.)
from .fixtures import *  # noqa: F401,F403


@pytest.fixture(autouse=True)
def knowledge_bucket(monkeypatch):
    """Keep every test's knowledge document files in memory instead of object storage."""
    bucket = InMemoryKnowledgeBucket()
    monkeypatch.setattr(
        "tables.services.knowledge_services.document_content_storage.knowledge_bucket",
        lambda: bucket,
    )
    yield bucket


@pytest.fixture(scope="session", autouse=True)
def flush_test_db_once(django_db_setup, django_db_blocker):
    """Flush the test DB once per session to remove stale data from previous
    runs, then re-create the built-in roles that `flush` wipes.

    `BuiltInRoleSeeder` is the same code `manage.py seed_builtin_roles` runs at
    container start, so tests see exactly the state in
    `rbac/access/builtin_roles.json`.

    pytest-django creates test databases only when a collected test needs
    one. A run of database-free tests alone leaves the connection on the
    real database from `.env`, and flushing that would wipe a developer's
    data, so the flush only ever targets a database Django created for tests.
    """
    if not connection.settings_dict["NAME"].startswith("test_"):
        return
    with django_db_blocker.unblock():
        call_command("flush", "--noinput")
        BuiltInRoleSeeder().seed()


@pytest.fixture(autouse=True)
def heal_builtin_roles(request):
    """Make sure the built-in Roles exist before every database test.

    A `django_db(transaction=True)` test truncates every table at teardown,
    including the built-in Roles that `flush_test_db_once` seeds once per
    session. That damage cannot be repaired by the offending test: fixture
    teardown is LIFO, and pytest-django's transactional helper is set up
    before anything the test itself requests, so its flush always runs
    *last*. Healing at setup time is therefore the only order-independent
    place to do it.

    Cheap in the common case — one EXISTS query when the rows are present.
    Skipped entirely for tests that never touch the database, so it cannot
    trigger database setup for a pure unit test.
    """
    touches_db = request.node.get_closest_marker("django_db") is not None or bool(
        {"db", "transactional_db"} & set(request.fixturenames)
    )
    if not touches_db:
        return
    if not Role.objects.filter(is_built_in=True).exists():
        BuiltInRoleSeeder().seed()


@pytest.fixture(autouse=True)
def run_password_reset_jobs_inline(monkeypatch):
    """Run password-reset jobs on the test thread instead of the worker pool.

    A pool thread has its own database connection, outside the test's
    transaction: it would not see the test's rows, and its writes would land
    after the test's assertions, or after the test.
    """
    monkeypatch.setattr(
        reset_dispatcher,
        "default_dispatcher",
        reset_dispatcher.PasswordResetDispatcher(executor=InlineExecutor(), max_in_flight=1),
    )
    yield


# Half an hour and half a minute past a whole hour: the middle of every minute and hour window.
THROTTLE_CLOCK = 1_800_001_830.0


@pytest.fixture
def pin_throttle_clock(monkeypatch):
    """Hold the rate throttles' clock still for the whole test.

    Throttle windows are aligned to the wall clock, so a test that runs a throttle up to its
    limit would now and then straddle a window boundary, see its count reset, and get no
    429. A module whose tests reach a limit or read `Retry-After` applies this through
    `pytestmark`; a test that needs another moment patches `timer` on its own throttle class.
    `PluginServiceAccountRateThrottle` reads `time.time()` itself, so this does not hold it.
    """
    monkeypatch.setattr(FixedWindowRateThrottle, "timer", staticmethod(lambda: THROTTLE_CLOCK))


@pytest.fixture(autouse=True)
def clear_default_models_cache():
    from tables.models.base_models import DefaultBaseModel

    DefaultBaseModel._load_cache.clear()
    yield
    DefaultBaseModel._load_cache.clear()


@pytest.fixture
def resources_path():
    return Path("./tests/resources/").resolve()


@pytest.fixture
def tmp_path():
    return Path("./tests/tmp/").resolve()


@pytest.fixture
def media_root(settings, tmp_path_factory):
    """A fresh MEDIA_ROOT: a test transaction's rollback does not remove a stored file.

    Not tmp_path above, which is one directory every test shares.
    """
    media_root = tmp_path_factory.mktemp("media")
    settings.MEDIA_ROOT = str(media_root)
    return media_root


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def mock_telegram_service(mocker):
    return mocker.patch(
        "tables.services.telegram_trigger_service.TelegramTriggerService.register_telegram_trigger"
    )


# -----------------------------------
# RBAC
# -----------------------------------
@pytest.fixture
def superadmin_user(db):
    return get_user_model().objects.create_superuser(
        email="superadmin@example.com",
        password="SuperStrongPass123!",
    )


@pytest.fixture
def default_org(db):
    return Organization.objects.create(name="Default Organization")


@pytest.fixture
def server_without_public_https(settings):
    """A server whose own address Telegram and Twilio cannot call: not https, not public."""
    settings.WEBHOOK_PUBLIC_BASE_URL = "http://localhost"


@pytest.fixture
def server_with_public_https(settings):
    """A server on a public https address, which Telegram and Twilio can call directly."""
    settings.WEBHOOK_PUBLIC_BASE_URL = "https://staff.example.com"


@pytest.fixture
def org_admin_role(db):
    return Role.objects.get(name="Org Admin", is_built_in=True, org__isnull=True)


@pytest.fixture
def regular_user(db, default_org, org_admin_role):
    user = get_user_model().objects.create_user(
        email="user@example.com",
        password="UserStrongPass123!",
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=org_admin_role)
    return user


@pytest.fixture
def jwt_tokens(regular_user):
    refresh = RefreshToken.for_user(regular_user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


@pytest.fixture
def auth_client(api_client, jwt_tokens, default_org) -> APIClient:
    # regular_user is an Org Admin member of default_org; the shared resource
    # fixtures (graph/agent) are created in the same org, so sending the
    # active-org header makes org-scoped endpoints resolve and authorize.
    api_client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {jwt_tokens['access']}",
        HTTP_X_ORGANIZATION_ID=str(default_org.id),
    )
    return api_client


@pytest.fixture
def superadmin_jwt_tokens(superadmin_user):
    refresh = RefreshToken.for_user(superadmin_user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


@pytest.fixture
def superadmin_client(api_client, superadmin_jwt_tokens) -> APIClient:
    api_client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {superadmin_jwt_tokens['access']}"
    )
    return api_client


@pytest.fixture
def superadmin_client_with_org(
    api_client, superadmin_jwt_tokens, default_org
) -> APIClient:
    """Superadmin client with an active-org header set.

    `OrgContextService` requires the `X-Organization-Id` header on every
    request even for a superadmin caller — it only skips the *membership*
    check for superadmins, not the header itself. Endpoints that call
    `get_active_org_id()`/`OrgContextService.resolve()` unconditionally
    (e.g. cross-org storage transfers, which resolve an active org even
    though the actual source/destination orgs come from the payload) need
    this over plain `superadmin_client`.
    """
    api_client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {superadmin_jwt_tokens['access']}",
        HTTP_X_ORGANIZATION_ID=str(default_org.id),
    )
    return api_client


@pytest.fixture
def issue_api_key(db):
    """Factory: create an ApiKey directly (bypasses endpoint/cap) and
    return (raw_key, ApiKey). user=None + key_type=SYSTEM makes a system key.

    A USER key without `org` is bound to the owner's first membership in an active
    org, else to the first org (a superadmin without memberships), else to a new
    one. A SYSTEM key never has an org."""

    def _issue(user=None, org=None, **overrides):
        generated = ApiKeyGenerator.generate()
        key_type = overrides.pop(
            "key_type",
            ApiKey.KeyType.USER if user else ApiKey.KeyType.SYSTEM,
        )
        if key_type == ApiKey.KeyType.SYSTEM:
            org = None
        elif org is None:
            membership = (
                OrganizationUser.objects.filter(user=user, org__is_active=True)
                .order_by("id")
                .first()
            )
            org = (
                membership.org
                if membership
                else Organization.objects.order_by("id").first()
                or Organization.objects.create(name="api-key-test-org")
            )
        key = ApiKey.objects.create(
            name=overrides.pop("name", "test-key"),
            key_type=key_type,
            prefix=generated.prefix,
            key_hash=generated.key_hash,
            created_by=user,
            org=org,
            **overrides,
        )
        return generated.raw_key, key

    return _issue


@pytest.fixture
def env_api_key(issue_api_key):
    return issue_api_key(user=None, name="env-system")


@pytest.fixture
def user_api_key(regular_user, issue_api_key):
    return issue_api_key(user=regular_user, name="user-key")
