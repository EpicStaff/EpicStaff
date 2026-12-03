import pytest
from proxies.sandbox.models import SandboxVenvBinding
from rest_framework.test import APIRequestFactory

from tables.exceptions import PythonCodeToolConfigSerializerError
from tables.serializers.model_serializers import (
    PythonCodeSerializer,
    PythonCodeToolConfigSerializer,
    PythonCodeToolSerializer,
)
from tables.models import PythonCode, PythonCodeTool
from rbac.models import Organization


def _org_request(org_id: int):
    """A minimal request whose active org is pre-resolved — lets a serializer
    unit test satisfy the org-scoped `tool` field without the full auth stack."""
    request = APIRequestFactory().post("/")
    request._rbac_active_org_id = org_id
    return request


@pytest.mark.django_db
def test_python_code_serializer_basic(default_org):
    venv = SandboxVenvBinding.objects.create(org_id=default_org.id, resource_id="4711")
    code = PythonCode.objects.create(code="print('Hello')", venv=venv)
    serializer = PythonCodeSerializer(code)
    data = serializer.data
    assert data["code"] == "print('Hello')"
    # The venv is the only thing that decides what the code can import. The API
    # names it by its binding, never by the id the sandbox knows it under.
    assert data["venv_id"] == venv.pk


@pytest.mark.django_db
def test_python_code_serializer_to_internal_value():
    data = {"code": "print('ok')"}
    serializer = PythonCodeSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    obj = serializer.save()
    assert obj.code == "print('ok')"
    # No venv given means the sandbox's default one.
    assert obj.venv_id is None


@pytest.mark.django_db
def test_python_code_tool_serializer_create_and_update():
    code = PythonCode.objects.create(code="def main(): pass")
    tool_data = {
        "name": "MyTool",
        "description": "test tool",
        "variables": [],
        "python_code": {
            "code": code.code,
            "entrypoint": code.entrypoint,
            "global_kwargs": {},
        },
    }

    serializer = PythonCodeToolSerializer(data=tool_data)
    serializer.is_valid(raise_exception=True)
    tool = serializer.save()
    assert tool.python_code.code == "def main(): pass"

    update_data = {
        "description": "updated",
        "python_code": {"code": "def main(): return 1"},
    }
    serializer = PythonCodeToolSerializer(instance=tool, data=update_data, partial=True)
    serializer.is_valid(raise_exception=True)
    updated_tool = serializer.save()
    assert updated_tool.description == "updated"
    assert updated_tool.python_code.code == "def main(): return 1"


@pytest.mark.django_db
def test_python_code_tool_serializer_prevents_built_in_update():
    code = PythonCode.objects.create(code="print('ok')")
    tool = PythonCodeTool.objects.create(
        name="BuiltIn",
        description="desc",
        variables=[],
        python_code=code,
        built_in=True,
    )

    update_data = {
        "description": "update attempt",
        "python_code": {"code": "print('no')"},
    }
    serializer = PythonCodeToolSerializer(instance=tool, data=update_data, partial=True)
    with pytest.raises(Exception):
        serializer.is_valid(raise_exception=True)
        serializer.save()


@pytest.mark.django_db
def test_python_code_tool_serializer_strips_control_chars_from_description():
    code = PythonCode.objects.create(code="def main(): pass")
    tool_data = {
        "name": "ControlCharTool",
        # NUL (0x00) is deliberately excluded: DRF's CharField already rejects it
        # with a 400 before this field is even validated, and Postgres text
        # columns cannot store it either — both are defenses this test doesn't
        # need to duplicate.
        "description": "line one\x1b[2Jinjected\x07 line two",
        "variables": [],
        "python_code": {
            "code": code.code,
            "entrypoint": code.entrypoint,
            "global_kwargs": {},
        },
    }

    serializer = PythonCodeToolSerializer(data=tool_data)
    serializer.is_valid(raise_exception=True)
    tool = serializer.save()

    assert tool.description == "line one[2Jinjected line two"


@pytest.mark.django_db
def test_python_code_tool_serializer_rejects_nul_byte_in_description():
    """Documents that NUL never reaches `validate_description`: DRF's CharField
    rejects it upstream with a clean 400 rather than a 500 from Postgres."""
    code = PythonCode.objects.create(code="def main(): pass")
    tool_data = {
        "name": "NulByteTool",
        "description": "before\x00after",
        "variables": [],
        "python_code": {
            "code": code.code,
            "entrypoint": code.entrypoint,
            "global_kwargs": {},
        },
    }

    serializer = PythonCodeToolSerializer(data=tool_data)
    assert not serializer.is_valid()
    assert "description" in serializer.errors


@pytest.mark.django_db
def test_python_code_tool_serializer_truncates_long_description():
    code = PythonCode.objects.create(code="def main(): pass")
    long_description = "a" * 2000
    tool_data = {
        "name": "LongDescriptionTool",
        "description": long_description,
        "variables": [],
        "python_code": {
            "code": code.code,
            "entrypoint": code.entrypoint,
            "global_kwargs": {},
        },
    }

    serializer = PythonCodeToolSerializer(data=tool_data)
    serializer.is_valid(raise_exception=True)
    tool = serializer.save()

    assert len(tool.description) == 1024
    assert tool.description == "a" * 1024


@pytest.mark.django_db
def test_python_code_tool_copy_service_sanitizes_description():
    from tables.services.copy_services.python_code_tool_copy_service import (
        PythonCodeToolCopyService,
    )

    code = PythonCode.objects.create(code="def main(): pass")
    tool = PythonCodeTool.objects.create(
        name="SourceTool",
        # Bypasses the serializer, like a pre-existing unsanitized row would.
        # (NUL is excluded — Postgres text columns cannot store it at all.)
        description="control\x1bchars\x07here",
        variables=[],
        python_code=code,
    )

    copied = PythonCodeToolCopyService().copy(tool).instance

    assert copied.description == "controlcharshere"


@pytest.mark.django_db
@pytest.mark.parametrize("use_storage", [True, False])
def test_python_code_tool_copy_keeps_the_storage_switch(use_storage):
    from tables.services.copy_services.python_code_tool_copy_service import (
        PythonCodeToolCopyService,
    )

    code = PythonCode.objects.create(code="def main(): pass")
    tool = PythonCodeTool.objects.create(
        name="StorageTool",
        description="",
        variables=[],
        python_code=code,
        use_storage=use_storage,
    )

    copied = PythonCodeToolCopyService().copy(tool).instance

    assert copied.use_storage is use_storage


@pytest.mark.django_db
def test_python_code_tool_config_serializer_validation():
    # The config's `tool` FK is org-scoped (hybrid): the serializer needs a request
    # in context and the tool must be visible to the active org.
    org = Organization.objects.create(name="Tool Cfg Org")
    context = {"request": _org_request(org.id)}

    code = PythonCode.objects.create(code="def main(): pass")
    tool = PythonCodeTool.objects.create(
        name="Tool1",
        description="desc",
        python_code=code,
        org=org,
        variables=[
            {
                "name": "arg1",
                "type": "string",
                "input_type": "user_input",
                "required": True,
            },
            {
                "name": "arg2",
                "type": "integer",
                "input_type": "user_input",
                "required": False,
            },
        ],
    )

    config_data = {
        "name": "config1",
        "tool": tool.pk,
        "configuration": {"arg1": "value1", "arg2": 10},
    }
    serializer = PythonCodeToolConfigSerializer(data=config_data, context=context)
    serializer.is_valid(raise_exception=True)
    obj = serializer.save(org=org)
    assert obj.name == "config1"
    assert obj.tool == tool

    invalid_data = {
        "name": "config2",
        "tool": tool.pk,
        "configuration": {"arg1": "val"},
    }
    invalid_data["configuration"]["arg2"] = "not_a_number"
    # Needs the same org-resolved context as above — without it, `tool` is
    # invisible to OrgVisiblePrimaryKeyRelatedField's queryset and DRF raises
    # its own field-level ValidationError before `validate()` ever runs.
    serializer = PythonCodeToolConfigSerializer(data=invalid_data, context=context)
    with pytest.raises(PythonCodeToolConfigSerializerError):
        serializer.is_valid(raise_exception=True)
