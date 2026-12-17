import pytest
from django.core.management import get_commands, load_command_class

from tables.management.commands.run_background_jobs import BACKGROUND_COMMANDS


@pytest.mark.parametrize("command", BACKGROUND_COMMANDS, ids=" ".join)
def test_each_background_command_exists_and_accepts_its_arguments(command):
    name, *arguments = command

    command_class = load_command_class(get_commands()[name], name)

    command_class.create_parser("manage.py", name).parse_args(arguments)
