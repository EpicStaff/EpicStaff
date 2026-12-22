import { HttpErrorResponse } from '@angular/common/http';
import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of, switchMap } from 'rxjs';

import { AuthService } from '../../services/auth/auth.service';
import { ToastService } from '../../services/notifications/toast.service';

export const authGuard: CanActivateFn = (route, state) => {
    const authService = inject(AuthService);
    const router = inject(Router);
    const toastService = inject(ToastService);

    const redirectToLogin = () => {
        void router.navigate(['/login'], { queryParams: { returnUrl: state.url } });
        return of(false);
    };

    const handleTransient = () => {
        toastService.warning("Can't reach the server. You may need to sign in again.");
        return of(false);
    };

    const isFatal = (err: unknown) => err instanceof HttpErrorResponse && (err.status === 401 || err.status === 403);

    return authService.getStatus().pipe(
        switchMap((status) => {
            if (status.needs_setup) {
                void router.navigate(['/sign-up'], { queryParams: { returnUrl: state.url } });
                return of(false);
            }
            if (authService.isAuthenticated()) {
                return of(true);
            }
            // Access token expired or missing — try to refresh
            return authService.refreshToken().pipe(
                map((accessToken) => {
                    if (accessToken) return true;
                    void router.navigate(['/login'], { queryParams: { returnUrl: state.url } });
                    return false;
                }),
                catchError((err) => (isFatal(err) ? redirectToLogin() : handleTransient()))
            );
        }),
        catchError((err) => {
            if (authService.isAuthenticated()) {
                return of(true);
            }
            return isFatal(err) ? redirectToLogin() : handleTransient();
        })
    );
};
