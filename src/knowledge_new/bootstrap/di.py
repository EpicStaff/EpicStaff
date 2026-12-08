from collections.abc import Callable

import settings
from foundation.cryptographer import AbstractCryptographer, FernetRotatedCryptographer
from foundation.s3_file_storage import S3Bucket
from infrastructure.database.unit_of_work import SQLAlchemyUnitOfWork
from infrastructure.document_content_reader import S3DocumentContentReader
from infrastructure.graphrag.artifact_store import S3ArtifactStore
from infrastructure.graphrag.s3_bucket import open_bucket
from litestar.di import Provide
from redis.asyncio import Redis

__all__ = ["get_dependencies"]

from infrastructure.task_register import TaskRegister

_dependencies: dict[str, Provide] = {}


def get_dependencies() -> dict[str, Provide]:
    return _dependencies


def register(
    fn: Callable | None = None,
    /,
    use_cache=False,
    sync_to_thread: bool | None = None,
):
    def decorator(func: Callable):
        _dependencies[func.__name__] = Provide(
            func,
            use_cache=use_cache,
            sync_to_thread=sync_to_thread,
        )
        return func

    if fn is None:
        return decorator
    else:
        return decorator(fn)


@register(sync_to_thread=False)
def uow() -> SQLAlchemyUnitOfWork:
    return SQLAlchemyUnitOfWork()


@register(use_cache=True, sync_to_thread=False)
def task_register() -> TaskRegister:
    return TaskRegister()


def _knowledge_bucket() -> S3Bucket:
    return open_bucket(
        settings.STORAGE_ENDPOINT,
        settings.KNOWLEDGE_BUCKET,
        settings.STORAGE_ACCESS_KEY,
        settings.STORAGE_SECRET_KEY,
    )


@register(use_cache=True, sync_to_thread=False)
def artifact_store() -> S3ArtifactStore:
    return S3ArtifactStore(_knowledge_bucket())


@register(use_cache=True, sync_to_thread=False)
def content_reader() -> S3DocumentContentReader:
    return S3DocumentContentReader(_knowledge_bucket())


@register(use_cache=True, sync_to_thread=False)
def redis() -> Redis:
    """The spend ledger's connection: knowledge_new keeps nothing else in Redis."""
    return Redis(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        password=settings.REDIS_PASSWORD,
        decode_responses=True,
    )


@register(use_cache=True, sync_to_thread=False)
def cryptographer() -> AbstractCryptographer:
    return FernetRotatedCryptographer(
        settings.SECRETS_TRANSPORT_KEY,
        settings.SECRETS_TRANSPORT_PREVIOUS_KEYS,
        hkdf_info=settings.SECRETS_TRANSPORT_HKDF_INFO.encode(),
    )
