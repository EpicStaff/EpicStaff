"""Errors the package-manager port (`AbstractUVProvider`) raises.

Declared with the port, not in the domain: they report what building an environment
or a wheel ran into, which is the port's operation, not a domain rule. An adapter
turns its tool's failures into these. They are still `BaseError`s, so a failed venv or
wheel records their `code` and keeps their text like any domain error's.
"""

from typing import ClassVar

from manager.domain.errors import BaseError

__all__ = [
    "DependencyConflictError",
    "EnvironmentBuildError",
    "PackageNotFoundError",
    "PackageVersionNotFoundError",
    "VenvBuildTimeoutError",
]


class EnvironmentBuildError(BaseError):
    code: ClassVar[str] = "build_failed"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "The environment couldn't be built."


class VenvBuildTimeoutError(BaseError):
    code: ClassVar[str] = "build_timeout"
    # A fixed text with nothing of the sandbox's own in it, so the user may read it.
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "Library installation took longer than the server allows."


class PackageNotFoundError(BaseError):
    code: ClassVar[str] = "package_not_found"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "Package '{package}' does not exist."


class PackageVersionNotFoundError(BaseError):
    code: ClassVar[str] = "package_version_not_found"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = "Package '{package}' has no version matching '{specification}'."


class DependencyConflictError(BaseError):
    code: ClassVar[str] = "dependency_conflict"
    message_is_for_users: ClassVar[bool] = True
    default_message: str = (
        "Package '{package}' requires versions of its dependencies "
        "that conflict with the other requested packages."
    )
