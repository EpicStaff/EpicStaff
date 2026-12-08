"""The runtime node name django_app builds and crew reads the label back from.

Lives in crew's suite, like the other `src.shared` tests here, because no shared suite
covers the package's top-level modules.
"""

import pytest

from src.shared.runtime_node_name import format_runtime_node_name, runtime_node_name_to_label


@pytest.mark.parametrize(
    ("label", "node_id", "expected"),
    [
        ("Writer #1", 352, "Writer #1 #352"),
        ("Writer", 352, "Writer #352"),
        ("unknown node", 7, "unknown node #7"),
        ("Name with #hash", 0, "Name with #hash #0"),
    ],
)
def test_format_runtime_node_name(label, node_id, expected):
    assert format_runtime_node_name(label, node_id) == expected


@pytest.mark.parametrize(
    ("runtime_name", "expected_label"),
    [
        ("Writer #1 #352", "Writer #1"),
        ("Writer #352", "Writer"),
        # Only the one trailing id suffix goes.
        ("Writer #1 #2 #352", "Writer #1 #2"),
        # No suffix: unchanged.
        ("Writer", "Writer"),
        ("Writer #", "Writer #"),
        ("Writer #12a", "Writer #12a"),
        ("Writer#352", "Writer#352"),
        ("#352 Writer", "#352 Writer"),
        # A newline after the digits is not the end of the name.
        ("Writer #352\n", "Writer #352\n"),
        ("", ""),
    ],
)
def test_runtime_node_name_to_label(runtime_name, expected_label):
    assert runtime_node_name_to_label(runtime_name) == expected_label


@pytest.mark.parametrize("label", ["Writer", "Writer #1", "Writer #1 #2", "Py #3 #9", ""])
def test_the_label_survives_the_round_trip(label):
    assert runtime_node_name_to_label(format_runtime_node_name(label, 352)) == label
