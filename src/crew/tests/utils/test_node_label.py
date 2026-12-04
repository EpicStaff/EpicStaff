from utils.node_label import display_name


def test_display_name_labels_the_node_by_the_name_its_user_gave_it():
    assert display_name("Python node", "Clean data #2 #352") == 'Python node "Clean data #2"'
