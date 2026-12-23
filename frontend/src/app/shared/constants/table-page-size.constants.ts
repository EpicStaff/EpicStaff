/** Rows per page a paged table allows; the server checks a saved page size against the same limits. */
export const MIN_TABLE_PAGE_SIZE = 10;
export const MAX_TABLE_PAGE_SIZE = 100;
export const TABLE_PAGE_SIZE_STEP = 10;

/** Rows per page the audit tables open with while the user has not chosen a page size. */
export const AUDIT_TABLE_DEFAULT_PAGE_SIZE = 20;

/** Rows per page the session lists open with while the user has not chosen a page size. */
export const SESSION_LIST_DEFAULT_PAGE_SIZE = 10;
