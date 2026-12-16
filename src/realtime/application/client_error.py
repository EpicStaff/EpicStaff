from enum import StrEnum


class ClientErrorCode(StrEnum):
    """Failures a browser conversation reports to its client.

    A code names what failed and carries no wording.
    """

    INVALID_JSON = "invalid_json"
    MESSAGE_PROCESSING_FAILED = "message_processing_failed"
