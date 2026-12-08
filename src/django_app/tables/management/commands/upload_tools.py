import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from django.db import transaction
from loguru import logger
from src.shared.models import (
    args_schema_to_variables as _shared_args_schema_to_variables,
)
from tables.models import PythonCode, PythonCodeTool
from tables.services.recycle_bin.deleting import move_to_recycle_bin


@dataclass
class ToolData:
    name: str
    description: str
    args_schema: str
    code_file: str
    entrypoint: str
    use_storage: bool = False


BASE_FOLDER_PATH: Path = Path("../shared/tools").absolute().resolve()
TOOL_DATA_FILE_NAME = "tool_data.yaml"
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
        use_storage=tool_data.get("use-storage", False),
    )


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
    use_storage: bool = False,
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
            use_storage=use_storage,
            libraries=libraries,
        )
        return python_tool_obj
    else:
        python_code_obj: PythonCode = python_tool_obj.python_code
        python_code_obj.code = code
        python_code_obj.entrypoint = entrypoint
        python_tool_obj.description = description
        python_tool_obj.variables = variables
        python_tool_obj.use_storage = use_storage
        python_tool_obj.libraries = libraries
        python_tool_obj.save()
        python_code_obj.save()
        return python_tool_obj


def upload_tools():
    with transaction.atomic():
        tool_path_list = get_all_tool_paths()
        tool_name_set: set[str] = set()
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
                create_or_update_python_tool(
                    name=name,
                    code=code,
                    entrypoint=entrypoint,
                    description=description,
                    variables=variables,
                    use_storage=tool_data.use_storage,
                    libraries=get_libraries(tool_path),
                )
                tool_name_set.add(name)
            except FileNotFoundError as e:
                logger.error(f"Error processing {tool_path}: {e}")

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
