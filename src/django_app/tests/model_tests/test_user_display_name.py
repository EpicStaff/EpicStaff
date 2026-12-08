import pytest

from tables.models.user import User, display_name_from_email


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("mary_ann-lee@x.io", "Mary Ann Lee"),
        ("john+newsletter@gmail.com", "John Newsletter"),
        ("o'brien@gmail.com", "O'brien"),
        ("john.1990.smith@gmail.com", "John Smith"),
        ("JOHN.SMITH@ACME.COM", "John Smith"),
        ("JohnSmithJr@gmail.com", "John Smith Jr"),
        ("joooooooohn@x.com", "Jooooohn"),
        ("380501234567@gmail.com", "380501234567"),
        ("{{7*7}}@x.com", "{{7*7}}"),
        ("@x.com", "@x.com"),
        ("john.smith", "John Smith"),
        ("ab" * 150 + "@x.io", "Ab" + "ab" * 126 + "a"),
        ("ab" * 127 + ".cd@x.io", "Ab" + "ab" * 126),
    ],
    ids=[
        "separators",
        "symbols",
        "inner-apostrophe",
        "digits-dropped",
        "recased",
        "camel-case",
        "repeats-cut-to-five",
        "no-letters-raw",
        "template-kept-raw",
        "empty-local-part",
        "no-at-sign",
        "truncated",
        "truncation-strips-trailing-space",
    ],
)
def test_display_name_from_email(email, expected):
    assert display_name_from_email(email) == expected


@pytest.mark.parametrize(
    ("stored_display_name", "expected"),
    [("Jane O.", "Jane O."), (None, "Jane Operator"), ("   ", "Jane Operator")],
)
def test_effective_display_name_falls_back_to_the_email(stored_display_name, expected):
    user = User(email="jane.operator@acme.com", display_name=stored_display_name)

    assert user.effective_display_name == expected
