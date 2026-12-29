from collections.abc import Callable
from dataclasses import replace

from agents.models import AgentDefinition
from agents.services.node_surface_service import NodeSurfaceService
from ai_models.services.decision_config_review import DecisionConfigReviewService
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from rbac.access.principals import is_pinned_org_principal
from rbac.governance.organization_retention import effective_retention_days_for_org
from rbac.identity.api_keys.principals import SystemServicePrincipal
from rest_framework import status
from rest_framework.exceptions import APIException
from src.shared.bench_log import BENCH_LEVEL
from src.shared.models import (
    AgentNodeData,
    EdgeData,
    GraphData,
    GraphSessionMessageData,
    KnowledgeNodeData,
    SessionData,
    SessionInitiator,
    SubGraphData,
    SubGraphNodeData,
    TaskNodeData,
)
from src.shared.retention import DataType
from tables.constants.variables_constants import DOMAIN_VARIABLES_KEY
from tables.enums import SessionWarningType
from tables.exceptions import (
    GraphEntryPointException,
    SubflowEntryPointException,
    SubGraphValidationError,
)
from tables.import_export.utils import flatten_error_detail
from tables.models import (
    AudioTranscriptionNode,
    Edge,
    FileExtractorNode,
    Graph,
    HumanApprovalNode,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
    Session,
    SessionCallback,
)
from tables.models.graph_models import (
    AgentNode,
    ClassificationConditionGroup,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    ConditionGroup,
    DecisionTableNode,
    GraphSessionMessage,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.session_models import (
    SessionPrincipal,
    SessionTrigger,
    SessionWarningMessage,
)
from tables.services.agent_node_payload_service import AgentNodePayloadService
from tables.services.approvals.approver_directory import OrgApproverDirectory
from tables.services.approvals.waiting_sessions import (
    STOPPED_WHILE_WAITING_REASON,
    PausedSessionStopper,
)
from tables.services.converter_service import ConverterService, secret_names_prefetch
from tables.services.outdated_knowledge_warning_service import (
    KnowledgeRagWarning,
    OutdatedKnowledgeWarningService,
)
from tables.services.persistent_variables_service import PersistentVariablesService
from tables.services.redis_service import RedisService
from tables.services.run_admission import (
    RunAdmission,
    RunAdmissionRefusedError,
    RunKind,
    RunSubject,
    assert_run_admitted,
    assert_still_admitted,
)
from tables.services.secrets import (
    UndeclaredSecretError,
    secret_declaration_validator,
    secret_encryption,
)
from tables.services.session_callbacks.service import SessionCallbackService
from tables.services.session_run.session_run_publisher import (
    PreparedRun,
    SessionLeftPendingError,
    SessionRunPublisher,
)
from tables.services.surface_knowledge_warning_service import (
    KnowledgeSearchConfigWarning,
    SurfaceKnowledgeWarningService,
)
from tables.services.task_node_payload_service import TaskNodePayloadService
from tables.services.trigger_spec import TriggerSpec
from tables.validators.end_node_validator import EndNodeValidator
from tables.validators.file_node_validator import FileNodeValidator
from tables.validators.human_approval_node_validator import HumanApprovalNodeValidator
from tables.validators.knowledge_node_validator import KnowledgeNodeValidator
from tables.validators.subgraph_validator import SubGraphValidator
from utils.graph_utils import (
    NodeNameResolver,
    generate_node_name,
    node_label,
    resolve_node_names,
    runtime_node_name,
)
from utils.logger import logger
from utils.singleton_meta import SingletonMeta


class SessionManagerService(metaclass=SingletonMeta):
    def __init__(
        self,
        redis_service: RedisService,
        converter_service: ConverterService,
    ) -> None:
        self.redis_service = redis_service
        self.converter_service = converter_service
        self.file_node_validator: FileNodeValidator = FileNodeValidator()
        self.knowledge_node_validator: KnowledgeNodeValidator = KnowledgeNodeValidator()
        self.human_approval_node_validator = HumanApprovalNodeValidator()
        self.end_node_validator: EndNodeValidator = EndNodeValidator()
        self.subgraph_validator = SubGraphValidator()
        self.persistent_variables_service = PersistentVariablesService()
        self.surface_knowledge_warning_service = SurfaceKnowledgeWarningService()
        self.outdated_knowledge_warning_service = OutdatedKnowledgeWarningService()

    def get_session(self, session_id: int) -> Session:
        return Session.objects.get(id=session_id)

    def stop_session(self, session_id: int) -> int:
        return self.redis_service.publish_stop_session(session_id=session_id)

    def stop_running_session(self, session: Session) -> None:
        """Stop `session`: locally when it waits for approval, otherwise through crew.

        A `pending` session resuming after a decision is stopped both ways: locally, so the
        resume retry never sends it again, and through crew, which may already hold it.
        """
        stopper = PausedSessionStopper()
        if session.status == Session.SessionStatus.WAIT_FOR_USER and stopper.stop(
            [session.pk], reason=STOPPED_WHILE_WAITING_REASON
        ):
            return
        # A `wait_for_user` status may predate a decision that set the session `pending`;
        # `stop_resuming` reads the status under its own lock. A `run` session is held by crew.
        stopped_locally = session.status in (
            Session.SessionStatus.WAIT_FOR_USER,
            Session.SessionStatus.PENDING,
        ) and stopper.stop_resuming(session.pk)
        received_n = self.stop_session(session_id=session.pk)
        if received_n == 0 and not stopped_locally:
            logger.error("Session {} was stopped, but no crew instance is listening.", session.pk)
            self._mark_session_error(
                session=session, reason="No crew instance received the stop session command."
            )
            try:
                SessionCallbackService().enqueue(
                    session_id=session.pk, status=Session.SessionStatus.ERROR, token_usage={}
                )
            except Exception as exc:  # a callback failure must never mask the stop error
                logger.error("Session {} callback enqueue failed: {}", session.pk, exc)

    def get_session_status(self, session_id: int) -> Session.SessionStatus:
        session: Session = self.get_session(session_id=session_id)
        return session.status

    def _resolve_template_variables(self, obj, context: dict):
        """Recursively resolve {variable} or {variable:default} templates in nested structures"""
        if isinstance(obj, str):
            import re

            pattern = r"\{([^}:]+)(?::([^}]*))?\}"

            def replace_template(match):
                var_name = match.group(1)
                default_value = match.group(2)
                if var_name in context:
                    return str(context[var_name])
                elif default_value is not None:
                    return default_value
                else:
                    return match.group(0)

            return re.sub(pattern, replace_template, obj)
        elif isinstance(obj, dict):
            return {
                self._resolve_template_variables(k, context): self._resolve_template_variables(
                    v, context
                )
                for k, v in obj.items()
            }
        elif isinstance(obj, list):
            return [self._resolve_template_variables(item, context) for item in obj]
        else:
            return obj

    def create_session(
        self,
        graph: Graph,
        *,
        start_node: StartNode | None,
        variables: dict | None = None,
        graph_user=None,
        trigger: TriggerSpec,
        entrypoint: str | None = None,
        parent_session_id: int | None = None,
        token_budget: int | None = None,
        user=None,
        api_key=None,
        callback_url: str | None = None,
        callback_secret: str | None = None,
        principal_fields: dict | None = None,
        on_session_created: Callable[[Session], None] | None = None,
    ) -> Session:
        if variables is None:
            variables = {}

        if start_node is not None and start_node.variables:
            # Resolve template variables in start_node config using user-provided variables
            resolved_start_vars = self._resolve_template_variables(start_node.variables, variables)
            start_node_variables = self._get_actual_variables(resolved_start_vars)
            if variables:
                variables = self.persistent_variables_service.deep_merge(
                    start_node_variables, variables
                )
            else:
                variables = start_node_variables

        # Trigger nodes name the entrypoint; manual/parent-flow triggers have no
        # node id, so generate_node_name returns None and an explicitly passed
        # entrypoint wins.
        entrypoint = (
            generate_node_name(trigger.node_id, trigger.node_name, trigger.node_number)
            or entrypoint
        )

        with transaction.atomic():
            # Passing the instance caches it on session.graph for create_session_data.
            session = Session.objects.create(
                graph=graph,
                status=Session.SessionStatus.PENDING,
                variables=variables,
                time_to_live=graph.time_to_live,
                graph_user=graph_user,
                entrypoint=entrypoint,
                parent_session_id=parent_session_id,
                token_budget=token_budget,
            )
            SessionTrigger.objects.create(session=session, **trigger.to_fields())
            SessionPrincipal.objects.create(
                session=session,
                **(
                    principal_fields
                    if principal_fields is not None
                    else self._resolve_principal_fields(user, api_key)
                ),
            )
            if callback_url is not None:
                # Same transaction as the Session: the status listener must find the row
                # even if the run finishes before this request returns.
                SessionCallback.objects.create(
                    session=session,
                    url=callback_url,
                    encrypted_secret=secret_encryption.encrypt(text=callback_secret).encryptedtext,
                )
            if on_session_created is not None:
                on_session_created(session)
        logger.log(
            BENCH_LEVEL, "bench {checkpoint}", checkpoint="session_created", session_id=session.pk
        )
        return session

    def create_session_data(
        self,
        session: Session,
        *,
        start_node: StartNode | None,
        token_budget: int | None = None,
        run_type: str = "",
        is_resume: bool = False,
    ) -> SessionData:
        """Build what crew runs for `session` from its live flow.

        Args:
            is_resume: The session continues after a decision, so a Human approval node
                without active approvers does not refuse it; crew fails the session if it
                reaches one.
        """
        self.subgraph_validator.validate(session.graph)

        unique_subgraphs: dict[int, SubGraphData] = {}
        graph_data = self._build_graph_data(
            session.graph,
            unique_subgraphs,
            session,
            start_node=start_node,
            default_model_resolver=self._default_model_resolver(session.graph.org_id),
            is_resume=is_resume,
        )

        org_id = session.graph.org_id
        initiator = None
        principal = getattr(session, "principal", None)
        trigger = getattr(session, "trigger", None)
        if principal is not None and trigger is not None:
            trigger_flow_name = None
            if trigger.triggered_by_session_id:
                trigger_flow_name = (
                    Session.objects.filter(pk=trigger.triggered_by_session_id)
                    .values_list("graph__name", flat=True)
                    .first()
                )
            initiator = SessionInitiator(
                kind=principal.kind,
                trigger_type=trigger.trigger_type,
                trigger_node_name=trigger.node_name,
                trigger_flow_name=trigger_flow_name,
                user_email=principal.email,
                api_key_name=principal.api_key.name if principal.api_key_id else None,
                plugin_identifier=principal.plugin_identifier,
            )
        return SessionData(
            id=session.pk,
            org_id=org_id,
            graph=graph_data,
            unique_subgraph_list=list(unique_subgraphs.values()),
            initial_state=dict(session.variables),
            run_type=run_type,
            audit_retention_days=effective_retention_days_for_org(org_id, DataType.AUDIT),
            token_budget=token_budget,
            initiator=initiator,
        )

    def run_refusal(self, graph: Graph) -> str | None:
        """What a manual run of `graph` would be refused with now; None when it would start.

        Goes through the checks of `run_session` without creating or publishing a session.
        """
        try:
            assert_run_admitted(RunSubject(RunKind.FLOW, graph.pk, graph.org_id))
            violations = secret_declaration_validator.violations(graph_id=graph.pk)
            if violations:
                raise UndeclaredSecretError(
                    " ".join(violation.describe() for violation in violations)
                )
            self.subgraph_validator.validate(graph)
            self._build_graph_data(
                graph,
                {},
                start_node=StartNode.objects.filter(graph_id=graph.pk).first(),
                default_model_resolver=self._default_model_resolver(graph.org_id),
            )
        except APIException as error:
            if status.is_server_error(error.status_code):
                raise
            return flatten_error_detail(error.detail)
        return None

    def run_publisher(self) -> SessionRunPublisher:
        """The publisher a start and a resume share, building with `create_session_data`."""
        return SessionRunPublisher(
            build_session_data=self.create_session_data, redis_service=self.redis_service
        )

    def _stop_refused_session(self, session: Session, refusal: RunAdmissionRefusedError) -> None:
        """End a session that run admission refused after it was created.

        Crew never hears of the session, so nothing else would end it or revoke the
        storage account issued for it.
        """
        now = timezone.now()
        Session.objects.filter(pk=session.pk).update(
            status=Session.SessionStatus.STOP,
            status_data={"reason": str(refusal.detail)},
            status_updated_at=now,
            finished_at=now,
        )
        from storage_credentials.services.session_credential_service import (
            session_credential_service,
        )

        session_credential_service.revoke_for_session(session.pk)

    def _mark_session_error(self, session: Session, reason: str) -> None:
        """Write the ERROR status to the row and to `session`, so the caller sees it too.

        `update()`, not `save()`: a full-row save would write back this instance's other
        columns, which are stale once crew has written to the row.
        """
        now = timezone.now()
        fields = {
            "status": Session.SessionStatus.ERROR,
            "status_data": {"reason": reason},
            "status_updated_at": now,
            "finished_at": now,
        }
        Session.objects.filter(pk=session.pk).update(**fields)
        for name, value in fields.items():
            setattr(session, name, value)

    def run_session(
        self,
        graph_id: int,
        *,
        variables: dict | None = None,
        user=None,
        trigger: TriggerSpec,
        entrypoint: str | None = None,
        parent_session_id: int | None = None,
        token_budget: int | None = None,
        api_key=None,
        callback_url: str | None = None,
        callback_secret: str | None = None,
        allow_persistent_override: bool = False,
        principal_fields: dict | None = None,
        on_session_created: Callable[[Session], None] | None = None,
    ) -> int:
        """Create a session and publish it to crew once the current transaction commits.

        Inside a transaction, crew hears of the session only after it commits, and never
        if it rolls back; outside one, the publish runs before this returns.

        `callback_url` / `callback_secret`: delivered on the terminal status by the
        callback sender; validated by the caller.

        Once crew has received the session, nothing raises: the run is live, and a caller
        retrying the error would start it a second time.

        Args:
            principal_fields: `SessionPrincipal` fields to store as they are, instead of
                deriving them from `user` and `api_key`. For a run started on behalf of
                another session's principal.
            on_session_created: Called with the new session inside the transaction that
                writes its rows, before anything is built or published. An exception it
                raises rolls the rows back and reaches the caller.

        Raises:
            RunAdmissionRefusedError: The run is refused. Before the session is created,
                nothing is written; refused again once it is built, the session is
                stopped and nothing is published. Refused at the publish after the
                caller's transaction committed, the session is stopped and nothing is
                raised.
        """
        variables = self._get_actual_variables(variables)
        # Keys only: values hold user input and base64-encoded uploads, and the log
        # truncation runs after the whole message has been formatted.
        logger.info("'run_session' got variables with keys: {}", list(variables))

        # Nothing on the run path reads the canvas JSON in metadata; org is joined
        # here because issuing session storage credentials reads graph.org.
        graph = Graph.objects.defer("metadata").select_related("org").get(pk=graph_id)
        # Before anything is written: building the run variables can create
        # persistent-variable rows.
        admission = assert_run_admitted(RunSubject(RunKind.FLOW, graph.pk, graph.org_id))
        # The server does not require a start node (the editor only hides its delete
        # button); without one, the run needs an entrypoint from its trigger.
        start_node = StartNode.objects.filter(graph_id=graph_id).first()
        run_vars = self.persistent_variables_service.build_run_variables(
            graph=graph,
            user=user,
            payload=variables,
            allow_persistent_override=allow_persistent_override,
        )

        if trigger.trigger_type == SessionTrigger.TriggerType.MANUAL:
            trigger = replace(trigger, triggered_by_user=run_vars.graph_user)

        session: Session = self.create_session(
            graph=graph,
            start_node=start_node,
            variables=run_vars.variables,
            graph_user=run_vars.graph_user,
            trigger=trigger,
            entrypoint=entrypoint,
            parent_session_id=parent_session_id,
            token_budget=token_budget,
            user=user,
            api_key=api_key,
            callback_url=callback_url,
            callback_secret=callback_secret,
            principal_fields=principal_fields,
            on_session_created=on_session_created,
        )
        try:
            violations = secret_declaration_validator.violations(graph_id=graph_id)
            if violations:
                raise UndeclaredSecretError(
                    "Session aborted: " + " ".join(violation.describe() for violation in violations)
                )

            publisher = self.run_publisher()
            prepared = publisher.prepare(
                session,
                start_node=start_node,
                run_type=trigger.trigger_type,
                token_budget=token_budget,
            )
            # Checked here, in the caller's flow, so a refusal still reaches the caller
            # as an exception; checked again by the publish itself.
            assert_still_admitted(admission)
        except RunAdmissionRefusedError as refusal:
            self._stop_refused_session(session=session, refusal=refusal)
            raise
        except Exception as e:
            msg = f"Error occured running a session: {e}"
            logger.exception(msg)
            self._mark_session_error(session=session, reason=msg)
            raise

        # Crew looks the session row up as soon as it hears of it, so it must not hear
        # before the caller's transaction (the schedule trigger's) commits, nor ever if it
        # rolls back. Outside a transaction this runs at once. Raising from it reaches
        # only a caller that is not in a transaction (an API view): inside one, the
        # caller has already committed, so Django logs the error and runs the other
        # commit hooks instead.
        transaction.on_commit(
            lambda: self._publish_session(
                publisher=publisher,
                prepared=prepared,
                admission=admission,
                graph=graph,
                run_warnings=run_vars.warnings,
            ),
            robust=transaction.get_connection().in_atomic_block,
        )
        return session.pk

    def _publish_session(
        self,
        *,
        publisher: SessionRunPublisher,
        prepared: PreparedRun,
        admission: RunAdmission,
        graph: Graph,
        run_warnings: list,
    ) -> None:
        """Hand a committed session to crew, then save its warnings.

        A refusal here is not raised: the transaction that created the session has
        committed, so the session is stopped and nothing is published. Neither is a
        session that left `pending` meanwhile: whoever ended it wrote its status.

        Raises:
            Exception: Publishing failed; the session is marked ERROR first.
        """
        session = prepared.session
        try:
            published = publisher.send(prepared, admission=admission)
        except RunAdmissionRefusedError as refusal:
            logger.warning("Session {} refused before its publish: {}", session.pk, refusal)
            self._stop_refused_session(session=session, refusal=refusal)
            return
        except SessionLeftPendingError as left:
            # Whoever ended the session already wrote its status; an error must not replace it.
            logger.warning("Session {} not published: {}", session.pk, left)
            return
        except Exception as e:
            msg = f"Error occured running a session: {e}"
            logger.exception(msg)
            self._mark_session_error(session=session, reason=msg)
            raise
        received_n = published.received_count

        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="published",
            session_id=session.pk,
            received_n=received_n,
        )
        if received_n == 0:
            logger.error("Session {} was published, but no crew instance is listening.", session.pk)
            self._mark_session_error(
                session=session, reason="No crew instance received the session."
            )
            # The status handler will never see this session end.
            try:
                SessionCallbackService().enqueue(
                    session_id=session.pk, status=Session.SessionStatus.ERROR, token_usage={}
                )
            except Exception as exc:  # a callback failure must never mask the session error
                logger.error("Session {} callback enqueue failed: {}", session.pk, exc)
        logger.info("Session data published in Redis for session ID: {}.", session.pk)

        run_warnings = list(run_warnings)
        default_failure = prepared.storage_accounts.default_failure
        if default_failure:
            run_warnings.append(
                f"{SessionWarningType.AGENT_TOOLS_WITHOUT_STORAGE.value} {default_failure}"
            )
        self._save_warnings(
            session=session,
            graph=graph,
            subflow_ids=[subflow.id for subflow in prepared.session_data.unique_subgraph_list],
            run_warnings=run_warnings,
        )

    def _save_warnings(
        self, *, session: Session, graph: Graph, subflow_ids: list[int], run_warnings: list
    ) -> None:
        # Best effort: the session is already published, so a failure here must not reach
        # the caller (or fail the commit hook this runs in), and each step is isolated so a
        # failing one drops only its own warnings.
        # The run's own warnings come as they are; each knowledge warning is a dict with a
        # `type` and the human-readable `reason` the UI shows.
        warnings: list[str | KnowledgeSearchConfigWarning | KnowledgeRagWarning] = list(
            run_warnings
        )
        # Loaded once for both knowledge checks: combining surfaces is the costly part.
        # If loading fails, both knowledge checks are skipped and only the run's warnings stay.
        node_surfaces = self._run_warning_step(
            session,
            "load the node surfaces",
            lambda: NodeSurfaceService.load_combined_surfaces([graph.pk, *subflow_ids]),
        )
        if node_surfaces is not None:
            warnings += (
                self._run_warning_step(
                    session,
                    "build the knowledge search config warnings",
                    lambda: self.surface_knowledge_warning_service.build_warnings(
                        graph, node_surfaces
                    ),
                )
                or []
            )
            warnings += (
                self._run_warning_step(
                    session,
                    "build the knowledge RAG warnings",
                    lambda: self.outdated_knowledge_warning_service.build_warnings(
                        graph, subflow_ids, node_surfaces
                    ),
                )
                or []
            )
        if warnings:
            self._run_warning_step(
                session,
                "save the warnings",
                lambda: SessionWarningMessage.objects.create(
                    session_id=session.pk, messages=warnings
                ),
            )

    @staticmethod
    def _run_warning_step[T](session: Session, step: str, run: Callable[[], T]) -> T | None:
        """Run one step of saving a session's warnings; on failure log it and return None.

        Each step runs in its own atomic block, so a failed query cannot abort a
        transaction this runs inside or break the steps after it.
        """
        try:
            with transaction.atomic():
                return run()
        except Exception as error:
            logger.opt(exception=error).error(
                "Session {} started, but could not {} for it", session.pk, step
            )
            return None

    # message_type values handled generically by the branch below: this is a
    # plain GraphSessionMessage row + redis republish. "user" is the original
    # AnswerToLLM path (kept byte-for-byte). Adding a message_type here never
    # requires a migration -- message_data is a free-form JSONField.
    _GENERIC_MESSAGE_TYPES = ("user",)

    def register_message(self, data: dict, created_at_dt) -> None:
        if data["message_data"]["message_type"] in self._GENERIC_MESSAGE_TYPES:
            graph_session_message_data = GraphSessionMessageData.model_validate(data)
            session = Session.objects.select_related("graph").get(
                id=graph_session_message_data.session_id
            )
            GraphSessionMessage.objects.create(
                session=session,
                name=graph_session_message_data.name,
                execution_order=graph_session_message_data.execution_order,
                message_data=graph_session_message_data.message_data,
                uuid=graph_session_message_data.uuid,
                created_at=created_at_dt,
            )

            self.redis_service.publish_user_graph_message(session.id, data)

        else:
            raise ValueError(f"Unsupported message_type: {data['message_data']['message_type']}")

    @staticmethod
    def _default_model_resolver(org_id: int | None) -> OrgDefaultModelResolver:
        """Return a resolver of the defaults a flow of organization `org_id` can run on."""
        return OrgDefaultModelResolver(
            org_id,
            roles=(
                AgentDefinition.default_model_role,
                ClassificationDecisionTableNode.default_model_role,
            ),
        )

    def _get_actual_variables(self, variables: dict) -> dict:
        actual_variables = variables.get(DOMAIN_VARIABLES_KEY)
        output = actual_variables if actual_variables else variables
        return output

    def _build_graph_data(
        self,
        graph: Graph,
        unique_subgraphs: dict[int, SubGraphData] | None = None,
        session: Session = None,
        *,
        start_node: StartNode | None,
        visiting_graph_ids: set[int] | None = None,
        subflow_node: SubGraphNode | None = None,
        default_model_resolver: OrgDefaultModelResolver,
        decision_config_review: DecisionConfigReviewService | None = None,
        is_resume: bool = False,
    ) -> GraphData:
        """Recursively build GraphData for a graph to handle subgraphs

        Args:
            graph: The graph to build data for
            unique_subgraphs: Dictionary to collect unique subgraphs (only used at top level)
            start_node: The graph's start node, already loaded by the caller, or
                None when the graph has none.
            visiting_graph_ids: Set of graph IDs currently being visited in the recursion stack.
                Used to detect cycles that bypass the validator.
            subflow_node: The Subflow node that uses this graph, named if the re-entry
                guard below fires; None for the flow that was run. Run errors about this
                graph name it as a subflow when this is set.
            default_model_resolver: The session's resolver of the graph organization's
                defaults. Agents and Classification Decision Tables that use the
                organization default resolve their LLM from it; it reads the defaults only
                when one of them does.
            decision_config_review: The session's check of decision model configs, handed to the
                subflows so that each organization's limit is read once; None for the
                flow that was run, which creates it.
            is_resume: Whether a paused session is continued: Human approval nodes without
                active approvers, here and in the subflows, are then sent to crew instead
                of refusing the run.
        """
        decision_config_review = decision_config_review or DecisionConfigReviewService()
        if visiting_graph_ids is None:
            visiting_graph_ids = set()

        # Guard against re-entry into a graph currently being built
        if graph.pk in visiting_graph_ids:
            raise SubGraphValidationError.leads_to_loop(
                node_label=node_label(
                    node_name=subflow_node.node_name, node_number=subflow_node.node_number
                ),
                flow_name=graph.name,
            )

        # Run errors name a subflow; the flow the user ran needs no naming.
        flow_name = graph.name if subflow_node is not None else None

        visiting_graph_ids_for_recursion = visiting_graph_ids | {graph.pk}
        python_node_list = (
            PythonNode.objects.filter(graph=graph.pk)
            .defer("test_input")
            .select_related("python_code__venv")
            .prefetch_related(secret_names_prefetch("python_code__secrets"))
        )
        knowledge_node_list = KnowledgeNode.objects.filter(graph=graph.pk).select_related(
            "source_collection",
            "naive_search_config",
            "graph_basic_search_config",
            "graph_local_search_config",
            "graph_global_search_config",
            "graph_drift_search_config",
        )
        file_extractor_node_list = FileExtractorNode.objects.filter(graph=graph.pk)
        key_value_node_list = KeyValueNode.objects.filter(graph=graph.pk)
        audio_transcription_node_list = AudioTranscriptionNode.objects.filter(graph=graph.pk)
        edge_list = Edge.objects.filter(graph=graph.pk)
        decision_table_node_list = DecisionTableNode.objects.filter(
            graph=graph.pk
        ).prefetch_related("condition_groups__conditions")
        subgraph_node_list = (
            SubGraphNode.objects.filter(graph=graph.pk)
            .select_related("subgraph")
            .defer("subgraph__metadata")
        )
        webhook_trigger_node_list = (
            WebhookTriggerNode.objects.filter(graph=graph.pk)
            .defer("test_payload")
            .select_related("python_code__venv")
            .prefetch_related(secret_names_prefetch("python_code__secrets"))
        )
        telegram_trigger_node_list = TelegramTriggerNode.objects.filter(graph=graph.pk).defer(
            "test_payload"
        )
        schedule_trigger_node_list = ScheduleTriggerNode.objects.filter(graph=graph.pk)
        human_approval_node_list = (
            HumanApprovalNode.objects.filter(graph=graph.pk)
            .prefetch_related("approver_users")
            .order_by("id")
        )
        classification_decision_table_node_list = (
            ClassificationDecisionTableNode.objects.filter(graph=graph.pk)
            .select_related(
                "pre_python_code__venv",
                "post_python_code__venv",
                "default_llm_config__model__llm_provider",
                "fallback_llm_config__model__llm_provider",
            )
            .prefetch_related(
                "condition_groups",
                Prefetch(
                    "prompt_configs",
                    queryset=ClassificationDecisionTablePrompt.objects.select_related(
                        "llm_config__model__llm_provider",
                        "decision_config__api_key_secret",
                        "decision_config__llm_config__model__llm_provider",
                    ),
                ),
                secret_names_prefetch("pre_python_code__secrets"),
                secret_names_prefetch("post_python_code__secrets"),
            )
        )
        task_node_list = (
            TaskNode.objects.filter(graph=graph.pk)
            .select_related(
                "inline_surface",
                "agent_definition",
                "agent_definition__llm_config",
                "agent_definition__llm_config__model",
                "agent_definition__llm_config__model__llm_provider",
                "agent_definition__fallback_llm_config",
                "agent_definition__fallback_llm_config__model",
                "agent_definition__fallback_llm_config__model__llm_provider",
            )
            .prefetch_related(
                "surface_list__python_tools",
                "surface_list__mcp_tools",
                "surface_list__storage_items",
                "surface_list__knowledge__naive_search_config",
                "surface_list__knowledge__graph_basic_search_config",
                "surface_list__knowledge__graph_local_search_config",
                "surface_list__knowledge__graph_global_search_config",
                "surface_list__knowledge__graph_drift_search_config",
                "inline_surface__python_tools",
                "inline_surface__mcp_tools",
                "inline_surface__storage_items",
                "inline_surface__knowledge__naive_search_config",
                "inline_surface__knowledge__graph_basic_search_config",
                "inline_surface__knowledge__graph_local_search_config",
                "inline_surface__knowledge__graph_global_search_config",
                "inline_surface__knowledge__graph_drift_search_config",
            )
        )
        agent_node_list = (
            AgentNode.objects.filter(graph=graph.pk)
            .select_related(
                "inline_surface",
                "agent_definition",
                "agent_definition__llm_config",
                "agent_definition__llm_config__model",
                "agent_definition__llm_config__model__llm_provider",
                "agent_definition__fallback_llm_config",
                "agent_definition__fallback_llm_config__model",
                "agent_definition__fallback_llm_config__model__llm_provider",
            )
            .prefetch_related(
                "tasks",
                "tasks__context_tasks",
                "surface_list__python_tools",
                "surface_list__mcp_tools",
                "surface_list__storage_items",
                "surface_list__knowledge__naive_search_config",
                "surface_list__knowledge__graph_basic_search_config",
                "surface_list__knowledge__graph_local_search_config",
                "surface_list__knowledge__graph_global_search_config",
                "surface_list__knowledge__graph_drift_search_config",
                "inline_surface__python_tools",
                "inline_surface__mcp_tools",
                "inline_surface__storage_items",
                "inline_surface__knowledge__naive_search_config",
                "inline_surface__knowledge__graph_basic_search_config",
                "inline_surface__knowledge__graph_local_search_config",
                "inline_surface__knowledge__graph_global_search_config",
                "inline_surface__knowledge__graph_drift_search_config",
            )
        )

        if file_extractor_node_list:
            self.file_node_validator.validate_file_nodes(
                file_extractor_node_list, flow_name=flow_name
            )
        if audio_transcription_node_list:
            self.file_node_validator.validate_file_nodes(
                audio_transcription_node_list, flow_name=flow_name
            )
        if knowledge_node_list:
            self.knowledge_node_validator.validate_runnable(
                knowledge_node_list, flow_name=flow_name
            )
        # Members who left the org since the flow was saved cannot decide, so they do not count.
        active_approver_ids = OrgApproverDirectory(graph.org_id).active_member_ids(
            user.pk for item in human_approval_node_list for user in item.approver_users.all()
        )
        # A resume must still deliver the decision already made.
        if not is_resume:
            self.human_approval_node_validator.validate_runnable(
                human_approval_node_list,
                active_approver_ids=active_approver_ids,
                flow_name=flow_name,
            )

        condition_group_next_ids = list(
            ConditionGroup.objects.filter(
                decision_table_node__in=decision_table_node_list
            ).values_list("next_node_id", flat=True)
        )

        classification_condition_group_next_ids = list(
            ClassificationConditionGroup.objects.filter(
                classification_decision_table_node__in=classification_decision_table_node_list
            ).values_list("next_node_id", flat=True)
        )

        # Build name cache directly from already-fetched node instances
        # to avoid re-querying the same tables via NodeNameResolver
        name_cache: dict[int, str] = {}
        for node_list in (
            python_node_list,
            knowledge_node_list,
            file_extractor_node_list,
            key_value_node_list,
            audio_transcription_node_list,
            decision_table_node_list,
            classification_decision_table_node_list,
            subgraph_node_list,
            webhook_trigger_node_list,
            telegram_trigger_node_list,
            schedule_trigger_node_list,
            task_node_list,
            agent_node_list,
            human_approval_node_list,
        ):
            for node in node_list:
                name_cache[node.id] = runtime_node_name(
                    node_name=node.node_name, node_number=node.node_number, node_id=node.id
                )

        # IDs only referenced by edges/conditions (not node instances)
        # need to be resolved from DB — collect any that are missing
        edge_referenced_ids = set(
            [n.default_next_node_id for n in decision_table_node_list]
            + [n.next_error_node_id for n in decision_table_node_list]
            + [n.default_next_node_id for n in classification_decision_table_node_list]
            + [n.next_error_node_id for n in classification_decision_table_node_list]
            + [
                getattr(n, field_name)
                for n in human_approval_node_list
                for field_name in HumanApprovalNode.ROUTE_FIELDS
            ]
            + [e.start_node_id for e in edge_list]
            + [e.end_node_id for e in edge_list]
            + condition_group_next_ids
            + classification_condition_group_next_ids
        )
        missing_ids = [i for i in edge_referenced_ids if i is not None and i not in name_cache]
        if missing_ids:
            name_cache.update(resolve_node_names(missing_ids, graph_ids=[graph.pk]))

        resolver = NodeNameResolver(cache=name_cache, graph_id=graph.pk)
        """
        TODO: future improvements: use cleaner approach
        """
        cv = self.converter_service
        # Read once per graph from the Graph row, never from node or tool config:
        # it becomes the X-Organization-Id header of sandbox callback tools.
        org_id = graph.org_id
        # Read once per graph: every code node below gets the storage of its graph.
        attached_storage_paths = (
            cv.attached_storage_paths(graph.pk)
            if python_node_list
            or webhook_trigger_node_list
            or classification_decision_table_node_list
            else None
        )

        python_node_data_list = [
            cv.convert_python_node_to_pydantic(
                python_node=item,
                resolver=resolver,
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
                attached_storage_paths=attached_storage_paths,
            )
            for item in python_node_list
        ]
        knowledge_node_data_list: list[KnowledgeNodeData] = [
            cv.convert_knowledge_node_to_pydantic(knowledge_node=item, resolver=resolver)
            for item in knowledge_node_list
        ]
        webhook_trigger_node_data_list = [
            cv.convert_webhook_trigger_node_to_pydantic(
                webhook_trigger_node=item,
                resolver=resolver,
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
                attached_storage_paths=attached_storage_paths,
            )
            for item in webhook_trigger_node_list
        ]
        telegram_trigger_node_data_list = [
            cv.convert_telegram_trigger_node_to_pydantic(
                telegram_trigger_node=item, resolver=resolver
            )
            for item in telegram_trigger_node_list
        ]
        schedule_trigger_node_data_list = [
            cv.convert_schedule_trigger_node_to_pydantic(
                schedule_trigger_node=item, resolver=resolver
            )
            for item in schedule_trigger_node_list
        ]
        file_extractor_node_data_list = [
            cv.convert_file_extractor_node_to_pydantic(
                file_extractor_node=item,
                resolver=resolver,
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
            )
            for item in file_extractor_node_list
        ]
        key_value_node_data_list = [
            cv.convert_key_value_node_to_pydantic(key_value_node=item, resolver=resolver)
            for item in key_value_node_list
        ]
        audio_transcription_node_data_list = [
            cv.convert_audio_transcription_node_to_pydantic(
                audio_transcription_node=item,
                resolver=resolver,
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
            )
            for item in audio_transcription_node_list
        ]

        task_node_payload_service = TaskNodePayloadService(cv)
        task_node_data_list: list[TaskNodeData] = [
            task_node_payload_service.build_task_node_data(
                item,
                node_name=resolver(item.id),
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
                default_model_resolver=default_model_resolver,
            )
            for item in task_node_list
        ]

        agent_node_payload_service = AgentNodePayloadService(cv)
        agent_node_data_list: list[AgentNodeData] = [
            agent_node_payload_service.build_agent_node_data(
                item,
                node_name=resolver(item.id),
                graph_id=graph.pk,
                session_id=session.pk if session else None,
                org_id=org_id,
                default_model_resolver=default_model_resolver,
            )
            for item in agent_node_list
        ]

        entrypoint = session.entrypoint if session else None
        start_node_id = start_node.id if start_node else None

        edge_data_list: list[EdgeData] = []
        for item in edge_list:
            edge_data = cv.convert_edge_to_pytdantic(edge=item, resolver=resolver)
            if start_node_id and item.start_node_id == start_node_id:
                if entrypoint is None:
                    entrypoint = edge_data.end_key
                continue
            edge_data_list.append(edge_data)

        if entrypoint is None:
            if subflow_node is not None:
                raise SubflowEntryPointException(
                    flow_name=graph.name,
                    subflow_node_label=node_label(
                        node_name=subflow_node.node_name, node_number=subflow_node.node_number
                    ),
                )
            raise GraphEntryPointException()

        decision_table_node_data_list = [
            cv.convert_decision_table_node_to_pydantic(decision_table_node=item, resolver=resolver)
            for item in decision_table_node_list
        ]
        human_approval_node_data_list = [
            cv.convert_human_approval_node_to_pydantic(
                human_approval_node=item,
                resolver=resolver,
                has_approvers=self.human_approval_node_validator.has_active_approver(
                    item, active_approver_ids
                ),
            )
            for item in human_approval_node_list
        ]

        subgraph_node_data_list: list[SubGraphNodeData] = []
        for item in subgraph_node_list:
            subgraph = item.subgraph

            if unique_subgraphs is not None and item.subgraph_id not in unique_subgraphs:
                subgraph_start_node = subgraph.start_node_list.first()
                subgraph_data = self._build_graph_data(
                    subgraph,
                    unique_subgraphs,
                    None,
                    start_node=subgraph_start_node,
                    visiting_graph_ids=visiting_graph_ids_for_recursion,
                    subflow_node=item,
                    # A subflow is in its parent's organization; were it not, it gets a
                    # resolver of its own organization's defaults.
                    default_model_resolver=(
                        default_model_resolver
                        if subgraph.org_id == graph.org_id
                        else self._default_model_resolver(subgraph.org_id)
                    ),
                    decision_config_review=decision_config_review,
                    is_resume=is_resume,
                )
                # Not None here: _build_graph_data raises GraphEntryPointException without one.
                variables = self._get_actual_variables(subgraph_start_node.variables or {})
                unique_subgraphs[item.subgraph_id] = SubGraphData(
                    id=subgraph.id,
                    data=subgraph_data,
                    initial_state=variables,
                )

            subgraph_node_data_list.append(
                cv.convert_subgraph_node_to_pydantic(
                    subgraph_node=item, subgraph=subgraph, resolver=resolver
                )
            )

        classification_dt_node_data_list = []
        for item in classification_decision_table_node_list:
            classification_dt_node_data_list.append(
                cv.convert_classification_decision_table_node_to_pydantic(
                    node=item,
                    resolver=resolver,
                    graph_id=graph.pk,
                    session_id=session.pk if session else None,
                    org_id=org_id,
                    attached_storage_paths=attached_storage_paths,
                    default_model_resolver=default_model_resolver,
                    decision_config_review=decision_config_review,
                )
            )

        end_node = self.end_node_validator.validate(graph_id=graph.pk, flow_name=flow_name)

        # TODO: remove validation
        end_node_data = (
            cv.convert_end_node_to_pydantic(end_node=end_node, resolver=resolver)
            if end_node is not None
            else None
        )

        return GraphData(
            graph_id=graph.pk,
            name=graph.name,
            webhook_trigger_node_data_list=webhook_trigger_node_data_list,
            python_node_list=python_node_data_list,
            knowledge_node_list=knowledge_node_data_list,
            file_extractor_node_list=file_extractor_node_data_list,
            key_value_node_list=key_value_node_data_list,
            audio_transcription_node_list=audio_transcription_node_data_list,
            task_node_list=task_node_data_list,
            agent_node_list=agent_node_data_list,
            edge_list=edge_data_list,
            decision_table_node_list=decision_table_node_data_list,
            subgraph_node_list=subgraph_node_data_list,
            entrypoint=entrypoint,
            end_node=end_node_data,
            telegram_trigger_node_data_list=telegram_trigger_node_data_list,
            schedule_trigger_node_data_list=schedule_trigger_node_data_list,
            classification_decision_table_node_list=classification_dt_node_data_list,
            human_approval_node_list=human_approval_node_data_list,
        )

    def _resolve_principal_fields(self, user, api_key) -> dict:
        # First: a plugin credential is not an ApiKey, so the run view passes
        # api_key=None and the USER branch would otherwise read a missing email.
        if is_pinned_org_principal(user):
            person = user.person
            return {
                "kind": SessionPrincipal.ActionKind.PLUGIN,
                "plugin_identifier": user.plugin_identifier,
                "user": person,
                "email": person.email if person is not None else None,
            }
        if user is None:
            return {"kind": SessionPrincipal.ActionKind.TRIGGER}
        if isinstance(user, SystemServicePrincipal):
            return {
                "kind": SessionPrincipal.ActionKind.API_KEY_SYSTEM,
                "api_key": api_key,
            }
        if api_key is not None:
            return {
                "kind": SessionPrincipal.ActionKind.API_KEY_USER,
                "api_key": api_key,
                "user": user,
                "email": user.email,
            }
        return {
            "kind": SessionPrincipal.ActionKind.USER,
            "user": user,
            "email": user.email,
        }
