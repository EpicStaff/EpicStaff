from importlib import import_module
from types import SimpleNamespace

import pytest

from agents.models import AgentDefinition

instruction_list_migration = import_module(
    "agents.migrations.0013_agentdefinition_instruction_list"
)

# tests/conftest.py has an autouse fixture that queries the database; without the
# marker it would read the dev database instead of the test one.
pytestmark = pytest.mark.django_db


def test_instructions_joins_non_blank_contents_in_list_order():
    agent_definition = AgentDefinition(
        name="compiled",
        instruction_list=[
            {"name": "B.md", "content": "second"},
            {"name": "Blank.md", "content": " \n "},
            {"name": "A.md", "content": "first"},
        ],
    )

    assert agent_definition.instructions == "second\n\nfirst"


@pytest.mark.parametrize(
    ("legacy_instructions", "expected_instruction_list"),
    [
        ("Be concise.", [{"name": "Instruction_1.md", "content": "Be concise."}]),
        ("   ", []),
    ],
    ids=["moved-into-one-file", "blank-becomes-empty-list"],
)
def test_migration_moves_legacy_instructions_into_instruction_list(
    legacy_instructions, expected_instruction_list
):
    agent_definition = SimpleNamespace(
        instructions=legacy_instructions,
        instruction_list=[],
        metadata={"instructions_format": "markdown", "color": "blue"},
    )

    instruction_list_migration.convert_to_instruction_list(agent_definition)

    assert agent_definition.instruction_list == expected_instruction_list
    assert agent_definition.metadata == {"color": "blue"}


def test_migration_reverse_compiles_instruction_list_skipping_blanks():
    instruction_list = [
        {"name": "A.md", "content": "one"},
        {"name": "Blank.md", "content": ""},
        {"name": "B.md", "content": "two"},
    ]

    assert instruction_list_migration.compile_instructions(instruction_list) == "one\n\ntwo"
