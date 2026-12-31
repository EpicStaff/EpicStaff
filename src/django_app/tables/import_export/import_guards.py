"""The checks `tables` makes every import pass before it writes anything.

Registered with `register_import_guard` from `TablesConfig.ready()`, in the order the
imports have always run them: node lists outside a flow, trigger nodes, approvers, named
secrets, then flows crew would refuse to run. Each guard runs at the check points
listed below and returns early at every other one.

- The synchronous full import (`sync_import`): the node-list check on the file as
  uploaded (`before_prepare`), the other four on the prepared file (`after_prepare`).
- The check before an import job is created (`job_precheck`): all five, once, on the
  archive's envelope; the job runs them again when it imports.
- The partial import (`partial`, a paste), on the prepared file: the trigger-node and
  approver checks, on the pasted node entries only, and the secrets check, on those and
  on the dependencies pasted with them.

The node-list and run-refusal checks protect what crew runs, so a trusted internal
caller (`effective_permissions` is None) passes them too; the trigger-node, approver and
secrets checks are permission checks, which such a caller skips. The check before an import
job resolves the user's permissions only when the file needs them.
"""

from import_export.hooks import ImportGuardContext, register_import_guard

from tables.import_export.secret_names import imported_data_naming_secrets, names_a_secret
from tables.import_export.services.partial_import_service import pasted_data, pasted_node_entries
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.secrets.secret_code_inspector import secret_code_access
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access
from tables.validators.run_refusal_validator import assert_no_run_refusals_in_export
from tables.validators.top_level_node_list_validator import assert_no_top_level_node_lists


def _checks_file_to_write(context: ImportGuardContext) -> bool:
    """Whether this is where an import checks the file it will write.

    The prepared file of a synchronous or partial import, and the envelope an import
    job is created from.
    """
    return context.stage == "after_prepare" or context.site == "job_precheck"


def refuse_top_level_node_lists(context: ImportGuardContext) -> None:
    """Refuse a full import file holding a node list outside a flow (as uploaded)."""
    if context.site == "partial" or context.stage != "before_prepare":
        return
    assert_no_top_level_node_lists(context.export_data)


def refuse_trigger_nodes_without_use(context: ImportGuardContext) -> None:
    """Refuse an import that brings a trigger node when the caller lacks flows:USE."""
    if not _checks_file_to_write(context):
        return
    if context.site == "job_precheck":
        if TriggerNodeInspector.has_any_in_export(context.export_data):
            trigger_node_access.assert_user_may_recreate(context.user, context.organization_id)
        return
    if context.effective_permissions is None:
        return
    # A paste imports only its node entries, so only they count.
    has_trigger_node = (
        TriggerNodeInspector.has_any_in_node_entries(pasted_node_entries(context.export_data))
        if context.site == "partial"
        else TriggerNodeInspector.has_any_in_export(context.export_data)
    )
    if has_trigger_node:
        trigger_node_access.assert_may_recreate(context.effective_permissions)


def refuse_approvers_without_change_access(context: ImportGuardContext) -> None:
    """Refuse an import that brings approvers when the caller may not change them."""
    if not _checks_file_to_write(context):
        return
    if context.site == "job_precheck":
        approver_change_access.assert_user_may_import(
            context.user, context.export_data, context.organization_id
        )
        return
    if context.effective_permissions is None:
        return
    if context.site == "partial":
        # The pasted nodes are saved later by the flow save, but a paste that brings
        # approvers is refused now, so the editor never shows nodes it cannot save.
        approver_change_access.assert_may_paste(
            context.effective_permissions, pasted_node_entries(context.export_data)
        )
    else:
        approver_change_access.assert_may_import(context.effective_permissions, context.export_data)


def refuse_named_secrets_without_use(context: ImportGuardContext) -> None:
    """Refuse an import whose file names a secret when the caller lacks secrets:USE.

    Code bound to a secret, an entity linked to one, and a config or tool connection whose
    text names one, get its value when they run. So naming any secret needs the right,
    whether or not the organization has a secret of that name, and whether the import would
    create the entity naming it or reuse it. Entries the import leaves out do not count.
    """
    if not _checks_file_to_write(context):
        return
    if context.site == "job_precheck":
        # Nobody has prepared the envelope or left anything out of it yet.
        imported_data = imported_data_naming_secrets(
            context.export_data, organization_id=context.organization_id
        )
        if names_a_secret(imported_data):
            secret_code_access.assert_user_may_import(context.user, context.organization_id)
        return
    if context.effective_permissions is None:
        return
    # A paste imports only its nodes and their dependencies, so only they count.
    imported_data = (
        pasted_data(context.export_data) if context.site == "partial" else context.export_data
    )
    if names_a_secret(imported_data):
        secret_code_access.assert_may_import(context.effective_permissions)


def refuse_run_refusals(context: ImportGuardContext) -> None:
    """Refuse a full import file holding a flow crew would refuse to run."""
    if context.site == "partial" or not _checks_file_to_write(context):
        return
    assert_no_run_refusals_in_export(context.export_data)


def register_tables_import_guards() -> None:
    """Register the import guards of `tables`, in the order every import runs them."""
    register_import_guard(refuse_top_level_node_lists)
    register_import_guard(refuse_trigger_nodes_without_use)
    register_import_guard(refuse_approvers_without_change_access)
    register_import_guard(refuse_named_secrets_without_use)
    register_import_guard(refuse_run_refusals)
