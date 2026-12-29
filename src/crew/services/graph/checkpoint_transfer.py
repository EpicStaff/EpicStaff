"""Move a paused session's LangGraph checkpoint out of crew and back in.

Format `langgraph-jsonplus/1` (`CHECKPOINT_FORMAT`): the base64 of LangGraph's
`JsonPlusSerializer` msgpack bytes of `{"checkpoint", "metadata", "pending_writes"}`, the
latest checkpoint of the root namespace as `InMemorySaver.get_tuple` returns it, with
`pending_writes` as `[task_id, channel, value]` lists. The pickle fallback is never used.
"""

import base64
import binascii
from importlib.metadata import version

import ormsgpack
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from src.shared.models import CHECKPOINT_FORMAT

LANGGRAPH_VERSION = version("langgraph")

_ROOT_NAMESPACE = ""
_SERIALIZED_TYPE = "msgpack"
_EXPORT_SERIALIZER = JsonPlusSerializer(pickle_fallback=False)
# Loads only LangGraph's safe types: a checkpoint is data, it must never import or call code.
# Any other object comes back as its plain value, so the flow variables arrive as plain dicts.
_LOAD_SERIALIZER = JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=None)


class CheckpointLoadError(Exception):
    """The checkpoint is in an unknown format or can't be loaded."""


def session_thread_config(session_id: int) -> dict:
    """The LangGraph config of a session's thread: one thread per session, root namespace."""
    return {"configurable": {"thread_id": str(session_id), "checkpoint_ns": _ROOT_NAMESPACE}}


def export_checkpoint(checkpointer: BaseCheckpointSaver, session_id: int) -> str:
    """Return the session's latest checkpoint in `CHECKPOINT_FORMAT`.

    Raises:
        ormsgpack.MsgpackEncodeError: The state holds a value LangGraph can't serialize.
    """
    saved = checkpointer.get_tuple(session_thread_config(session_id))
    if saved is None:
        raise LookupError(f"Session {session_id} has no checkpoint")
    document = {
        "checkpoint": saved.checkpoint,
        "metadata": saved.metadata,
        "pending_writes": [list(write) for write in saved.pending_writes or ()],
    }
    serialized_type, data = _EXPORT_SERIALIZER.dumps_typed(document)
    if serialized_type != _SERIALIZED_TYPE:
        raise TypeError(f"Checkpoint serialized as {serialized_type}, not {_SERIALIZED_TYPE}")
    return base64.b64encode(data).decode("ascii")


def load_checkpoint(encoded: str, checkpoint_format: str, session_id: int) -> InMemorySaver:
    """Return a fresh `InMemorySaver` holding the exported checkpoint as the session's thread.

    Raises:
        CheckpointLoadError: Unknown `checkpoint_format`, or the data does not load.
    """
    if checkpoint_format != CHECKPOINT_FORMAT:
        raise CheckpointLoadError(f"Unknown checkpoint format {checkpoint_format!r}")
    try:
        document = _LOAD_SERIALIZER.loads_typed(
            (_SERIALIZED_TYPE, base64.b64decode(encoded, validate=True))
        )
        checkpoint = document["checkpoint"]
        checkpointer = InMemorySaver()
        config = checkpointer.put(
            session_thread_config(session_id),
            checkpoint,
            document["metadata"],
            checkpoint["channel_versions"],
        )
        # One call per task, in the saved order: the saver numbers a task's writes by position.
        writes_by_task: dict[str, list[tuple[str, object]]] = {}
        for task_id, channel, value in document["pending_writes"]:
            writes_by_task.setdefault(task_id, []).append((channel, value))
        for task_id, writes in writes_by_task.items():
            checkpointer.put_writes(config, writes, task_id)
    except (
        binascii.Error,
        ormsgpack.MsgpackDecodeError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        raise CheckpointLoadError("The checkpoint does not load") from error
    return checkpointer
