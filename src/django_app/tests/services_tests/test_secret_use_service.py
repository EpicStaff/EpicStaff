"""SecretUseService asks for Use on each secret a write starts to use, and on nothing else.

The custom role "Support" may View secrets by default: "Stripe key" is view-only, an own
rule adds Use on "OpenAI key", an own rule with no actions hides "Payroll key".
"""

from types import SimpleNamespace

import pytest
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import PythonCode
from tables.services.secrets import (
    SecretActor,
    SecretUseDeniedError,
    SecretUseService,
    secret_service,
)
from tests.entity_permission_fixtures import give_rule, make_role

_DENIED = (
    'Changing the secrets referenced here requires the "Use" permission on '
    "Secrets. The existing selection was left unchanged. Ask an organization "
    "admin to grant it."
)
_DESTINATION_DENIED = (
    'Changing where this sends its secrets requires the "Use" permission on '
    "Secrets. The existing value was left unchanged. Ask an organization admin "
    "to grant it."
)
_CODE_DENIED = (
    'Changing code that reads secrets, or what it runs with, requires the "Use" '
    "permission on Secrets. The existing value was left unchanged. Ask an organization "
    "admin to grant it."
)
MISSING_ID = 999_999

service = SecretUseService()


@pytest.fixture
def secrets(default_org):
    return SimpleNamespace(
        view_only=secret_service.create(text="sk-1", org=default_org, name="Stripe key"),
        usable=secret_service.create(text="sk-2", org=default_org, name="OpenAI key"),
        hidden=secret_service.create(text="sk-3", org=default_org, name="Payroll key"),
    )


@pytest.fixture
def actor(django_user_model, default_org, secrets):
    role = make_role(default_org, "Support", **{ResourceType.SECRETS.value: int(Permission.READ)})
    give_rule(role, secrets.usable, Permission.READ | Permission.USE)
    give_rule(role, secrets.hidden, 0)
    user = django_user_model.objects.create_user(
        email="secret_use_support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role)
    return SecretActor.for_user(user, default_org.id)


def refused_secrets(refusal):
    return [
        (entity["name"], entity["action"])
        for entity in refusal.value.extra_response_data["denied_entities"]
    ]


@pytest.mark.django_db
def test_references_kept_or_removed_need_nothing(actor, secrets, django_assert_num_queries):
    with django_assert_num_queries(0):
        for incoming in ([secrets.hidden], secrets.hidden.pk, None, [], ()):
            service.check_references(
                actor, field_path=("api_key_secret_id",), current=secrets.hidden, incoming=incoming
            )


@pytest.mark.django_db
def test_a_new_reference_needs_use_on_that_secret(actor, secrets):
    field_path = ("api_key_secret_id",)
    held = secrets.view_only
    added = secrets.usable
    service.check_references(actor, field_path=field_path, current=held, incoming=added)
    with pytest.raises(EntityPermissionDeniedError) as refusal:
        service.check_references(
            actor,
            field_path=("python_code", "secret_ids"),
            current=[secrets.usable],
            incoming=[secrets.usable, secrets.view_only],
        )

    assert refused_secrets(refusal) == [("Stripe key", "use")]


@pytest.mark.django_db
@pytest.mark.parametrize("unreachable", ["hidden", "missing"])
def test_a_new_reference_to_a_secret_out_of_sight_answers_like_a_missing_id(
    actor, secrets, unreachable
):
    secret_id = secrets.hidden.pk if unreachable == "hidden" else MISSING_ID

    with pytest.raises(SecretUseDeniedError) as refusal:
        service.check_references(
            actor,
            field_path=("python_code", "secret_ids"),
            current=None,
            # The view-only one comes first: the one out of sight still answers.
            incoming=[secrets.view_only.pk, secret_id],
        )

    assert refusal.value.field_errors() == {
        "python_code": {"secret_ids": [f'Invalid pk "{secret_id}" - object does not exist.']}
    }


@pytest.mark.django_db
def test_a_binned_secret_the_row_links_to_counts_as_current(actor, secrets):
    python_code = PythonCode.objects.create(code="def main(): pass")
    python_code.secrets.add(secrets.view_only)
    secrets.view_only.delete()

    service.check_references(
        actor,
        field_path=("python_code", "secret_ids"),
        current=python_code.secrets,
        incoming=[secrets.view_only.pk],
    )


@pytest.mark.django_db
def test_a_new_marker_needs_use_on_the_secret_it_names(actor, secrets):
    kept = {"X-Key": "epicstaff_secret(Stripe key)"}

    service.check_markers(
        actor,
        field_path=("extra_headers",),
        current_headers=kept,
        incoming_headers={**kept, "X-Other": "Bearer epicstaff_secret(OpenAI key)"},
    )
    with pytest.raises(EntityPermissionDeniedError) as refusal:
        service.check_markers(
            actor, field_path=("extra_headers",), current_headers=None, incoming_headers=kept
        )

    assert refused_secrets(refusal) == [("Stripe key", "use")]


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Payroll key", "Nobody's key"])
def test_a_new_marker_naming_no_secret_in_sight_is_denied_alike(actor, secrets, name):
    with pytest.raises(SecretUseDeniedError) as refusal:
        service.check_markers(
            actor,
            field_path=("extra_headers",),
            current_headers={},
            incoming_headers={"X-Key": f"epicstaff_secret({name})"},
        )

    assert refusal.value.field_errors() == {"extra_headers": [_DENIED]}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "incoming_headers",
    [
        {"X-Key": "epicstaff_secret(Stripe key)", "X-Plain": "changed"},
        {"X-Renamed": "epicstaff_secret( Stripe key )"},
        {},
        None,
        ["epicstaff_secret(OpenAI key)"],
    ],
    ids=["kept-with-other-edit", "kept-under-new-header", "all-removed", "null", "not-a-dict"],
)
def test_markers_kept_or_removed_need_nothing(actor, django_assert_num_queries, incoming_headers):
    with django_assert_num_queries(0):
        service.check_markers(
            actor,
            field_path=("extra_headers",),
            current_headers={
                "X-Key": "epicstaff_secret(Stripe key)",
                "X-B": "epicstaff_secret(Payroll key)",
            },
            incoming_headers=incoming_headers,
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "current, incoming",
    [
        ("https://api.openai.com/v1", "https://attacker.example"),
        (None, "https://attacker.example"),
        ("https://api.openai.com/v1", ""),
        (("https://a.example", None), ("https://a.example", "https://attacker.example")),
    ],
    ids=["replaced", "set-from-default", "reset-to-default", "one-part-of-tuple"],
)
def test_a_destination_change_needs_use_on_each_secret_the_row_carries(
    actor, secrets, current, incoming
):
    def change(*, secret_ids=frozenset(), secret_marker_names=frozenset()):
        service.check_destination(
            actor,
            field_path=("base_url",),
            secret_ids=frozenset(secret_ids),
            secret_marker_names=secret_marker_names,
            current=current,
            incoming=incoming,
        )

    change()
    change(secret_ids={secrets.usable.pk}, secret_marker_names={"OpenAI key"})
    with pytest.raises(EntityPermissionDeniedError) as by_id:
        change(secret_ids={secrets.usable.pk, secrets.view_only.pk})
    with pytest.raises(EntityPermissionDeniedError) as by_name:
        change(secret_marker_names={"Stripe key"})
    # A secret out of sight is decided first, and names nothing.
    with pytest.raises(SecretUseDeniedError) as hidden_id:
        change(secret_ids={secrets.view_only.pk, secrets.hidden.pk})
    with pytest.raises(SecretUseDeniedError) as hidden_name:
        change(secret_ids={secrets.view_only.pk}, secret_marker_names={"Payroll key"})

    assert refused_secrets(by_id) == refused_secrets(by_name) == [("Stripe key", "use")]
    assert hidden_id.value.field_errors() == {"base_url": [_DESTINATION_DENIED]}
    assert hidden_name.value.field_errors() == hidden_id.value.field_errors()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "current, incoming",
    [("", None), (None, ""), (("", "https://a.example"), (None, "https://a.example"))],
    ids=["empty-to-null", "null-to-empty", "tuple"],
)
def test_an_empty_destination_equals_none(
    actor, secrets, django_assert_num_queries, current, incoming
):
    with django_assert_num_queries(0):
        service.check_destination(
            actor,
            field_path=("base_url",),
            secret_ids=frozenset({secrets.hidden.pk}),
            current=current,
            incoming=incoming,
        )


@pytest.mark.django_db
def test_a_code_change_needs_use_on_each_declared_secret(actor, secrets):
    def change(*secret_ids, current="a", incoming="b"):
        service.check_code(
            actor,
            field_path=("python_code", "code"),
            secret_ids=frozenset(secret_ids),
            current=current,
            incoming=incoming,
        )

    change()
    change(secrets.usable.pk)
    change(secrets.hidden.pk, current="a", incoming="a")
    with pytest.raises(EntityPermissionDeniedError) as view_only:
        change(secrets.usable.pk, secrets.view_only.pk)
    with pytest.raises(SecretUseDeniedError) as hidden:
        change(secrets.view_only.pk, secrets.hidden.pk)

    assert refused_secrets(view_only) == [("Stripe key", "use")]
    assert hidden.value.field_errors() == {"python_code": {"code": [_CODE_DENIED]}}


@pytest.mark.django_db
def test_an_actor_reads_its_secrets_once_however_many_writes_it_checks(
    actor, secrets, django_assert_num_queries
):
    service.check_references(
        actor, field_path=("api_key_secret_id",), current=None, incoming=secrets.usable
    )

    with django_assert_num_queries(0):
        for _ in range(3):
            service.check_references(
                actor, field_path=("api_key_secret_id",), current=None, incoming=secrets.usable
            )
            service.check_code(
                actor,
                field_path=("python_code", "code"),
                secret_ids=frozenset({secrets.usable.pk}),
                current="a",
                incoming="b",
            )
        assert service.may_use(actor, [secrets.usable]) is True
        assert service.may_use(actor, [secrets.usable, secrets.view_only]) is False
        assert service.may_use(actor, [secrets.hidden]) is False
        # Without secrets it is the resource-type gate: Use on some secret.
        assert service.may_use(actor) is True


@pytest.mark.django_db
def test_no_actor_is_denied_when_a_write_uses_a_secret(secrets):
    with pytest.raises(SecretUseDeniedError) as refusal:
        service.check_references(
            None, field_path=("api_key_secret_id",), current=None, incoming=secrets.usable
        )

    assert refusal.value.field_errors() == {"api_key_secret_id": [_DENIED]}
    assert service.may_use(None) is False


@pytest.mark.django_db
@pytest.mark.parametrize("in_the_organization", [True, False], ids=["non-member", "no-org"])
def test_an_actor_without_permissions_in_the_organization_cannot_use(
    django_user_model, default_org, secrets, in_the_organization
):
    user = django_user_model.objects.create_user(
        email="secret_use_outsider@example.com", password="StrongPass123!"
    )
    outsider = SecretActor(user=user, org_id=default_org.id if in_the_organization else None)

    assert service.may_use(outsider) is False
    assert service.may_use(outsider, [secrets.usable]) is False
    with pytest.raises(SecretUseDeniedError) as refusal:
        service.check_references(
            outsider, field_path=("api_key_secret_id",), current=None, incoming=secrets.usable
        )
    assert refusal.value.field_errors() == {"api_key_secret_id": [_DENIED]}
