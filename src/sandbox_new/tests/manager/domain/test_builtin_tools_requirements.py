"""The builtin_tools system venv takes its libraries from the generated builtin_tools.in."""

from manager.domain.models import (
    BUILTIN_TOOLS_REQUIREMENTS,
    SYSTEM_VENV_LIBS,
    Library,
    read_requirements_input,
)


def test_reads_pins_with_extras_and_skips_comments_and_blank_lines(tmp_path):
    requirements = tmp_path / "builtin_tools.in"
    requirements.write_text(
        "# Generated, do not edit.\n\npsycopg[binary]==3.3.4\n  sqlparse==0.6.0  \n# trailing\n"
    )

    assert read_requirements_input(requirements) == [
        Library(name="psycopg[binary]", specification="==3.3.4"),
        Library(name="sqlparse", specification="==0.6.0"),
    ]


def test_an_input_with_only_comments_pins_nothing(tmp_path):
    requirements = tmp_path / "builtin_tools.in"
    requirements.write_text("# Generated, do not edit.\n")

    assert read_requirements_input(requirements) == []


def test_the_builtin_tools_venv_is_the_generated_input_and_pins_every_library_exactly():
    libraries = SYSTEM_VENV_LIBS["builtin_tools"]

    assert libraries == read_requirements_input(BUILTIN_TOOLS_REQUIREMENTS)
    assert libraries
    assert all(library.specification.startswith("==") for library in libraries)
