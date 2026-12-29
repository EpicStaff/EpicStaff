from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class NodeRef:
    """Reference to a node, either by real DB id or by temp_id."""

    is_temp: bool
    value: str | int


@dataclass(frozen=True, slots=True)
class ParsedNodeRef:
    """Result of parsing a node reference from payload data."""

    error: str | None = None
    ref: NodeRef | None = None


@dataclass(slots=True)
class BuildSaveableResult:
    """Result of building a saveable from validated data."""

    # The item's problems: a DRF detail dict, or a list of messages and detail dicts.
    error: dict | list | None = None
    inner_saveable: Any = None
    deferred_saveable: Any = None
    # Client-sent uuid of a node being created; None on update or when omitted.
    created_uuid: UUID | None = None


@dataclass(slots=True)
class NodeListValidationResult:
    """Result of validating all items in one node list."""

    # (payload index, problems) of each item that failed.
    errors: list[tuple[int, Any]] = field(default_factory=list)
    node_saveables: list = field(default_factory=list)
    deferred_saveables: list = field(default_factory=list)
    # (payload index, uuid) of each node being created with a client-sent uuid.
    created_uuids: list[tuple[int, UUID]] = field(default_factory=list)
    # Real (non-temp) routing target ids, keyed by the index of the item that references them,
    # then by the route field holding them (None: the item as a whole, a decision table).
    real_routing_node_ids_by_index: dict[int, dict[str | None, set[int]]] = field(
        default_factory=dict
    )


@dataclass(frozen=True, slots=True)
class EdgeItemEnds:
    """Both ends of a valid edge item; `edge_id` is None for an edge being created."""

    index: int
    start_ref: NodeRef
    end_ref: NodeRef
    edge_id: int | None


@dataclass(slots=True)
class EdgeListValidationResult:
    """Result of validating all items in an edge list."""

    # (payload index, problems) of each edge that failed.
    errors: list[tuple[int, Any]] = field(default_factory=list)
    saveables: list = field(default_factory=list)
    real_node_ids: set[int] = field(default_factory=set)
    # Every item that passed validation, in payload order.
    valid_item_ends: list[EdgeItemEnds] = field(default_factory=list)
    # (start node id, end node id) of each stored edge of the graph, keyed by edge id.
    stored_pairs_by_id: dict[int, tuple[int, int]] = field(default_factory=dict)
