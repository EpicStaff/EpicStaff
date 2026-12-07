import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ResetPasswordResponse } from '@shared/models';
import { Observable, of } from 'rxjs';

import { AuthService } from '../../../../services/auth/auth.service';
import { ToastService } from '../../../../services/notifications';
import { ForgotPasswordPageComponent } from './forgot-password-page.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

// Account-neutral wording from the server; the page must render it as sent.
const SERVER_DETAIL = 'If that address belongs to an account, reset instructions are on their way.';
const SUBMITTED_EMAIL = 'user@example.com';

describe('ForgotPasswordPageComponent', () => {
    let fixture: ComponentFixture<ForgotPasswordPageComponent>;
    let requestResetPassword: ReturnType<typeof vi.fn>;

    afterEach(() => vi.unstubAllGlobals());

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        requestResetPassword = vi.fn();
        TestBed.configureTestingModule({
            imports: [ForgotPasswordPageComponent],
            providers: [
                provideRouter([]),
                { provide: AuthService, useValue: { requestResetPassword } as unknown as AuthService },
                { provide: ToastService, useValue: { error: vi.fn() } as unknown as ToastService },
            ],
        });
        fixture = TestBed.createComponent(ForgotPasswordPageComponent);
        fixture.detectChanges();
    });

    function submitEmail(result: Observable<ResetPasswordResponse>): void {
        requestResetPassword.mockReturnValue(result);
        const element: HTMLElement = fixture.nativeElement;
        const input = element.querySelector<HTMLInputElement>('app-custom-input input')!;
        input.value = SUBMITTED_EMAIL;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        element.querySelector<HTMLButtonElement>('app-button button')!.click();
        fixture.detectChanges();
    }

    function normalizedText(selector: string): string | undefined {
        const element: HTMLElement = fixture.nativeElement;
        return element.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim();
    }

    it('sends the email and shows the server wording, which does not reveal whether the account exists', () => {
        submitEmail(of({ detail: SERVER_DETAIL, smtp_configured: true }));

        expect(requestResetPassword).toHaveBeenCalledWith({ email: SUBMITTED_EMAIL });
        expect(normalizedText('.title')).toBeTruthy();
        expect(normalizedText('.subtitle')).toBe(SERVER_DETAIL);
        expect(fixture.nativeElement.textContent).not.toContain(SUBMITTED_EMAIL);
    });

    it.each([
        ['false', false],
        ['missing', undefined],
    ])('tells the user to ask an administrator, not that a link was sent, when the SMTP flag is %s', (_case, smtp) => {
        submitEmail(of({ detail: SERVER_DETAIL, smtp_configured: smtp }));

        expect(normalizedText('.title')).toBeTruthy();
        expect(fixture.nativeElement.textContent).not.toContain(SERVER_DETAIL);
        expect(fixture.nativeElement.textContent).not.toContain(SUBMITTED_EMAIL);
    });
});
