"""Handlers for this service's own errors, and the one place they meet HTTP.

The status each error class is answered with is chosen here and nowhere else:

- `NotFoundError` and `ExecutionNotFoundError`: 404, the addressed resource is missing.
- `ConflictError`: 409, the request conflicts with what is stored.
- `BadRequestError`: 400, the request itself is invalid.
- `SandboxOverloadedError`: 503 with `Retry-After`, the sandbox is full for now.

The build errors in `manager.application.ports.errors` have no handler: they are never
raised as a request error, but recorded on the failed venv or wheel.

The HTTP boundary decides what a client is told. The code is the error class's own
(the `code` on each error class); the text for it is a fixed `detail`
that names no id or internal name, chosen in `manager.presentation.rest.error_answers`
so a failed venv or wheel reads the same. The error's own text and fields --
the ids, names and counts it is about -- go to the log only. The django gateway hands a
4xx envelope from here to the browser and to API clients as it is, so nothing in it may
be meant for an operator.
"""

from foundation.schemas import ErrorResponseSchema
from foundation.utils.litestar import error_handler
from litestar import Request, Response, status_codes
from loguru import logger

from manager.application.intake import SandboxOverloadedError
from manager.domain import errors
from manager.presentation.rest.error_answers import public_error


def _refuse(request: Request, error: errors.BaseError, status_code: int) -> Response:
    public = public_error(error)
    # INFO, not WARNING: the caller's request was refused, nothing in the service failed.
    logger.bind(**error.fields).info(
        "{} {} refused with {} {}: {}",
        request.method,
        request.url.path,
        status_code,
        public.code,
        error,
    )
    return error_handler.create_response(status_code=status_code, errors=[public])


# Registered on the base classes: Litestar resolves a handler by walking the raised
# exception's MRO, so every domain error under them is covered. `ExecutionNotFoundError`
# is named too -- it stands on its own rather than under `NotFoundError`.
@error_handler.registry(errors.NotFoundError, errors.ExecutionNotFoundError)
def handle_not_found_error(
    request: Request, error: errors.NotFoundError | errors.ExecutionNotFoundError
) -> Response:
    return _refuse(request, error, status_codes.HTTP_404_NOT_FOUND)


@error_handler.registry(errors.ConflictError)
def handle_conflict_error(request: Request, error: errors.ConflictError) -> Response:
    return _refuse(request, error, status_codes.HTTP_409_CONFLICT)


@error_handler.registry(errors.BadRequestError)
def handle_bad_request_error(request: Request, error: errors.BadRequestError) -> Response:
    return _refuse(request, error, status_codes.HTTP_400_BAD_REQUEST)


@error_handler.registry(SandboxOverloadedError)
def handle_overloaded_error(request: Request, error: SandboxOverloadedError) -> Response:
    # Not logged here: the intake gate already logs every refusal as a BENCH checkpoint.
    # Built directly rather than through `create_response`, which takes no headers;
    # the envelope is the same one it produces.
    return Response(
        content=ErrorResponseSchema.for_status(
            status_codes.HTTP_503_SERVICE_UNAVAILABLE, [public_error(error)]
        ),
        status_code=status_codes.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": str(error.retry_after)},
    )
