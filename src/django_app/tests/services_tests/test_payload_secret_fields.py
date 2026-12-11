"""CodeTaskData is the crew->sandbox message. Its `secrets` must reach the wire
(excluding it silently delivers no plaintext to the sandbox), and the sandbox logs
every task it receives through `log_summary()`, which must carry neither a
secret's value nor its name.
"""

import json

from src.shared.models import CodeTaskData


def _task():
    return CodeTaskData(
        venv_id=9,
        code="def main(): return 1",
        execution_id="exec-42",
        entrypoint="main",
        secrets={"STRIPE_KEY": "sk-live-for-the-sandbox"},
    )


def test_code_task_secrets_reach_the_wire():
    wire = json.loads(_task().model_dump_json())

    assert wire["secrets"] == {"STRIPE_KEY": "sk-live-for-the-sandbox"}


def test_log_summary_names_no_secret_and_shows_no_value():
    summary = _task().log_summary()

    assert "sk-live-for-the-sandbox" not in summary
    assert "STRIPE_KEY" not in summary
