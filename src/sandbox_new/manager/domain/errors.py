from typing import ClassVar

__all__ = [
    "SERVER_ERROR_CODE",
    "BadRequestError",
    "ConflictError",
    "CustomLibraryInUseError",
    "CustomLibraryNameNotFoundError",
    "CustomLibraryNameTakenError",
    "CustomLibraryNotFoundError",
    "CustomLibraryNotPublishedError",
    "CustomLibraryStillBuildingError",
    "ExecutionNotFoundError",
    "NotFoundError",
    "SandboxOverloadedError",
    "SecretNotDecryptableError",
    "SystemVenvNotFoundError",
    "SystemVenvProtectedError",
    "UVBuildError",
    "UVDependencyResolutionError",
    "UVPackageNotFoundError",
    "UVVersionNotFoundError",
    "UnsupportedUploadError",
    "VenvNotFoundError",
    "WheelInUseError",
    "WheelNameMismatchError",
    "WheelNotBuiltError",
    "WheelNotFoundError",
    "WheelSourceAlreadyUploadedError",
    "WheelVersionTakenError",
]

# The code a failed venv or wheel records when what failed it is not a domain error: a
# storage outage, a bug. Nothing more specific is known about it, so nothing more
# specific can be told.
SERVER_ERROR_CODE = "server_error"


class BaseError(Exception):
    """Base class for domain errors.

    Every subclass names its own `code`: what went wrong, stable and snake_case, never
    renamed when the wording changes. The keyword arguments name what the error is
    about (ids, names, counts) and are kept in `fields`, for the log. The error's text
    is `default_message` filled with them, or the message given, and is for the log
    too: what a client is told for a code is the presentation layer's choice.

    The one exception is an error whose text is built from what the user sent
    (`message_is_for_users`): a failed build keeps that text, so the user reads which of
    their own packages or versions to fix.
    """

    code: ClassVar[str]
    default_message: str = ""
    # True only when every text the error can carry is built from the user's own input
    # -- a package name, a version specification, their own source's build output --
    # and never from an id or the sandbox's own state. The build output is not free of
    # paths: the build backend runs in a temporary directory, and the lines
    # `UVBuildError` keeps can quote paths inside it (`/tmp/tmpk3x9/pkg/README.md`).
    message_is_for_users: ClassVar[bool] = False

    def __init__(self, message: str = "", **fields: object) -> None:
        if not message and self.default_message:
            message = self.default_message.format(**fields)
        super().__init__(message)
        self.fields = fields


class NotFoundError(BaseError):
    """The addressed resource does not exist. Rendered as 404."""

    code: ClassVar[str] = "not_found"


class ConflictError(BaseError):
    """The request clashes with what is already stored. Rendered as 409."""

    code: ClassVar[str] = "conflict"


class BadRequestError(BaseError):
    """The request itself is wrong, whatever is stored. Rendered as 400.

    For what the schemas cannot check on their own: a rule that needs the stored
    state, such as an uploaded wheel belonging to a different library.
    """

    code: ClassVar[str] = "bad_request"


class VenvNotFoundError(NotFoundError):
    code: ClassVar[str] = "venv_not_found"
    default_message: str = "Venv(id={venv_id}) not found."


class SystemVenvNotFoundError(NotFoundError):
    """The key names no venv the sandbox owns, or the sandbox has not declared it yet."""

    code: ClassVar[str] = "system_venv_not_found"
    default_message: str = "System venv '{system_key}' not found."


class CustomLibraryNotFoundError(NotFoundError):
    code: ClassVar[str] = "custom_library_not_found"
    default_message: str = "CustomLibrary(id={custom_library_id}) not found."


class CustomLibraryNameNotFoundError(NotFoundError):
    """Addressed by name rather than by id: a venv names its libraries, it does not
    hold their ids."""

    code: ClassVar[str] = "custom_library_name_not_found"
    default_message: str = "Custom library '{name}' is not stored here."


class CustomLibraryNotPublishedError(BaseError):
    code: ClassVar[str] = "custom_library_not_published"
    default_message: str = (
        "Custom library '{name}' has no built version yet. Upload a wheel, or a source "
        "archive that builds into one, before a virtual environment can install it."
    )


class CustomLibraryStillBuildingError(BaseError):
    """A version the venv needs is on its way.

    Never reaches a client: the build catches it and leaves the venv waiting rather
    than failing it, because nothing is wrong and the next tick may succeed.
    """

    code: ClassVar[str] = "custom_library_still_building"
    default_message: str = "Custom library '{name}' is still being built."


class WheelNotFoundError(NotFoundError):
    code: ClassVar[str] = "wheel_not_found"
    default_message: str = "Wheel(id={wheel_id}) not found."


class CustomLibraryNameTakenError(ConflictError):
    code: ClassVar[str] = "custom_library_name_taken"
    default_message: str = "CustomLibrary(name='{name}') already exists."


class SystemVenvProtectedError(ConflictError):
    """A system venv is built by the sandbox itself and changed by no one."""

    code: ClassVar[str] = "system_venv_protected"
    default_message: str = (
        "Venv(id={venv_id}) is built by the sandbox itself and cannot be changed or removed."
    )


class WheelVersionTakenError(ConflictError):
    code: ClassVar[str] = "wheel_version_taken"
    default_message: str = (
        "CustomLibrary(id={custom_library_id}) already has version '{version}'. "
        "A version is published once; delete the existing wheel to replace it, which "
        "is only possible while no virtual environment has that version installed."
    )


class WheelSourceAlreadyUploadedError(ConflictError):
    code: ClassVar[str] = "wheel_source_already_uploaded"
    default_message: str = (
        "This exact file was already uploaded to CustomLibrary(id={custom_library_id}) "
        "as Wheel(id={wheel_id})."
    )


class CustomLibraryInUseError(ConflictError):
    code: ClassVar[str] = "custom_library_in_use"
    default_message: str = (
        "CustomLibrary(id={custom_library_id}) is used by {venv_count} virtual "
        "environment(s). Remove it from them before deleting it."
    )


class WheelInUseError(ConflictError):
    code: ClassVar[str] = "wheel_in_use"
    default_message: str = (
        "Version '{version}' of CustomLibrary(id={custom_library_id}) is installed in "
        "{venv_count} virtual environment(s). Remove it from them before deleting it."
    )


class WheelNotBuiltError(ConflictError):
    code: ClassVar[str] = "wheel_not_built"
    default_message: str = "Wheel(id={wheel_id}) has no wheel file: its status is '{status}'."


class UnsupportedUploadError(BadRequestError):
    code: ClassVar[str] = "unsupported_upload"
    default_message: str = (
        "'{filename}' is neither a wheel (.whl) nor a source archive (.tar.gz, .tgz, .zip)."
    )


class WheelNameMismatchError(BadRequestError):
    code: ClassVar[str] = "wheel_name_mismatch"
    default_message: str = (
        "CustomLibrary(id={custom_library_id}) is '{library_name}', but this is a "
        "distribution named '{wheel_name}'."
    )


class SecretNotDecryptableError(BadRequestError):
    """A submitted secret is not a value this sandbox's transport key opens.

    Names the secret only: its value, sealed or not, never goes into the message.
    """

    code: ClassVar[str] = "secret_not_decryptable"
    default_message: str = "Secret '{name}' could not be decrypted; the job was not run."


class UVBuildError(BaseError):
    code: ClassVar[str] = "build_failed"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "The environment couldn't be built."


class UVPackageNotFoundError(BaseError):
    code: ClassVar[str] = "package_not_found"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "Package '{package}' does not exist."


class UVVersionNotFoundError(BaseError):
    code: ClassVar[str] = "package_version_not_found"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "Package '{package}' has no version matching '{specification}'."


class UVDependencyResolutionError(BaseError):
    code: ClassVar[str] = "dependency_conflict"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = (
        "Package '{package}' requires versions of its dependencies "
        "that conflict with the other requested packages."
    )


class ExecutionNotFoundError(BaseError):
    code: ClassVar[str] = "execution_not_found"
    default_message: str = "Execution(id={execution_id}) not found."

    def __init__(self, execution_id: str) -> None:
        super().__init__(execution_id=execution_id)


class SandboxOverloadedError(BaseError):
    """The sandbox cannot take another execution now.

    Args:
        retry_after: Seconds the caller should wait before re-posting.
    """

    code: ClassVar[str] = "overloaded"
    default_message: str = "The sandbox is full; retry later."

    def __init__(self, *, retry_after: int) -> None:
        super().__init__()
        self.retry_after = retry_after
