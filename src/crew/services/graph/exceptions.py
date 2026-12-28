from src.shared.flow_templates import RefusedPlaceholderError

# Codes of the error item a session streams on an error card or stores in its status. They
# are a contract with every reader of a session's errors: never rename one, add a new one.
NODE_FAILED_CODE = "node_failed"
SUBFLOW_FAILED_CODE = "subflow_failed"
FLOW_FAILED_CODE = "flow_failed"


class PublicError(Exception):
    """A failure whose message is written for the user and carries nothing internal.

    A node's error card shows the message as `detail` under `code`, instead of the fixed
    `Node "<name>" failed.`. Every subclass sets its own stable `code`. A failure whose
    text can hold internals (hosts, paths, provider replies) must not be one of these: it
    is logged, and the card gets the fixed fact.

    Args:
        code: Overrides the class's `code` for this instance, when another service named
            the failure itself (the code of a sandbox platform failure).
    """

    code: str

    def __init__(self, *args: object, code: str | None = None) -> None:
        super().__init__(*args)
        if code is not None:
            self.code = code


class ReturnCodeError(PublicError):
    """The user's code failed; the message is its own stderr, shown as written."""

    code = "python_code_failed"


class SandboxRunError(PublicError):
    """The sandbox couldn't run the code, or the run broke for a reason that isn't the code.

    Raised with the code and detail of the result's `error`, so the card names the platform
    failure (e.g. `isolation_unavailable`) instead of blaming the user's code.
    """

    code = "sandbox_failed"


class KnowledgeSearchError(PublicError):
    code = "knowledge_search_failed"


class KeyValueNodeError(PublicError):
    code = "key_value_failed"


class NodeConfigurationError(PublicError):
    """A node can't run with the settings the flow author gave it.

    The message names only the node and the missing or wrong setting, so it is safe to
    show to the user.
    """

    code = "node_not_configured"


class InvalidStatePathError(PublicError):
    """A flow state path the flow author wrote cannot be read or written.

    The message names only the author's own path, so it is safe to show to the user.
    """

    code = "invalid_state_path"


class RefusedTemplatePlaceholderError(PublicError):
    """A node's template holds a placeholder that is never allowed.

    Crew's form of the shared `RefusedPlaceholderError`, raised from it with the same text
    and code.
    """

    code = RefusedPlaceholderError.code


class SessionPauseError(Exception):
    """A session can't pause, or can't resume from its checkpoint.

    `reason` is safe to show and goes to `Session.status_data.reason` of the `error` status.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class StopSession(Exception):  # noqa: N818
    def __init__(self, *args, status: str | None = None, reason: str | None = None):
        self.status = status
        # Optional human-readable reason surfaced via Session.status_data.
        # None for the existing manual-stop/timeout paths, so their
        # behavior is unchanged.
        self.reason = reason

        super().__init__(*args)
