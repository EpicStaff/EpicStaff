"""No new type-level permission check on an item of the six kinds.

A check on the resource type passes when the role holds the action on any one item of
the type, so it must never decide about one item: that is the resolver's job. Every
literal call of `can`, `can_by_default`, `assert_org_permission` or
`assert_row_org_permission` with `ResourceType.<flows, agents, tools, knowledge
sources, secrets or files>` and `Permission.<READ, UPDATE, DELETE, EXPORT or USE>` in
the code of `src/django_app` (tests and migrations left out) is either allow-listed
here with its reason, or an open finding. An entry names the file, the function and the
call, never a line, so unrelated edits do not break it.

Not seen: a call that passes the resource type or the action in a variable (it cannot
be read without running it), and one that names the enums through an alias or a module
(`from rbac.models.enums import ResourceType as Types`, `enums.ResourceType.FLOWS`):
only the bare names `ResourceType` and `Permission` are read.
"""

import ast
import os
from functools import cache
from pathlib import Path

DJANGO_APP = Path(__file__).resolve().parents[2]
_SKIPPED_DIRECTORIES = {"tests", "migrations"}
_SIX_TYPES = {"FLOWS", "AGENTS", "TOOLS", "KNOWLEDGE_SOURCES", "SECRETS", "FILES"}
_ITEM_ACTIONS = {"READ", "UPDATE", "DELETE", "EXPORT", "USE"}
_CHECKS = {"can", "can_by_default", "assert_org_permission", "assert_row_org_permission"}

# (file, function, check, resource type, action) -> why it stays on the type.
ALLOWED = {
    ("tables/views/model_view_sets.py", "GraphViewSet.import_entity",
     "assert_org_permission", "FLOWS", "UPDATE"):
        "type gate of a replacing import; Edit on each replaced flow, and Run when its entry "
        "holds trigger nodes, are asked when it is written over (`GraphStrategy`)",
    ("realtime/views.py", "InitRealtimeAPIView.post",
     "assert_org_permission", "AGENTS", "READ"):
        "type gate first, then View on the agent (`assert_can`)",
    ("tables/views/storage_bin_purge_access.py", "StorageBinPurgeAccess.for_request",
     "can", "FILES", "DELETE"):
        "type gate first, then each binned entry is judged by `StoragePathAccess.purgeable`",
    ("tables/services/trigger_nodes.py", "TriggerNodeAccess.assert_may_recreate",
     "can_by_default", "FLOWS", "USE"):
        "Create: a copied or imported flow is new, so the permissions for new items decide its Run",
    ("tables/services/secrets/secret_use_service.py",
     "_SecretPermissions.may_name_absent_secrets", "can_by_default", "SECRETS", "USE"):
        "by decision: a marker naming no secret in sight passes only for a role that takes "
        "no per-item rules and holds Use by default",
    ("tables/services/subflow_dispatch_service.py", "SubflowDispatchService._run_as_plugin",
     "can", "FLOWS", "USE"):
        "by decision (ADR-0009): a dispatch runs on behalf of a run; the subflow was checked "
        "when it was saved (View and Run on it), and this only asks whether the plugin may "
        "still start flows at all",
    ("tables/views/approval_views.py", "ApproverCandidatesView.get",
     "assert_org_permission", "FLOWS", "UPDATE"):
        "type gate first, then Edit on the flow (`get_in_active_org_or_404`)",
    ("tables/views/approval_views.py", "ApproverCandidatesView.get",
     "assert_org_permission", "FLOWS", "USE"):
        "type gate first, then Run on the flow (`assert_can`)",
    ("tables/services/approvals/approver_change_access.py",
     "ApproverChangeAccess._assert_may_create_with", "can_by_default", "FLOWS", "USE"):
        "Create: a copied or imported flow, or one made from a version, is new, so the "
        "permissions for new items decide its Run; a flow that exists is asked for Run itself "
        "(`_assert_may_change_in_flows`)",
    ("tables/import_export/services/secret_review.py", "review_named_secrets",
     "can", "SECRETS", "READ"):
        "only whether the review tells outcomes at all; each name is judged on its own secret, "
        "a hidden one reads `not_found` (`SecretDeclarationBinder.preview`)",
    ("tables/import_export/services/secret_review.py", "review_named_secrets",
     "can", "SECRETS", "USE"):
        "only whether the review tells outcomes at all, as the import is refused without Use on "
        "some secret; each name is judged on its own secret (`SecretDeclarationBinder.preview`)",
    ("tables/services/secrets/secret_code_inspector.py", "SecretCodeAccess.assert_may_import",
     "can", "SECRETS", "USE"):
        "type gate of an import that names secrets; `SecretDeclarationBinder` then binds only "
        "the secrets the importer may use and reports the rest",
    ("tables/services/secrets/secret_use_service.py", "_SecretPermissions.may_use_some",
     "can", "SECRETS", "USE"):
        "the question is about some secret, not one; a caller that has a secret in hand asks "
        "`may_use` about it",
}  # fmt: skip

# Type-level checks that decide about one item: known bugs, not fixed yet. Listed so that the
# test still fails on any new one and on one that is gone but not removed here.
OPEN_FINDINGS: dict[tuple[str, str, str, str, str], str] = {
    ("tables/views/approval_views.py", "ApprovalRequestScopeMixin.get_serializer_context",
     "can", "FLOWS", "READ"):
        "`can_open_session` is one answer for every row and ignores the per-item rules, so the "
        "Approvals list offers the session of a flow the approver cannot view, and opening it "
        "is a 404; it must ask View on each row's flow",
}  # fmt: skip


def _member(node: ast.expr, enum: str) -> str | None:
    """`X` of `<enum>.X` or `<enum>.X.value`, else None."""
    if isinstance(node, ast.Attribute) and node.attr == "value":
        node = node.value
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.attr if node.value.id == enum else None
    return None


class _TypeLevelChecks(ast.NodeVisitor):
    def __init__(self, file: str):
        self.file = file
        self.scope: list[str] = []
        self.found: set[tuple[str, str, str, str, str]] = set()

    def _visit_scope(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _visit_scope

    def visit_Call(self, node: ast.Call):
        function = node.func
        check = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        if check in _CHECKS:
            arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
            types = {_member(argument, "ResourceType") for argument in arguments} & _SIX_TYPES
            actions = {_member(argument, "Permission") for argument in arguments} & _ITEM_ACTIONS
            where = ".".join(self.scope) or "<module>"
            self.found |= {
                (self.file, where, check, resource_type, action)
                for resource_type in types
                for action in actions
            }
        self.generic_visit(node)


@cache
def _type_level_checks() -> frozenset[tuple[str, str, str, str, str]]:
    found = set()
    for directory, subdirectories, files in os.walk(DJANGO_APP):
        # Pruned in place, so no virtualenv is ever walked.
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in _SKIPPED_DIRECTORIES and not Path(directory, name, "pyvenv.cfg").exists()
        ]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = Path(directory, name)
            visitor = _TypeLevelChecks(path.relative_to(DJANGO_APP).as_posix())
            visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
            found |= visitor.found
    return frozenset(found)


def test_no_type_level_check_on_an_item_kind_outside_the_allow_list():
    unexpected = _type_level_checks() - ALLOWED.keys() - OPEN_FINDINGS.keys()

    assert not unexpected, (
        "a check on the resource type decides nothing about one item: use the resolver "
        f"(EntityPermissionResolver) or allow-list it with a reason: {sorted(unexpected)}"
    )


def test_every_allow_list_entry_and_open_finding_still_names_a_check():
    stale = (ALLOWED.keys() | OPEN_FINDINGS.keys()) - _type_level_checks()

    assert not stale, f"no longer in the code, remove: {sorted(stale)}"


def test_the_scan_sees_a_call_written_with_keywords_and_value():
    tree = ast.parse(
        "def check(user, org_id):\n"
        "    assert_org_permission(user=user, org_id=org_id,\n"
        "        resource_type=ResourceType.SECRETS.value, action=Permission.USE)\n"
    )
    visitor = _TypeLevelChecks("example.py")
    visitor.visit(tree)

    assert visitor.found == {("example.py", "check", "assert_org_permission", "SECRETS", "USE")}
