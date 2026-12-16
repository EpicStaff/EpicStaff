import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { extractErrorCode, formatDeniedEntitiesMessage } from '@shared/utils';
import { catchError, concatWith, throwError } from 'rxjs';

import { CurrentUserRefreshService } from '../../services/auth/current-user-refresh.service';
import { ToastService } from '../../services/notifications';
import { wasHandledByForbiddenInterceptor } from './forbidden-interceptor-handled.util';

/**
 * 403 codes that refuse an action on items the user's role does not reach: the role did not change under the
 * session, so the user is told (the items named) and nothing is reloaded.
 */
const ROLE_UNCHANGED_FORBIDDEN_CODES = new Set<string>([
    'entity_permission_denied',
    'trigger_nodes_require_use_permission',
]);

/**
 * Tells the user about a 403 and passes the error on; the caller stays quiet (`wasHandledByForbiddenInterceptor`).
 * A refusal on items is only shown. Any other 403 may mean the user's access changed: it goes to
 * `CurrentUserRefreshService` (a toast, a reload of the user, a re-entry of the current page) first.
 * A caller that shows some refusals itself lists their codes in `INLINE_FORBIDDEN_CODES`; one that handles every
 * 403 itself sends the request with `SKIP_FORBIDDEN_RELOAD`.
 */
export const forbiddenInterceptor: HttpInterceptorFn = (req, next) => {
    const currentUserRefresh = inject(CurrentUserRefreshService);
    const toast = inject(ToastService);

    return next(req).pipe(
        catchError((err: HttpErrorResponse) => {
            if (!wasHandledByForbiddenInterceptor(err, req.context)) {
                return throwError(() => err);
            }
            if (ROLE_UNCHANGED_FORBIDDEN_CODES.has(extractErrorCode(err) ?? '')) {
                toast.error(formatDeniedEntitiesMessage(err));
                return throwError(() => err);
            }
            return currentUserRefresh.handleForbidden(req, err).pipe(concatWith(throwError(() => err)));
        })
    );
};
