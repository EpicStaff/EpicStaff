import pytest

from rbac.authorship import represent_user_summary


@pytest.mark.django_db
@pytest.mark.parametrize("display_name", ["", None])
def test_blank_display_name_renders_as_null_without_email_fallback(display_name, django_user_model):
    user = django_user_model.objects.create_user(
        email="nameless@example.com", password="StrongPass123!"
    )
    # `create_user` derives a name from the email; a blank one is only reachable afterwards.
    django_user_model.objects.filter(pk=user.pk).update(display_name=display_name)
    user.refresh_from_db()

    assert represent_user_summary(user, None) == {
        "id": user.id,
        "display_name": None,
        "avatar_url": None,
    }
