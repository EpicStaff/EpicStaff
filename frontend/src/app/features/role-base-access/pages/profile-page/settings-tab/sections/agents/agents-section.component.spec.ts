import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { AgentDefaults, GetMeResponse } from '@shared/models';
import { of } from 'rxjs';

import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { PREFERENCES_SAVE_DEBOUNCE_MS } from '../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../services/config';
import { AgentsSectionComponent } from './agents-section.component';

const AGENTS_URL = '/api/profile/preferences/agents/';

const NO_AGENT_DEFAULTS: AgentDefaults = {
    max_iter: null,
    max_execution_time: null,
    max_tool_calls: null,
    tool_timeout: null,
    max_retry_limit: null,
};

// jsdom has no ResizeObserver; the reset buttons' collapse on overflow only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentsSectionComponent', () => {
    let fixture: ComponentFixture<AgentsSectionComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    function render(agents: Partial<AgentDefaults> = {}): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: { ...user.preferences, agents: { ...NO_AGENT_DEFAULTS, ...agents } },
        });
        fixture = TestBed.createComponent(AgentsSectionComponent);
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function input(label: string): HTMLInputElement {
        return element().querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    }

    /** The header's "Reset to defaults": always there, so the header keeps its height, but hidden at times. */
    function headerReset(): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.settings-section__actions button')).find(
            (button) => button.textContent?.includes('Reset to defaults')
        )!;
    }

    /** Hidden, a button is out of sight, out of the tab order, and out of reach of a click or a screen reader. */
    function isShown(button: HTMLElement): boolean {
        return getComputedStyle(button).visibility !== 'hidden';
    }

    function savedBody(): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url: AGENTS_URL });
        save.flush({ ...NO_AGENT_DEFAULTS, ...(save.request.body as Partial<AgentDefaults>) });
        fixture.detectChanges();
        return save.request.body;
    }

    it('saves a typed limit through the agents section', () => {
        render();
        expect(isShown(headerReset())).toBe(false);

        const field = input('Max iterations');
        field.value = '30';
        field.dispatchEvent(new Event('input'));

        expect(savedBody()).toEqual({ max_iter: 30 });
        expect(isShown(headerReset())).toBe(true);
    });

    it('"Reset to defaults" clears every limit in one save and shows the defaults again', () => {
        render({ max_iter: 30, tool_timeout: 60 });

        headerReset().click();

        expect(savedBody()).toEqual(NO_AGENT_DEFAULTS);
        expect(input('Max iterations').value).toBe('15');
        expect(input('Tool timeout (seconds)').value).toBe('300');
        expect(isShown(headerReset())).toBe(false);
    });

    it('moves the focus to the first limit after "Reset to defaults", as the button hides', () => {
        render({ tool_timeout: 60 });

        headerReset().focus();
        headerReset().click();
        fixture.detectChanges();

        expect(isShown(headerReset())).toBe(false);
        expect(document.activeElement).toBe(input('Max iterations'));
        savedBody();
    });
});
