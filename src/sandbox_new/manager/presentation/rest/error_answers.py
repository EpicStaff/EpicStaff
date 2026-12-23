"""What a client reads for each error code of this service.

Chosen here, at the boundary, and nowhere else: a fixed text per code that names no id
or internal name. Two places answer with it -- a refused request (the handlers in
`manager.bootstrap.error_handlers`) and a venv or wheel whose build failed (its `error`
in the REST schemas) -- so a code reads the same wherever a client meets it. The
error's own text and fields stay in the log.
"""

from foundation.schemas import ErrorDetailSchema

from manager.application.intake import SandboxOverloadedError
from manager.application.ports import errors as port_errors
from manager.domain import errors

__all__ = ["failure_text", "public_error"]

# Read for a failure that is none of this service's errors, and for a stored code nothing here knows
# (one written by a newer release, or renamed since).
_SERVER_FAILURE_TEXT = "The build failed because of a server error."

# The text a client reads for each code.
_ANSWERS: dict[str, str] = {
    errors.VenvNotFoundError.code: "The virtual environment wasn't found.",
    errors.SystemVenvNotFoundError.code: "The system virtual environment wasn't found.",
    errors.CustomLibraryNotFoundError.code: "The custom library wasn't found.",
    errors.CustomLibraryNameNotFoundError.code: (
        "A custom library the virtual environment names isn't stored in the sandbox."
    ),
    errors.CustomLibraryNotPublishedError.code: (
        "A custom library the virtual environment names has no built version yet."
    ),
    errors.WheelNotFoundError.code: "The wheel wasn't found.",
    errors.ExecutionNotFoundError.code: "The execution wasn't found.",
    errors.CustomLibraryNameTakenError.code: "A custom library with this name already exists.",
    errors.SystemVenvProtectedError.code: (
        "This virtual environment is built by the sandbox itself and can't be changed or removed."
    ),
    errors.WheelVersionTakenError.code: "The custom library already has this version.",
    errors.WheelSourceAlreadyUploadedError.code: (
        "This exact file was already uploaded to the custom library."
    ),
    errors.CustomLibraryInUseError.code: (
        "The custom library is used by a virtual environment, so it can't be deleted."
    ),
    errors.WheelInUseError.code: (
        "This version of the custom library is installed in a virtual environment, so it "
        "can't be deleted."
    ),
    errors.WheelNotBuiltError.code: (
        "This version has no wheel file: it is still being built, or its build failed."
    ),
    errors.WheelFileMissingError.code: (
        "This version's wheel file is missing from storage, so it can't be downloaded."
    ),
    errors.UnsupportedUploadError.code: (
        "The file isn't a valid wheel (.whl) or source archive (.tar.gz, .tgz, .zip)."
    ),
    errors.WheelNameMismatchError.code: (
        "This wheel is a different distribution from the one the custom library holds."
    ),
    # For a build failure whose own text was not kept: the generic one stored by earlier
    # releases, which the data migration drops.
    port_errors.EnvironmentBuildError.code: "The environment couldn't be built.",
    errors.SecretNotDecryptableError.code: (
        "A secret couldn't be decrypted, so the code wasn't run."
    ),
    SandboxOverloadedError.code: "The sandbox is full; retry later.",
}


def public_error(error: errors.BaseError) -> ErrorDetailSchema:
    """What a client is told for a request refused with `error`."""
    return ErrorDetailSchema(code=type(error).code, detail=_ANSWERS[type(error).code])


def failure_text(code: str | None, kept_text: str | None) -> str | None:
    """What a client reads for a failed venv or wheel.

    Args:
        code: What the failure recorded; None when nothing failed.
        kept_text: The failure's own words, stored only when they are built from the
            user's input (see `BaseError.message_is_for_users`), and then shown as they
            are: they say which of the user's packages or versions to fix.

    Returns:
        The kept text when there is one, otherwise the fixed text for the code, and the
        generic one for a code nothing here knows. None when nothing failed.
    """
    if code is None:
        return None
    if kept_text is not None:
        return kept_text
    return _ANSWERS.get(code, _SERVER_FAILURE_TEXT)
