import asyncio
import json
import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from types import CoroutineType
from typing import Any

import redis
from clients.key_value import KeyValueClient
from clients.session_pause import PauseOutcome, SessionPauseClient
from clients.subflow_dispatch import SubflowDispatchClient
from dotdict import DotDict
from foundation.cryptographer import AbstractCryptographer
from foundation.schemas import ErrorDetailSchema
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command, Interrupt
from loguru import logger
from models.graph_models import GraphMessage
from monitoring.metrics import SESSION_DURATION, SESSIONS_FINISHED, SESSIONS_IN_PROGRESS
from services.agent_task_service import AgentTaskService
from services.graph.checkpoint_transfer import (
    LANGGRAPH_VERSION,
    CheckpointLoadError,
    export_checkpoint,
    load_checkpoint,
    session_thread_config,
)
from services.graph.events import StopEvent
from services.graph.exceptions import FLOW_FAILED_CODE, SessionPauseError, StopSession
from services.graph.graph_builder import SessionGraphBuilder
from services.graph.remembered_outputs import RememberedOutputsStore
from services.knowledge_search_service import KnowledgeSearchService
from services.redis_service import AsyncPubsubSubscriber, RedisService
from services.run_python_code_service import RunPythonCodeService
from settings import DEFAULT_TOKEN_BUDGET
from src.crew.services.graph.session_audit_provider import (
    SessionAuditContext,
    clear_session_audit_context,
    emit_session_audit_event,
    get_session_audit_context,
    get_session_audit_writer,
    register_session_audit_context,
    track_audit_task,
)
from src.shared.bench_log import BENCH_LEVEL
from src.shared.models import (
    CHECKPOINT_FORMAT,
    CrewEnvelope,
    PauseRequest,
    SessionData,
    StopSessionMessage,
)
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from utils.singleton_meta import SingletonMeta

# Shown to the user when a session fails outside a node; the raw error is only logged.
SESSION_FAILED_MESSAGE = "The flow failed."
TOO_LARGE_TO_PAUSE_REASON = "Session state is too large to pause."
CANNOT_RESUME_REASON = "The paused session can no longer be resumed."


def _plain_variables(variables: DotDict | dict) -> dict:
    # A state loaded from a checkpoint holds the variables as a plain dict until a node runs.
    return variables.model_dump() if isinstance(variables, DotDict) else dict(variables)


def _dispatch_session_audit(build_audit_coroutine: Callable[[], Coroutine]) -> None:
    """Schedule a session-level audit write without ever failing the session.

    Building the coroutine resolves the audit writer, which can raise (e.g. a
    misconfigured client); that failure is logged and the event dropped so the
    session's own status and cleanup are unaffected.
    """
    try:
        track_audit_task(build_audit_coroutine())
    except Exception as audit_exc:
        logger.warning("Session audit dispatch failed, dropping: {}", audit_exc)


async def _audit_skipped_session(session_data: SessionData, session_status: str) -> None:
    """Record a session that was stopped or expired before it left the queue.

    The end event is parented to the identity document that add_session_start
    creates, so the start must be written first even though nothing ran.
    """
    context = SessionAuditContext.from_session_data(session_data)
    audit_writer = get_session_audit_writer()
    await audit_writer.add_session_start(
        session_id=session_data.id,
        org_id=context.org_id,
        flow_name=context.flow_name,
        started_by=context.started_by,
        trigger_type=context.trigger_type,
        event_id=str(uuid.uuid4()),
        run_type=session_data.run_type,
        initiator=session_data.initiator.model_dump(exclude_none=True)
        if session_data.initiator
        else None,
        retention_days=context.audit_retention_days,
    )
    await audit_writer.add_session_end(
        session_id=session_data.id,
        org_id=context.org_id,
        name="Session Skipped",
        flow_name=context.flow_name,
        started_by=context.started_by,
        trigger_type=context.trigger_type,
        event_id=str(uuid.uuid4()),
        status="failed",
        details={"reason": "stopped while queued", "session_status": session_status},
        run_type=session_data.run_type,
        retention_days=context.audit_retention_days,
    )


@dataclass
class SessionCoroItem:
    coro: CoroutineType
    stop_event: StopEvent


class GraphSessionManagerService(metaclass=SingletonMeta):
    def __init__(
        self,
        redis_service: RedisService,
        python_code_executor_service: RunPythonCodeService,
        session_schema_channel: str,
        session_timeout_channel: str,
        stop_session_channel: str,
        knowledge_search_service: KnowledgeSearchService,
        secrets_cryptographer: AbstractCryptographer,
        agent_task_service: AgentTaskService | None = None,
        key_value_client: KeyValueClient | None = None,
        subflow_dispatch_client: SubflowDispatchClient | None = None,
        session_pause_client: SessionPauseClient | None = None,
        max_concurrent_sessions: int = 20,
    ):
        """
        Initializes the GraphSessionManagerService with the required services and configuration.

        Args:
            redis_service (RedisService): The service responsible for Redis operations.
            python_code_executor_service (RunPythonCodeService): The service responsible for executing Python code.
            session_schema_channel (str): The Redis channel for listening to session schema messages.
            secrets_cryptographer (AbstractCryptographer): Decrypts the transport-sealed secrets of
                the nodes that call an LLM from crew itself; passed to every session's graph builder.
            agent_task_service (AgentTaskService | None): The service responsible for delegating TaskNode
                execution to the agent microservice.
            key_value_client (KeyValueClient | None): The client used by KeyValueNode to read/write/delete
                key-value table entries.
            subflow_dispatch_client (SubflowDispatchClient | None): The client a Subflow node
                uses to start its child flow as a separate session.
            session_pause_client (SessionPauseClient | None): The client that hands a session
                paused by a Human approval node to Django.
        """

        self.redis_service = redis_service
        self.python_code_executor_service = python_code_executor_service
        self.session_schema_channel = session_schema_channel
        self.session_timeout_channel = session_timeout_channel
        self.stop_session_channel = stop_session_channel
        self.knowledge_search_service = knowledge_search_service
        self.secrets_cryptographer = secrets_cryptographer
        self.agent_task_service = agent_task_service
        self.key_value_client = key_value_client
        self.subflow_dispatch_client = subflow_dispatch_client
        self.session_pause_client = session_pause_client
        self.session_graph_pool: dict[int, SessionCoroItem] = {}
        self.session_queue = asyncio.Queue()
        self._worker_task: asyncio.Task | None = None
        self._semaphore = asyncio.Semaphore(max_concurrent_sessions)
        self.counter = 0

    def start(self):
        self._listener_task = asyncio.create_task(self._listen_to_channels())
        self._worker_task = asyncio.create_task(self._session_worker())
        logger.info("Session Manager Service is now running.")

    async def run_session(self, session_data: SessionData, stop_event: StopEvent):
        session_id = session_data.id
        # The error item of the card streamed in the current graph step, if any. A failing
        # node streams its card right before its exception ends the run, so a session that
        # fails with one set needs no second error item.
        node_error: dict | None = None
        # The status this run ends with, for the metrics. A failure inside an end path below
        # leaves it at error. A run that pauses ends too: its resume is a run of its own.
        final_status = "error"
        started_at = time.monotonic()
        SESSIONS_IN_PROGRESS.inc()
        try:
            audit_context = SessionAuditContext.from_session_data(session_data)
            register_session_audit_context(session_id, audit_context)
            # The audit start is write-once; a resumed session already has it.
            if session_data.resume is None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_start(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        run_type=session_data.run_type,
                        initiator=session_data.initiator.model_dump(exclude_none=True)
                        if session_data.initiator
                        else None,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
            # Run-level token hard stop: the run's typed budget, else the global
            # default. Both None means no limit. Every LLM call checks it through the
            # spend ledger before it runs.
            token_budget = session_data.token_budget
            if token_budget is None:
                token_budget = DEFAULT_TOKEN_BUDGET
            agent_task_service = (
                self.agent_task_service.for_session(
                    org_id=session_data.org_id, session_id=session_id, token_budget=token_budget
                )
                if self.agent_task_service is not None
                else None
            )

            resumed_checkpointer = None
            if session_data.resume is not None:
                # Decoding a large state is CPU work: it runs off the event loop.
                try:
                    resumed_checkpointer = await asyncio.to_thread(
                        load_checkpoint,
                        session_data.resume.checkpoint,
                        session_data.resume.checkpoint_format,
                        session_id,
                    )
                except CheckpointLoadError as error:
                    logger.opt(exception=error).warning("Session {} can't be resumed", session_id)
                    raise SessionPauseError(CANNOT_RESUME_REASON) from error

            session_graph_builder = SessionGraphBuilder(
                session_id=session_id,
                redis_service=self.redis_service,
                python_code_executor_service=self.python_code_executor_service,
                knowledge_search_service=self.knowledge_search_service,
                stop_event=stop_event,
                secrets_cryptographer=self.secrets_cryptographer,
                agent_task_service=agent_task_service,
                key_value_client=self.key_value_client,
                subflow_dispatch_client=self.subflow_dispatch_client,
                resumed_checkpointer=resumed_checkpointer,
                token_budget=token_budget,
            )

            state = {
                "state_history": [],
                "variables": DotDict(session_data.initial_state),
                "system_variables": {"nodes": {}},
                "execution_counts": {},
            }
            graph_input: dict | Command = state
            run_config: dict = {"recursion_limit": 1000}  # TODO: change hardcoded recursion limit
            stream_options: dict = {}
            # A flow that can pause runs on a checkpointer (see compile_from_schema), one thread
            # per session. Its state is saved only when the run stops: a pause hands it to Django.
            can_pause = session_data.resume is not None or bool(
                session_data.graph.human_approval_node_list
            )
            if can_pause:
                run_config.update(session_thread_config(session_id))
                stream_options["durability"] = "exit"
            if session_data.resume is not None:
                graph_input = Command(resume=session_data.resume.decision.model_dump(mode="json"))

            graph = session_graph_builder.compile_from_schema(session_data=session_data)
            logger.log(
                BENCH_LEVEL, "bench {checkpoint}", checkpoint="compiled", session_id=session_id
            )
            if session_data.resume is not None:
                await self._assert_resumable(graph, run_config)
                # The wait can outlast the remembered outputs' Redis TTL.
                await session_graph_builder.remembered_outputs_store.restore_entries(
                    session_id, session_data.resume.envelope.remembered_outputs
                )

            await self.redis_service.aupdate_session_status(session_id=session_id, status="run")
            final_state = state  # Will be updated with last 'values' chunk
            try:
                async for stream_mode, chunk in graph.astream(
                    input=graph_input,
                    config=run_config,
                    stream_mode=["values", "custom"],
                    **stream_options,
                ):
                    if stream_mode == "values":
                        final_state = chunk
                        # A step that ends normally handled any error card it streamed.
                        node_error = None
                    elif stream_mode == "custom":
                        data = chunk.to_payload()
                        encoded_data = GraphMessage.encode_payload(data)
                        message_data = data.get("message_data") or {}
                        if message_data.get("message_type") == "error":
                            node_error = message_data.get("error")
                        try:
                            emit_session_audit_event(encoded_data)
                        except Exception as audit_exc:
                            # Audit must never break the primary pipeline - this
                            # dispatch call must never propagate, no matter what
                            # goes wrong inside it.
                            logger.warning("Audit dispatch failed, dropping: {}", audit_exc)

                        await self.redis_service.aadd_graph_message(data["uuid"], encoded_data)
                    elif stream_mode == "values":
                        final_state = chunk

                    # Never log the chunk itself: it is the session's full state (variables, LLM
                    # replies), and crew's log mixes every organization's sessions.
                    logger.debug("Session {} streamed a {} chunk", session_id, stream_mode)
                    stop_event.check_stop()
            except (TokenBudgetReached, SpendLimitReached) as refusal:
                # A node's LLM call was refused: end the session through the same
                # StopSession path as a manual stop (StopEvent default_status="stop").
                logger.warning("Session {} stopped: {!r}", session_id, refusal)
                stop_event.reason = (
                    "token budget exceeded"
                    if isinstance(refusal, TokenBudgetReached)
                    else "spend limit reached"
                )
                stop_event.set()
                stop_event.check_stop()

            if can_pause:
                pending_interrupts = (await graph.aget_state(run_config)).interrupts
                if pending_interrupts:
                    # No end path: the session continues on resume, so its final variables,
                    # `end` status and remembered outputs stay unwritten.
                    await self._pause(
                        session_data=session_data,
                        checkpointer=graph.checkpointer,
                        pending_interrupt=pending_interrupts[0],
                        remembered_outputs_store=session_graph_builder.remembered_outputs_store,
                    )
                    final_status = "wait_for_user"
                    return

            end_node_result = session_graph_builder.end_node_result

            graph_end_data = GraphMessage(
                session_id=session_id,
                name="",
                execution_order=0,
                message_data={
                    "message_type": "graph_end",
                    "end_node_result": end_node_result,
                },
            )
            graph_end_payload = graph_end_data.to_payload()
            await self.redis_service.aadd_graph_message(
                graph_end_payload["uuid"], GraphMessage.encode_payload(graph_end_payload)
            )

            audit_context = get_session_audit_context(session_id)
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=graph_end_payload["uuid"],
                        status="completed",
                        output=end_node_result,
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )

            await self._store_final_variables(
                session_id=session_id, variables=_plain_variables(final_state["variables"])
            )
            await self.redis_service.aupdate_session_status(session_id=session_id, status="end")

            await session_graph_builder.remembered_outputs_store.clear(session_id)
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="session_end",
                session_id=session_id,
                status="end",
                reason=None,
            )
            final_status = "end"

        except asyncio.CancelledError:
            final_status = "cancelled"
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="session_end",
                session_id=session_id,
                status="cancelled",
                reason=None,
            )
            # Status updated in _handle_session_timeout
            logger.warning(f"Session {session_id} was cancelled")
            audit_context = get_session_audit_context(session_id)
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        name="Session Cancelled",
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details={"reason": "timeout"},
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
        except SessionPauseError as e:
            pause_failure_reason = e.reason
            logger.warning(
                "Session {} failed to pause or resume: {}", session_id, pause_failure_reason
            )
            await self.redis_service.aupdate_session_status(
                session_id=session_id, status="error", reason=pause_failure_reason
            )
            audit_context = get_session_audit_context(session_id)
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        name="Session Failed",
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details={"error": pause_failure_reason},
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
        except StopSession as e:
            final_status = stop_event.status
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="session_end",
                session_id=session_id,
                status=stop_event.status,
                reason=e.reason,
            )
            status_kwargs = {"reason": e.reason} if e.reason else {}
            await self.redis_service.aupdate_session_status(
                session_id=session_id, status=stop_event.status, **status_kwargs
            )
            audit_context = get_session_audit_context(session_id)
            stop_details = {"reason": e.reason or "stopped"}
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        name="Session Stopped",
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details=stop_details,
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )

        except Exception as e:
            logger.opt(exception=e).error(
                "Failed to start session {session_id}: {error}",
                session_id=session_id,
                error=str(e),
            )
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="session_end",
                session_id=session_data.id,
                status="error",
                reason=type(e).__name__,
            )

            # A node's failure is already on its error card; only a failure outside any
            # node gets the session-level fact.
            status_kwargs = {}
            if not node_error:
                status_kwargs["error"] = ErrorDetailSchema(
                    code=FLOW_FAILED_CODE, detail=SESSION_FAILED_MESSAGE
                ).model_dump()
            await self.redis_service.aupdate_session_status(
                session_id=session_id, status="error", **status_kwargs
            )
            audit_context = get_session_audit_context(session_id)
            failure_details = {
                "error": node_error["detail"] if node_error else SESSION_FAILED_MESSAGE
            }
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        name="Session Failed",
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details=failure_details,
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
        finally:
            # The end paths above read the context first. Clearing here, and only
            # here, also covers an error raised inside one of those handlers.
            clear_session_audit_context(session_id)
            SESSIONS_IN_PROGRESS.dec()
            SESSIONS_FINISHED.labels(status=final_status).inc()
            SESSION_DURATION.observe(time.monotonic() - started_at)

    @staticmethod
    async def _assert_resumable(graph, run_config: dict) -> None:
        """Refuse a resume whose interrupted node is not in the graph built from the live flow.

        LangGraph plans only the tasks of nodes the graph has: when the flow was changed
        so the interrupted node is renamed or gone, it plans none, raises nothing and the
        run would end at once as if the flow had finished.

        Raises:
            SessionPauseError: The checkpoint has no pending interrupt in this graph.
        """
        snapshot = await graph.aget_state(run_config)
        if not snapshot.interrupts:
            logger.warning("Resume found no interrupted node of the checkpoint in the graph")
            raise SessionPauseError(CANNOT_RESUME_REASON)

    async def _pause(
        self,
        session_data: SessionData,
        checkpointer: BaseCheckpointSaver,
        pending_interrupt: Interrupt,
        remembered_outputs_store: RememberedOutputsStore,
    ) -> None:
        """Hand the paused session to Django, which then sets it `wait_for_user`.

        A session Django no longer runs (stopped meanwhile) is dropped without a status.

        Raises:
            SessionPauseError: The checkpoint is too large to store.
            RuntimeError: Django did not store the pause.
        """
        session_id = session_data.id
        if self.session_pause_client is None:
            raise RuntimeError("No session_pause_client: a session can't pause")
        # Encoding a large state is CPU work: it runs off the event loop. The run has ended,
        # so nothing writes to the checkpointer meanwhile.
        checkpoint = await asyncio.to_thread(export_checkpoint, checkpointer, session_id)
        pause_request = PauseRequest(
            interrupt_id=pending_interrupt.id,
            node_id=pending_interrupt.value["node_id"],
            message=pending_interrupt.value["message"],
            checkpoint=checkpoint,
            checkpoint_format=CHECKPOINT_FORMAT,
            langgraph_version=LANGGRAPH_VERSION,
            envelope=CrewEnvelope(
                remembered_outputs=await remembered_outputs_store.export_entries(session_id),
            ),
        )
        outcome = await self.session_pause_client.pause(session_id, pause_request)
        if outcome == PauseOutcome.STORED:
            logger.info("Session {} paused for approval", session_id)
            return
        if outcome == PauseOutcome.NOT_RUNNING:
            logger.info("Session {} stopped before its pause was stored; dropped", session_id)
            audit_context = get_session_audit_context(session_id)
            if audit_context is not None:
                _dispatch_session_audit(
                    lambda: get_session_audit_writer().add_session_end(
                        session_id=session_id,
                        org_id=audit_context.org_id,
                        name="Session Stopped",
                        flow_name=audit_context.flow_name,
                        started_by=audit_context.started_by,
                        trigger_type=audit_context.trigger_type,
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details={"reason": "stopped before the pause was stored"},
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
            return
        if outcome == PauseOutcome.TOO_LARGE:
            raise SessionPauseError(TOO_LARGE_TO_PAUSE_REASON)
        raise RuntimeError(f"Django did not store the pause of session {session_id}")

    async def _store_final_variables(self, session_id: int, variables: dict) -> None:
        # A Redis outage must not lose the `end` status: the session still finished,
        # only its final variables are missing. Anything else (unserialisable
        # variables) propagates, so the session ends as `error`.
        try:
            await self.redis_service.aset_session_final_variables(
                session_id=session_id, variables=variables
            )
        except redis.RedisError:
            logger.exception("Failed to store final variables of session {}", session_id)

    async def _listen_callback(self, message: dict[str, Any]):
        try:
            channel = message["channel"]
            data = message["data"]
            logger.debug("Get message from {}", channel)

            if channel == self.session_schema_channel:
                await self._handle_session_start(data)

            elif channel == self.session_timeout_channel:
                await self._handle_session_timeout(data)
            elif channel == self.stop_session_channel:
                await self._handle_stop_session(data)
            else:
                logger.info(f"Unknown channel {channel}")
        except asyncio.CancelledError:
            logger.exception("Listener task cancelled.")
        finally:
            pass

    async def _listen_to_channels(self):
        subscriber = AsyncPubsubSubscriber(self._listen_callback)
        await self.redis_service.asubscribe(
            [
                self.session_schema_channel,
                self.session_timeout_channel,
                self.stop_session_channel,
            ],
            subscriber=subscriber,
        )

    async def _handle_session_start(self, data: str):
        try:
            logger.info(f"Received message from channel {self.session_schema_channel}")
            session_data = SessionData.model_validate_json(data)
            # A repeated start, or a resume Django sent again before it saw this crew's `run`.
            if session_data.id in self.session_graph_pool:
                logger.warning(
                    "Session {} is already held by this crew; ignoring the repeated {}",
                    session_data.id,
                    "resume" if session_data.resume is not None else "start",
                )
                return

            stop_event = StopEvent()
            coro = self.session_runner(session_data, stop_event)
            coro_item = SessionCoroItem(coro, stop_event)
            self.session_graph_pool[session_data.id] = coro_item
            logger.log(
                BENCH_LEVEL, "bench {checkpoint}", checkpoint="received", session_id=session_data.id
            )
            if session_data.resume is not None:
                # Acknowledged now, not when a slot frees up: Django sends a resume still
                # `pending` again, and a busy crew may queue it for longer than that wait.
                # The `run` published again at slot time stores the same status.
                await self.redis_service.aupdate_session_status(
                    session_id=session_data.id, status="run"
                )
            await self.session_queue.put(session_data.id)

        except Exception as e:
            logger.exception(f"Error handling session start: {e}")

    async def _handle_session_timeout(self, data: str):
        """
        Handle session timeout message
        """
        logger.info(f"Received message from channel {self.session_timeout_channel}")
        try:
            timeout_data = json.loads(data)
            session_id = timeout_data.get("session_id")
            action = timeout_data.get("action")

            if action == "timeout":
                if session_id in self.session_graph_pool:
                    logger.info(f"Handling timeout for session {session_id}")

                    # Remove task from pool and cancel
                    session_task = self.session_graph_pool.pop(session_id)

                    stop_event = session_task.stop_event
                    stop_event.status = "expired"
                    stop_event.set()

                    await self.redis_service.aupdate_session_status(
                        session_id=session_id, status="expired"
                    )

                    logger.info(
                        f"Session {session_id} cancelled due to timeout. Setted status: expired"
                    )
                else:
                    # A run or pending session crew lost (a crew restart) is cleaned up here.
                    # Django ignores `expired` over a session that waits for approval.
                    logger.info(
                        "Session {} is not held by crew; setting status: expired", session_id
                    )
                    await self.redis_service.aupdate_session_status(
                        session_id=session_id, status="expired"
                    )
            else:
                logger.info(f"Handling timeout for session {session_id}")

        except Exception as e:
            logger.exception(f"Error handling session timeout: {e}")

    async def _handle_stop_session(self, data: str):
        logger.info(f"Received message from channel {self.stop_session_channel}")

        stop_session_message = StopSessionMessage.model_validate(json.loads(data))
        session_id = stop_session_message.session_id

        if session_id not in self.session_graph_pool:
            logger.warning(
                f"Can not fetch task from session_graph_pool for session ID: {session_id}."
            )
            return

        await self.redis_service.aupdate_session_status(session_id=session_id, status="stop")
        self.session_graph_pool[session_id].stop_event.set()
        self.session_graph_pool.pop(session_id, None)

    async def session_runner(self, data: SessionData, stop_event: StopEvent):
        async with self._semaphore:
            with logger.contextualize(session_id=data.id):
                logger.log(
                    BENCH_LEVEL,
                    "bench {checkpoint}",
                    checkpoint="slot_acquired",
                    session_id=data.id,
                )
                logger.info(f"Acquired semaphore for session {data.id}")
                # Stopped or expired while waiting for a slot: the stop/timeout
                # handler already published the final status, so running would overwrite it.
                if stop_event.is_set():
                    logger.info("Session {} was stopped while queued, skipping", data.id)
                    _dispatch_session_audit(lambda: _audit_skipped_session(data, stop_event.status))
                    return
                await self.run_session(data, stop_event)
            self.counter += 1
            logger.debug(f"Tasks executed: {self.counter}")

    def create_callback(self, sid):
        def remove_task_from_pool(completed_task):
            if sid not in self.session_graph_pool:
                logger.warning(f"Task for session {sid} is not in pool")
                return

            self.session_graph_pool.pop(sid)
            logger.info(f"Task for session {sid} removed from pool")

        return remove_task_from_pool

    async def _session_worker(self):
        logger.info("Session worker started")
        while True:
            session_id: int = await self.session_queue.get()
            session_coro_item: SessionCoroItem = self.session_graph_pool.get(session_id)
            if session_coro_item is None:
                logger.warning(f"Session {session_id} was removed before it started")
                logger.log(
                    BENCH_LEVEL,
                    "bench {checkpoint}",
                    checkpoint="session_end",
                    session_id=session_id,
                    status="stop",
                    reason="removed before start",
                )
                continue

            logger.info(f"Dequeued session {session_id}")

            task = asyncio.create_task(session_coro_item.coro)

            task.add_done_callback(self.create_callback(session_id))
            self.session_queue.task_done()
