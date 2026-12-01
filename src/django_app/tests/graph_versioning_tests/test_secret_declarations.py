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

from tables.exceptions import (
    CodeWithSecretsRequiresSecretsUsePermissionError,
    FlowWithTriggerNodesRequiresUsePermissionError,
)
from tables.models.graph_models import ScheduleTriggerNode
from tables.graph_versioning.manager import GraphVersioningManager
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.id_mapper import IDMapper
from rbac.models import Organization
from tables.models import ClassificationDecisionTableNode, Graph, PythonCode, PythonNode, Secret, TelegramTriggerNode, WebhookTriggerNode
from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission, ResourceType
from tables.services.secrets import secret_service
from tables.services.secrets.declaration_validator import SecretDeclarationValidator
from tables.services.secrets.python_code_sites import GRAPH_PYTHON_CODE_SITES
from tests.fixtures import *  # noqa: F401,F403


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


# ---------------------------------------------------------------------------
# Collecting
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestCollectSecretDeclarations:
    def test_a_declaring_python_node_is_recorded_under_its_node_id(
        self, manager, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])

        recorded = manager.collect_secret_declarations(graph=graph)

        assert recorded["nodes"] == {str(node.pk): {"python_code": ["STRIPE_KEY"]}}

    def test_a_node_that_declares_nothing_is_absent(self, manager, graph, default_org):
        """Recorded only when there is something to record, so the block stays small
        and a missing key is unambiguous."""
        _python_node(graph=graph, name="STRIPE_KEY")

        assert manager.collect_secret_declarations(graph=graph)["nodes"] == {}

    def test_an_empty_graph_produces_empty_sub_blocks(self, manager, graph):
        assert manager.collect_secret_declarations(graph=graph) == {
            "nodes": {},
            "telegram": {},
        }

    def test_classification_table_pre_and_post_are_recorded_separately(
        self, manager, graph, default_org
    ):
        """One node, two independent declarations — which is why the block keys on
        (node, code_field) rather than node alone."""
        pre_secret = _secret(org=default_org, name="PRE_KEY")
        post_secret = _secret(org=default_org, name="POST_KEY")
        pre = PythonCode.objects.create(code=CODE.format(name="PRE_KEY"))
        pre.secrets.set([pre_secret])
        post = PythonCode.objects.create(code=CODE.format(name="POST_KEY"))
        post.secrets.set([post_secret])
        node = ClassificationDecisionTableNode.objects.create(
            graph=graph,
            node_name="CDT",
            pre_python_code=pre,
            post_python_code=post,
        )

        recorded = manager.collect_secret_declarations(graph=graph)

        assert recorded["nodes"][str(node.pk)] == {
            "pre_python_code": ["PRE_KEY"],
            "post_python_code": ["POST_KEY"],
        }

    def test_a_telegram_bot_token_is_recorded(self, manager, graph, default_org):
        """A plain FK, not the M2M, but excluded from its import serializer for the
        same reason and therefore lost the same way."""
        secret = _secret(org=default_org, name="TG_TOKEN")
        node = TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )

        recorded = manager.collect_secret_declarations(graph=graph)

        assert recorded["telegram"] == {str(node.pk): "TG_TOKEN"}

    def test_graph_python_code_sites_still_holds_exactly_the_four_known_sites(self):
        """Canary for the decision-5 invariant. The collector walks this same tuple —
        the one the session-start validator walks — so a site the validator enforces
        cannot be a site the snapshot forgets. This asserts the constant's contents
        rather than the collector's behaviour: if a fifth site appears upstream it
        fails here, prompting a matching round-trip test below.
        """
        walked = {(site.model, site.code_field) for site in GRAPH_PYTHON_CODE_SITES}

        assert walked == {
            (PythonNode, "python_code"),
            (WebhookTriggerNode, "python_code"),
            (ClassificationDecisionTableNode, "pre_python_code"),
            (ClassificationDecisionTableNode, "post_python_code"),
        }

    def test_save_version_stores_the_block_in_the_snapshot(self, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])

        version = _save(graph=graph)

        assert version.snapshot["secret_declarations"]["nodes"]


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRestoreReattachesDeclarations:
    def test_a_round_trip_keeps_the_declaration_and_leaves_no_violation(
        self, graph, default_org
    ):
        """The end-to-end guarantee, and the case that fails without this work:
        restore wipes the PythonCode rows and assigns fresh node ids, so the
        declaration has to be re-attached through node_mapper."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        result = _restore(version=version, graph=graph)

        restored = (
            PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        )
        assert restored.pk != node.pk, "expected a fresh node id after wipe/recreate"
        assert _declared_names(graph=graph) == ["STRIPE_KEY"]
        assert result["warnings"] == []
        assert SecretDeclarationValidator().violations(graph_id=graph.pk) == []

    def test_the_graph_serializer_still_exports_no_secrets_key(
        self, graph, default_org
    ):
        """Pins the mechanism rather than only the outcome: the export path is
        untouched, so re-attachment is doing the work — not some incidental
        persistence of the old rows. Also the canary for decision 2: if someone
        "fixes" this by relaxing the import/export exclusion, this fails."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])

        snapshot = GraphVersioningManager().create_snapshot(graph)

        assert "secrets" not in snapshot["nodes"][0]["python_code"]

    def test_a_webhook_trigger_node_relinks_despite_sharing_a_code_field(
        self, graph, default_org
    ):
        """The one genuinely ambiguous lookup. WebhookTriggerNode and PythonNode both
        use code_field 'python_code', so _find_site_row separates them by pk alone --
        sound only because node ids come from one shared sequence. PythonNode is tried
        first, so this exercises the fall-through the other tests never reach."""
        secret = _secret(org=default_org, name="HOOK_KEY")
        python_code = PythonCode.objects.create(code=CODE.format(name="HOOK_KEY"))
        python_code.secrets.set([secret])
        node = WebhookTriggerNode.objects.create(
            graph=graph, node_name="Hook", python_code=python_code
        )
        version = _save(graph=graph)

        result = _restore(version=version, graph=graph)

        restored = (
            WebhookTriggerNode.objects.filter(graph=graph)
            .select_related("python_code")
            .get()
        )
        assert restored.pk != node.pk
        assert list(restored.python_code.secrets.values_list("name", flat=True)) == [
            "HOOK_KEY"
        ]
        assert result["warnings"] == []

    def test_a_python_node_and_a_webhook_node_keep_their_own_declarations(
        self, graph, default_org
    ):
        """Both sites present at once, so a pk mix-up between them would show up as a
        swapped or duplicated declaration rather than passing quietly."""
        py_secret = _secret(org=default_org, name="PY_KEY")
        hook_secret = _secret(org=default_org, name="HOOK_KEY")
        _python_node(graph=graph, name="PY_KEY", declared=[py_secret])
        hook_code = PythonCode.objects.create(code=CODE.format(name="HOOK_KEY"))
        hook_code.secrets.set([hook_secret])
        WebhookTriggerNode.objects.create(
            graph=graph, node_name="Hook", python_code=hook_code
        )
        version = _save(graph=graph)

        result = _restore(version=version, graph=graph)

        py = PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        hook = (
            WebhookTriggerNode.objects.filter(graph=graph)
            .select_related("python_code")
            .get()
        )
        assert list(py.python_code.secrets.values_list("name", flat=True)) == ["PY_KEY"]
        assert list(hook.python_code.secrets.values_list("name", flat=True)) == [
            "HOOK_KEY"
        ]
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
        assert sorted(node.pre_python_code.secrets.values_list("name", flat=True)) == [
            "PRE_KEY"
        ]
        assert sorted(node.post_python_code.secrets.values_list("name", flat=True)) == [
            "POST_KEY"
        ]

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
        """Rotation is delete + recreate, because Secret.value is editable=False and
        there is no update endpoint. Recording the name rather than the id is what
        makes a version saved before a rotation still restore afterwards."""
        original = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[original])
        version = _save(graph=graph)

        original.delete()
        rotated = _secret(org=default_org, name="STRIPE_KEY")

        result = _restore(version=version, graph=graph)

        node = (
            PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        )
        assert list(node.python_code.secrets.values_list("id", flat=True)) == [
            rotated.pk
        ]
        assert result["warnings"] == []


@pytest.mark.django_db
class TestRestoreFailsClosed:
    """A declaration that cannot be re-attached is dropped and reported, never
    guessed. Under-declaring costs a precise error at session start; over-declaring
    authorises a node for a credential nobody granted it."""

    def test_a_deleted_secret_warns_and_leaves_the_declaration_off(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        result = _restore(version=version, graph=graph)

        assert _declared_names(graph=graph) == []
        assert [w["type"] for w in result["warnings"]] == ["secret_declaration_dropped"]
        assert "STRIPE_KEY" in result["warnings"][0]["reason"]

    def test_the_restore_still_succeeds_when_a_secret_is_gone(self, graph, default_org):
        """A missing secret must not abort the restore — the rest of the graph is
        still worth recovering, and the validator will name the gap precisely."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        result = _restore(version=version, graph=graph)

        assert result["restored"] is True
        assert PythonNode.objects.filter(graph=graph).exists()

    def test_the_dropped_declaration_is_then_caught_by_the_validator(
        self, graph, default_org
    ):
        """Why fail-closed is safe: the gap surfaces as a precise, actionable error at
        session start rather than silently running unauthorised.

        Not a guard for the re-linking itself — it passes with or without it, since
        both leave the node undeclared. What it does guard is the alternative this
        design rejected: auto-declaring from parse_secret_names(code) on restore would
        drive violations to zero here, silently re-authorising a node from the very
        code the allow-list exists to police.
        """
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        _restore(version=version, graph=graph)

        violations = SecretDeclarationValidator().violations(graph_id=graph.pk)

        assert len(violations) == 1
        assert violations[0].undeclared == ["STRIPE_KEY"]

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


    def test_a_dropped_declaration_is_anchored_to_the_restored_node_and_field(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        result = _restore(version=version, graph=graph)

        restored = PythonNode.objects.get(graph=graph)
        assert result["warnings"] == [
            {
                "type": "secret_declaration_dropped",
                "node_name": "Python-Node #1",
                "node_id": restored.pk,
                "field": "python_code",
                "missing_name": "STRIPE_KEY",
                "reason": (
                    'Secret "STRIPE_KEY" was declared when this version was saved, but it '
                    "no longer exists in this organization. The declaration is dropped."
                ),
            }
        ]

    def test_a_dropped_bot_key_is_anchored_to_the_restored_telegram_node(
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
        [warning] = result["warnings"]
        assert warning["node_id"] == restored.pk
        assert warning["field"] == "telegram_bot_api_key_secret"
        assert warning["missing_name"] == "TG_TOKEN"
        assert warning["reason"] == (
            'Secret "TG_TOKEN" was declared when this version was saved, but it no longer '
            "exists in this organization, so the bot token is left empty. "
            "The declaration is dropped."
        )


@pytest.mark.django_db
class TestBackwardCompatibility:
    def test_a_snapshot_without_the_block_restores_unchanged(self, graph):
        """Versions saved before this existed have no block. Restoring one must
        behave exactly as it did, not raise."""
        _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)
        del version.snapshot["secret_declarations"]
        version.save(update_fields=["snapshot"])

        result = _restore(version=version, graph=graph)

        assert result["restored"] is True
        assert _declared_names(graph=graph) == []

    def test_an_explicit_none_block_is_tolerated(self, manager, graph):
        assert (
            manager.restore_secret_declarations(
                graph=graph, declarations=None, node_mapper=IDMapper(), user=None
            )
            == []
        )

    def test_an_unmapped_node_warns_rather_than_raising(
        self, manager, graph, default_org
    ):
        """filter_snapshot can drop a node whose dependency is missing, leaving its
        declaration with nowhere to attach. node_mapper.get() would raise here;
        get_or_none is what keeps it a warning."""
        _secret(org=default_org, name="STRIPE_KEY")

        warnings = manager.restore_secret_declarations(
            graph=graph,
            declarations={"nodes": {"999": {"python_code": ["STRIPE_KEY"]}}},
            node_mapper=IDMapper(),
            user=None,
        )

        assert [w["type"] for w in warnings] == ["secret_declaration_dropped"]
        assert "not restored" in warnings[0]["reason"]

    def test_an_unmapped_node_keeps_no_node_id_after_remapping(self, manager, graph, default_org):
        """The snapshot id would point at an unrelated node of the restored graph."""
        _secret(org=default_org, name="STRIPE_KEY")
        warnings = manager.restore_secret_declarations(
            graph=graph,
            declarations={"nodes": {"999": {"python_code": ["STRIPE_KEY"]}}},
            node_mapper=IDMapper(),
            user=None,
        )

        manager.change_old_warnings_ids(warnings, IDMapper())

        [warning] = warnings
        assert "node_id" not in warning
        assert warning["field"] == "python_code"
        assert warning["missing_name"] == "STRIPE_KEY"

    def test_a_preview_of_a_snapshot_without_the_block_resolves_nothing(
        self, service, graph
    ):
        _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)
        del version.snapshot["secret_declarations"]
        version.save(update_fields=["snapshot"])

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {}
        assert preview["warnings"] == []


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


@pytest.mark.django_db
class TestLegacyConditionalEdgeSnapshot:
    """Snapshots saved before conditional edges were removed still restore and preview.

    The edges and their secret declarations are discarded with one ``edge_dropped``
    warning; everything else in the snapshot comes back as before.
    """

    def test_restore_drops_the_edges_and_keeps_the_rest(self, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _secret(org=default_org, name="EDGE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _with_legacy_conditional_edge(
            version=_save(graph=graph), source_node_id=node.pk
        )

        result = _restore(version=version, graph=graph)

        assert result["restored"] is True
        assert [w["type"] for w in result["warnings"]] == ["edge_dropped"]
        assert "no longer supported" in result["warnings"][0]["reason"]
        assert _declared_names(graph=graph) == ["STRIPE_KEY"]
        assert PythonNode.objects.filter(graph=graph).count() == 1
        assert not PythonCode.objects.filter(code=CODE.format(name="EDGE_KEY")).exists()

    def test_preview_drops_the_edges_and_their_declarations(self, service, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _with_legacy_conditional_edge(
            version=_save(graph=graph), source_node_id=node.pk
        )

        preview = service.preview_version(version)

        assert [w["type"] for w in preview["warnings"]] == ["edge_dropped"]
        assert "conditional_edge_list" not in preview["snapshot"]
        assert set(preview["snapshot"]["secret_declarations"]) == {"nodes", "telegram"}
        assert len(preview["snapshot"]["nodes"]) == 1


@pytest.mark.django_db
class TestPreviewResolvesDeclarationsLikeARestore:
    """The preview reports what a restore would re-link, so a caller needs no access
    to the secrets list to see it. Only declared names are resolved, never written."""

    def test_a_declared_name_resolves_to_its_secret_id_and_nothing_else_is_listed(
        self, service, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _secret(org=default_org, name="UNDECLARED_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"STRIPE_KEY": secret.pk}
        assert preview["warnings"] == []

    def test_a_deleted_name_is_reported_on_its_node_and_field_and_left_out(
        self, service, graph, default_org
    ):
        kept = _secret(org=default_org, name="STRIPE_KEY")
        deleted = _secret(org=default_org, name="GONE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[kept, deleted])
        version = _save(graph=graph)
        _purge(deleted)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"STRIPE_KEY": kept.pk}
        assert preview["warnings"] == [
            {
                "type": "secret_declaration_dropped",
                "node_name": "Python-Node #1",
                "node_id": node.pk,
                "field": "python_code",
                "missing_name": "GONE_KEY",
                "reason": (
                    'Secret "GONE_KEY" was declared when this version was saved, but it '
                    "no longer exists in this organization. The declaration is dropped."
                ),
            }
        ]

    def test_classification_table_pre_and_post_are_reported_per_field(
        self, service, graph, default_org
    ):
        pre_secret = _secret(org=default_org, name="PRE_KEY")
        post_secret = _secret(org=default_org, name="POST_KEY")
        pre = PythonCode.objects.create(code=CODE.format(name="PRE_KEY"))
        pre.secrets.set([pre_secret])
        post = PythonCode.objects.create(code=CODE.format(name="POST_KEY"))
        post.secrets.set([post_secret])
        node = ClassificationDecisionTableNode.objects.create(
            graph=graph, node_name="CDT", pre_python_code=pre, post_python_code=post
        )
        version = _save(graph=graph)
        _purge(post_secret)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"PRE_KEY": pre_secret.pk}
        assert [
            (warning["node_id"], warning["field"], warning["missing_name"])
            for warning in preview["warnings"]
        ] == [(node.pk, "post_python_code", "POST_KEY")]

    def test_a_telegram_bot_key_resolves_to_its_secret_id(self, service, graph, default_org):
        secret = _secret(org=default_org, name="TG_TOKEN")
        TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"TG_TOKEN": secret.pk}
        assert preview["warnings"] == []

    def test_a_deleted_telegram_bot_key_is_reported_on_the_bot_key_field(
        self, service, graph, default_org
    ):
        secret = _secret(org=default_org, name="TG_TOKEN")
        node = TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)
        _purge(secret)

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {}
        assert preview["warnings"] == [
            {
                "type": "secret_declaration_dropped",
                "node_name": "TG",
                "node_id": node.pk,
                "field": "telegram_bot_api_key_secret",
                "missing_name": "TG_TOKEN",
                "reason": (
                    'Secret "TG_TOKEN" was declared when this version was saved, but it '
                    "no longer exists in this organization, so the bot token is left "
                    "empty. The declaration is dropped."
                ),
            }
        ]

    def test_a_node_filtered_out_of_the_preview_resolves_nothing(
        self, service, graph, default_org
    ):
        """A node of a removed type is not in the preview, so its declaration has no node
        to anchor to and its names must not reach the map."""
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

    def test_the_preview_reports_the_drop_a_restore_then_reports(
        self, service, graph, default_org
    ):
        """Same warning, same words; only the node id differs, since a restore gives the
        node a new one."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        snapshot_node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        [preview_warning] = service.preview_version(version)["warnings"]
        [restore_warning] = _restore(version=version, graph=graph)["warnings"]

        restored_node = PythonNode.objects.get(graph=graph)
        assert preview_warning["node_id"] == snapshot_node.pk
        assert restore_warning["node_id"] == restored_node.pk
        assert {**preview_warning, "node_id": None} == {**restore_warning, "node_id": None}

    def test_a_binned_secret_resolves_and_is_warned_about_on_its_node_and_field(
        self, service, graph, default_org
    ):
        """A restore links a binned secret again, so the preview resolves it too, and
        gives the restore's recycle-bin warning."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        secret.delete()

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"STRIPE_KEY": secret.pk}
        assert preview["warnings"] == [
            {
                "type": "secret_in_recycle_bin",
                "node_name": "Python-Node #1",
                "node_id": node.pk,
                "field": "python_code",
                "reason": (
                    'Secret "STRIPE_KEY" is in the recycle bin. It was linked again; '
                    "restore it from the Recycle Bin for the code to read it."
                ),
            }
        ]

    def test_a_binned_telegram_bot_key_resolves_and_is_warned_about_on_the_bot_key_field(
        self, service, graph, default_org
    ):
        secret = _secret(org=default_org, name="TG_TOKEN")
        node = TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)
        secret.delete()

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"TG_TOKEN": secret.pk}
        assert [
            (warning["type"], warning["node_id"], warning["field"])
            for warning in preview["warnings"]
        ] == [("secret_in_recycle_bin", node.pk, "telegram_bot_api_key_secret")]

    def test_only_the_binned_name_of_a_node_is_warned_about(
        self, service, graph, default_org
    ):
        live = _secret(org=default_org, name="LIVE_KEY")
        binned = _secret(org=default_org, name="BINNED_KEY")
        _python_node(graph=graph, name="LIVE_KEY", declared=[live, binned])
        version = _save(graph=graph)
        binned.delete()

        preview = service.preview_version(version)

        assert preview["resolved_secrets"] == {"LIVE_KEY": live.pk, "BINNED_KEY": binned.pk}
        assert [warning["reason"] for warning in preview["warnings"]] == [
            'Secret "BINNED_KEY" is in the recycle bin. It was linked again; '
            "restore it from the Recycle Bin for the code to read it."
        ]

    @pytest.mark.parametrize("declares_on", ["python_node", "telegram_node"])
    def test_the_preview_reports_the_binned_secret_a_restore_then_reports(
        self, service, graph, default_org, declares_on
    ):
        """Same warning, same words; only the node id differs, since a restore gives the
        node a new one."""
        if declares_on == "python_node":
            secret = _secret(org=default_org, name="STRIPE_KEY")
            snapshot_node = _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
            node_model = PythonNode
        else:
            secret = _secret(org=default_org, name="TG_TOKEN")
            snapshot_node = TelegramTriggerNode.objects.create(
                graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
            )
            node_model = TelegramTriggerNode
        version = _save(graph=graph)
        secret.delete()

        [preview_warning] = service.preview_version(version)["warnings"]
        [restore_warning] = _restore(version=version, graph=graph)["warnings"]

        restored_node = node_model.objects.get(graph=graph)
        assert preview_warning["type"] == "secret_in_recycle_bin"
        assert preview_warning["node_id"] == snapshot_node.pk
        assert restore_warning["node_id"] == restored_node.pk
        assert {**preview_warning, "node_id": None} == {**restore_warning, "node_id": None}


@pytest.mark.django_db
class TestCreateGraphFromVersion:
    def test_a_new_graph_from_a_version_keeps_the_declaration(
        self, service, graph, default_org
    ):
        """create-graph runs a different code path from restore and lost the
        declaration identically."""
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        result = service.create_graph_from_version(version, user=_org_admin(graph.org))

        new_graph = Graph.objects.get(pk=result["graph_id"])
        assert new_graph.pk != graph.pk
        assert _declared_names(graph=new_graph) == ["STRIPE_KEY"]
        assert SecretDeclarationValidator().violations(graph_id=new_graph.pk) == []

    def test_a_deleted_secret_warns_on_the_create_graph_path_too(
        self, service, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        _purge(secret)

        result = service.create_graph_from_version(version, user=_org_admin(graph.org))

        assert [w["type"] for w in result["warnings"]] == ["secret_declaration_dropped"]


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
        assert response.json()["denied_entities"] == _use_denied(secret)
        graph.refresh_from_db()
        assert graph.save_version == save_version_before
        assert list(PythonNode.objects.filter(graph=graph).values_list("pk", flat=True)) == [
            node.pk
        ]
        assert graph.versions.count() == 1, "no backup is written"

    def test_the_trigger_refusal_wins_when_both_apply(self, no_use_client, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        ScheduleTriggerNode.objects.create(graph=graph, node_name="Hourly")
        version = _save(graph=graph)

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 403, response.json()
        assert response.json()["code"] == FlowWithTriggerNodesRequiresUsePermissionError.default_code

    def test_create_graph_without_use_is_refused_and_creates_nothing(
        self, no_use_client, graph, default_org
    ):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        graph_ids_before = set(Graph.objects.values_list("pk", flat=True))

        response = no_use_client.post(f"/api/graph-versions/{version.id}/create-graph/")

        assert response.status_code == 403, response.json()
        assert response.json()["denied_entities"] == _use_denied(secret)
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
        assert response.json()["denied_entities"] == _use_denied(secret)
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

    def test_without_use_a_version_without_declarations_restores(self, no_use_client, graph):
        _python_node(graph=graph, name="STRIPE_KEY")
        version = _save(graph=graph)

        response = no_use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()

    def test_restore_with_use_relinks_the_declaration(self, use_client, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        response = use_client.post(
            f"/api/graph-versions/{version.id}/restore/",
            {"save_version": Graph.objects.get(pk=graph.pk).save_version},
            format="json",
        )

        assert response.status_code == 200, response.json()
        assert _declared_names(graph=graph) == ["STRIPE_KEY"]

    def test_create_graph_with_use_relinks_the_declaration(self, use_client, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)

        response = use_client.post(f"/api/graph-versions/{version.id}/create-graph/")

        assert response.status_code == 201, response.json()
        new_graph = Graph.objects.get(pk=response.json()["graph_id"])
        assert _declared_names(graph=new_graph) == ["STRIPE_KEY"]


@pytest.mark.django_db
class TestRestoreWithASecretInTheRecycleBin:
    """A binned secret keeps its links until it's purged, so a restore links it again
    and says why the code can't read it yet."""

    def test_it_is_linked_again_with_a_recycle_bin_warning(self, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        version = _save(graph=graph)
        secret.delete()

        result = _restore(version=version, graph=graph)

        node = PythonNode.objects.filter(graph=graph).select_related("python_code").get()
        linked = node.python_code.secrets(manager="all_objects").values_list("id", flat=True)
        assert list(linked) == [secret.pk]
        assert result["warnings"] == [
            {
                "type": "secret_in_recycle_bin",
                "node_name": "Python-Node #1",
                "node_id": node.pk,
                "field": "python_code",
                "reason": (
                    'Secret "STRIPE_KEY" is in the recycle bin. It was linked again; '
                    "restore it from the Recycle Bin for the code to read it."
                ),
            }
        ]

    def test_a_binned_bot_key_is_linked_again_with_a_warning_on_the_restored_node(
        self, graph, default_org
    ):
        secret = _secret(org=default_org, name="TG_TOKEN")
        TelegramTriggerNode.objects.create(
            graph=graph, node_name="TG", telegram_bot_api_key_secret=secret
        )
        version = _save(graph=graph)
        secret.delete()

        result = _restore(version=version, graph=graph)

        restored = TelegramTriggerNode.objects.get(graph=graph)
        assert restored.telegram_bot_api_key_secret_id == secret.pk
        assert [
            (warning["type"], warning["node_id"], warning["field"])
            for warning in result["warnings"]
        ] == [("secret_in_recycle_bin", restored.pk, "telegram_bot_api_key_secret")]

    def test_the_session_check_names_it_as_binned_not_undeclared(self, graph, default_org):
        secret = _secret(org=default_org, name="STRIPE_KEY")
        _python_node(graph=graph, name="STRIPE_KEY", declared=[secret])
        secret.delete()

        (violation,) = SecretDeclarationValidator().violations(graph_id=graph.pk)

        assert violation.binned == ["STRIPE_KEY"]
        assert "in the recycle bin" in violation.describe()
        assert "not declared" not in violation.describe()

