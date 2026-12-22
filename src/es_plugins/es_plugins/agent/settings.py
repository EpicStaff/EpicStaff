from dataclasses import dataclass, field

from src.shared.envtools import Env, EnvironmentNotFoundError

from es_plugins.uid_range import UidRange

MINIMUM_NODE_KEY_LENGTH = 32
MINIMUM_DATABASE_PASSWORD_LENGTH = 32


class AgentSettingsError(Exception):
    """A variable the agent needs is missing or invalid; the message names it, never its value."""


@dataclass(frozen=True)
class AgentSettings:
    node_name: str
    node_key: str = field(repr=False)
    api_url: str
    uid_range: UidRange
    disk_megabytes_per_plugin: int
    """`ES_PLUGINS_DISK_MB_PER_PLUGIN`: the disk a plugin's HOME may take, for every plugin."""

    files_per_plugin: int
    """`ES_PLUGINS_FILES_PER_PLUGIN`: the files (inodes) a plugin's HOME may hold."""

    database_transaction_seconds: int
    """`ES_PLUGINS_DB_TRANSACTION_SECONDS`: how long a plugin's transaction on plugins_db may stay
    open before the node ends its session."""

    database_admin_password: str = field(repr=False)
    """`PLUGINS_DB_ADMIN_PASSWORD`: `plugins_admin`'s password on plugins_db."""

    database_backup_password: str = field(repr=False)
    """`PLUGINS_DB_BACKUP_PASSWORD`: `plugins_backup`'s password; only `pg_dump` is given it."""

    @classmethod
    def from_environment(cls, env: Env | None = None) -> "AgentSettings":
        """Read the node's variables (the launcher passes them on from the container).

        Raises:
            AgentSettingsError: A variable is missing, the node key or a database password is
                `none` or short, or a disk cap or the transaction limit is not a whole number
                above 0.
        """
        env = env or Env()
        try:
            node_name = env.str("PLUGINS_NODE_NAME")
            node_key = env.str("PLUGINS_NODE_KEY")
            api_url = env.str("PLUGINS_INTERNAL_API_URL")
            uid_range = UidRange.parse(env.str("PLUGINS_NODE_UID_RANGE") or "")
            database_admin_password = env.str("PLUGINS_DB_ADMIN_PASSWORD")
            database_backup_password = env.str("PLUGINS_DB_BACKUP_PASSWORD")
        except (EnvironmentNotFoundError, ValueError) as error:
            raise AgentSettingsError(str(error)) from None
        disk_megabytes = _whole_number_above_zero(env, "ES_PLUGINS_DISK_MB_PER_PLUGIN")
        files = _whole_number_above_zero(env, "ES_PLUGINS_FILES_PER_PLUGIN")
        transaction_seconds = _whole_number_above_zero(env, "ES_PLUGINS_DB_TRANSACTION_SECONDS")
        if not node_key or len(node_key) < MINIMUM_NODE_KEY_LENGTH:
            raise AgentSettingsError(
                "PLUGINS_NODE_KEY must be set to the key django_app knows, at least 32 characters "
                "(generate one with: openssl rand -hex 32)"
            )
        # `none`, the variables' default, is shorter than the minimum too.
        for name, password in (
            ("PLUGINS_DB_ADMIN_PASSWORD", database_admin_password),
            ("PLUGINS_DB_BACKUP_PASSWORD", database_backup_password),
        ):
            if not password or len(password) < MINIMUM_DATABASE_PASSWORD_LENGTH:
                raise AgentSettingsError(
                    f"{name} must be set to the password plugins_db was first started with, at "
                    "least 32 characters (generate one with: openssl rand -hex 32)"
                )
        if not node_name or not api_url:
            raise AgentSettingsError("PLUGINS_NODE_NAME and PLUGINS_INTERNAL_API_URL must be set")
        if not api_url.endswith("/"):
            api_url += "/"
        return cls(
            node_name=node_name,
            node_key=node_key,
            api_url=api_url,
            uid_range=uid_range,
            disk_megabytes_per_plugin=disk_megabytes,
            files_per_plugin=files,
            database_transaction_seconds=transaction_seconds,
            database_admin_password=database_admin_password,
            database_backup_password=database_backup_password,
        )


def _whole_number_above_zero(env: Env, name: str) -> int:
    try:
        value = env.int(name)
    except EnvironmentNotFoundError as error:
        raise AgentSettingsError(str(error)) from None
    except ValueError:
        value = None
    if value is None or value < 1:
        raise AgentSettingsError(f"{name} must be a whole number above 0")
    return value
