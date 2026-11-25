from django.db import models


class PluginState(models.TextChoices):
    UPLOADED = "uploaded"
    PROVISIONING = "provisioning"
    RUNNING = "running"
    FAILED = "failed"
    MAINTENANCE = "maintenance"
    UNINSTALLING = "uninstalling"
    PURGING = "purging"


class Trust(models.TextChoices):
    TRUSTED = "trusted"
    UNTRUSTED = "untrusted"


class SignatureStatus(models.TextChoices):
    VALID = "valid"
    ABSENT = "absent"
    UNKNOWN_KEY = "unknown_key"


class ReviewState(models.TextChoices):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class GrantState(models.TextChoices):
    GRANTING = "granting"
    ACTIVE = "active"
    INSTALL_FAILED = "install_failed"
    UPGRADING = "upgrading"
    UPGRADE_FAILED = "upgrade_failed"
    SUSPENDED = "suspended"
    PURGING = "purging"


class SuspensionCause(models.TextChoices):
    """Why a grant is suspended.

    `grant`: a Superadmin suspended it from the plugin admin. `uninstall`: its plugin was
    uninstalled; a reinstall resumes only these. `organization`: someone acting in the
    organization removed the plugin from it through the Store (a Superadmin acting there
    included). Someone acting in the organization may resume only an `organization` one, so a
    Superadmin's suspension binds the organization until a Superadmin resumes it. Retention
    deletes the data of `grant` and `organization` grants once their grace period ends, never
    of `uninstall` ones (the plugin's own deletion does).
    """

    GRANT = "grant"
    UNINSTALL = "uninstall"
    ORGANIZATION = "organization"


class PlacementObservedState(models.TextChoices):
    UNKNOWN = "unknown"
    DOWNLOADING = "downloading"
    BUILDING = "building"
    STARTING = "starting"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


class PlacementHealth(models.TextChoices):
    OK = "ok"
    FAILING = "failing"
    UNKNOWN = "unknown"


class PlacementRemovalState(models.TextChoices):
    """How the node's removal of a placement goes, as it last reported it."""

    REMOVING = "removing"
    FAILED = "failed"


class PluginDatabaseState(models.TextChoices):
    PENDING = "pending"
    PROVISIONING = "provisioning"
    READY = "ready"
    FAILED = "failed"


class UpgradeStage(models.TextChoices):
    """How far an upgrade has gone; the first three are open, the last three closed."""

    PREPARING = "preparing"
    MAINTENANCE = "maintenance"
    MIGRATING = "migrating"
    DONE = "done"
    CANCELLED = "cancelled"
    ABANDONED = "abandoned"


class BackupReason(models.TextChoices):
    PRE_UPGRADE = "pre_upgrade"
    PRE_RESTORE = "pre_restore"


class RestoreState(models.TextChoices):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ServiceAccountKeyPurpose(models.TextChoices):
    """Where a service-account key may authenticate.

    `node` keys are minted for the plugin node's runtime file and work only through the
    internal listener on the plugins network. `development` keys are minted only by a
    SuperAdmin's download of the development runtime file, and work only through the
    development API listener on the host's loopback, while plugin development mode is on.
    """

    NODE = "node"
    DEVELOPMENT = "development"


class MarketSyncStatus(models.TextChoices):
    """`never_synced` until a source's first sync; then the outcome of its last one."""

    NEVER_SYNCED = "never_synced"
    OK = "ok"
    FAILING = "failing"


class MarketSyncActivity(models.TextChoices):
    """What a source's sync is doing now, apart from the outcome of its last one: `queued` until
    a worker takes it, `running` while one syncs it, `idle` otherwise."""

    IDLE = "idle"
    QUEUED = "queued"
    RUNNING = "running"


class MarketSourceKeyStatus(models.TextChoices):
    """Whether a market source trusts a key. Only `pinned` is ever trusted.

    `pinned`: a Superadmin confirmed it (by adding the source, or by confirming a proposal);
    the market's files must verify with a pinned key that market.json lists. `proposed`: a key
    a verified market.json lists that the source has not pinned, waiting for a Superadmin's
    confirmation. `withdrawn`: a proposal an accepted sync's market.json no longer listed.
    `retired`: a pinned key a newer pinned key's market.json no longer listed. No file, package
    or check verifies with a key in any status but `pinned`.
    """

    PINNED = "pinned"
    PROPOSED = "proposed"
    WITHDRAWN = "withdrawn"
    RETIRED = "retired"


class MarketFailureCode(models.TextChoices):
    """Why a market request or sync failed: the API error code, and `sync_error_code`."""

    URL_REFUSED = "market_url_refused"
    UNREACHABLE = "market_unreachable"
    FILE_TOO_LARGE = "market_file_too_large"
    INVALID = "market_invalid"
    SIGNATURE_INVALID = "market_signature_invalid"
    KEY_CHANGED = "market_key_changed"
    KEY_UNCONFIRMED = "market_key_unconfirmed"
    ACCESS_DENIED = "market_access_denied"
    SOURCE_EXISTS = "market_source_exists"
    SOURCE_NOT_FOUND = "market_source_not_found"
    ROLLED_BACK = "market_rolled_back"
    PROTOCOL_UNSUPPORTED = "market_protocol_unsupported"
    OVER_LIMIT = "market_over_limit"
    SYNC_ERROR = "market_sync_error"
    INTERNAL_NETWORK_DISABLED = "market_internal_network_disabled"
    INTERNAL_CA_REFUSED = "market_internal_ca_refused"
    INTERNAL_CA_INVALID = "market_internal_ca_invalid"


class MarketUpdatePolicy(models.TextChoices):
    """How a market source's newer releases reach the plugins installed from it: offered for a
    Superadmin to review (`manual`), or installed by the background sync when the release brings
    nothing new to approve (`automatic`; `packages.upgrade_review.AUTOMATIC_UPDATE_BLOCKERS`)."""

    MANUAL = "manual"
    AUTOMATIC = "automatic"


class AutomaticUpdateOutcome(models.TextChoices):
    """Why an automatic update did not leave the plugin on the new version: the release brings
    something a Superadmin must review (`held`), or installing or upgrading failed (`failed`)."""

    HELD = "held"
    FAILED = "failed"
