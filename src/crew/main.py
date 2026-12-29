import asyncio
import gc

import settings
from clients.key_value import KeyValueClient
from clients.knowledge import KnowledgeClient
from clients.sandbox import SandboxClient
from clients.session_pause import SessionPauseClient
from clients.subflow_dispatch import SubflowDispatchClient
from foundation.cryptographer import FernetRotatedCryptographer
from foundation.utils.monitoring.server import start_monitoring_server
from services.agent_task_service import AgentTaskService
from services.graph.graph_session_manager_service import GraphSessionManagerService
from services.knowledge_search_service import KnowledgeSearchService
from services.redis_service import RedisService
from services.run_python_code_service import RunPythonCodeService

# Must match the `src.crew...` path every other caller uses: a second import path
# creates a second module object with its own lru_cache singleton, so shutdown
# would drain an empty client while the real one's queued events are dropped.
from src.crew.services.graph.session_audit_provider import get_session_audit_writer
from utils.logger import logger


async def main():
    # Initialize services
    redis_service = RedisService(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        user=settings.REDIS_USER,
        password=settings.REDIS_PASSWORD,
    )
    sandbox_client = SandboxClient(
        queue_timeout=settings.SANDBOX_QUEUE_TIMEOUT,
        base_url=f"http://{settings.SANDBOX_HOST}:{settings.SANDBOX_PORT}",
        timeout=settings.SANDBOX_TIMEOUT,
    )
    python_code_executor_service = RunPythonCodeService(
        redis_service=redis_service, sandbox_client=sandbox_client
    )
    knowledge_client = KnowledgeClient(
        base_url=f"http://{settings.KNOWLEDGE_HOST}:{settings.KNOWLEDGE_PORT}"
    )
    knowledge_search_service = KnowledgeSearchService(
        redis_service=redis_service, knowledge_client=knowledge_client
    )
    agent_task_service = AgentTaskService(
        redis_service=redis_service,
        request_stream=settings.AGENT_REQUEST_STREAM,
        result_stream_prefix=settings.AGENT_RESULT_STREAM,
        default_timeout=settings.AGENT_RESULT_TIMEOUT,
    )
    key_value_client = KeyValueClient(
        base_url=f"http://{settings.DJANGO_HOST}:{settings.DJANGO_PORT}/api/",
        api_key=settings.DJANGO_API_KEY,
        timeout=settings.KEY_VALUE_TIMEOUT,
    )
    subflow_dispatch_client = SubflowDispatchClient(
        base_url=f"http://{settings.DJANGO_HOST}:{settings.DJANGO_PORT}/api/",
        api_key=settings.DJANGO_API_KEY,
        timeout=settings.SUBFLOW_DISPATCH_TIMEOUT,
    )
    session_pause_client = SessionPauseClient(
        base_url=f"http://{settings.DJANGO_HOST}:{settings.DJANGO_PORT}/api/",
        api_key=settings.DJANGO_API_KEY,
        timeout=settings.SESSION_PAUSE_TIMEOUT,
    )
    # Opens the secrets django_app seals for transport, for the nodes that call an LLM
    # from crew itself; everything else crew forwards still sealed.
    secrets_cryptographer = FernetRotatedCryptographer(
        settings.SECRETS_TRANSPORT_KEY,
        settings.SECRETS_TRANSPORT_PREVIOUS_KEYS,
        hkdf_info=settings.SECRETS_TRANSPORT_HKDF_INFO.encode(),
    )
    session_manager_service = GraphSessionManagerService(
        redis_service=redis_service,
        session_schema_channel=settings.SESSION_SCHEMA_CHANNEL,
        session_timeout_channel=settings.SESSION_TIMEOUT_CHANNEL,
        stop_session_channel=settings.STOP_SESSION_CHANNEL,
        python_code_executor_service=python_code_executor_service,
        # Note:  Used for process human_input
        knowledge_search_service=knowledge_search_service,
        secrets_cryptographer=secrets_cryptographer,
        agent_task_service=agent_task_service,
        key_value_client=key_value_client,
        subflow_dispatch_client=subflow_dispatch_client,
        session_pause_client=session_pause_client,
        max_concurrent_sessions=settings.MAX_CONCURRENT_SESSIONS,
    )

    monitoring_task = None
    try:
        # Initialize Redis and start listening
        logger.info("Initializing Redis connection...")
        await redis_service.connect()
        logger.info("Redis connection established.")
        await python_code_executor_service.subscribe_to_results()

        await key_value_client.start()
        await subflow_dispatch_client.start()
        await session_pause_client.start()

        # Freezing moves startup objects out of the scanned generations.
        gc.collect()
        gc.freeze()
        gc.set_threshold(50_000, 20, 100)

        monitoring_task = start_monitoring_server(settings.MONITORING_PORT)

        logger.info("Starting Session Manager Service...")
        session_manager_service.start()
        logger.info("Session Manager Service started.")
        # Run indefinitely
        # monitor = MemoryMonitor()
        while True:
            await asyncio.sleep(1)
            # monitor.log_memory_usage()

    except Exception as e:
        logger.error(f"An error occurred: {e}", exc_info=True)
    finally:
        if monitoring_task:
            monitoring_task.cancel()
        await key_value_client.stop()
        await subflow_dispatch_client.close()
        await session_pause_client.close()
        await sandbox_client.aclose()
        await knowledge_client.aclose()
        logger.info("Shutting down...")
        # Best-effort drain of whatever's still queued in the audit client.
        # NOTE: this only runs on an exception or KeyboardInterrupt (Ctrl+C) -
        # a plain `docker stop`/`docker compose down` sends SIGTERM, which
        # this process has no handler for, so this path is NOT hit on a
        # normal container stop today. That's a pre-existing gap in this
        # file (redis_service has the same exposure), not something this
        # change introduces or fixes.
        try:
            await get_session_audit_writer().shutdown()
        except Exception as shutdown_exc:
            logger.warning(f"Audit client shutdown failed: {shutdown_exc}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Shutting down due to keyboard interrupt.")
