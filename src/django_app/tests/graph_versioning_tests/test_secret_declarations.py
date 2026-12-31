"""Secret declarations must survive a version round trip.

The import/export serializers this snapshot is built from deliberately strip every
Secret reference, so versioning records the declarations itself. Without that, a
restore silently revokes them — and because the session-start validator treats an
undeclared get_secret() call as fatal, a working flow comes back refusing to run.

Recorded by name rather than id: rotating a credential is delete + recreate
(Secret.value is editable=False with no update endpoint), so an id would dangle on
every rotation. test_a_rotated_secret_relinks_by_name is the case that pins this.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonCode,
    PythonNode,
    Secret,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.services.secrets import secret_service
from tables.services.secrets.declaration_validator import SecretDeclarationValidator
from tests.fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_context


def _purge(secret):
    """Gone for good: deleting only moves a secret to the recycle bin, where links are kept."""
    secret.delete()
    Secret.all_objects.get(pk=secret.pk).purge()

CODE = 'def main(**kwargs):\n    return get_secret("{name}")\n'


def _secret(*, org, name):
    return secret_service.create(text=f"value-of-{name}", org=org, name=name)


def _python_node(*, graph, name, declared=(), node_name="Python-Node #1"):
    """A PythonNode whose code reads `name` and which declares `declared`."""
    python_code = PythonCode.objects.create(code=CODE.format(name=name))
    if declared:
        python_code.secrets.set(declared)
    return PythonNode.objects.create(
        graph=graph, node_name=node_name, python_code=python_code
    )


def _save(*, graph, name="v1"):
    return GraphVersioningService().save_version(graph=graph, name=name)


def _org_admin(org):
    """An Org Admin of `org`, so holding secrets:USE: re-linking a declaration needs it."""
    user, created = get_user_model().objects.get_or_create(email=f"restorer-{org.pk}@example.com")
    if created:
        OrganizationUser.objects.create(
            user=user,
            org=org,
            role=Role.objects.get(name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True),
        )
    return user


def _restore(*, version, graph):
    return GraphVersioningService().restore_version(
        version,
        expected_save_version=Graph.objects.values_list("save_version", flat=True).get(
            pk=graph.pk
        ),
        user=_org_admin(graph.org),
    )


def _declared_names(*, graph):
    node = PythonNode.objects.filter(graph=graph).select_related("python_code").first()
    return sorted(node.python_code.secrets.values_list("name", flat=True))


def _with_legacy_conditional_edge(*, version, source_node_id):
    """Rewrite a stored snapshot into the shape saved while conditional edges existed."""
    version.snapshot["conditional_edge_list"] = [
        {
            "id": 990001,
            "graph": version.graph_id,
            "source_node_id": source_node_id,
            "python_code": {
                "code": CODE.format(name="EDGE_KEY"),
                "entrypoint": "main",
                "libraries": "",
                "global_kwargs": {},
            },
            "input_map": {},
            "metadata": {},
        }
    ]
    version.snapshot["secret_declarations"]["conditional_edges"] = [
        {"source_node_id": source_node_id, "names": ["EDGE_KEY"]}
    ]
    version.save(update_fields=["snapshot"])
    return version


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRestoreReattachesDeclarations:
    def test_a_python_node_and_a_webhook_node_keep_their_own_declarations(
        self, graph, default_org
    ):
        """Both share code_field 'python_code' and are told apart by node id alone, so a
        mix-up shows as a swapped or duplicated declaration."""
        py_secret = _secret(org=default_org, name="PY_KEY")
        hook_secret = _secret(org=default_org, name="HOOK_KEY")
        python_node = _python_node(graph=graph, name="PY_KEY", declared=[py_secret])
        hook_code = PythonCode.objects.create(code=CODE.format(name="HOOK_KEY"))
        hook_code.secrets.set([hook_secret])
        hook_node = WebhookTriggerNode.objects.create(
            graph=graph, node_name="Hook", python_code=hook_code
        )
        version = _save(graph=graph)

        result = _restore(version=version, graph=graph)

        py = PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        hook = WebhookTriggerNode.objects.filter(graph=graph).select_related("python_code").get()
        assert py.pk != python_node.pk and hook.pk != hook_node.pk
        assert list(py.python_code.secrets.values_list("name", flat=True)) == ["PY_KEY"]
        assert list(hook.python_code.secrets.values_list("name", flat=True)) == ["HOOK_KEY"]
        assert result["warnings"] == []

    def test_classification_table_pre_and_post_keep_their_distinct_sets(
        self, graph, default_org
    ):
        pre_secret = _secret(org=default_org, name="PRE_KEY")
        post_secret = _secret(org=default_org, name="POST_KEY")
        pre = PythonCode.objects.create(code=CODE.format(name="PRE_KEY"))
        pre.secrets.set([pre_secret])
        post = PythonCode.objects.create(code=CODE.format(name="POST_KEY"))
        post.secrets.set([post_secret])
        ClassificationDecisionTableNode.objects.create(
            graph=graph, node_name="CDT", pre_python_code=pre, post_python_code=post
        )
        version = _save(graph=graph)

        _restore(version=version, graph=graph)

        node = ClassificationDecisionTableNode.objects.filter(graph=graph).get()
        assert list(node.pre_python_code.secrets.values_list("name", flat=True)) == ["PRE_KEY"]
        assert list(node.post_python_code.secrets.values_list("name", flat=True)) == ["POST_KEY"]

    def test_a_telegram_bot_token_is_reattached(self, graph, default_org):
        secret = _secret(org=default_org, name="TG_TOKEN")
        TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)

        result = _restore(version=version, graph=graph)

        node = TelegramTriggerNode.objects.filter(graph=graph).get()
        assert node.telegram_bot_api_key_secret_id == secret.pk
        assert result["warnings"] == []

    def test_a_rotated_secret_relinks_by_name(self, graph, default_org):
        """Rotation is delete + recreate, so a version saved before a rotation must
        relink to the new secret by name."""
        original = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[original])
        version = _save(graph=graph)
        original.delete()
        rotated = _secret(org=default_org, name="STRIPE_KEY")

        result = _restore(version=version, graph=graph)

        node = PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        assert list(node.python_code.secrets.values_list("id", flat=True)) == [rotated.pk]
        assert result["warnings"] == []


@pytest.mark.django_db
class TestRestoreFailsClosed:
    """A declaration that cannot be re-attached is dropped and reported, never
    guessed: over-declaring authorises a node for a credential nobody granted it."""

    def test_a_purged_secret_is_dropped_on_the_restored_node_and_caught_by_the_validator(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        result = _restore(version=version, graph=graph)

        restored = PythonNode.objects.get(graph=graph)
        assert result["restored"] is True
        assert _declared_names(graph=graph) == []
        assert [
            (w["type"], w["node_id"], w["field"], w["missing_name"]) for w in result["warnings"]
        ] == [("secret_declaration_dropped", restored.pk, "python_code", "STRIPE_KEY")]
        # Never auto-declared from the code: the gap surfaces at session start.
        [violation] = SecretDeclarationValidator().violations(graph_id=graph.pk)
        assert violation.undeclared == ["STRIPE_KEY"]

    def test_a_purged_bot_key_is_dropped_on_the_restored_telegram_node(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="TG_TOKEN")
        TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)
        _purge(secret)

        result = _restore(version=version, graph=graph)

        restored = TelegramTriggerNode.objects.get(graph=graph)
        assert restored.telegram_bot_api_key_secret_id is None
        assert [
            (w["type"], w["node_id"], w["field"], w["missing_name"]) for w in result["warnings"]
        ] == [("secret_declaration_dropped", restored.pk, "telegram_bot_api_key_secret", "TG_TOKEN")]

    def test_a_secret_from_another_org_does_not_relink(self, graph, default_org):
        """Names are only unique per org, so resolution must be org-scoped or a
        version could pull in a same-named credential from elsewhere."""
        other_org = Organization.objects.create(name="other-org")
        secret = _secret(org=default_org, name="SHARED_NAME")
        _python_node(graph=graph, name="SHARED_NAME", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)
        _secret(org=other_org, name="SHARED_NAME")

        result = _restore(version=version, graph=graph)

        assert _declared_names(graph=graph) == []
        assert [w["type"] for w in result["warnings"]] == ["secret_declaration_dropped"]

    def test_a_declaration_on_a_node_the_restore_drops_warns_without_a_node_id(
        self, graph, default_org
    ):
        """A node of a removed type is not recreated; its snapshot id would point at an
        unrelated node of the restored graph, so the warning carries none."""
        _secret(org=default_org, name="CREW_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)
        crew_node_id = node.pk + 1000
        version.snapshot["nodes"].append(
            {"id": crew_node_id, "node_type": "CrewNode", "node_name": "Crew Node #1"}
        )
        version.snapshot["secret_declarations"]["nodes"][str(crew_node_id)] = {
            "python_code": ["CREW_KEY"]
        }
        version.save(update_fields=["snapshot"])

        result = _restore(version=version, graph=graph)

        [dropped] = [w for w in result["warnings"] if w["type"] == "secret_declaration_dropped"]
        assert "node_id" not in dropped
        assert (dropped["field"], dropped["missing_name"]) == ("python_code", "CREW_KEY")
        assert PythonNode.objects.filter(graph=graph).count() == 1


@pytest.mark.django_db
class TestOlderSnapshots:
    def test_a_snapshot_without_the_block_restores_unchanged(self, graph):
        """Versions saved before declarations were recorded have no block."""
        _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)
        del version.snapshot["secret_declarations"]
        version.save(update_fields=["snapshot"])

        result = _restore(version=version, graph=graph)

        assert result["restored"] is True
        assert _declared_names(graph=graph) == []

    def test_a_legacy_conditional_edge_is_dropped_and_the_rest_restores(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _secret(org=default_org, name="EDGE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _with_legacy_conditional_edge(
            version=_save(graph=graph), source_node_id=node.pk
        )

        result = _restore(version=version, graph=graph)

        assert [w["type"] for w in result["warnings"]] == ["edge_dropped"]
        assert _declared_names(graph=graph) == ["STRIPE_KEY"]
        assert PythonNode.objects.filter(graph=graph).count() == 1
        assert not PythonCode.objects.filter(code=CODE.format(name="EDGE_KEY")).exists()


def _declaring_node(*, graph, org, declares_on, name):
    """A node of `declares_on` kind that declares a new secret `name`."""
    secret = _secret(org=org, name=name)
    if declares_on == "python_node":
        node = _python_node(graph=graph, name=name, declared=[secret])
        return secret, node, "python_code"
    node = TelegramTriggerNode.objects.create(
        graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
    )
    return secret, node, "telegram_bot_api_key_secret"


@pytest.mark.django_db
class TestPreviewResolvesDeclarationsLikeARestore:
    """The preview reports what a restore would re-link, so a caller needs no access
    to the secrets list to see it. Only declared names are resolved."""

    @pytest.mark.parametrize("declares_on", ["python_node", "telegram_node"])
    def test_a_declared_name_resolves_to_its_secret_id_and_nothing_else_is_listed(
        self, service, graph, default_org, declares_on
    ):
        secret, _, _ = _declaring_node(
            graph=graph, org=default_org, declares_on=declares_on, name="DECLARED_KEY"
        )
        _secret(org=default_org, name="UNDECLARED_KEY")
        version = _save(graph=graph)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"DECLARED_KEY": secret.pk}
        assert preview["warnings"] == []

    def test_a_purged_name_is_reported_on_its_node_and_left_out(
        self, service, graph, default_org
    ):
        kept = _secret(org=default_org, name="STRIPE_KEY")
        purged = _secret(org=default_org, name="GONE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[kept, purged])
        version = _save(graph=graph)
        _purge(purged)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"STRIPE_KEY": kept.pk}
        assert [
            (w["type"], w["node_id"], w["field"], w["missing_name"]) for w in preview["warnings"]
        ] == [("secret_declaration_dropped", node.pk, "python_code", "GONE_KEY")]

    def test_a_node_filtered_out_of_the_preview_resolves_nothing(
        self, service, graph, default_org
    ):
        """A node of a removed type is not in the preview, so its declared names must
        not reach the map."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _secret(org=default_org, name="CREW_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        crew_node_id = node.pk + 1000
        version.snapshot["nodes"].append(
            {"id": crew_node_id, "node_type": "CrewNode", "node_name": "Crew Node #1"}
        )
        version.snapshot["secret_declarations"]["nodes"][str(crew_node_id)] = {
            "python_code": ["CREW_KEY"]
        }
        version.save(update_fields=["snapshot"])

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"STRIPE_KEY": secret.pk}
        assert [warning["type"] for warning in preview["warnings"]] == ["node_type_unsupported"]

    @pytest.mark.parametrize(
        "declares_on, fate, warning_type, resolves",
        [
            ("python_node", "purged", "secret_declaration_dropped", False),
            ("python_node", "binned", "secret_in_recycle_bin", True),
            ("telegram_node", "binned", "secret_in_recycle_bin", True),
        ],
    )
    def test_the_preview_reports_what_a_restore_then_reports(
        self, service, graph, default_org, declares_on, fate, warning_type, resolves
    ):
        """Same warning; only the node id differs, since a restore gives the node a
        new one. A binned secret is linked again, so the preview resolves it too."""
        secret, snapshot_node, field = _declaring_node(
            graph=graph, org=default_org, declares_on=declares_on, name="SOME_KEY"
        )
        version = _save(graph=graph)
        if fate == "purged":
            _purge(secret)
        else:
            secret.delete()

        preview = service.preview_version(version)
        [restore_warning] = _restore(version=version, graph=graph)["warnings"]

        [preview_warning] = preview["warnings"]
        restored_node = type(snapshot_node).objects.get(graph=graph)
        assert preview["resolved_secrets"] == ({"SOME_KEY": secret.pk} if resolves else {})
        assert (preview_warning["type"], preview_warning["field"]) == (warning_type, field)
        assert preview_warning["node_id"] == snapshot_node.pk
        assert restore_warning["node_id"] == restored_node.pk
        assert {**preview_warning, "node_id": None} == {**restore_warning, "node_id": None}


@pytest.mark.django_db
def test_create_graph_from_version_reports_a_purged_secret(service, graph, default_org):
    secret = _secret(org=default_org, name="STRIPE_KEY")
    _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
    version = _save(graph=graph)
    _purge(secret)

    result = service.create_graph_from_version(version, user=_org_admin(graph.org))

    assert [w["type"] for w in result["warnings"]] == ["secret_declaration_dropped"]
    assert _declared_names(graph=Graph.objects.get(pk=result["graph_id"])) == []


def _client_with_secrets_permissions(*, org, email, secrets_bitmask):
    """An APIClient whose role holds CREATE|READ|UPDATE on flows and `secrets_bitmask` on secrets."""
    role = Role.objects.create(name=f"role-{email}", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=ResourceType.FLOWS.value,
        permissions=int(Permission.CREATE | Permission.READ | Permission.UPDATE),
    )
    RolePermission.objects.create(
        role=role, resource_type=ResourceType.SECRETS.value, permissions=secrets_bitmask
    )
    user = get_user_model().objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def no_use_client(default_org):
    return _client_with_secrets_permissions(
        org=default_org, email="restore_nouse@example.com", secrets_bitmask=int(Permission.READ)
    )


@pytest.fixture
def use_client(default_org):
    return _client_with_secrets_permissions(
        org=default_org,
        email="restore_use@example.com",
        secrets_bitmask=int(Permission.READ | Permission.USE),
    )


def _change_code(node):
    """Edit the node's code after the version was saved, keeping what it declares."""
    node.python_code.code += "# edited since the version\n"
    node.python_code.save(update_fields=["code"])


def _use_denied(secret):
    return [{"entity_type": "secret", "id": secret.pk, "name": secret.name, "action": "use"}]


@pytest.mark.django_db
class TestRestoreRequiresSecretsUse:
    """Restoring a version, or creating a flow from one, re-links its declared secrets to
    code the caller can then edit and run. Each secret is asked on its own, as an edit of
    that code would ask it: a secret the code newly declares needs Use, and so does one the
    flow declares now when the restore changes the code declaring it. A refusal names the
    secrets and writes nothing."""

    def test_restore_changing_code_that_declares_a_held_secret_needs_use_on_it(
        self, no_use_client, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _change_code(node)
        graph.refresh_from_db()
        save_version_before = graph.save_version

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/?backup=true",
            {"save_version": save_version_before},
            format="json",
        )

        assert response.status_code == 403, response.json()
        assert error_context(response.json())["denied_entities"] == _use_denied(secret)
        graph.refresh_from_db()
        assert graph.save_version == save_version_before
        assert list(PythonNode.objects.filter(graph=graph).values_list("pk", flat=True)) == [
            node.pk
        ]
        assert graph.versions.count() == 1, "no backup is written"

    def test_create_graph_without_use_is_refused_and_creates_nothing(
        self, no_use_client, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        graph_ids_before = set(Graph.objects.values_list("pk", flat=True))

        response = no_use_client.post(f"/api/graph-versions/{version.id}/create-graph/")

        assert response.status_code == 403, response.json()
        assert error_context(response.json())["denied_entities"] == _use_denied(secret)
        assert set(Graph.objects.values_list("pk", flat=True)) == graph_ids_before

    def test_restore_keeping_the_code_of_a_held_secret_needs_no_use(
        self, no_use_client, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()
        assert _declared_names(graph=graph) == ["STRIPE_KEY"]

    def test_a_binned_declared_secret_still_needs_use(self, no_use_client, graph, default_org):
        """A binned secret stays linked, so restoring changed code re-links it."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _change_code(node)
        secret.delete()

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 403, response.json()
        assert error_context(response.json())["denied_entities"] == _use_denied(secret)
        assert list(PythonNode.objects.filter(graph=graph).values_list("pk", flat=True)) == [
            node.pk
        ]

    @pytest.mark.parametrize("action", ["restore", "create-graph"])
    def test_without_use_a_version_whose_secret_was_purged_restores_without_it(
        self, no_use_client, graph, default_org, action
    ):
        """A purged secret is no secret to use: the declaration is dropped and warned
        about, and the restored code reads nothing. A secret recreated later under the
        name is linked only by an edit that asks Use on it."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)
        flows_before = Graph.objects.count()

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/{action}/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code in (200, 201), response.json()
        assert [w["missing_name"] for w in response.json()["warnings"]] == ["STRIPE_KEY"]
        restored = Graph.objects.get(pk=response.json()["graph_id"])
        assert _declared_names(graph=restored) == []
        assert Graph.objects.count() == flows_before + (action == "create-graph")

    def test_without_use_a_version_declaring_a_name_no_secret_has_restores_without_it(
        self, no_use_client, graph
    ):
        _python_node(graph=graph, name="NEVER_CREATED")
        version = _save(graph=graph)
        [node_id] = PythonNode.objects.filter(graph=graph).values_list("pk", flat=True)
        version.snapshot["secret_declarations"]["nodes"] = {
            str(node_id): {"python_code": ["NEVER_CREATED"]}
        }
        version.save(update_fields=["snapshot"])

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()
        assert [w["missing_name"] for w in response.json()["warnings"]] == ["NEVER_CREATED"]
        assert _declared_names(graph=graph) == []

    def test_without_use_a_version_without_declarations_restores(self, no_use_client, graph):
        _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()

    def test_with_use_a_version_whose_secret_was_purged_restores_and_warns(
        self, use_client, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        response = use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()
        assert [w["type"] for w in response.json()["warnings"]] == ["secret_declaration_dropped"]
        assert _declared_names(graph=graph) == []


@pytest.mark.django_db
class TestRestoreWithASecretInTheRecycleBin:
    """A binned secret keeps its links until it's purged, so a restore links it again
    and says why the code can't read it yet."""

    @pytest.mark.parametrize("declares_on", ["python_node", "telegram_node"])
    def test_it_is_linked_again_with_a_recycle_bin_warning_on_the_restored_node(
        self, graph, default_org, declares_on
    ):
        secret, snapshot_node, field = _declaring_node(
            graph=graph, org=default_org, declares_on=declares_on, name="SOME_KEY"
        )
        version = _save(graph=graph)
        secret.delete()

        result = _restore(version=version, graph=graph)

        restored = type(snapshot_node).objects.get(graph=graph)
        if declares_on == "python_node":
            linked = list(
                restored.python_code.secrets(manager="all_objects").values_list("id", flat=True)
            )
        else:
            linked = [restored.telegram_bot_api_key_secret_id]
        assert linked == [secret.pk]
        assert [(w["type"], w["node_id"], w["field"]) for w in result["warnings"]] == [
            ("secret_in_recycle_bin", restored.pk, field)
        ]

    def test_the_session_check_names_it_as_binned(self, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        secret.delete()

        (violation,) = SecretDeclarationValidator().violations(graph_id=graph.pk)

        assert violation.binned == ["STRIPE_KEY"]
