import base64
import binascii
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.domains.base import IndexSpec
from app.filtering.ast import FilterError
from app.repositories.base import AuditRepository, T
from app.repositories.document_limits import fit_document_to_index
from app.repositories.index_routing import index_name_for
from loguru import logger
from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_bulk
from pydantic import ValidationError
from src.shared.audit.surrogates import without_lone_surrogates


def _encode_cursor(sort_values: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(sort_values).encode()).decode()


def _decode_cursor(cursor: str) -> list:
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise FilterError("invalid or malformed cursor") from exc


def _utc_now() -> datetime:
    return datetime.now(UTC)


class OpenSearchAuditRepository(AuditRepository[T]):
    """AuditRepository implementation backed by OpenSearch.

    Writes route each event to its tiered monthly index (see index_name_for); reads go
    to the index family's pattern. Indices are created on the first write to them, by
    OpenSearch auto-create from the index template the setup runner installs.
    """

    def __init__(
        self,
        client: AsyncOpenSearch,
        index: IndexSpec,
        model: type[T],
        *,
        clock: Callable[[], datetime] = _utc_now,
    ):
        self._client = client
        self._index = index
        self._model = model
        self._clock = clock
        self._flat_object_fields = index.flat_object_fields

    async def write_batch(self, events: list[T]) -> list[dict] | None:
        if not events:
            return

        # One receive time per batch: it is both the stored record_time and the month
        # the batch is routed to, so the two can never disagree.
        received_at = self._clock()
        actions = [
            {
                "_op_type": "index",
                "_index": index_name_for(self._index, event, received_at),
                "_id": event.id,
                "_source": self._indexable_source(event, received_at),
            }
            for event in events
        ]

        success_count, errors = await async_bulk(self._client, actions, raise_on_error=False)

        if errors:
            logger.warning(f"OpenSearch bulk write had {len(errors)} error(s): {errors}")
            return errors

        logger.info(
            "OpenSearch bulk write: {}/{} event(s) indexed into {}",
            success_count,
            len(events),
            sorted({action["_index"] for action in actions}),
        )
        return

    def _indexable_source(self, event: T, received_at: datetime) -> dict[str, Any]:
        # Any client can send an escaped lone surrogate ("\ud800"); UTF-8 cannot
        # encode it, so left in, it fails the whole bulk request.
        source = (
            without_lone_surrogates(event)
            .model_copy(update={"record_time": received_at})
            .model_dump(mode="json")
        )
        fitted, shortened_paths = fit_document_to_index(source, self._flat_object_fields)
        for path in shortened_paths:
            logger.warning(
                "Audit event {} has a key or value at {} longer than OpenSearch indexes, "
                "storing it shortened",
                event.id,
                path,
            )
        return fitted

    async def query(
        self,
        query: dict[str, Any],
        cursor: str | None = None,
        size: int = 50,
    ) -> tuple[list[T], str | None]:
        """`query` is a fully-compiled OpenSearch query clause (see
        compiler.py) - the scope (org_id, org_created_at, retention_days) and
        the AST are already baked in.
        The sort order always comes from the domain's IndexSpec.sort_keys."""
        return await self._execute(query, cursor=cursor, size=size)

    async def _execute(
        self, query: dict[str, Any], *, cursor: str | None, size: int
    ) -> tuple[list[T], str | None]:
        body: dict[str, Any] = {
            "query": query,
            "sort": [{field: direction} for field, direction in self._index.sort_keys],
            "size": size,
            # Pagination here is search_after/next_cursor-based, and no search
            # response surfaces a hit count - so there is no reason to pay for
            # an exact match count on every query.
            "track_total_hits": False,
        }
        if cursor:
            body["search_after"] = _decode_cursor(cursor)

        response = await self._client.search(index=self._index.read_pattern, body=body)
        hits = response["hits"]["hits"]
        logger.info(f"Audit query -> {len(hits)} hit(s)")

        events = []
        for hit in hits:
            try:
                events.append(self._model.model_validate(hit["_source"]))
            except ValidationError as exc:
                logger.warning(
                    "Skipping malformed {index} document id={doc_id!r}: {exc}",
                    index=hit.get("_index"),
                    doc_id=hit.get("_id"),
                    exc=exc,
                )

        next_cursor = _encode_cursor(hits[-1]["sort"]) if hits and len(hits) == size else None

        return events, next_cursor

    async def distinct_values(self, query: dict[str, Any], field: str, limit: int) -> list[str]:
        body: dict[str, Any] = {
            "query": query,
            "size": 0,
            "track_total_hits": False,
            "aggs": {
                "values": {
                    "terms": {
                        "field": field,
                        "size": limit,
                        # Key order is exact across shards (doc-count order is not) and
                        # makes which values survive the `limit` cut deterministic.
                        "order": {"_key": "asc"},
                        "exclude": [""],
                    }
                }
            },
        }
        response = await self._client.search(index=self._index.read_pattern, body=body)
        return [bucket["key"] for bucket in response["aggregations"]["values"]["buckets"]]

    async def close(self) -> None:
        await self._client.close()
