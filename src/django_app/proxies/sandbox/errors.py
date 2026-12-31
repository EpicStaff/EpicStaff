"""Errors the sandbox gateway answers with.

Failures of the proxied resource itself, as opposed to the transport errors
`foundation.transport.http` raises for the upstream call. Each one carries the
status the gateway renders it as.
"""

from utils.exceptions import CustomAPIExeption

__all__ = [
    "CustomLibraryInUseError",
    "FailedVenvCannotBeDefaultError",
    "UnknownCustomLibraryError",
    "VenvInRecycleBinError",
    "VenvInUseError",
    "VenvNameTakenError",
]


class UnknownCustomLibraryError(CustomAPIExeption):
    """Raised when a venv names a stored library the organization does not have.

    Worded as unknown rather than forbidden on purpose: a library of another
    organization and a library that was never created have to read the same, or
    the refusal says which private package names exist.
    """

    status_code = 400
    default_detail = "This organization has no custom library by that name."
    default_code = "unknown_custom_library"


class VenvInUseError(CustomAPIExeption):
    """Raised when a virtual environment still has Python code pointing at it.

    409, not 400: the request is well formed, the resource is just not in a state
    that allows deleting it.
    """

    status_code = 409
    default_detail = "This virtual environment is still in use."
    default_code = "venv_in_use"


class VenvNameTakenError(CustomAPIExeption):
    """Raised when the organization already has a virtual environment of that name.

    Checked here rather than in the sandbox: the sandbox knows no organizations, and a
    name is unique only within one of them.
    """

    status_code = 400
    default_detail = "This organization already has a virtual environment with that name."
    default_code = "venv_name_taken"


class CustomLibraryInUseError(CustomAPIExeption):
    """Raised when a live virtual environment still installs a custom library being deleted."""

    status_code = 409
    default_detail = "This custom library is still installed by a virtual environment."
    default_code = "custom_library_in_use"


class VenvInRecycleBinError(CustomAPIExeption):
    """Raised when a restore would bring back Python code whose venv is in the recycle bin.

    Nothing live may point at a binned venv, so the venv comes back first.
    """

    status_code = 409
    default_detail = "Restore the virtual environment first."
    default_code = "venv_in_recycle_bin"


class FailedVenvCannotBeDefaultError(CustomAPIExeption):
    """Raised when a virtual environment whose build failed is made the organization's default.

    409, not 400: the request is well formed, only the venv's state forbids it. A failed
    build gives code nothing to run in.
    """

    status_code = 409
    default_detail = "A virtual environment whose build failed cannot be the default."
    default_code = "venv_build_failed"
