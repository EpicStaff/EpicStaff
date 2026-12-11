"""Declaring secrets on a node's python_code, over the API: what is stored, and the
save-time check that the code only reads secrets it declares."""

import pytest
from rest_framework.test import APIClient

from tables.models import PythonCode
from tables.models.graph_models import Graph, PythonNode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.secrets import secret_service

DECLARING_CODE = 'def main(**kwargs):\n    return get_secret("DECL_KEY")\n'
PLAIN_CODE = "def main(**kwargs):\n    return 1\n"


def _python_code(code, secret_ids=None):
    payload = {"code": code, "entrypoint": "main", "libraries": [], "global_kwargs": {}}
    if secret_ids is not None:
        payload["secret_ids"] = secret_ids
    return payload


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretDecl")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org SecretDecl Other")


@pytest.fixture
def admin_client(db, django_user_model, org):
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="decl_admin@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def secret(org):
    return secret_service.create(text="sk-decl", org=org, name="DECL_KEY")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="Decl flow", org=org)


def _create_node(client, graph, node_name, python_code):
    return client.post(
        "/api/pythonnodes/",
        {"graph": graph.pk, "node_name": node_name, "python_code": python_code},
        format="json",
    )


@pytest.mark.django_db
class TestDeclaringViaTheApi:
    def test_python_node_create_stores_the_declaration(
        self, admin_client, graph, secret
    ):
        resp = _create_node(
            admin_client, graph, "charge_card", _python_code(DECLARING_CODE, [secret.pk])
        )

        assert resp.status_code == 201, resp.content
        node = PythonNode.objects.get(node_name="charge_card")
        assert list(node.python_code.secrets.values_list("name", flat=True)) == [
            "DECL_KEY"
        ]

    def test_another_orgs_secret_is_rejected_as_a_bad_pk(
        self, admin_client, graph, other_org
    ):
        foreign = secret_service.create(
            text="sk-foreign", org=other_org, name="FOREIGN_KEY"
        )

        resp = _create_node(
            admin_client, graph, "foreign", _python_code(PLAIN_CODE, [foreign.pk])
        )

        assert resp.status_code == 400, resp.content
        assert f'Invalid pk "{foreign.pk}" - object does not exist' in str(resp.data)
        assert not PythonNode.objects.filter(node_name="foreign").exists()


@pytest.mark.django_db
class TestSaveTimeValidation:
    def test_undeclared_secret_is_rejected_on_create(self, admin_client, graph, secret):
        resp = _create_node(admin_client, graph, "undeclared", _python_code(DECLARING_CODE))

        assert resp.status_code == 400, resp.content
        assert "DECL_KEY" in str(resp.data)
        assert not PythonNode.objects.filter(node_name="undeclared").exists()

    @pytest.mark.parametrize(
        "code, declare",
        [
            # A secret may be selected before the code that reads it exists.
            pytest.param(PLAIN_CODE, True, id="declared-but-unused"),
            # The check parses code: a name only in a comment must not block a save.
            pytest.param(
                'def main(**kwargs):\n    # get_secret("DECL_KEY") one day\n    return 1\n',
                False,
                id="name-only-in-a-comment",
            ),
        ],
    )
    def test_saves_that_read_no_undeclared_secret_are_accepted(
        self, admin_client, graph, secret, code, declare
    ):
        resp = _create_node(
            admin_client, graph, "accepted", _python_code(code, [secret.pk] if declare else None)
        )

        assert resp.status_code == 201, resp.content
        assert PythonNode.objects.filter(node_name="accepted").exists()

    def test_patching_code_alone_validates_against_stored_declarations(
        self, admin_client, graph, secret
    ):
        """A PATCH carries only what changed, so the stored declaration is what counts."""
        node = PythonNode.objects.create(
            graph=graph,
            node_name="patch_code",
            python_code=PythonCode.objects.create(code=PLAIN_CODE),
        )

        resp = admin_client.patch(
            f"/api/pythonnodes/{node.pk}/",
            {"python_code": _python_code(DECLARING_CODE)},
            format="json",
        )

        assert resp.status_code == 400, resp.content
        node.python_code.refresh_from_db()
        assert node.python_code.code == PLAIN_CODE

    def test_patching_the_declaration_away_is_rejected(
        self, admin_client, graph, secret
    ):
        """Removing a secret the stored code still reads must not silently succeed."""
        node = PythonNode.objects.create(
            graph=graph,
            node_name="patch_decl",
            python_code=PythonCode.objects.create(
                code=DECLARING_CODE, entrypoint="main"
            ),
        )
        node.python_code.secrets.set([secret])

        resp = admin_client.patch(
            f"/api/pythonnodes/{node.pk}/",
            {"python_code": _python_code(DECLARING_CODE, [])},
            format="json",
        )

        assert resp.status_code == 400, resp.content
        node.python_code.refresh_from_db()
        assert node.python_code.secrets.count() == 1
