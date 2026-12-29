"""The checks `tables` makes every import pass before it writes anything.

Registered with `register_import_guard` from `TablesConfig.ready()`, in the order the
imports have always run them: node lists outside a flow, trigger nodes, approvers, then
flows crew would refuse to run. Each guard runs at the check points listed below and
returns early at every other one.

- The synchronous full import (`sync_import`): the node-list check on the file as
  uploaded (`before_prepare`), the other three on the prepared file (`after_prepare`).
- The check before an import job is created (`job_precheck`): all four, once, on the
  archive's envelope; the job runs them again when it imports.
- The partial import (`partial`, a paste), on the prepared file: none of the four. Its
  trigger-node and approver checks need Run on the flow pasted into, so
  `PartialImportService` makes them.

The node-list and run-refusal checks protect what crew runs, so a trusted internal
caller (`effective_permissions` is None) passes them too; the trigger-node and approver
checks are permission checks, which such a caller skips. The check before an import
job resolves the user's permissions only when the file needs them.
"""

from import_export.hooks import ImportGuardContext, register_import_guard

from tables.services.approvals.approver_change_access import approver_change_access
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
    """Refuse an import that brings a trigger node when Run is not in the permissions for new flows.

    A trigger node is live once created. Without replacing, every flow of the file is a
    new one. A replacing import is decided flow by flow by `GraphStrategy` (Run on a
    replaced flow, the permissions for new flows on a new one), inside the transaction,
    so a refusal there still writes nothing.
    """
    if not _checks_file_to_write(context) or context.replace_existing:
        return
    if context.site == "job_precheck":
        if TriggerNodeInspector.has_any_in_export(context.export_data):
            trigger_node_access.assert_user_may_recreate(context.user, context.organization_id)
        return
    # A paste needs Run on the very flow it pastes into, which this context does not
    # name: `PartialImportService.import_data` checks it.
    if context.effective_permissions is None or context.site == "partial":
        return
    if TriggerNodeInspector.has_any_in_export(context.export_data):
        trigger_node_access.assert_may_recreate(context.effective_permissions)


def refuse_approvers_without_change_access(context: ImportGuardContext) -> None:
    """Refuse an import that brings approvers when Run is not in the permissions for new flows.

    Without replacing, every flow of the file is a new one. A replacing import is decided
    flow by flow by `GraphStrategy` (Run on a replaced flow, the permissions for new flows
    on a new one), inside the transaction, so a refusal there still writes nothing.
    """
    if not _checks_file_to_write(context) or context.replace_existing:
        return
    if context.site == "job_precheck":
        approver_change_access.assert_user_may_import(
            context.user, context.export_data, context.organization_id
        )
        return
    # A paste needs Run on the very flow it pastes into, which this context does not
    # name: `PartialImportService.import_data` checks it.
    if context.effective_permissions is None or context.site == "partial":
        return
    approver_change_access.assert_may_import(context.effective_permissions, context.export_data)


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
    register_import_guard(refuse_run_refusals)
