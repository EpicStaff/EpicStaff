"""Organisation spend limits: kept on `OrganizationConfig`, copied to the Redis hash the
spend ledger checks before every LLM call."""

from decimal import Decimal

from django.db import transaction
from rbac.models import Organization, OrganizationConfig
from redis.exceptions import RedisError
from src.shared.models import UserAction
from src.shared.redis_keys import org_spend_limits_key
from tables.services.spend.summary import SpendUnavailableError
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action


def _queue_limits(pipeline, config: OrganizationConfig) -> None:
    key = org_spend_limits_key(config.org_id)
    limits = {
        period: f"{limit:.2f}"
        for period, limit in config.spend_limits().items()
        if limit is not None
    }
    # Replaced whole, so a removed limit does not linger as a stale field.
    pipeline.delete(key)
    if limits:
        pipeline.hset(key, mapping=limits)


def sync_limits(redis, config: OrganizationConfig) -> None:
    """Write the organisation's limits to its Redis limits hash, or delete the hash when it has none.

    One MULTI, so a concurrent ledger check never sees the hash half-written.
    """
    with redis.pipeline(transaction=True) as pipeline:
        _queue_limits(pipeline, config)
        pipeline.execute()


def sync_all_limits(redis) -> None:
    """Re-copy every organisation's limits to Redis, in one MULTI.

    Restores the hashes after a Redis wipe and repairs any copy a failed write left stale.
    """
    configs = OrganizationConfig.objects.only(
        "org_id", *OrganizationConfig.SPEND_LIMIT_FIELD_BY_PERIOD.values()
    )
    with redis.pipeline(transaction=True) as pipeline:
        for config in configs:
            _queue_limits(pipeline, config)
        pipeline.execute()


def update_spend_limits(
    redis, *, org_id: int, changes: dict[str, Decimal | None]
) -> OrganizationConfig:
    """Set or remove the organisation's limits for the periods in `changes`, then copy them to Redis.

    Periods not in `changes` keep their limit; None removes one. The caller must already have
    authorized `org_id`. The Redis copy runs inside the transaction, so a Redis failure leaves
    the stored limits unchanged.

    Raises:
        SpendUnavailableError: Redis could not be written; nothing was changed.
    """
    with transaction.atomic():
        organization = Organization.objects.get(pk=org_id)
        config, _ = OrganizationConfig.objects.select_for_update().get_or_create(org=organization)
        changed_fields = [
            OrganizationConfig.SPEND_LIMIT_FIELD_BY_PERIOD[period]
            for period, limit in changes.items()
            if config.spend_limits()[period] != limit
        ]
        if not changed_fields:
            mark_request_handled()
            return config
        for period, limit in changes.items():
            setattr(config, OrganizationConfig.SPEND_LIMIT_FIELD_BY_PERIOD[period], limit)
        config.save(update_fields=changed_fields)
        try:
            sync_limits(redis, config)
        except RedisError as error:
            # Raised inside the transaction, so the stored limits roll back with it.
            raise SpendUnavailableError() from error
        record_user_action(action=UserAction.UPDATED, org_id=org_id, target=organization)
    return config
