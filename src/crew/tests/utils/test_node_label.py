import pytest

from utils.node_label import display_name, runtime_node_name_to_label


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


def test_display_name_labels_the_node_by_the_name_its_user_gave_it():
    assert display_name("Python node", "Clean data #2 #352") == 'Python node "Clean data #2"'
