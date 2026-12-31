from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import (
    ConfigInRecycleBinError,
    ConfigNeedsReviewError,
    GraphEntryPointException,
    HumanApprovalNodeRunValidationError,
    SubGraphValidationError,
)
from tables.models import Session, SubGraphNode
from tables.models.session_models import SessionPrincipal, SessionTrigger
from tables.services.plugin_run_scope import run_as_plugin
from tables.services.run_admission import RunAdmissionRefusedError
from tables.services.secrets import UndeclaredSecretError
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from utils.logger import logger

# Counted per dispatch tree: a run started any other way and every session dispatched
# from it, at any depth, share it, as do the inline subflows of each. A per-session count
# would let a chain of flows that each dispatch multiply it (50 + 50^2 + ...).
MAX_DISPATCHES_PER_TREE = 50

_PRINCIPAL_FIELDS = ("kind", "user_id", "api_key_id", "email", "plugin_identifier")


class DispatchError(StrEnum):
    """Why a dispatch did not start. Crew shows it to the flow author, so it never
    carries internal detail."""

    INVALID_REQUEST = "invalid dispatch request"
    PARENT_NOT_FOUND = "parent session not found"
    PARENT_NOT_RUNNING = "parent session is not running"
    NODE_NOT_FOUND = "subflow node not found"
    SUBFLOW_NOT_FOUND = "subflow not found"
    LIMIT_REACHED = "dispatch limit reached"
    PLUGIN_CANNOT_START_FLOWS = "plugin can no longer start flows"
    RUN_REFUSED = "subflow run was refused"
    NO_ENTRY_POINT = "subflow has no node connected to its start"
    CONFIG_IN_RECYCLE_BIN = "a config the subflow uses is in the recycle bin"
    CONFIG_NEEDS_REVIEW = "a config the subflow uses needs review"
    UNDECLARED_SECRET = "the subflow reads a secret its code does not declare"
    INVALID_SUBFLOW = "subflow is not valid"
    NO_ACTIVE_APPROVERS = "a Human approval node in the subflow has no active approvers"
    NOT_STARTED = "subflow could not be started"


# First match wins; GraphEntryPointException also covers SubflowEntryPointException,
# and ConfigNeedsReviewError also covers ConfigInRecycleBinError.
_ERROR_BY_RUN_FAILURE: tuple[tuple[type[Exception], DispatchError], ...] = (
    (RunAdmissionRefusedError, DispatchError.RUN_REFUSED),
    (GraphEntryPointException, DispatchError.NO_ENTRY_POINT),
    (ConfigInRecycleBinError, DispatchError.CONFIG_IN_RECYCLE_BIN),
    (ConfigNeedsReviewError, DispatchError.CONFIG_NEEDS_REVIEW),
    (UndeclaredSecretError, DispatchError.UNDECLARED_SECRET),
    (SubGraphValidationError, DispatchError.INVALID_SUBFLOW),
    (HumanApprovalNodeRunValidationError, DispatchError.NO_ACTIVE_APPROVERS),
)


@dataclass(frozen=True)
class DispatchResult:
    """Outcome of one dispatch, as crew receives it.

    `session_id` is set whenever a child row exists, also when it then failed to start,
    so the run view can link to the failed session.
    """

    started: bool
    session_id: int | None
    error: str | None


class _DispatchRefusedError(Exception):
    def __init__(self, error: DispatchError):
        super().__init__(error)
        self.error = error


class SubflowDispatchService:
    """Start the flow of a Subflow node with "separate session" on as a new root session.

    Crew calls it from a running session through the system-key internal endpoint, so
    the organization comes from the parent session, never from the caller: the child
    flow is read from the node row and must be in the parent flow's organization.
    """

    def __init__(self, session_manager_service: SessionManagerService | None = None):
        self.session_manager_service = session_manager_service or SessionManagerService()

    def dispatch(self, parent_session_id: int, node_id: int, input: dict) -> DispatchResult:
        """Start the child flow of dispatch node `node_id` for running session `parent_session_id`.

        The child is a root session (`parent_session` is null), linked to the parent only
        through its `dispatched_by_flow` trigger, runs as the parent's principal, is a test
        run when the parent is, and has no session callback. `input` is merged into the
        child's Start variables the way an API run's payload is. When a plugin started the
        parent, the child passes the plugin's run rules as if the plugin started it now.

        At most `MAX_DISPATCHES_PER_TREE` sessions are dispatched per dispatch tree. The
        child's trigger records the tree's root: the parent's root when the parent was
        itself dispatched, otherwise the parent. A parent whose root was deleted becomes
        the root of a new tree.

        A refused or failed start comes back as a result with a public `error`, not as
        an exception.
        """
        try:
            parent = self._get_running_parent(parent_session_id)
            subflow_id = self._get_subflow_id(parent, node_id)
            root_id = self._dispatch_root_id(parent)
            if self._limit_reached(root_id):
                raise _DispatchRefusedError(DispatchError.LIMIT_REACHED)
        except _DispatchRefusedError as refusal:
            return DispatchResult(started=False, session_id=None, error=refusal.error)
        return self._start_child(parent, root_id, subflow_id, input)

    def _get_running_parent(self, parent_session_id: int) -> Session:
        parent = (
            Session.objects.select_related("graph", "trigger", "principal__user")
            .defer("variables", "status_data", "graph__metadata")
            .filter(pk=parent_session_id)
            .first()
        )
        if parent is None or parent.graph is None:
            raise _DispatchRefusedError(DispatchError.PARENT_NOT_FOUND)
        if parent.status not in Session.ACTIVE_STATUSES:
            raise _DispatchRefusedError(DispatchError.PARENT_NOT_RUNNING)
        return parent

    def _get_subflow_id(self, parent: Session, node_id: int) -> int:
        node = (
            SubGraphNode.objects.select_related("subgraph")
            .filter(pk=node_id, separate_session=True)
            .first()
        )
        if node is None or node.graph_id not in self._inline_flow_ids(parent.graph_id):
            raise _DispatchRefusedError(DispatchError.NODE_NOT_FOUND)
        subflow = node.subgraph
        # A binned or foreign flow answers like a missing one.
        if subflow is None or not subflow.active or subflow.org_id != parent.graph.org_id:
            raise _DispatchRefusedError(DispatchError.SUBFLOW_NOT_FOUND)
        return subflow.pk

    def _inline_flow_ids(self, root_flow_id: int) -> set[int]:
        """The flows a session of `root_flow_id` runs inside itself: the flow and every
        flow reached through Subflow nodes that run in the same session."""
        reached = {root_flow_id}
        frontier = {root_flow_id}
        while frontier:
            frontier = (
                set(
                    SubGraphNode.objects.filter(
                        graph_id__in=frontier, separate_session=False, subgraph__isnull=False
                    ).values_list("subgraph_id", flat=True)
                )
                - reached
            )
            reached |= frontier
        return reached

    @staticmethod
    def _dispatch_root_id(parent: Session) -> int:
        # Old sessions may lack the row; a missing reverse one-to-one is an AttributeError.
        parent_trigger: SessionTrigger | None = getattr(parent, "trigger", None)
        if (
            parent_trigger is not None
            and parent_trigger.trigger_type == SessionTrigger.TriggerType.DISPATCHED_BY_FLOW
            and parent_trigger.dispatch_root_session_id is not None
        ):
            return parent_trigger.dispatch_root_session_id
        return parent.pk

    def _limit_reached(
        self, root_session_id: int, *, excluding_session_id: int | None = None
    ) -> bool:
        dispatched = SessionTrigger.objects.filter(
            trigger_type=SessionTrigger.TriggerType.DISPATCHED_BY_FLOW,
            dispatch_root_session_id=root_session_id,
        )
        if excluding_session_id is not None:
            dispatched = dispatched.exclude(session_id=excluding_session_id)
        return dispatched.count() >= MAX_DISPATCHES_PER_TREE

    def _start_child(
        self, parent: Session, root_id: int, subflow_id: int, input: dict
    ) -> DispatchResult:
        created_child_ids: list[int] = []

        def admit_child(child: Session) -> None:
            self._recheck_under_root_lock(root_id, parent.pk, child.pk)
            created_child_ids.append(child.pk)

        # Old sessions may lack these rows; a missing reverse one-to-one is an AttributeError.
        parent_trigger: SessionTrigger | None = getattr(parent, "trigger", None)
        parent_principal: SessionPrincipal | None = getattr(parent, "principal", None)
        trigger = TriggerSpec.dispatched_by_flow(parent.pk, root_id)
        if parent_trigger is not None and parent_trigger.is_test_run:
            trigger = trigger.as_test_run()
        try:
            child_id = self._run_as(
                parent_principal,
                org_id=parent.graph.org_id,
                subflow_id=subflow_id,
                variables=input,
                trigger=trigger,
                on_session_created=admit_child,
            )
        except _DispatchRefusedError as refusal:
            return DispatchResult(started=False, session_id=None, error=refusal.error)
        # Broad on purpose: whatever went wrong, the parent carries on, and only a public
        # reason leaves this service.
        except Exception as failure:
            error = self._public_error(failure)
            if error is DispatchError.NOT_STARTED:
                logger.exception("Session {} could not dispatch flow {}", parent.pk, subflow_id)
            else:
                logger.warning(
                    "Session {} did not dispatch flow {}: {}", parent.pk, subflow_id, failure
                )
            child_id = created_child_ids[0] if created_child_ids else None
            return DispatchResult(started=False, session_id=child_id, error=error)

        # run_session returns normally when no crew instance received the session; it
        # ends the row instead.
        child_status = Session.objects.filter(pk=child_id).values_list("status", flat=True).first()
        if child_status in (Session.SessionStatus.ERROR, Session.SessionStatus.STOP):
            return DispatchResult(
                started=False, session_id=child_id, error=DispatchError.NOT_STARTED
            )
        return DispatchResult(started=True, session_id=child_id, error=None)

    def _recheck_under_root_lock(
        self, root_session_id: int, parent_session_id: int, child_session_id: int
    ) -> None:
        # Runs in the transaction that writes the child, which commits before the child
        # is published. Every dispatch in a tree locks the tree's root row, so the count
        # and the new row are one step and two dispatches anywhere in the tree cannot both
        # take the last slot. The parent row is locked with it, so a parent stopped while
        # the call was in flight gets no child. Rows lock in id order, so two dispatches
        # never wait on each other crosswise.
        locked_statuses = dict(
            Session.objects.select_for_update(no_key=True)
            .filter(pk__in={root_session_id, parent_session_id})
            .order_by("pk")
            .values_list("pk", "status")
        )
        parent_status = locked_statuses.get(parent_session_id)
        if parent_status is None:
            raise _DispatchRefusedError(DispatchError.PARENT_NOT_FOUND)
        if parent_status not in Session.ACTIVE_STATUSES:
            raise _DispatchRefusedError(DispatchError.PARENT_NOT_RUNNING)
        # The root was deleted while this call was in flight: the child's trigger would
        # point at a missing row. A retry takes the parent as the new root.
        if root_session_id not in locked_statuses:
            raise _DispatchRefusedError(DispatchError.NOT_STARTED)
        if self._limit_reached(root_session_id, excluding_session_id=child_session_id):
            raise _DispatchRefusedError(DispatchError.LIMIT_REACHED)

    def _run_as(
        self,
        parent_principal: SessionPrincipal | None,
        *,
        org_id: int,
        subflow_id: int,
        variables: dict,
        trigger: TriggerSpec,
        on_session_created: Callable[[Session], None],
    ) -> int:
        """Run the child as the parent session's principal. Returns the child session id."""
        if (
            parent_principal is not None
            and parent_principal.kind == SessionPrincipal.ActionKind.PLUGIN
        ):
            return self._run_as_plugin(
                parent_principal,
                org_id=org_id,
                subflow_id=subflow_id,
                variables=variables,
                trigger=trigger,
                on_session_created=on_session_created,
            )
        if parent_principal is None:
            principal_fields = {"kind": SessionPrincipal.ActionKind.UNKNOWN}
            user = None
        else:
            principal_fields = {
                field: getattr(parent_principal, field) for field in _PRINCIPAL_FIELDS
            }
            user = parent_principal.user
        return self.session_manager_service.run_session(
            subflow_id,
            variables=variables,
            user=user,
            trigger=trigger,
            parent_session_id=None,
            principal_fields=principal_fields,
            on_session_created=on_session_created,
        )

    def _run_as_plugin(
        self,
        parent_principal: SessionPrincipal,
        *,
        org_id: int,
        subflow_id: int,
        variables: dict,
        trigger: TriggerSpec,
        on_session_created: Callable[[Session], None],
    ) -> int:
        """Run the child as the plugin that started the parent, checked as if the plugin
        started it now: it must still be able to call in the organization, act for the
        parent's person and run flows there, and run admission sees its service account as the caller, so the plugin run
        guard applies its rules and the child's principal is the plugin's."""
        with run_as_plugin(
            parent_principal.plugin_identifier, org_id, person_id=parent_principal.user_id
        ) as principal:
            if principal is None or not (
                PermissionResolver()
                .resolve(user=principal, org_id=org_id)
                .can(ResourceType.FLOWS, Permission.USE)
            ):
                raise _DispatchRefusedError(DispatchError.PLUGIN_CANNOT_START_FLOWS)
            return self.session_manager_service.run_session(
                subflow_id,
                variables=variables,
                user=principal,
                trigger=trigger,
                parent_session_id=None,
                on_session_created=on_session_created,
            )

    @staticmethod
    def _public_error(failure: Exception) -> DispatchError:
        for failure_type, error in _ERROR_BY_RUN_FAILURE:
            if isinstance(failure, failure_type):
                return error
        return DispatchError.NOT_STARTED
