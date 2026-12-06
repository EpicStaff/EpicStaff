import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { of } from 'rxjs';

import { AuthService } from '../../../../services/auth/auth.service';
import { ToastService } from '../../../../services/notifications';
import { PluginLoginNavigationService } from '../../services/plugin-login-navigation.service';
import { PluginLoginContinuePageComponent } from './plugin-login-continue-page.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const CONTINUE = `/api/auth/plugin-authorize/?plugin=weather&state=${'S'.repeat(43)}&code_challenge=${'C'.repeat(
    43
)}&code_challenge_method=S256`;

describe('PluginLoginContinuePageComponent', () => {
    // Leaving the page is a full-page `location.replace`: the boundary this spec observes.
    const navigation = { continueTo: vi.fn() };
    const router = { navigate: vi.fn(), navigateByUrl: vi.fn() };
    let authenticated: boolean;

    afterEach(() => vi.unstubAllGlobals());

    beforeEach(() => {
        vi.clearAllMocks();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        sessionStorage.clear();
        authenticated = false;
    });

    function render(continueParameter: string | null): ComponentFixture<PluginLoginContinuePageComponent> {
        TestBed.resetTestingModule();
        TestBed.configureTestingModule({
            imports: [PluginLoginContinuePageComponent],
            providers: [
                { provide: PluginLoginNavigationService, useValue: navigation },
                { provide: Router, useValue: router },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        snapshot: {
                            queryParamMap: convertToParamMap(
                                continueParameter === null ? {} : { continue: continueParameter }
                            ),
                        },
                    },
                },
                {
                    provide: AuthService,
                    useValue: {
                        isAuthenticated: () => authenticated,
                        getStatus: () => of({ needs_setup: false }),
                        login: () => of(true),
                    },
                },
                { provide: ToastService, useValue: { info: vi.fn() } },
            ],
        });
        const fixture = TestBed.createComponent(PluginLoginContinuePageComponent);
        fixture.detectChanges();
        return fixture;
    }

    function loginForm(fixture: ComponentFixture<PluginLoginContinuePageComponent>): Element | null {
        return (fixture.nativeElement as HTMLElement).querySelector('app-login-page');
    }

    function typeInto(fixture: ComponentFixture<unknown>, dataTest: string, value: string): void {
        const page = fixture.nativeElement as HTMLElement;
        const input = page.querySelector<HTMLInputElement>(`[data-test="${dataTest}"] input`)!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
    }

    it('continues to the authorize request only after a successful login', () => {
        const fixture = render(CONTINUE);
        const page = fixture.nativeElement as HTMLElement;
        expect(navigation.continueTo).not.toHaveBeenCalled();

        typeInto(fixture, 'login-email-input', 'ada@acme.test');
        typeInto(fixture, 'login-password-input', 'password-123');
        fixture.detectChanges();
        page.querySelector<HTMLButtonElement>('[data-test="login-submit-button"] button')!.click();
        fixture.detectChanges();

        expect(navigation.continueTo).toHaveBeenCalledExactlyOnceWith(CONTINUE);
        expect(router.navigateByUrl).not.toHaveBeenCalled();
    });

    it('continues at once when signed in, but shows the login form when the same sign-in comes back', () => {
        authenticated = true;

        const first = render(CONTINUE);
        expect(navigation.continueTo).toHaveBeenCalledExactlyOnceWith(CONTINUE);
        expect(loginForm(first)).toBeNull();

        const again = render(CONTINUE);
        expect(navigation.continueTo).toHaveBeenCalledTimes(1);
        expect(loginForm(again)).not.toBeNull();
    });

    it('goes to the start page in-app for a continue that is not EpicStaff’s authorize request, never to it', () => {
        authenticated = true;

        for (const value of [
            null,
            `https://evil.example${CONTINUE}`,
            `//evil.example${CONTINUE}`,
            `${CONTINUE}&prompt=none`,
            '/api/auth/logout/?plugin=weather',
        ]) {
            vi.clearAllMocks();
            const fixture = render(value);

            expect(router.navigateByUrl, String(value)).toHaveBeenCalledExactlyOnceWith('/', { replaceUrl: true });
            expect(navigation.continueTo).not.toHaveBeenCalled();
            expect(loginForm(fixture)).toBeNull();
        }
    });
});
