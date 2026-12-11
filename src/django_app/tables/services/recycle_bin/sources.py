from enum import StrEnum


class RecycleBinSource(StrEnum):
    """A recycle bin of `tables` or an app shipped with it, one per tab, plus storage.

    Another app's bin is registered from its `ready()` under a key of its own
    (`registry.register_bin`); `bin_resources()` has both. The values are API strings
    (the empty endpoint's `source`, the frontend's RecycleBinSourceKey), so they never
    change.
    """

    FLOW = "flow"
    FLOW_VERSION = "flow_version"
    AGENT = "agent"
    SURFACE = "surface"
    PYTHON_TOOL = "python_tool"
    MCP_TOOL = "mcp_tool"
    STORAGE = "storage"
    COLLECTION = "collection"
    KEY_VALUE_TABLE = "key_value_table"
    SECRET = "secret"
    WEBHOOK_TRIGGER = "webhook_trigger"
