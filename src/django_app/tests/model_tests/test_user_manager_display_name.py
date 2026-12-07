import pytest
from django.contrib.auth import get_user_model

UserModel = get_user_model()

OMITTED = object()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("create_method", "email", "display_name", "expected"),
    [
        ("create_user", "John.Smith@ACME.COM", OMITTED, "John Smith"),
        ("create_user", "mary_ann@acme.com", "\t\n", "Mary Ann"),
        # An explicit name is stored exactly as given.
        ("create_user", "john.smith@acme.com", "  Jane  ", "  Jane  "),
        ("create_superuser", "mary_ann@acme.com", None, "Mary Ann"),
    ],
    ids=["omitted", "blank", "explicit-untrimmed", "superuser"],
)
def test_a_missing_display_name_is_derived_from_the_email(create_method, email, display_name, expected):
    extra = {} if display_name is OMITTED else {"display_name": display_name}

    user = getattr(UserModel.objects, create_method)(email=email, password="StrongPass123!", **extra)

    user.refresh_from_db()
    assert user.display_name == expected
