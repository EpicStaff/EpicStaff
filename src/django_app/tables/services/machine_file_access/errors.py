from storage_credentials.exceptions import TemporaryPolicyTooLargeError


class MachineFileAccessTooLargeError(TemporaryPolicyTooLargeError):
    """A file access list, or the credential combining several, is over the storage backend's size limit.

    Raised when a list is saved, and when a run starts whose credential combines lists
    that each fit.
    """

    default_detail = "Too many single files — grant their folder instead"
