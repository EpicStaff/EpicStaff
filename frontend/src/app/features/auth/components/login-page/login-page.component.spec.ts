import { HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { Provider } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { NEVER, of, throwError } from 'rxjs';

import { AuthService } from '../../../../services/auth/auth.service';
import { ToastService } from '../../../../services/notifications';
import { LoginPageComponent } from './login-page.component';
import { POST_LOGIN_STEP, PostLoginStep } from './post-login-step';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function throttledResponse(retryAfter: string): HttpErrorResponse {
    return new HttpErrorResponse({
        status: 429,
        statusText: 'Too Many Requests',
        headers: new HttpHeaders({ 'Retry-After': retryAfter }),
        error: {
            type: 'client_error',
            errors: [
                {
                    code: 'throttled',
                    detail: 'Request was throttled. Expected available in 58 seconds.',
                    attr: null,
                    context: null,
                },
            ],
        },
    });
}

function typeInto(fixture: ComponentFixture<LoginPageComponent>, dataTest: string, value: string): void {
    const element: HTMLElement = fixture.nativeElement;
    const input = element.querySelector<HTMLInputElement>(`[data-test="${dataTest}"] input`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
}

function fillValidCredentials(fixture: ComponentFixture<LoginPageComponent>): void {
    typeInto(fixture, 'login-email-input', 'user@example.com');
    typeInto(fixture, 'login-password-input', 'password-123');
    fixture.detectChanges();
}

function loginButton(fixture: ComponentFixture<LoginPageComponent>): HTMLButtonElement {
    const element: HTMLElement = fixture.nativeElement;
    return element.querySelector<HTMLButtonElement>('[data-test="login-submit-button"] button')!;
}

function clickLogIn(fixture: ComponentFixture<LoginPageComponent>): void {
    loginButton(fixture).click();
    fixture.detectChanges();
}

function pressEnterInForm(fixture: ComponentFixture<LoginPageComponent>): void {
    const form: HTMLFormElement = fixture.nativeElement.querySelector('form');
    form.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    fixture.detectChanges();
}

describe('LoginPageComponent failed or pending login', () => {
    let fixture: ComponentFixture<LoginPageComponent>;
    let login: ReturnType<typeof vi.fn>;

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        login = vi.fn();
        TestBed.configureTestingModule({
            imports: [LoginPageComponent],
            providers: [
                { provide: Router, useValue: { navigate: vi.fn(), navigateByUrl: vi.fn() } as unknown as Router },
                {
                    provide: ActivatedRoute,
                    useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } as unknown as ActivatedRoute,
                },
                {
                    provide: AuthService,
                    useValue: { getStatus: () => of({ needs_setup: false }), login } as unknown as AuthService,
                },
                { provide: ToastService, useValue: { info: vi.fn() } as unknown as ToastService },
            ],
        });
        fixture = TestBed.createComponent(LoginPageComponent);
        fixture.detectChanges();
    });

    it('blocks resubmitting for the Retry-After wait of a throttled login, then allows it again', () => {
        login.mockReturnValue(throwError(() => throttledResponse('58')));
        fillValidCredentials(fixture);
        clickLogIn(fixture);
        expect(loginButton(fixture).disabled).toBe(true);

        vi.advanceTimersByTime(3000);
        fixture.detectChanges();
        pressEnterInForm(fixture);
        expect(login).toHaveBeenCalledTimes(1);

        vi.advanceTimersByTime(55_000);
        fixture.detectChanges();
        expect(loginButton(fixture).disabled).toBe(false);
    });

    it('sends one request when Enter is pressed again while the first login is still pending', () => {
        login.mockReturnValue(NEVER);
        fillValidCredentials(fixture);

        pressEnterInForm(fixture);
        pressEnterInForm(fixture);

        expect(login).toHaveBeenCalledTimes(1);
    });
});

describe('LoginPageComponent after a successful login', () => {
    const navigateByUrl = vi.fn();

    afterEach(() => vi.unstubAllGlobals());

    function setup(providers: Provider[] = []): ComponentFixture<LoginPageComponent> {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        navigateByUrl.mockClear();
        TestBed.configureTestingModule({
            imports: [LoginPageComponent],
            providers: [
                { provide: Router, useValue: { navigate: vi.fn(), navigateByUrl } as unknown as Router },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        snapshot: { queryParamMap: convertToParamMap({ returnUrl: '/flows' }) },
                    } as unknown as ActivatedRoute,
                },
                {
                    provide: AuthService,
                    useValue: {
                        getStatus: () => of({ needs_setup: false }),
                        login: () => of(true),
                    } as unknown as AuthService,
                },
                { provide: ToastService, useValue: { info: vi.fn() } as unknown as ToastService },
                ...providers,
            ],
        });
        const fixture = TestBed.createComponent(LoginPageComponent);
        fixture.detectChanges();
        return fixture;
    }

    it('goes to the returnUrl', () => {
        const fixture = setup();
        fillValidCredentials(fixture);

        clickLogIn(fixture);

        expect(navigateByUrl).toHaveBeenCalledExactlyOnceWith('/flows');
    });

    it('runs the post-login step a hosting page provides, instead of navigating', () => {
        const step: PostLoginStep = { continueAfterLogin: vi.fn() };
        const fixture = setup([{ provide: POST_LOGIN_STEP, useValue: step }]);
        fillValidCredentials(fixture);

        clickLogIn(fixture);

        expect(step.continueAfterLogin).toHaveBeenCalledTimes(1);
        expect(navigateByUrl).not.toHaveBeenCalled();
    });
});
