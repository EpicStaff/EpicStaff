from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from storage_credentials.exceptions import TemporaryPolicyTooLargeError


class MachineFileAccessTooLargeError(TemporaryPolicyTooLargeError):
    """A file access list, or the credential combining several, is over the storage backend's size limit.

    Raised when a list is saved, and when a run starts whose credential combines lists
    that each fit.
    """

    default_detail = "Too many single files — grant their folder instead"


class MachineFileAccessDeniedError(EntityPermissionDeniedError):
    """A save would hand a machine a file action the saver does not hold (403).

    The body is every refusal's: `denied_entities` names the files and folders the saver
    can view, and `hidden_denied_count` counts the others, the items inside a folder
    that lack the action included.
    """
