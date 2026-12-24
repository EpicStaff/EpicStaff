import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from django.db import transaction
from django.db.models import Q
from loguru import logger
from src.shared.models import (
    args_schema_to_variables as _shared_args_schema_to_variables,
)
from tables.models import Label, PythonCode
from tables.services.label_names import indexed_label_name
from tables.services.recycle_bin.deleting import move_to_recycle_bin

from tools.models import PythonCodeTool


@dataclass
class ToolData:
    name: str
    description: str
    args_schema: str
    code_file: str
    entrypoint: str
    # Full paths of built-in Tool labels, e.g. "Storage/Read".
    labels: list[str] = field(default_factory=list)


BASE_FOLDER_PATH: Path = Path("../shared/tools").absolute().resolve()
TOOL_DATA_FILE_NAME = "tool_data.yaml"
BUILT_IN_LABEL_METADATA = {"color": "default"}
REQUIREMENTS_FILE_NAME = "requirements.txt"

# name[extra,extra]==version: the only form scripts/collect_builtin_tool_requirements.py
# lets into a tool's requirements.txt.
_PIN = re.compile(
    r"^(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(?:\[[A-Za-z0-9._-]+(?:\s*,\s*[A-Za-z0-9._-]+)*\])?)"
    r"\s*==\s*(?P<version>[A-Za-z0-9.+!_-]+)$"
)


class ToolRequirementsError(ValueError):
    """A built-in tool's requirements.txt holds a line that is not an exact pin."""


class ToolLabelsError(ValueError):
    """A built-in tool's `labels` is not a list of label paths like "Storage/Read"."""


def get_all_tool_paths() -> list[Path]:
    return [p for p in BASE_FOLDER_PATH.iterdir() if p.is_dir() and p.name.endswith("_tool")]


def get_tool_data(tool_path: Path) -> ToolData:
    tool_data_file = tool_path / TOOL_DATA_FILE_NAME
    with tool_data_file.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    tool_data = data.get("tool-data", {})
    return ToolData(
        name=tool_data.get("name", ""),
        description=tool_data.get("description", ""),
        args_schema=tool_data.get("args-schema", ""),
        code_file=tool_data.get("code-file", ""),
        entrypoint=tool_data.get("entrypoint", ""),
        labels=tool_data.get("labels") or [],
    )


def validate_labels(labels) -> list[str]:
    """Return `labels` when it is a list of paths whose every segment has a name.

    Raises:
        ToolLabelsError: Not a list, an item that is not a string, or an empty segment
            ("", "Storage//Read", "/Storage").
    """
    if not isinstance(labels, list):
        raise ToolLabelsError(f"labels must be a list, got {type(labels).__name__}.")
    for label in labels:
        if not isinstance(label, str) or not all(segment.strip() for segment in label.split("/")):
            raise ToolLabelsError(f"{label!r} is not a label path like 'Storage/Read'.")
    return labels


def get_args_schema(tool_path: Path, args_schema_file_name: str) -> dict:
    args_schema_file = tool_path / args_schema_file_name

    with args_schema_file.open("r", encoding="utf-8") as f:
        args_schema = json.load(f)
    return args_schema


def get_code_file(tool_path: Path, code_file_name: str) -> str:
    with open(tool_path / code_file_name, encoding="utf-8") as f:
        code = f.read()
    return code


def get_libraries(tool_path: Path) -> list[dict]:
    """Return the libraries a tool's requirements.txt pins, as venv libraries.

    A tool without the file imports nothing outside the standard library: no libraries.

    Raises:
        ToolRequirementsError: A line is not an exact pin (name==version).
    """
    requirements_file = tool_path / REQUIREMENTS_FILE_NAME
    if not requirements_file.is_file():
        return []

    libraries = []
    lines = requirements_file.read_text(encoding="utf-8").splitlines()
    for number, raw_line in enumerate(lines, start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        match = _PIN.match(line)
        if match is None:
            raise ToolRequirementsError(
                f"{tool_path.name}/{REQUIREMENTS_FILE_NAME}:{number}: '{line}' is not an exact "
                "pin (name==version)."
            )
        name = re.sub(r"\s+", "", match["name"])
        libraries.append({"name": name, "specification": f"=={match['version']}"})
    return libraries


def args_schema_to_variables(args_schema: dict) -> list[dict]:
    return _shared_args_schema_to_variables(args_schema)


def create_or_update_python_tool(
    name: str,
    code: str,
    entrypoint: str,
    description: str,
    variables: list[dict],
    libraries: list[dict] | None = None,
) -> PythonCodeTool:
    libraries = libraries or []
    python_tool_obj = PythonCodeTool.objects.filter(name=name, built_in=True).first()

    if python_tool_obj is None:
        python_code_obj = PythonCode.objects.create(code=code, entrypoint=entrypoint)
        python_tool_obj = PythonCodeTool.objects.create(
            name=name,
            python_code=python_code_obj,
            description=description,
            variables=variables,
            built_in=True,
            libraries=libraries,
        )
        return python_tool_obj
    else:
        python_code_obj: PythonCode = python_tool_obj.python_code
        python_code_obj.code = code
        python_code_obj.entrypoint = entrypoint
        python_tool_obj.description = description
        python_tool_obj.variables = variables
        python_tool_obj.libraries = libraries
        python_tool_obj.save()
        python_code_obj.save()
        return python_tool_obj


def get_or_create_built_in_label(full_path: str, labels_by_path: dict[str, Label]) -> Label:
    """Return the built-in Tool label at `full_path`, creating it and its missing parents.

    An existing label is reused by path, so its id never changes; its metadata is reset
    to the default colour. Every label met on the way is recorded in `labels_by_path`.
    """
    parent = None
    path = ""
    for name in full_path.split("/"):
        path = f"{path}/{name}" if path else name
        label = labels_by_path.get(path)
        if label is None:
            label, _ = Label.objects.update_or_create(
                org=None,
                scope=Label.Scope.TOOL,
                name=name,
                parent=parent,
                defaults={"metadata": BUILT_IN_LABEL_METADATA},
            )
            labels_by_path[path] = label
        parent = label
    return parent


def set_built_in_labels(tool: PythonCodeTool, labels: list[Label]) -> None:
    """Make `labels` the tool's only built-in labels; its organization labels stay."""
    wanted_ids = {label.pk for label in labels}
    current_ids = set(tool.labels.filter(org__isnull=True).values_list("pk", flat=True))
    tool.labels.remove(*(current_ids - wanted_ids))
    tool.labels.add(*(wanted_ids - current_ids))


def sync_built_in_labels(
    labels_by_tool: dict[PythonCodeTool, list[str]], delete_unlisted: bool = True
) -> None:
    """Attach each tool's listed built-in labels and delete those no tool lists.

    A parent of a listed label is kept. Deleting the rest is safe: no organization
    label can be a child of a built-in label, and only built-in tools carry one.
    With `delete_unlisted` off nothing is deleted.
    """
    labels_by_path: dict[str, Label] = {}
    for tool, paths in labels_by_tool.items():
        set_built_in_labels(
            tool, [get_or_create_built_in_label(path, labels_by_path) for path in paths]
        )
    if not delete_unlisted:
        return
    kept_ids = [label.pk for label in labels_by_path.values()]
    Label.objects.filter(org__isnull=True, scope=Label.Scope.TOOL).exclude(pk__in=kept_ids).delete()


def rename_org_labels_clashing_with_built_in() -> None:
    """Give an index suffix to each organization's top-level Tool label named like a
    top-level built-in label ("Storage" -> "Storage #1"), letter case ignored.

    Two "Storage" labels side by side could not be told apart. Only the name changes:
    the id, colour, children and tool links stay.
    """
    top_level_tool_labels = Label.objects.filter(scope=Label.Scope.TOOL, parent__isnull=True)
    built_in_names = top_level_tool_labels.filter(org__isnull=True).values_list("name", flat=True)
    clash_q = Q()
    for name in built_in_names:
        clash_q |= Q(name__iexact=name)
    if not clash_q:
        return
    org_labels = top_level_tool_labels.filter(org__isnull=False)
    for label in org_labels.filter(clash_q).order_by("pk"):
        taken_names = {
            name.lower()
            for name in org_labels.filter(org_id=label.org_id).values_list("name", flat=True)
        }
        new_name = indexed_label_name(label.name, taken_names)
        Label.objects.filter(pk=label.pk).update(name=new_name)
        logger.info(f"Renamed label {label.name!r} of org {label.org_id} to {new_name!r}.")


def upload_tools():
    with transaction.atomic():
        tool_path_list = get_all_tool_paths()
        tool_name_set: set[str] = set()
        labels_by_tool: dict[PythonCodeTool, list[str]] = {}
        any_tool_failed = False
        for tool_path in tool_path_list:
            try:
                tool_data = get_tool_data(tool_path)
                args_schema = get_args_schema(
                    tool_path=tool_path, args_schema_file_name=tool_data.args_schema
                )
                variables = args_schema_to_variables(args_schema)
                code = get_code_file(tool_path=tool_path, code_file_name=tool_data.code_file)
                name = tool_data.name
                entrypoint = tool_data.entrypoint
                description = tool_data.description
                tool = create_or_update_python_tool(
                    name=name,
                    code=code,
                    entrypoint=entrypoint,
                    description=description,
                    variables=variables,
                    libraries=get_libraries(tool_path),
                )
                tool_name_set.add(name)
            except FileNotFoundError as e:
                logger.error(f"Error processing {tool_path}: {e}")
                any_tool_failed = True
                continue
            try:
                labels_by_tool[tool] = validate_labels(tool_data.labels)
            except ToolLabelsError as e:
                # The tool still loads; only its built-in labels stay as they are.
                logger.error(f"Built-in labels of tool {name!r} are not updated: {e}")
                any_tool_failed = True

        if any_tool_failed:
            # Its labels are unknown: deleting one only it lists would give the label a
            # new id on the next start and break the saved filters that use it.
            logger.error(
                "A built-in tool or its labels failed to load: unused built-in labels are kept."
            )
        sync_built_in_labels(labels_by_tool, delete_unlisted=not any_tool_failed)
        rename_org_labels_clashing_with_built_in()

        db_tools: set[str] = set(
            PythonCodeTool.objects.filter(built_in=True).values_list("name", flat=True)
        )
        to_delete = db_tools.difference(tool_name_set)

        # Queryset .delete() bypasses Model.delete() entirely (Django never calls
        # instance delete() for queryset-level deletes), so it would hard-delete.
        # Delete per-instance instead so SoftDeleteMixin.delete() (and thus
        # DeleteService) moves each removed tool to the recycle bin. No person
        # asked for it, so no one is recorded as the deleter.
        for tool in PythonCodeTool.objects.filter(built_in=True, name__in=to_delete):
            move_to_recycle_bin(tool, None)
