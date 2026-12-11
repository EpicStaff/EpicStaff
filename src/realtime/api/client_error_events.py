"""Wording of the error events the browser conversation socket sends.

Raw exception text may carry credentials or internal details, so it is only logged;
the client gets one of these fixed sentences.
"""

from application.client_error import ClientErrorCode

_CLIENT_ERROR_MESSAGES: dict[ClientErrorCode, str] = {
    ClientErrorCode.INVALID_JSON: "Invalid JSON format",
    ClientErrorCode.MESSAGE_PROCESSING_FAILED: "The message couldn't be processed.",
}


def client_error_event(code: ClientErrorCode) -> dict[str, str]:
    """Return the websocket event that tells the browser client which failure happened."""
    return {"type": "error", "message": _CLIENT_ERROR_MESSAGES[code]}
