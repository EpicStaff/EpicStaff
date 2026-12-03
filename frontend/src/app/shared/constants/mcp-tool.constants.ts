/** Seconds an MCP tool waits for the answer to a request while none is set: the server's default. */
export const DEFAULT_MCP_TIMEOUT = 30;
/** Seconds an MCP tool waits for its server session to start while none is set: the server's default. */
export const DEFAULT_MCP_INIT_TIMEOUT = 10;

/** The ranges the server accepts for an MCP tool's timeouts, in seconds. */
export const MCP_TIMEOUT_MIN = 1;
export const MCP_TIMEOUT_MAX = 1800;
export const MCP_INIT_TIMEOUT_MIN = 1;
export const MCP_INIT_TIMEOUT_MAX = 120;
