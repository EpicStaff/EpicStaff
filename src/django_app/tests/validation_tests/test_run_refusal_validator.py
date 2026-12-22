"""The path and template rules crew refuses at run time, found before a write.

Which fields are checked, and that a refusal is a 400 on its item, is pinned through bulk save
(tests/api_tests/bulk_save_test/test_bulk_save_run_refusals.py) and import
(tests/import_export_tests/test_import_run_refusals.py). Here: the parsing rules themselves.
"""

import pytest

from tables.validators.run_refusal_validator import node_run_refusals

# Nothing here queries the ORM, but tests/conftest.py's autouse `heal_builtin_roles`
# does before every database test; without the `db` fixture it would query the
# real dev database instead of the test one.
pytestmark = pytest.mark.django_db

# Marks a field that carries an error; the wording is not pinned.
REFUSED = "refused"


def _refused_fields(errors):
    """The error tree with each field's message list replaced by REFUSED."""
    if isinstance(errors, dict):
        return {key: _refused_fields(value) for key, value in errors.items()}
    if errors and all(isinstance(message, str) for message in errors):
        return REFUSED
    return [_refused_fields(item) for item in errors]


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        pytest.param(
            {"input_map": {"blank": "", "default_only": "|null", "user": "variables.user"}},
            {"input_map": REFUSED},
            id="input-map-entry-without-a-path",
        ),
        pytest.param(
            {"output_variable_path": "variables.result|_x"},
            {"output_variable_path": REFUSED},
            id="output-path-is-read-whole",
        ),
        pytest.param(
            {"post_input_map": {"nested": "variables.m[variables.a[variables.b]]"}},
            {"post_input_map": REFUSED},
            id="classification-table-nested-bracket",
        ),
        pytest.param(
            {"post_input_map": {"negative": "variables.m[-1]"}},
            {"post_input_map": REFUSED},
            id="classification-table-negative-index",
        ),
        pytest.param(
            {"pre_input_map": {"leading": "[variables.k]|null"}},
            {"pre_input_map": REFUSED},
            id="classification-table-leading-bracket",
        ),
    ],
)
def test_a_refused_path_is_reported_on_its_field(node, expected):
    assert _refused_fields(node_run_refusals(node)) == expected


@pytest.mark.parametrize(
    "node",
    [
        pytest.param({"instructions": 'Reply as JSON: {"answer": 1}'}, id="json-example"),
        pytest.param({"instructions": "{} {0} {topic:>10}"}, id="positional-and-format-spec"),
        pytest.param({"instructions": "Unclosed {a._b"}, id="template-that-does-not-parse"),
        pytest.param(
            {"input_map": {"user": "variables.user|_guest"}}, id="underscore-only-in-the-default"
        ),
        pytest.param(
            {"input_map": {"user": "variables.users[0].name"}, "output_variable_path": "variables"},
            id="valid-paths",
        ),
        pytest.param(
            {
                "pre_input_map": {
                    "text": "variables.messages[variables.index].text|_none",
                    "session": "session_id",
                },
                "post_input_map": {"node": "system_variables.nodes[node_name].result_node"},
                "prompt_configs": [{"kind": "decision", "input_map": {"x": "variables.x|null"}}],
            },
            id="classification-table-input-maps-with-dynamic-keys",
        ),
        # Crew reads a prompt's input map only for decision models, and the editor cannot clear it.
        pytest.param(
            {
                "prompt_configs": [
                    {"kind": "llm", "prompt_text": "Rate {x}", "input_map": {"x": "variables._x"}},
                    {"prompt_text": "Rate {x}", "input_map": {"x": ""}},
                ]
            },
            id="llm-prompt-input-map",
        ),
        # Not decided yet for the output map, although crew fails the end node on it.
        pytest.param({"output_map": {"context": ""}}, id="end-node-output-map-without-a-path"),
        # Only a classification table's input maps refuse dynamic key brackets.
        pytest.param(
            {"input_map": {"x": "variables.m[variables.i]"}},
            id="regular-input-map-brackets",
        ),
        pytest.param(
            {
                "instructions": None,
                "query": 5,
                "input_map": "__all__",
                "output_map": {"context": 1},
                "output_variable_path": None,
                "tasks": [None, "text", {"instructions": ["{a._b}"]}],
                "prompt_configs": {"prompt_text": "{a._b}"},
                "fields": "variables._x",
            },
            id="values-of-another-type",
        ),
    ],
)
def test_what_crew_runs_is_not_reported(node):
    assert node_run_refusals(node) == {}
