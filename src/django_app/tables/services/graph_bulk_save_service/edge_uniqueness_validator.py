from collections import Counter

from django.db import IntegrityError
from tables.services.graph_bulk_save_service.data_types import EdgeListValidationResult, NodeRef
from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY

EDGE_UNIQUE_CONSTRAINT_NAME = "unique_graph_edge"

DUPLICATE_EDGE_MESSAGE = (
    "This edge has the same start and end node as another edge in the request. "
    "A flow holds one edge per pair of nodes."
)
EXISTING_EDGE_MESSAGE = (
    "This flow already has an edge with this start and end node. "
    "A flow holds one edge per pair of nodes."
)
EDGE_PAIR_CONFLICT_MESSAGE = (
    "These edges would give two edges of the flow the same start and end node. "
    "A flow holds one edge per pair of nodes."
)


class EdgeUniquenessValidator:
    """
    Checks that a bulk save leaves the graph with one edge per (start, end) node pair.

    The database enforces it too, but only as an IntegrityError at write time, and the
    edge serializer cannot (its unique validator is dropped because an end may be a
    temp id). Ends are compared as the nodes they finally are: a temp id of a payload
    node that also carries its real id counts as that id.
    """

    def find_errors(
        self,
        edge_result: EdgeListValidationResult,
        validated_input: dict,
        deleted_edge_ids: set[int],
    ) -> list[tuple[int, str]]:
        """Return `(payload index, message)` for each edge item that repeats a pair.

        An item is reported when another item has the same pair (every item of that
        pair is reported) or when a stored edge that this request neither deletes nor
        updates has it. Items that failed validation are not looked at.

        Args:
            validated_input: The save payload, to learn which temp ids name a real node.
            deleted_edge_ids: Edges the request deletes; deletions are written first.
        """
        real_ids_by_temp_id = self._real_ids_by_temp_id(validated_input)
        pair_by_index = {
            ends.index: (
                self._final_end(ends.start_ref, real_ids_by_temp_id),
                self._final_end(ends.end_ref, real_ids_by_temp_id),
            )
            for ends in edge_result.valid_item_ends
        }
        occurrences = Counter(pair_by_index.values())

        # An updated edge may move away from its stored pair, so its old pair is free.
        updated_edge_ids = {
            ends.edge_id for ends in edge_result.valid_item_ends if ends.edge_id is not None
        }
        kept_stored_pairs = {
            pair
            for edge_id, pair in edge_result.stored_pairs_by_id.items()
            if edge_id not in deleted_edge_ids and edge_id not in updated_edge_ids
        }

        errors: list[tuple[int, str]] = []
        for index, pair in pair_by_index.items():
            if occurrences[pair] > 1:
                errors.append((index, DUPLICATE_EDGE_MESSAGE))
            elif pair in kept_stored_pairs:
                errors.append((index, EXISTING_EDGE_MESSAGE))
        return errors

    @staticmethod
    def is_edge_pair_conflict(error: IntegrityError) -> bool:
        """Return True when the error is a violation of the per-graph edge pair constraint."""
        diagnostics = getattr(error.__cause__, "diag", None)
        return getattr(diagnostics, "constraint_name", None) == EDGE_UNIQUE_CONSTRAINT_NAME

    @staticmethod
    def _real_ids_by_temp_id(validated_input: dict) -> dict[str, int]:
        return {
            str(item["temp_id"]): item["id"]
            for config in NODE_TYPE_REGISTRY
            for item in validated_input.get(config.list_key, [])
            if item.get("temp_id") is not None and item.get("id") is not None
        }

    @staticmethod
    def _final_end(ref: NodeRef, real_ids_by_temp_id: dict[str, int]) -> int | str:
        """Return the node id of an end, or its temp id when that node is created by this save."""
        if ref.is_temp:
            return real_ids_by_temp_id.get(str(ref.value), str(ref.value))
        return ref.value
