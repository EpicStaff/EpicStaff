import { HttpContextToken } from '@angular/common/http';

/**
 * The 403 codes a caller shows itself, inline (e.g. a file access refusal above a node's list): forbiddenInterceptor
 * neither toasts nor reloads for them. Any other 403 on the same request keeps the usual path, a permission refresh
 * included, as it may mean the user's role changed. Narrower than `SKIP_FORBIDDEN_RELOAD`, which skips every 403.
 */
export const INLINE_FORBIDDEN_CODES = new HttpContextToken<ReadonlySet<string>>(() => new Set());
