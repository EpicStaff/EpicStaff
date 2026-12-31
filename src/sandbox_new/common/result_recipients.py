"""The services the sandbox publishes execution results to.

A producer names itself on submission; the manager publishes the result to that
service's own channel, whose name it derives from its own ``CODE_RESULT_CHANNEL``.
The values mirror the producers' ``CodeResultRecipient``
(src/shared/models/sandbox_execution.py): a value the sandbox does not know is refused
at intake.

Its own module rather than ``common.contracts`` for the same reason as
``common.failure_codes``: domain models on both sides carry it.
"""

from enum import StrEnum

__all__ = ["ResultRecipient"]


class ResultRecipient(StrEnum):
    CREW = "crew"
    AGENT = "agent"
    REALTIME = "realtime"
    DJANGO = "django"
