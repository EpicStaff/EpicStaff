export const RAG_MAX_TOKENS = 2_000_000;
export const RAG_MAX_PROMPT_LENGTH = 10_000;

/** What the server gives new naive RAG document configs unless the user set their own default. */
export const DEFAULT_CHUNK_STRATEGY = 'token';
export const DEFAULT_CHUNK_SIZE = 1000;
export const DEFAULT_CHUNK_OVERLAP = 150;

/** What a naive RAG search uses while it has no stored config and the user set no default of their own. */
export const DEFAULT_NAIVE_SEARCH_LIMIT = 3;
export const DEFAULT_NAIVE_SIMILARITY_THRESHOLD = 0.2;
