import asyncio
import json
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from types import CoroutineType
from typing import Any

import redis
from clients.key_value import KeyValueClient
from clients.subflow_dispatch import SubflowDispatchClient
from dotdict import DotDict
from foundation.cryptographer import AbstractCryptographer
from foundation.schemas import ErrorDetailSchema
from loguru import logger
from models.graph_models import GraphMessage
from services.agent_task_service import AgentTaskService
from services.graph.events import StopEvent
from services.graph.exceptions import FLOW_FAILED_CODE, StopSession
from services.graph.graph_builder import SessionGraphBuilder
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
from src.shared.models import SessionData, StopSessionMessage
from utils.singleton_meta import SingletonMeta

# Shown to the user when a session fails outside a node; the raw error is only logged.
SESSION_FAILED_MESSAGE = "The flow failed."


def _extract_finish_token_total(message_data: dict) -> int:
    """Extract total_tokens from a streamed custom-chunk's message_data, if any.

    Mirrors the extraction logic in
    tables/services/session_token_usage.py::extract_token_usage so both
    sides agree on where token usage lives in a "finish" message: AgentNode
    (services/graph/nodes/agent_node.py) and TaskNode
    (services/graph/nodes/task_node.py) embed it as output["token_usage"].
    Subgraph finish messages are re-streamed through the same parent
    graph.astream() custom-stream (see subgraphs/subgraph_node.py
    _execute_subgraph -> writer(data)), so nested agent/task nodes' finish
    messages surface here too and are counted the same way.
    """
    if not isinstance(message_data, dict):
        return 0

    output = message_data.get("output")
    token_usage = None
    if isinstance(output, dict) and isinstance(output.get("token_usage"), dict):
        token_usage = output["token_usage"]
    elif isinstance(message_data.get("token_usage"), dict):
        token_usage = message_data["token_usage"]

    if not token_usage:
        return 0

    return token_usage.get("total_tokens", 0) or 0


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
        event_id=str(uuid.uuid4()),
        run_type=session_data.run_type,
        retention_days=context.audit_retention_days,
    )
    await audit_writer.add_session_end(
        session_id=session_data.id,
        org_id=context.org_id,
        name="Session Skipped",
        flow_name=context.flow_name,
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
        try:
            audit_context = SessionAuditContext.from_session_data(session_data)
            register_session_audit_context(session_id, audit_context)
            _dispatch_session_audit(
                lambda: get_session_audit_writer().add_session_start(
                    session_id=session_id,
                    org_id=audit_context.org_id,
                    flow_name=audit_context.flow_name,
                    event_id=str(uuid.uuid4()),
                    run_type=session_data.run_type,
                    retention_days=audit_context.audit_retention_days,
                )
            )
            # Run-level token hard stop: the run's typed budget, else the global
            # default. Both None means no limit.
            token_budget = session_data.token_budget
            if token_budget is None:
                token_budget = DEFAULT_TOKEN_BUDGET
            # Local to this call -- NOT stored on `self` -- so concurrent
            # sessions (GraphSessionManagerService is a process-wide
            # singleton) never share or leak a running total.
            token_usage_total = 0

            session_graph_builder = SessionGraphBuilder(
                session_id=session_id,
                redis_service=self.redis_service,
                python_code_executor_service=self.python_code_executor_service,
                knowledge_search_service=self.knowledge_search_service,
                stop_event=stop_event,
                secrets_cryptographer=self.secrets_cryptographer,
                agent_task_service=self.agent_task_service,
                key_value_client=self.key_value_client,
                subflow_dispatch_client=self.subflow_dispatch_client,
            )

            graph = session_graph_builder.compile_from_schema(session_data=session_data)
            logger.log(
                BENCH_LEVEL, "bench {checkpoint}", checkpoint="compiled", session_id=session_id
            )

            state = {
                "state_history": [],
                "variables": DotDict(session_data.initial_state),
                "system_variables": {"nodes": {}},
                "execution_counts": {},
            }

            await self.redis_service.aupdate_session_status(session_id=session_id, status="run")
            final_state = state  # Will be updated with last 'values' chunk
            async for stream_mode, chunk in graph.astream(
                input=state,
                config={"recursion_limit": 1000},
                stream_mode=["values", "custom"],
            ):  # TODO: change hardcoded recursion limit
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

                    if token_budget is not None:
                        token_usage_total += _extract_finish_token_total(message_data)
                        if token_usage_total > token_budget:
                            logger.warning(
                                f"Session {session_id} exceeded token budget "
                                f"({token_usage_total} > {token_budget}). "
                                "Stopping session."
                            )
                            stop_event.reason = "token budget exceeded"
                            # Reuse the existing manual-stop status/path
                            # (StopEvent default_status="stop") -- same
                            # mechanism as _handle_stop_session /
                            # _handle_session_timeout, so the abort is
                            # handled by the already-exercised StopSession
                            # flow (nodes' _cleanup_on_stop, EndNode skip,
                            # etc.) with no new status.
                            stop_event.set()

                    await self.redis_service.aadd_graph_message(data["uuid"], encoded_data)
                elif stream_mode == "values":
                    final_state = chunk

                # Never log the chunk itself: it is the session's full state (variables, LLM
                # replies), and crew's log mixes every organization's sessions.
                logger.debug("Session {} streamed a {} chunk", session_id, stream_mode)
                stop_event.check_stop()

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
                        event_id=graph_end_payload["uuid"],
                        status="completed",
                        output=end_node_result,
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )

            await self._store_final_variables(
                session_id=session_id, variables=final_state["variables"].model_dump()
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

        except asyncio.CancelledError:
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
                        event_id=str(uuid.uuid4()),
                        status="failed",
                        details={"reason": "timeout"},
                        run_type=session_data.run_type,
                        retention_days=audit_context.audit_retention_days,
                    )
                )
        except StopSession as e:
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

            stop_event = StopEvent()
            coro = self.session_runner(session_data, stop_event)
            coro_item = SessionCoroItem(coro, stop_event)
            self.session_graph_pool[session_data.id] = coro_item
            logger.log(
                BENCH_LEVEL, "bench {checkpoint}", checkpoint="received", session_id=session_data.id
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
                    logger.info(
                        f"Can not fetch task from session_graph_pool for session ID: {session_id}. Setted status: expired"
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
