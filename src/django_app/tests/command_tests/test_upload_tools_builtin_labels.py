"""upload_tools keeps the built-in Tool labels in step with the `labels` each tool_data.yaml lists.

A built-in label is a Tool label with no organization. The tool folders are its only source:
missing labels are created, labels no tool lists are removed, and ids never change.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from agents.models import Surface, SurfacePythonTool, ToolMode
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.management.commands.upload_tools import upload_tools
from tools.models import PythonCodeTool

DEFAULT_COLOR = {"color": "default"}


def _write_tool(folder: Path, name: str, labels: list[str] | None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    tool_data = {
        "name": name,
        "description": f"{name} description",
        "args-schema": "args_schema.json",
        "code-file": "main.py",
        "entrypoint": "main",
    }
    if labels is not None:
        tool_data["labels"] = labels
    (folder / "tool_data.yaml").write_text(yaml.safe_dump({"tool-data": tool_data}))
    (folder / "args_schema.json").write_text(json.dumps({"type": "object", "properties": {}}))
    (folder / "main.py").write_text("def main():\n    return 1\n")
    return folder


def _upload(*folders: Path) -> None:
    with patch("tools.management.commands.upload_tools.get_all_tool_paths", return_value=list(folders)):
        upload_tools()


def _built_in_labels() -> dict[str, Label]:
    return {label.full_path: label for label in Label.objects.filter(org__isnull=True)}


def _tool_label_paths(name: str) -> set[str]:
    tool = PythonCodeTool.objects.get(name=name, built_in=True)
    return {label.full_path for label in tool.labels.all()}


def _links() -> set[tuple[int, int]]:
    return set(PythonCodeTool.labels.through.objects.values_list("pythoncodetool_id", "label_id"))


@pytest.mark.django_db
def test_upload_creates_built_in_labels_with_their_parents_and_attaches_the_leaf(tmp_path):
    _upload(_write_tool(tmp_path / "reader_tool", "Reader Tool", ["Storage/Read"]))

    labels = _built_in_labels()
    assert set(labels) == {"Storage", "Storage/Read"}
    for label in labels.values():
        assert (label.scope, label.metadata) == (Label.Scope.TOOL, DEFAULT_COLOR)
    assert labels["Storage/Read"].parent_id == labels["Storage"].id
    assert _tool_label_paths("Reader Tool") == {"Storage/Read"}
    assert not labels["Storage"].python_code_tools.exists()


@pytest.mark.django_db
def test_a_second_upload_keeps_ids_and_links_and_resets_the_colour(tmp_path):
    folders = (
        _write_tool(tmp_path / "reader_tool", "Reader Tool", ["Storage/Read"]),
        _write_tool(tmp_path / "writer_tool", "Writer Tool", ["Storage/Write"]),
    )
    _upload(*folders)
    ids_before = {path: label.id for path, label in _built_in_labels().items()}
    links_before = _links()
    Label.objects.filter(id=ids_before["Storage/Read"]).update(metadata={"color": "red"})

    _upload(*folders)

    labels = _built_in_labels()
    assert {path: label.id for path, label in labels.items()} == ids_before
    assert _links() == links_before
    assert labels["Storage/Read"].metadata == DEFAULT_COLOR


@pytest.mark.django_db
def test_an_upload_follows_the_files_when_they_change(tmp_path, acme):
    web_tool = _write_tool(tmp_path / "web_tool", "Web Tool", ["Web"])
    sql_tool = _write_tool(tmp_path / "sql_tool", "SQL Tool", ["Database/SQL"])
    _upload(web_tool, sql_tool)
    org_label = Label.objects.create(name="Billing", org=acme, scope=Label.Scope.TOOL)
    PythonCodeTool.objects.get(name="Web Tool").labels.add(org_label)

    _write_tool(web_tool, "Web Tool", ["Code"])
    _write_tool(sql_tool, "SQL Tool", None)
    _upload(web_tool, sql_tool)

    # "Web", "Database/SQL" and its parent "Database" are no longer listed by any tool.
    assert set(_built_in_labels()) == {"Code"}
    assert _tool_label_paths("Web Tool") == {"Code", "Billing"}
    assert _tool_label_paths("SQL Tool") == set()
    assert Label.objects.filter(id=org_label.id).exists()


@pytest.mark.django_db
def test_a_tool_that_fails_to_load_keeps_the_built_in_label_only_it_lists(tmp_path):
    reader = _write_tool(tmp_path / "reader_tool", "Reader Tool", ["Storage/Read"])
    web = _write_tool(tmp_path / "web_tool", "Web Tool", ["Web"])
    _upload(reader, web)
    ids_before = {path: label.id for path, label in _built_in_labels().items()}

    (reader / "main.py").unlink()
    _upload(reader, web)

    assert {path: label.id for path, label in _built_in_labels().items()} == ids_before


@pytest.mark.django_db
@pytest.mark.parametrize("labels", ["Web", ["Storage//Read"]], ids=["a-string", "an-empty-segment"])
def test_malformed_labels_keep_the_tool_and_its_built_in_labels_as_they_were(tmp_path, acme, labels):
    folder = _write_tool(tmp_path / "odd_tool", "Odd Tool", ["Storage/Read"])
    _upload(folder)
    tool = PythonCodeTool.objects.get(name="Odd Tool", built_in=True)
    surface = Surface.objects.create(org=acme, name="Odd surface")
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    ids_before = {path: label.id for path, label in _built_in_labels().items()}
    data = yaml.safe_load((folder / "tool_data.yaml").read_text())
    data["tool-data"]["labels"] = labels
    (folder / "tool_data.yaml").write_text(yaml.safe_dump(data))

    _upload(folder)

    tool = PythonCodeTool._base_manager.get(pk=tool.pk)
    assert (tool.active, tool.soft_deleted_at) == (True, None)
    assert SurfacePythonTool.objects.filter(surface=surface, python_tool=tool).exists()
    assert {path: label.id for path, label in _built_in_labels().items()} == ids_before
    assert _tool_label_paths("Odd Tool") == {"Storage/Read"}


# ---- org labels that clash with a built-in top-level name ----


def _org_label(org, name, scope=Label.Scope.TOOL, parent=None, metadata=None) -> Label:
    return Label.objects.create(name=name, org=org, scope=scope, parent=parent, metadata=metadata or {})


def _names(org) -> dict[int, str]:
    return dict(Label.objects.filter(org=org).values_list("id", "name"))


@pytest.mark.django_db
def test_upload_suffixes_org_top_level_tool_labels_named_like_a_built_in_label(tmp_path, acme, beta):
    folder = _write_tool(tmp_path / "reader_tool", "Reader Tool", ["Storage/Read", "Web"])
    acme_storage = _org_label(acme, "Storage", metadata={"color": "red"})
    acme_child = _org_label(acme, "Read", parent=acme_storage)
    acme_web_taken = _org_label(acme, "Web #1")
    acme_web = _org_label(acme, "Web")
    acme_flow = _org_label(acme, "Storage", scope=Label.Scope.FLOW)
    acme_billing = _org_label(acme, "Billing")
    acme_nested = _org_label(acme, "Storage", parent=acme_billing)
    beta_storage = _org_label(beta, "storage")
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    own_tool = PythonCodeTool.objects.create(name="Own Tool", description="", python_code=code, org=acme)
    own_tool.labels.add(acme_storage)

    _upload(folder)

    expected_acme = {
        acme_storage.id: "Storage #1",
        acme_child.id: "Read",
        acme_web_taken.id: "Web #1",
        acme_web.id: "Web #2",
        acme_flow.id: "Storage",
        acme_billing.id: "Billing",
        acme_nested.id: "Storage",
    }
    assert _names(acme) == expected_acme
    assert _names(beta) == {beta_storage.id: "storage #1"}
    acme_storage.refresh_from_db()
    assert acme_storage.metadata == {"color": "red"}
    assert list(acme_storage.children.values_list("id", flat=True)) == [acme_child.id]
    assert list(own_tool.labels.values_list("id", flat=True)) == [acme_storage.id]

    _upload(folder)

    assert _names(acme) == expected_acme
    assert _names(beta) == {beta_storage.id: "storage #1"}


@pytest.mark.django_db
def test_a_suffixed_name_is_cut_to_fit_the_name_length(tmp_path, acme):
    long_name = "x" * 100
    own = _org_label(acme, long_name)

    _upload(_write_tool(tmp_path / "long_tool", "Long Tool", [long_name]))

    own.refresh_from_db()
    assert own.name == "x" * 97 + " #1"


STORAGE_READ = [
    "File Exists Tool",
    "File Info Tool",
    "File Line Read Tool",
    "File Count Lines Tool",
    "File Diff Tool",
    "Folder List Tool",
    "Glob Tool",
    "Grep Tool",
]
STORAGE_WRITE = [
    "File Create Tool",
    "File Append Tool",
    "File Insert Tool",
    "File Edit Line Tool",
    "File Copy Tool",
    "File Move Tool",
    "File Delete Tool",
    "File Compressor Tool",
    "Folder Create Tool",
    "Folder Delete Tool",
]
ONLINE = {
    "Web Search Tool",
    "Web Fetch Tool",
    "Scrape Element From Website Tool",
    "Scrapfly Web Scraper Tool",
    "GitHub Search Tool",
    "Vision Tool",
    "Picture Tool",
    "Qdrant Vector Search Tool",
    "MongoDB Vector Search Tool",
    "Natural Language To SQL Tool",
}
CATEGORY_BY_TOOL = {
    **{name: "Storage/Read" for name in STORAGE_READ},
    **{name: "Storage/Write" for name in STORAGE_WRITE},
    **{
        name: "Web"
        for name in (
            "Web Search Tool",
            "Web Fetch Tool",
            "Scrape Element From Website Tool",
            "Scrapfly Web Scraper Tool",
        )
    },
    **{name: "Database/SQL" for name in ("MySQL Search Tool", "PostgreSQL Search Tool", "Natural Language To SQL Tool")},
    **{name: "Database/Vector" for name in ("Qdrant Vector Search Tool", "MongoDB Vector Search Tool")},
    **{name: "Images" for name in ("Vision Tool", "Picture Tool")},
    "GitHub Search Tool": "Code",
    **{
        name: "Office/Word"
        for name in (
            "Word Read Tool",
            "Word Write Tool",
            "Word Edit Tool",
            "Word Fill Template Tool",
            "Word Comment Tool",
        )
    },
    **{name: "Office/Excel" for name in ("Excel Read Tool", "Excel Write Tool", "Excel Fill Template Tool")},
    **{
        name: "Office/Writer"
        for name in (
            "Writer Read Tool",
            "Writer Write Tool",
            "Writer Edit Tool",
            "Writer Fill Template Tool",
            "Writer Comment Tool",
        )
    },
    **{name: "Office/Calc" for name in ("Calc Read Tool", "Calc Write Tool", "Calc Fill Template Tool")},
}
# Every built-in tool carries its category plus exactly one of Online (needs the internet,
# a cloud AI API included) and Offline.
EXPECTED_LABELS_BY_TOOL = {
    name: {category, "Online" if name in ONLINE else "Offline"} for name, category in CATEGORY_BY_TOOL.items()
}


@pytest.mark.django_db
def test_the_shipped_tool_folders_carry_the_agreed_built_in_labels(acme):
    acme_online = _org_label(acme, "Online")
    acme_offline = _org_label(acme, "offline")

    upload_tools()

    tools = PythonCodeTool.objects.filter(built_in=True).prefetch_related("labels")
    labels_by_tool = {tool.name: {label.full_path for label in tool.labels.all()} for tool in tools}
    assert labels_by_tool == EXPECTED_LABELS_BY_TOOL
    assert sorted(name for name, paths in labels_by_tool.items() if "Online" in paths) == sorted(ONLINE)
    assert len([name for name, paths in labels_by_tool.items() if "Offline" in paths]) == 36
    assert set(_built_in_labels()) == {
        "Code",
        "Database",
        "Database/SQL",
        "Database/Vector",
        "Images",
        "Office",
        "Office/Calc",
        "Office/Excel",
        "Office/Word",
        "Office/Writer",
        "Offline",
        "Online",
        "Storage",
        "Storage/Read",
        "Storage/Write",
        "Web",
    }
    assert _names(acme) == {acme_online.id: "Online #1", acme_offline.id: "offline #1"}
    assert [tool.name for tool in tools if "S3" in tool.description] == []
