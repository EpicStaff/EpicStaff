"""A copy of a built-in tool gets its own venv with the libraries the tool declares."""

from unittest.mock import patch

import pytest

from proxies.sandbox.errors import VenvNameTakenError
from proxies.sandbox.models import SandboxVenvBinding
from tables.models import PythonCode
from tables.models.python_models import PythonCodeTool
from tables.services.copy_services import PythonCodeToolCopyService
from tables.services.copy_services.python_code_tool_copy_service import venv_name_for_copy
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIBRARIES = [
    {"name": "psycopg[binary]", "specification": "==3.3.4"},
    {"name": "sqlparse", "specification": "==0.6.0"},
]


class FakeSandbox:
    """The sandbox's venv API, kept in memory: the only thing these tests replace."""

    def __init__(self):
        self.venvs: dict[int, dict] = {}
        self.removed: list[int] = []
        self._next_id = 100

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def list(self, *, ids, **_page):
        rows = [dict(self.venvs[int(venv_id)]) for venv_id in ids if int(venv_id) in self.venvs]
        return {"count": len(rows), "next": None, "previous": None, "result": rows}

    def create(self, data: dict) -> dict:
        venv = {
            "id": self._next_id,
            "name": data["name"],
            "libs": data.get("libs", []),
            "status": "declared",
            "error": None,
        }
        self.venvs[self._next_id] = venv
        self._next_id += 1
        return dict(venv)

    def remove(self, venv_id: str) -> None:
        self.removed.append(int(venv_id))
        self.venvs.pop(int(venv_id), None)


@pytest.fixture
def sandbox():
    fake = FakeSandbox()
    with patch("proxies.sandbox.services.VenvService.client_class", staticmethod(lambda: fake)):
        yield fake


def _tool(name: str, *, built_in: bool, libraries=(), org=None, venv=None) -> PythonCodeTool:
    code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={}, venv=venv
    )
    return PythonCodeTool.objects.create(
        name=name,
        description="",
        variables=[],
        python_code=code,
        built_in=built_in,
        libraries=list(libraries),
        org=org,
    )


def _existing_venv(sandbox: FakeSandbox, org, name: str) -> SandboxVenvBinding:
    venv = sandbox.create({"name": name})
    return SandboxVenvBinding.objects.create(org=org, resource_id=str(venv["id"]))


@pytest.mark.parametrize(
    ("copy_name", "venv_name"),
    [
        ("PostgreSQL Search Tool #2", "PostgreSQL Search Tool 2"),
        ("OCR Vision Tool - TESTED", "OCR Vision Tool - TESTED"),
        ("Tool (copy) / v2", "Tool copy v2"),
        ("###", "Tool"),
        ("x" * 300, "x" * 240),
    ],
)
def test_the_venv_name_is_the_copy_name_in_the_characters_a_venv_name_allows(
    copy_name, venv_name
):
    assert venv_name_for_copy(copy_name) == venv_name


@pytest.mark.django_db
def test_a_copy_of_a_built_in_tool_runs_in_a_new_venv_with_its_libraries(sandbox, acme):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)

    copied = PythonCodeToolCopyService().copy(source, org_id=acme.id).instance

    binding = copied.python_code.venv
    assert binding is not None
    assert binding.org_id == acme.id
    venv = sandbox.venvs[int(binding.resource_id)]
    assert venv["name"] == venv_name_for_copy(copied.name)
    assert venv["libs"] == LIBRARIES
    assert source.python_code.venv_id is None


@pytest.mark.django_db
def test_each_copy_gets_a_venv_of_its_own(sandbox, acme):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)

    first = PythonCodeToolCopyService().copy(source, org_id=acme.id).instance
    second = PythonCodeToolCopyService().copy(source, org_id=acme.id).instance

    assert first.python_code.venv_id != second.python_code.venv_id
    assert len(sandbox.venvs) == 2


@pytest.mark.django_db
def test_a_taken_venv_name_moves_on_to_the_next_free_one(sandbox, acme):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)
    _existing_venv(sandbox, acme, "Pg copy")
    _existing_venv(sandbox, acme, "Pg copy 2")

    copied = PythonCodeToolCopyService().copy(source, name="Pg copy", org_id=acme.id).instance

    assert sandbox.venvs[int(copied.python_code.venv.resource_id)]["name"] == "Pg copy 3"


@pytest.mark.django_db
def test_a_venv_name_taken_in_another_org_is_free_here(sandbox, acme, beta):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)
    _existing_venv(sandbox, beta, "Pg copy")

    copied = PythonCodeToolCopyService().copy(source, name="Pg copy", org_id=acme.id).instance

    assert sandbox.venvs[int(copied.python_code.venv.resource_id)]["name"] == "Pg copy"


@pytest.mark.django_db
def test_the_copy_fails_when_every_venv_name_is_taken_and_leaves_nothing(sandbox, acme):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)
    for attempt in range(1, 21):
        _existing_venv(sandbox, acme, "Pg copy" if attempt == 1 else f"Pg copy {attempt}")

    with pytest.raises(VenvNameTakenError):
        PythonCodeToolCopyService().copy(source, name="Pg copy", org_id=acme.id).instance

    assert not PythonCodeTool.objects.filter(org=acme).exists()
    assert len(sandbox.venvs) == 20


@pytest.mark.django_db
def test_a_copy_that_fails_after_its_venv_was_created_removes_the_venv(sandbox, acme):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)

    with (
        patch(
            "tables.services.copy_services.python_code_tool_copy_service.record_last_edit",
            side_effect=RuntimeError("storing the copy failed"),
        ),
        pytest.raises(RuntimeError),
    ):
        PythonCodeToolCopyService().copy(source, org_id=acme.id).instance

    assert sandbox.removed == [100]
    assert sandbox.venvs == {}
    assert not SandboxVenvBinding.objects.filter(org=acme).exists()
    assert not PythonCodeTool.objects.filter(org=acme).exists()


@pytest.mark.django_db
def test_a_built_in_tool_without_libraries_is_copied_without_a_venv(sandbox, acme):
    source = _tool("Probe Sleep Tool", built_in=True)

    copied = PythonCodeToolCopyService().copy(source, org_id=acme.id).instance

    assert copied.python_code.venv_id is None
    assert sandbox.venvs == {}


@pytest.mark.django_db
def test_a_copy_of_a_custom_tool_keeps_its_venv_and_creates_none(sandbox, acme):
    own_venv = _existing_venv(sandbox, acme, "Own venv")
    source = _tool("Probe Custom Tool", built_in=False, org=acme, venv=own_venv)

    copied = PythonCodeToolCopyService().copy(source).instance

    assert copied.python_code.venv_id == own_venv.pk
    assert len(sandbox.venvs) == 1
