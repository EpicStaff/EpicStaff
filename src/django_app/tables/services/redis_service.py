import asyncio
import contextlib
import json
from threading import Lock

import redis
import redis.asyncio as async_redis
from django.conf import settings
from redis.backoff import ExponentialBackoff
from redis.retry import Retry
from src.shared.models import (
    ChunkDocumentMessage,
    ChunkDocumentMessageResponse,
    ProcessRagIndexingMessage,
    RealtimeAgentChatData,
    SessionData,
    StopSessionMessage,
    StorageCredentials,
)
from src.shared.redis_keys import session_messages_channel, session_status_channel
from tables.services.secrets import secret_resolver
from tables.utils.base64_preview import trim_base64_file_data
from utils.logger import logger
from utils.singleton_meta import SingletonMeta


class RedisService(metaclass=SingletonMeta):
    _lock: Lock = Lock()

    def __init__(self):
        self._redis_client = None
        self._pubsub = None
        self._async_redis_client = None
        self._redis_host = settings.REDIS_HOST
        self._redis_port = settings.REDIS_PORT
        self._redis_password = settings.REDIS_PASSWORD
        self._retry = Retry(backoff=ExponentialBackoff(cap=3), retries=10)

    def _initialize_redis(self):
        with self._lock:
            if self._redis_client is None:
                self._redis_client = redis.Redis(
                    host=self._redis_host,
                    port=self._redis_port,
                    password=self._redis_password,
                    retry=self._retry,
                )
                self._pubsub = self._redis_client.pubsub()

    def _initialize_async(self):
        if self._async_redis_client is None:
            self._async_redis_client = async_redis.Redis(
                host=self._redis_host,
                port=self._redis_port,
                password=self._redis_password,
                decode_responses=True,
                retry=self._retry,
            )

    @property
    def redis_client(self):
        """Lazy initialize redis_client"""
        if self._redis_client is None:
            self._initialize_redis()
        return self._redis_client

    @property
    def pubsub(self):
        """Lazy initialize pubsub"""
        if self._pubsub is None:
            self._initialize_redis()
        return self._pubsub

    @property
    def async_redis_client(self):
        if self._async_redis_client is None:
            self._initialize_async()
        return self._async_redis_client

    def publish_session_data(
        self,
        *,
        session_data: SessionData,
        org_id: int,
        storage_credentials: StorageCredentials | None = None,
        storage_credentials_by_grant: dict[str, StorageCredentials] | None = None,
    ) -> int:
        """Publish session data to crew, with every secret sealed for transport on a copy.

        The caller's `session_data` stays unresolved: neither sealed values nor
        `storage_credentials` may touch it. `resolve_payload` returns a deep copy and
        both exist only on that copy, which is the payload published to Redis.

        `storage_credentials` and `storage_credentials_by_grant` are authoritative and
        unconditionally overwrite whatever the copy carries -- the same fields of
        `session_data` are never read here, by design (they must never reach the
        original object at all).
        """
        resolved = secret_resolver.resolve_payload(payload=session_data, org_id=org_id)
        resolved.storage_credentials = storage_credentials
        resolved.storage_credentials_by_grant = dict(storage_credentials_by_grant or {})

        return self.redis_client.publish(
            settings.SESSION_SCHEMA_CHANNEL,
            resolved.model_dump_json(),
        )

    def publish_source_collection(self, collection_id) -> None:
        # TODO: move channel name higher.
        channel = "knowledge_sources"
        message = {
            "collection_id": collection_id,
            "event": f"embed collection {collection_id}.",
        }
        self.redis_client.publish(channel=channel, message=json.dumps(message))
        logger.info(f"Sent collection_id: {collection_id} to {channel}.")

    def publish_rag_indexing(
        self,
        *,
        rag_id: int,
        rag_type: str,
        collection_id: int,
        org_id: int,
        embedder_api_key_secret_id: int | None = None,
        llm_api_key_secret_id: int | None = None,
    ) -> None:
        """Publish a RAG indexing request with its credentials sealed for transport."""
        message = ProcessRagIndexingMessage(
            rag_id=rag_id,
            rag_type=rag_type,
            collection_id=collection_id,
            embedder_api_key_secret_id=embedder_api_key_secret_id,
            llm_api_key_secret_id=llm_api_key_secret_id,
        )
        resolved = secret_resolver.resolve_payload(payload=message, org_id=org_id)
        self.redis_client.publish(
            channel=settings.KNOWLEDGE_INDEXING_CHANNEL, message=resolved.model_dump_json()
        )
        logger.info(
            "Sent RAG indexing request to {}: rag_type={}, rag_id={}, collection_id={}",
            settings.KNOWLEDGE_INDEXING_CHANNEL,
            rag_type,
            rag_id,
            collection_id,
        )

    def publish_realtime_agent_chat(
        self, *, rt_agent_chat_data: RealtimeAgentChatData, org_id: int
    ) -> None:
        resolved = secret_resolver.resolve_payload(payload=rt_agent_chat_data, org_id=org_id)
        # Temporary diagnostic checkpoint (visibility only, no behavior
        # change) for the live org_id-null investigation: confirms whether
        # `org_id` is still present on the object at the exact instant it's
        # about to be published, immediately before it crosses into JSON /
        # Redis. `org_id` alone is safe to log (not a secret).
        logger.info(
            "publish_realtime_agent_chat: connection_key={} resolved.org_id={}",
            resolved.connection_key,
            resolved.org_id,
        )
        self.redis_client.publish(
            settings.REALTIME_AGENTS_SCHEMA_CHANNEL, resolved.model_dump_json()
        )
        logger.info("Sent realtime agent chat to: realtime_agents:schema.")

    def publish_channel_invalidation(self, token) -> None:
        """Tell the `realtime` service to drop its cached
        `RealtimeChannelViewSet.lookup_by_token` response for this token.

        `realtime`'s `get_channel_config()` caches that lookup for
        `_CHANNEL_TTL` seconds (60s), so without this, an operator flipping
        `RealtimeChannel.is_enabled` off (or deleting the channel) would still
        have inbound calls answered for up to a minute.
        """
        message = json.dumps({"token": str(token)})
        self.redis_client.publish(settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL, message)
        logger.info(
            "Sent channel invalidation to {}: token={}.",
            settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL,
            token,
        )

    def publish_user_graph_message(self, session_id: int, data: dict) -> None:
        """Send a stored user-created graph message to the session's SSE streams.

        The message must already be in the database: a stream that connects later
        replays it from there.
        """
        self.redis_client.publish(
            channel=session_messages_channel(session_id),
            message=json.dumps(trim_base64_file_data(data)),
        )
        logger.info("Published user graph message {} of session {}", data.get("uuid"), session_id)

    def publish_session_status(self, session_id: int, status: str, status_data: dict) -> None:
        """Publish a status Django set itself, in the shape crew publishes its statuses.

        The status listener stores what it receives here too, so `status_data` must hold
        everything the row's `status_data` should keep (such as a stop reason).
        """
        message = {"session_id": session_id, "status": status, "status_data": status_data}
        self.redis_client.publish(session_status_channel(session_id), json.dumps(message))

    async def redis_get_message(self, channels: list, pubsub):
        try:
            async for message in pubsub.listen():
                if message["type"] == "message":
                    logger.debug("message from redis_get_message {}", message["data"])
                    yield message

        except Exception as e:
            # TODO: fix reconection logic
            logger.warning(f"Redis PubSub connection error: {e}.")
            # if reconnections_left <= 0:
            #     raise

            # # Retry with a new pubsub
            # async for message in self.redis_get_message(
            #     channels, reconnections_left - 1
            # ):
            #     yield message

        finally:
            # Cleanly unsubscribe and close pubsub to avoid Redis leaks
            with contextlib.suppress(Exception):
                # TODO: refactor
                await pubsub.unsubscribe(*channels)
                await pubsub.close()

    async def publish_and_wait_for_chunking(
        self,
        rag_type: str,
        document_config_id: int,
        chunking_job_id: str,
        timeout: float = 50.0,
    ) -> ChunkDocumentMessageResponse:
        """
        Publish chunking request and wait for response.

        Uses async Redis to:
        1. Subscribe to response channel
        2. Publish chunking request
        3. Wait for response with matching chunking_job_id
        4. Return response or raise TimeoutError

        Args:
            rag_type: Type of RAG strategy ("naive", "graph", etc.)
            document_config_id: Generic ID of the document config to chunk
            chunking_job_id: UUID for tracking request/response
            timeout: Max time to wait for response (default: 30s)

        Returns:
            ChunkDocumentMessageResponse from Knowledge service

        Raises:
            asyncio.TimeoutError: If no response within timeout
        """
        response_channel = settings.KNOWLEDGE_DOCUMENT_CHUNK_RESPONSE_CHANNEL

        # Create pubsub and subscribe BEFORE publishing
        pubsub = self.async_redis_client.pubsub()
        await pubsub.subscribe(response_channel)

        try:
            # Publish chunking request
            message = ChunkDocumentMessage(
                chunking_job_id=chunking_job_id,
                rag_type=rag_type,
                document_config_id=document_config_id,
            )
            await self.async_redis_client.publish(
                settings.KNOWLEDGE_DOCUMENT_CHUNK_REQUEST_CHANNEL,
                message.model_dump_json(),
            )
            logger.info(
                f"Published chunking request: job_id={chunking_job_id}, "
                f"rag_type={rag_type}, config_id={document_config_id}"
            )

            # Wait for response with matching chunking_job_id
            async with asyncio.timeout(timeout):
                async for msg in pubsub.listen():
                    if msg["type"] == "message":
                        try:
                            data = json.loads(msg["data"])
                            if data.get("chunking_job_id") == chunking_job_id:
                                logger.info(
                                    f"Received chunking response for job_id={chunking_job_id}"
                                )
                                return ChunkDocumentMessageResponse.model_validate(data)
                        except json.JSONDecodeError:
                            logger.warning(f"Invalid JSON in chunking response: {msg['data']}")
                        except Exception as e:
                            logger.warning(f"Error parsing chunking response: {e}")

        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(response_channel)
                await pubsub.close()

    def publish_stop_session(self, session_id) -> int:
        message = StopSessionMessage(session_id=session_id)
        return self.redis_client.publish(
            settings.STOP_SESSION_CHANNEL, json.dumps(message.model_dump())
        )
