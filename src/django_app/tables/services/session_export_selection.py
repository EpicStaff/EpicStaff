"""Choosing the sessions a filtered session export carries."""

from datetime import date, datetime

from django.db.models import QuerySet
from django.http import QueryDict
from rest_framework.exceptions import NotFound
from tables.exceptions import TooManySessionsToExportError
from tables.filters import SessionFilter
from tables.models import Graph, Session

# Export-serializer keys that `SessionFilter`'s `CharInFilter` reads as comma-separated.
_MULTI_VALUE_KEYS = frozenset({"graph_name", "trigger_type", "status"})


def select_sessions_to_export(
    org_id: int, filters: dict, *, limit: int, _flows: QuerySet | None = None
) -> list[int]:
    """Return the ids of the top-level sessions of `org_id` that match `filters`.

    Args:
        filters: The validated filters of `SessionExportAllSerializer`; none at all
            selects every visible top-level session of the organization.
        limit: Most sessions one export may carry.
        _flows: The flows whose sessions may be selected; every flow of `org_id` when
            None. A `graph_id` outside them is not found, like one of another org.

    Raises:
        NotFound: `graph_id` is no flow of `org_id` (or of `_flows`), or no session matches.
        TooManySessionsToExportError: More than `limit` sessions match.
    """
    flows = Graph.objects.filter(org_id=org_id)
    if _flows is not None:
        flows = flows.filter(pk__in=_flows.values("pk"))
    if "graph_id" in filters and not flows.filter(id=filters["graph_id"]).exists():
        raise NotFound(f"Graph {filters['graph_id']} not found")

    base_qs = Session.objects.visible_in_org(org_id).filter(parent_session_id=None)
    if _flows is not None:
        base_qs = base_qs.filter(graph__in=flows.values("pk"))

    query = QueryDict(mutable=True)
    for key, value in filters.items():
        if key in _MULTI_VALUE_KEYS:
            # CharInFilter splits on comma — same wire format the list query uses.
            query[key] = ",".join(str(item) for item in value)
        elif isinstance(value, bool):
            query[key] = "true" if value else "false"
        elif isinstance(value, (datetime, date)):
            query[key] = value.isoformat()
        else:
            query[key] = str(value)

    filtered = SessionFilter(data=query, queryset=base_qs, request=None).qs

    # One past the limit tells "too many" apart without counting every match.
    session_ids = list(filtered.order_by("id").values_list("id", flat=True)[: limit + 1])
    if not session_ids:
        raise NotFound("No sessions match the given filters")
    if len(session_ids) > limit:
        raise TooManySessionsToExportError(limit)
    return session_ids
