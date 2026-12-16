from utils.exceptions import CustomAPIExeption


class SpendUnavailableError(CustomAPIExeption):
    """The live spend in Redis could not be read or written."""

    status_code = 503
    default_code = "spend_unavailable"
    default_detail = "The organization's spend cannot be read right now. Try again shortly."
