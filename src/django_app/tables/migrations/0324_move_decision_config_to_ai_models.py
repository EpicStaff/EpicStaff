"""Point decision table prompts at ai_models.DecisionConfig under the decision names.

The released prompt links its config through ``system_one_config`` with kind ``system_one``,
and flow versions name the config ``SystemOneConfig`` in their dependencies and keep the
prompt's fields in their snapshot. All of it is renamed, so restoring an old version keeps
its config link. Rows already under the new names are left as they are.
"""

import django.db.models.deletion
from django.db import migrations, models

CDT_NODE_TYPE = "ClassificationDecisionTableNode"
RELEASED = {"dependency": "SystemOneConfig", "kind": "system_one", "field": "system_one_config"}
RENAMED = {"dependency": "DecisionConfig", "kind": "decision", "field": "decision_config"}
BATCH_SIZE = 500


def _rename_snapshot_prompts(snapshot, source, target) -> bool:
    changed = False
    nodes = snapshot.get("nodes") if isinstance(snapshot, dict) else None
    for node in nodes or []:
        if not isinstance(node, dict) or node.get("node_type") != CDT_NODE_TYPE:
            continue
        for prompt in node.get("prompt_configs") or []:
            if not isinstance(prompt, dict):
                continue
            if prompt.get("kind") == source["kind"]:
                prompt["kind"] = target["kind"]
                changed = True
            if source["field"] in prompt:
                prompt[target["field"]] = prompt.pop(source["field"])
                changed = True
    return changed


def _rename_versions(apps, source, target) -> None:
    version_model = apps.get_model("tables", "GraphVersion")
    candidates = version_model._base_manager.filter(
        models.Q(dependencies__has_key=source["dependency"])
        | models.Q(snapshot__contains={"nodes": [{"node_type": CDT_NODE_TYPE}]})
    ).only("id", "snapshot", "dependencies")
    changed_versions = []
    for version in candidates.iterator(chunk_size=BATCH_SIZE):
        changed = _rename_snapshot_prompts(version.snapshot, source, target)
        dependencies = version.dependencies
        if isinstance(dependencies, dict) and source["dependency"] in dependencies:
            dependencies[target["dependency"]] = dependencies.pop(source["dependency"])
            changed = True
        if changed:
            changed_versions.append(version)
        if len(changed_versions) >= BATCH_SIZE:
            version_model._base_manager.bulk_update(changed_versions, ["snapshot", "dependencies"])
            changed_versions = []
    version_model._base_manager.bulk_update(changed_versions, ["snapshot", "dependencies"])


def _rename_prompt_kinds(apps, source, target) -> None:
    prompt_model = apps.get_model("tables", "ClassificationDecisionTablePrompt")
    prompt_model._base_manager.filter(kind=source["kind"]).update(kind=target["kind"])


def rename_prompt_kinds_to_decision(apps, schema_editor):
    _rename_prompt_kinds(apps, RELEASED, RENAMED)


def rename_prompt_kinds_back_to_system_one(apps, schema_editor):
    _rename_prompt_kinds(apps, RENAMED, RELEASED)


def rename_versions_to_decision(apps, schema_editor):
    _rename_versions(apps, RELEASED, RENAMED)


def rename_versions_back_to_system_one(apps, schema_editor):
    _rename_versions(apps, RENAMED, RELEASED)


class Migration(migrations.Migration):

    dependencies = [
        ('ai_models', '0016_decisionconfig'),
        ('tables', '0323_clear_email_of_deleted_users_from_session_principals'),
    ]

    operations = [
        # State only: ai_models owns the table now and has renamed it, and the foreign key
        # follows the table in the database.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='classificationdecisiontableprompt',
                    name='system_one_config',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='cdt_prompts', to='ai_models.decisionconfig'),
                ),
                migrations.DeleteModel(
                    name='SystemOneConfig',
                ),
            ],
        ),
        # The constraint names the old kind and field, so it is replaced around the rename.
        migrations.RemoveConstraint(
            model_name='classificationdecisiontableprompt',
            name='cdt_prompt_kind_fields',
        ),
        migrations.RenameField(
            model_name='classificationdecisiontableprompt',
            old_name='system_one_config',
            new_name='decision_config',
        ),
        migrations.AlterField(
            model_name='classificationdecisiontableprompt',
            name='kind',
            field=models.CharField(choices=[('llm', 'LLM'), ('decision', 'Decision model')], default='llm', max_length=16),
        ),
        migrations.RunPython(rename_prompt_kinds_to_decision, rename_prompt_kinds_back_to_system_one),
        migrations.AddConstraint(
            model_name='classificationdecisiontableprompt',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('decision_config__isnull', True), ('kind', 'llm')), models.Q(('kind', 'decision'), ('llm_config__isnull', True)), _connector='OR'), name='cdt_prompt_kind_fields'),
        ),
        migrations.RunPython(rename_versions_to_decision, rename_versions_back_to_system_one),
    ]
