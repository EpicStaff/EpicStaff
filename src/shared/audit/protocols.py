from collections.abc import Iterator
from typing import Any, Protocol, Self, TypeVar


class AuditEventLike(Protocol):
    """
    Structural contract any audit-domain event must satisfy to flow through
    this shared plumbing - a stable `id` (the dedup key every AuditClient/
    repository relies on) plus pydantic's model_dump, model_copy and field
    iteration (see surrogates.without_lone_surrogates). SessionAuditEvent
    satisfies this today; a future UserActionEvent does too, without either
    needing to inherit from a shared base model.
    """

    id: str

    def model_dump(self, *, mode: str = ...) -> dict[str, Any]: ...

    def model_copy(self, *, update: dict[str, Any] | None = ...) -> Self: ...

    def __iter__(self) -> Iterator[tuple[str, Any]]: ...


T = TypeVar("T", bound=AuditEventLike)
