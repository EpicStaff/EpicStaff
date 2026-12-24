import { HttpClient, HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable, of, throwError } from 'rxjs';

import { AuthService } from '../../services/auth/auth.service';
import { ToastService } from '../../services/notifications/toast.service';
import { authInterceptor } from './auth.interceptor';

describe('authInterceptor', () => {
    let httpClient: HttpClient;
    let httpMock: HttpTestingController;
    let refreshResult: Observable<string>;
    let logout: ReturnType<typeof vi.fn>;
    let toastWarning: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        refreshResult = of('fresh-token');
        logout = vi.fn();
        toastWarning = vi.fn();
        const authService = {
            getAccessToken: () => 'stale-token',
            refreshToken: () => refreshResult,
            removeTokenAndNavToLogin: logout,
        };
        const toastService = { warning: toastWarning };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([authInterceptor])),
                provideHttpClientTesting(),
                { provide: AuthService, useValue: authService as unknown as AuthService },
                { provide: ToastService, useValue: toastService as unknown as ToastService },
            ],
        });
        httpClient = TestBed.inject(HttpClient);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    function requestStatus(): () => number | 'ok' | null {
        let outcome: number | 'ok' | null = null;
        httpClient.get('/chat/operator/v1/inbox/badges').subscribe({
            next: () => (outcome = 'ok'),
            error: (err: HttpErrorResponse) => (outcome = err.status),
        });
        return () => outcome;
    }

    function rejectWith401(): void {
        httpMock.expectOne('/chat/operator/v1/inbox/badges').flush(null, { status: 401, statusText: 'Unauthorized' });
    }

    // Only a failed refresh ends the session: a 401 from another service after a good refresh goes to the caller.
    it('retries a 401 once with the refreshed token and keeps the session when the retry is still rejected', () => {
        const outcome = requestStatus();
        rejectWith401();
        const retry = httpMock.expectOne('/chat/operator/v1/inbox/badges');
        expect(retry.request.headers.get('Authorization')).toBe('Bearer fresh-token');
        retry.flush(null, { status: 401, statusText: 'Unauthorized' });
        expect(outcome()).toBe(401);
        expect(logout).not.toHaveBeenCalled();
    });

    it.each([
        {
            outcome: 'rejects with 401',
            refresh: () => throwError(() => new HttpErrorResponse({ status: 401, statusText: 'Unauthorized' })),
        },
        {
            outcome: 'rejects with 403',
            refresh: () => throwError(() => new HttpErrorResponse({ status: 403, statusText: 'Forbidden' })),
        },
    ])('logs out when the refresh $outcome', ({ refresh }) => {
        refreshResult = refresh();
        const status = requestStatus();
        rejectWith401();
        expect(status()).toBe(401);
        expect(logout).toHaveBeenCalledTimes(1);
        expect(toastWarning).not.toHaveBeenCalled();
    });

    // A transient refresh failure (network blip, 5xx) must NOT end the session: the user may still be
    // authenticated on the next retry. Warn via a toast and propagate the original 401 to the caller.
    it.each([
        {
            outcome: 'network error',
            refresh: () => throwError(() => new HttpErrorResponse({ status: 0, statusText: 'Unknown' })),
        },
        {
            outcome: 'server error',
            refresh: () => throwError(() => new HttpErrorResponse({ status: 503, statusText: 'Service Unavailable' })),
        },
    ])('keeps the session and warns when the refresh $outcome', ({ refresh }) => {
        refreshResult = refresh();
        const status = requestStatus();
        rejectWith401();
        expect(status()).toBe(401);
        expect(logout).not.toHaveBeenCalled();
        expect(toastWarning).toHaveBeenCalledTimes(1);
    });
});
