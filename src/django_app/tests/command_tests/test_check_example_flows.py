"""`check_example_flows`, the startup check of the example-flow catalog.

`entrypoint.sh` runs it after `upload_models`; a `CommandError` makes `manage.py` exit 1
and stops startup. It reads only the folder, never the database.
"""

import pytest
from django.core.management import CommandError, call_command

from tests.example_flow_fixtures import (
    catalog_example,
    end_node,
    flow,
    one_agent_example,
    publish_examples,  # noqa: F401
    start_node,
)


def test_the_shipped_catalog_is_valid():
    call_command("check_example_flows")


def test_an_invalid_catalog_stops_startup_naming_the_example(publish_examples):  # noqa: F811
    broken = one_agent_example()
    broken["Flow"].append(flow("A second flow", [start_node(), end_node()]))
    publish_examples([(catalog_example("broken-example"), broken)])

    with pytest.raises(CommandError) as error_info:
        call_command("check_example_flows")

    assert str(error_info.value).startswith("broken-example: ")
