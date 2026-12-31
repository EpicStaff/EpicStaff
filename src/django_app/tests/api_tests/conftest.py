"""Fixtures shared by several api_tests modules.

Fixtures that take `client_as`, `admin_acme` or `acme` need the cross-org fixtures
(`from tests.rbac_cross_org_fixtures import *`) in the test module.
"""

import pytest
from rbac.models.enums import Permission, ResourceType
from ai_models.models import LLMConfig
from tables.models.python_models import PythonCode
from tables.services.secrets import secret_service
from tests.api_tests.role_grant_clients import FULL_CRUD, client_with_grants
from tests.helpers import InlineExecutor
from tests.sandbox_fake import patched_sandbox
from tools.models import PythonCodeTool
from user_audit import background, recorder


@pytest.fixture(params=[False, True], ids=["plain-http", "https"])
def refresh_cookie_secure(request, settings):
    """Run a test once per refresh cookie: `auth.refresh` (plain http) and `__Host-auth.refresh`."""
    settings.REFRESH_COOKIE_SECURE = request.param
    return request.param


@pytest.fixture(autouse=True)
def sandbox_for_bin_case(request):
    """A sandbox stand-in for a test parametrized with a recycle-bin case that needs one."""
    callspec = getattr(request.node, "callspec", None)
    case = callspec.params.get("case") if callspec is not None else None
    if not getattr(case, "needs_sandbox", False):
        yield None
        return
    with patched_sandbox() as fake:
        yield fake


@pytest.fixture
def retention_seven_days(settings):
    # A developer's local .env can set DJANGO_RECYCLE_BIN_RETENTION_DAYS.
    settings.RECYCLE_BIN_RETENTION_DAYS = 7


@pytest.fixture
def acme_admin_client(client_as, admin_acme, acme):
    """An Acme org admin with Acme as the active org."""
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def sent_audit_events(monkeypatch, settings):
    """The user-action records sent to auditor, captured in a list instead of sent.

    Records go out after commit, so run the request under
    `django_capture_on_commit_callbacks(execute=True)`.
    """
    settings.USER_AUDIT_TRAIL_ENABLED = True
    events = []

    class _RecordingSender:
        def send(self, batch):
            events.extend(batch)

    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: _RecordingSender())
    monkeypatch.setattr(background, "executor", InlineExecutor())
    return events


@pytest.fixture
def secret_a(default_org):
    return secret_service.create(
        text="sk-fkuse-a", org=default_org, name="FKUSE_SECRET_A"
    )


@pytest.fixture
def llm_config_pointing_at_secret_a(gpt_4o_llm, default_org, secret_a) -> LLMConfig:
    return LLMConfig.objects.create(
        custom_name="fkuse-llm-config",
        model=gpt_4o_llm,
        api_key_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def python_code_tool_pointing_at_secret_a(default_org, secret_a) -> PythonCodeTool:
    python_code = PythonCode.objects.create(
        code="def main(**kwargs):\n    return 1\n",
        entrypoint="main",
        global_kwargs={},
    )
    python_code.secrets.set([secret_a])
    return PythonCodeTool.objects.create(
        name="fkuse-python-code-tool",
        description="fkuse python code tool",
        python_code=python_code,
        org=default_org,
    )


@pytest.fixture
def no_use_client_6b(db, django_user_model, default_org):
    """Holds READ (not USE) on secrets, plus full CRUD on the resources 6b's five viewsets gate on.

    USE on flows too: saving a flow with a trigger node needs it, and these tests are about secrets.
    """
    return client_with_grants(
        org=default_org,
        django_user_model=django_user_model,
        email="fkuse6b_nouse@example.com",
        resource_permissions={
            ResourceType.SECRETS.value: int(Permission.READ),
            ResourceType.LLM_CONFIGS.value: FULL_CRUD,
            ResourceType.VOICE.value: FULL_CRUD,
            ResourceType.TOOLS.value: FULL_CRUD,
            ResourceType.FLOWS.value: FULL_CRUD | int(Permission.USE),
        },
    )


@pytest.fixture
def use_client_6b(db, django_user_model, default_org):
    """Holds READ + USE on secrets, plus full CRUD on the resources 6b's five viewsets gate on.

    USE on flows too: saving a flow with a trigger node needs it, and these tests are about secrets.
    """
    return client_with_grants(
        org=default_org,
        django_user_model=django_user_model,
        email="fkuse6b_use@example.com",
        resource_permissions={
            ResourceType.SECRETS.value: int(Permission.READ | Permission.USE),
            ResourceType.LLM_CONFIGS.value: FULL_CRUD,
            ResourceType.VOICE.value: FULL_CRUD,
            ResourceType.TOOLS.value: FULL_CRUD,
            ResourceType.FLOWS.value: FULL_CRUD | int(Permission.USE),
        },
    )
