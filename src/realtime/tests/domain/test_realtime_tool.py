import pytest

from domain.models.realtime_tool import RealtimeTool, ToolParameters


def _tool_built_with(description):
    return RealtimeTool(name="t", description=description, parameters=ToolParameters(properties={}))


def _tool_assigned(description):
    tool = RealtimeTool(name="t", parameters=ToolParameters(properties={}))
    tool.description = description
    return tool


@pytest.mark.parametrize("make_tool", [_tool_built_with, _tool_assigned], ids=["constructor", "assigned"])
@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("", ""),
        ("short description", "short description"),
        ("a" * 1024, "a" * 1024),
        # Providers reject tool descriptions over 1024 characters.
        ("b" * 1025, "b" * 1021 + "..."),
        ("x" * 5000, "x" * 1021 + "..."),
        ("y" * 1020 + " " + "z" * 100, "y" * 1020 + "..."),
    ],
    ids=["empty", "short", "exactly-1024", "1025", "5000", "space-before-the-cut"],
)
def test_description_is_cut_to_the_providers_limit(make_tool, description, expected):
    assert make_tool(description).description == expected
