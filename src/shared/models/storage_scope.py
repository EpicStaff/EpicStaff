"""Storage credentials and scope contract for session, test-run, and realtime execution."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class StorageAction(StrEnum):
    """What a run's code may do to files outside its own folders.

    LIST enumerates what is in a folder; READ reads a file's content, WRITE creates or
    overwrites a file, DELETE deletes one. Each is a flag of a machine's file access
    list (see `StorageAccessEntry`).
    """

    LIST = "list"
    READ = "read"
    WRITE = "write"
    DELETE = "delete"


class StorageAccessEntry(BaseModel):
    """What code may do to one file or folder outside its run's own folders.

    Built from the resolved file access of the machine running the code: its flow's Flow
    files at and under the rows a code slot picks, or an agent's surfaces (in a flow, only
    where its Flow files allow too). A folder entry covers everything inside it. A denied
    action is refused even where another entry allows it, such as an entry for a folder the
    file lies in.
    """

    path: str
    """The file or folder; a folder's path ends with "/".

    Org-relative, as `StorageFile.path` holds it; the credential issuer places it under
    the organization's prefix.
    """

    allowed_actions: frozenset[StorageAction]
    denied_actions: frozenset[StorageAction]

    model_config = ConfigDict(frozen=True)


class StorageCredentials(BaseModel):
    """Temporary storage service account credentials.

    Issued per session/test-run/realtime chat, one account per distinct file access of
    the machines that use it (see `StorageScopedData.storage_access_key`). Never
    persisted — ephemeral payload only.
    """

    access_key: str
    """Temporary service account access key — unique identifier for the account."""

    secret_key: str
    """Temporary service account secret key — NOT logged."""

    shared_actions: list[StorageAction] | None = None
    """Actions the account allows somewhere outside `own_paths`.

    The union of the allowed actions of the account's entries, so `epicstaff_storage`
    can refuse an operation before calling storage. The check is coarse: the storage
    policy is what enforces each path's own actions. LIST is what lets the library
    list a folder; READ alone opens files by name. None means the issuer did not
    narrow them, and the library keeps its path-only checks.
    """

    own_paths: list[str] = Field(default_factory=list)
    """The run's own folders (`sessions/<id>/`, `test-runs/...`): every action allowed."""

    model_config = ConfigDict(from_attributes=True)


class StorageScopedData(BaseModel):
    """Mixin for models that declare storage access requirements.

    Contains scope fields only — credentials are never embedded here. Scope fields
    describe what paths and org boundaries the execution is allowed to access.

    Intended for inheritance by PythonCodeData (graph node) and CodeTaskData (payload).
    """

    use_storage: bool = False
    """Whether this execution needs storage access. If true, credentials must be
    supplied via a sibling field on the containing model (e.g. CodeTaskData.storage_credentials,
    SessionData.storage_credentials_by_access_key), never embedded here.
    """

    storage_allowed_paths: list[str] | None = None
    """Paths within storage this execution is allowed to access.

    The paths of the machine's compiled file access entries that allow an action, plus
    the run's own folder. A coarse check for the in-sandbox library only: the account's
    storage policy is what enforces the entries.
    """

    storage_org_prefix: str | None = None
    """Organization prefix for storage isolation (e.g., 'org_123').

    Used to construct credential scope policy. Must be set if use_storage=True.
    """

    session_id: int | None = None
    """Session ID for audit and credential scoping. Null for test-run/realtime contexts."""

    org_id: int | None = None
    """Organization ID — required if use_storage=True."""

    storage_access_key: str | None = None
    """The key of the compiled file access of the machine that runs this code.

    Picks which of the session's temporary accounts this code runs with (see
    `SessionData.storage_credentials_by_access_key`); machines with equal file access
    share one key and one account. None for code that uses no storage.
    """

    model_config = ConfigDict(from_attributes=True)

    def drop_storage(self) -> None:
        """Make this code run without storage: only a call to storage in it then fails."""
        self.use_storage = False
        self.storage_allowed_paths = None
        self.storage_org_prefix = None
        self.storage_access_key = None
