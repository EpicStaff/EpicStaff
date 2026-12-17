"""Version 8 adds custom libraries to an export; a version 7 file has none.

Version 7 readers drop the custom library marking of a venv library and would
resolve the name against a package index, so a file carrying one is written as
version 8, which those readers refuse.
"""

import copy

import pytest
from rest_framework.exceptions import ValidationError

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.preparation import convert_to_current_version


def test_the_export_version_is_8():
    assert IMPORT_VERSION == 8


def test_a_version_7_file_converts_unchanged():
    data = {
        "main_entity": "PythonCodeTool",
        "version": 7,
        "Venv": [{"id": 1, "name": "scraper-venv", "libs": [{"name": "httpx", "specification": ""}]}],
    }

    converted = convert_to_current_version(copy.deepcopy(data))

    assert converted["version"] == 8
    assert converted["Venv"] == data["Venv"]


def test_a_file_newer_than_8_is_refused():
    with pytest.raises(ValidationError):
        convert_to_current_version({"main_entity": "PythonCodeTool", "version": 9})
