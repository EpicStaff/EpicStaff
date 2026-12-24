import { HttpErrorResponse, HttpHandlerFn, HttpInterceptorFn, HttpRequest } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, throwError } from 'rxjs';

import { AuthService } from '../../services/auth/auth.service';
import { ToastService } from '../../services/notifications/toast.service';
import { SKIP_AUTH_HEADER_OVERRIDE } from './skip-auth-header-override.context';

export const authInterceptor: HttpInterceptorFn = (req: HttpRequest<unknown>, next: HttpHandlerFn) => {
    const authService = inject(AuthService);
    const toastService = inject(ToastService);

    const isAuthEndpoint = req.url.includes('/auth/login/') || req.url.includes('/auth/refresh/');
    const skipOverride = req.context.get(SKIP_AUTH_HEADER_OVERRIDE);

    const access = authService.getAccessToken();
    const authReq =
        access && !isAuthEndpoint && !skipOverride
            ? req.clone({ setHeaders: { Authorization: `Bearer ${access}` } })
            : req;

    return next(authReq).pipe(
        catchError((err: HttpErrorResponse) => {
            if (err.status !== 401 || isAuthEndpoint || skipOverride) {
                return throwError(() => err);
            }

            // Only a failed refresh ends the session. The retried request's own error goes to its caller: a 401 from
            // another service (the chat service) after a successful refresh is not a reason to log out.
            return authService.refreshToken().pipe(
                catchError((refreshErr) => {
                    if (
                        refreshErr instanceof HttpErrorResponse &&
                        (refreshErr.status === 401 || refreshErr.status === 403)
                    ) {
                        authService.removeTokenAndNavToLogin();
                    } else {
                        toastService.warning("Can't reach the server. You may need to sign in again.");
                    }
                    return throwError(() => err);
                }),
                switchMap((newAccess) => {
                    const retryReq = req.clone({
                        setHeaders: { Authorization: `Bearer ${newAccess}` },
                    });
                    return next(retryReq);
                })
            );
        })
    );
};
