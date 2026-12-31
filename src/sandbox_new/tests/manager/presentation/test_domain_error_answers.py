"""What a client is told for each domain error, and what the log keeps.

The django gateway hands a 4xx envelope from here on to the browser and to API clients
unchanged, so each refusal must carry its own stable code and a text naming no id or
internal name -- while the log still names them, or support cannot tell which row was
meant. Each error is raised from a bare route, so the cases pin the handlers' contract
rather than any one controller's path to it.
"""

from collections.abc import Callable
from typing import NamedTuple

import pytest
from foundation.utils.litestar import error_handler
from litestar import get, status_codes
from litestar.testing import create_test_client
from loguru import logger

import manager.bootstrap  # noqa: F401  registers the error handlers
from manager.application import intake
from manager.application.ports import errors as port_errors
from manager.domain import errors

# Values no fixed text could contain by chance: if one shows up in the answer, the
# error's own fields leaked into it.
ID = 4711
OTHER_ID = 4712
NAME = "acme-private-lib"


class Case(NamedTuple):
    build: Callable[[], errors.BaseError]
    status: int
    code: str
    fields: dict


CASES = [
    Case(lambda: errors.VenvNotFoundError(venv_id=ID), 404, "venv_not_found", {"venv_id": ID}),
    Case(
        lambda: errors.SystemVenvNotFoundError(system_key=NAME),
        404,
        "system_venv_not_found",
        {"system_key": NAME},
    ),
    Case(
        lambda: errors.CustomLibraryNotFoundError(custom_library_id=ID),
        404,
        "custom_library_not_found",
        {"custom_library_id": ID},
    ),
    Case(
        lambda: errors.CustomLibraryNameNotFoundError(name=NAME),
        404,
        "custom_library_name_not_found",
        {"name": NAME},
    ),
    Case(lambda: errors.WheelNotFoundError(wheel_id=ID), 404, "wheel_not_found", {"wheel_id": ID}),
    Case(
        lambda: errors.ExecutionNotFoundError(f"exec-{ID}"),
        404,
        "execution_not_found",
        {"execution_id": f"exec-{ID}"},
    ),
    Case(
        lambda: errors.CustomLibraryNameTakenError(name=NAME),
        409,
        "custom_library_name_taken",
        {"name": NAME},
    ),
    Case(
        lambda: errors.SystemVenvProtectedError(venv_id=ID),
        409,
        "system_venv_protected",
        {"venv_id": ID},
    ),
    Case(
        lambda: errors.WheelVersionTakenError(custom_library_id=ID, version="9.8.7"),
        409,
        "wheel_version_taken",
        {"custom_library_id": ID, "version": "9.8.7"},
    ),
    Case(
        lambda: errors.WheelSourceAlreadyUploadedError(custom_library_id=ID, wheel_id=OTHER_ID),
        409,
        "wheel_source_already_uploaded",
        {"custom_library_id": ID, "wheel_id": OTHER_ID},
    ),
    Case(
        lambda: errors.CustomLibraryInUseError(
            custom_library_id=ID, library_name=NAME, venv_names="acme-private-env"
        ),
        409,
        "custom_library_in_use",
        {"custom_library_id": ID, "library_name": NAME, "venv_names": "acme-private-env"},
    ),
    Case(
        lambda: errors.WheelInUseError(custom_library_id=ID, version="9.8.7", venv_count=OTHER_ID),
        409,
        "wheel_in_use",
        {"custom_library_id": ID, "version": "9.8.7", "venv_count": OTHER_ID},
    ),
    Case(
        lambda: errors.WheelNotBuiltError(wheel_id=ID, status="processing"),
        409,
        "wheel_not_built",
        {"wheel_id": ID, "status": "processing"},
    ),
    Case(
        lambda: errors.WheelFileMissingError(wheel_id=ID, key=f"{OTHER_ID}/{ID}/wheel/{NAME}.whl"),
        409,
        "wheel_file_missing",
        {"wheel_id": ID, "key": f"{OTHER_ID}/{ID}/wheel/{NAME}.whl"},
    ),
    Case(
        lambda: errors.UnsupportedUploadError(filename=f"{NAME}.bin"),
        400,
        "unsupported_upload",
        {"filename": f"{NAME}.bin"},
    ),
    Case(
        lambda: errors.WheelNameMismatchError(
            custom_library_id=ID, library_name=NAME, wheel_name="acme-other-lib"
        ),
        400,
        "wheel_name_mismatch",
        {"custom_library_id": ID, "library_name": NAME, "wheel_name": "acme-other-lib"},
    ),
    Case(
        lambda: errors.SecretNotDecryptableError(name="ACME_PRIVATE_KEY"),
        400,
        "secret_not_decryptable",
        {"name": "ACME_PRIVATE_KEY"},
    ),
]


def refusal_of(error: errors.BaseError):
    """Raise `error` from a bare route and return the response and the INFO+ log records."""

    @get("/refuse")
    async def refuse() -> None:
        raise error

    records: list = []
    sink_id = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        with create_test_client(
            route_handlers=[refuse], exception_handlers=error_handler.get_handlers()
        ) as client:
            response = client.get("/refuse")
    finally:
        logger.remove(sink_id)
    return response, records


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.code)
def test_a_refusal_has_its_own_code_and_a_fixed_text_while_the_log_keeps_the_errors_fields(case):
    response, records = refusal_of(case.build())

    assert response.status_code == case.status
    body = response.json()
    assert body["type"] == "client_error"
    [error] = body["errors"]
    assert error["code"] == case.code
    assert error["detail"]
    for value in case.fields.values():
        assert str(value) not in response.text
    [record] = [record for record in records if "refused with" in record["message"]]
    assert record["level"].name == "INFO"
    assert case.code in record["message"]
    assert {name: record["extra"][name] for name in case.fields} == case.fields
    # The error's own text, ids included, is what the log line quotes.
    for value in case.fields.values():
        assert str(value) in record["message"]


def subclasses(base: type) -> set[type]:
    """Every class under `base` that this service itself defines, in any of its modules.

    Matched by package rather than by a list of modules, so an error class declared in a
    new module is checked without anyone remembering to add it here.
    """
    found = set()
    for subclass in base.__subclasses__():
        if subclass.__module__.startswith("manager."):
            found |= {subclass} | subclasses(subclass)
    return found


SERVICE_ERRORS = sorted(subclasses(errors.BaseError), key=lambda error_class: error_class.__name__)


def test_no_two_error_classes_share_a_code():
    codes = [error_class.code for error_class in SERVICE_ERRORS]

    assert len(codes) == len(set(codes))


def test_every_domain_error_a_handler_answers_has_a_case_here():
    """A new error class under a handled base must get its own case, and with it a text."""
    answered = (
        subclasses(errors.NotFoundError)
        | subclasses(errors.ConflictError)
        | subclasses(errors.BadRequestError)
        | {errors.ExecutionNotFoundError}
    )

    assert answered == {type(case.build()) for case in CASES}


def test_an_overloaded_sandbox_answers_503_with_retry_after_and_a_fixed_text():
    response, _ = refusal_of(intake.SandboxOverloadedError(retry_after=17))

    assert response.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers["Retry-After"] == "17"
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == ("overloaded", "The sandbox is full; retry later.")


def test_only_the_build_failures_keep_their_own_words_for_the_user():
    """A failed build shows these errors' text as it is: each one must name nothing but
    the user's own input. Adding a class here is a decision, not a side effect."""
    kept = {error_class for error_class in SERVICE_ERRORS if error_class.message_is_for_users}

    assert kept == {
        port_errors.EnvironmentBuildError,
        port_errors.PackageNotFoundError,
        port_errors.PackageVersionNotFoundError,
        port_errors.DependencyConflictError,
    }
