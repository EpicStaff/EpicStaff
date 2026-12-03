import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { AiDefaults, GetLlmConfigRequest, GetMeResponse } from '@shared/models';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { PREFERENCES_SAVE_DEBOUNCE_MS } from '../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../services/config';
import { LlmSectionComponent } from './llm-section.component';

const AI_URL = '/api/profile/preferences/ai/';
const LLM_CONFIGS_URL = '/api/llm-configs/';
const DEFAULT_MODELS_URL = '/api/default-models/';

const MAIN = 0;
const FALLBACK = 1;

function llmConfig(id: number, modelName: string, customName = ''): GetLlmConfigRequest {
    return { id, custom_name: customName, model_name: modelName, provider: 'openai' } as GetLlmConfigRequest;
}

const NO_AI_DEFAULTS: AiDefaults = {
    agent_llm_config_id: {},
    agent_fallback_llm_config_id: {},
    temperature: null,
    max_tokens: null,
    top_p: null,
    timeout: null,
};

// jsdom has no ResizeObserver; the LLM picker's overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('LlmSectionComponent', () => {
    let fixture: ComponentFixture<LlmSectionComponent>;
    let http: HttpTestingController;
    /** What the user answers "Reset to defaults?" with. */
    let confirmsReset: boolean;

    beforeEach(() => {
        confirmsReset = true;
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(confirmsReset) } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
        localStorage.clear();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => element.remove());
    });

    /** The section in org A, whose default agent LLM is `orgDefault`, with the org's LLM configs listed. */
    function render(ai: Partial<AiDefaults> = {}, orgDefault: number | null = 4): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A, ORGANIZATION_B);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: { ...user.preferences, ai: { ...NO_AI_DEFAULTS, ...ai } },
        });
        fixture = TestBed.createComponent(LlmSectionComponent);
        fixture.detectChanges();
        http.expectOne((request) => request.url === LLM_CONFIGS_URL).flush({
            count: 2,
            next: null,
            previous: null,
            results: [llmConfig(4, 'gpt-large', 'Team'), llmConfig(5, 'gpt-small')],
        });
        http.expectOne({ method: 'GET', url: DEFAULT_MODELS_URL }).flush({ agent_llm_config: orgDefault });
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function pickerTrigger(picker: number): HTMLButtonElement {
        return element().querySelectorAll<HTMLButtonElement>('app-llm-model-selector .selected-model')[picker];
    }

    function pickLlm(picker: number, label: string): void {
        pickerTrigger(picker).click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.model-item, .empty-option'))
            .find((option) => option.textContent?.includes(label))!
            .click();
        fixture.detectChanges();
    }

    function numberField(label: string): HTMLElement {
        return element()
            .querySelector(`app-settings-number-input input[aria-label="${label}"]`)!
            .closest('app-settings-number-input')!;
    }

    function numberInput(label: string): HTMLInputElement {
        return numberField(label).querySelector('input')!;
    }

    /** What a screen reader adds to the field's name and value. */
    function description(label: string): string | undefined {
        const ids = numberInput(label).getAttribute('aria-describedby')?.split(' ') ?? [];
        return ids.map((id) => document.getElementById(id)?.textContent?.trim()).join(' ') || undefined;
    }

    /** The field's reset button: always there, so the row keeps its width, but disabled while the default applies. */
    function resetButton(label: string): HTMLButtonElement {
        return numberField(label).querySelector<HTMLButtonElement>(`button[aria-label="Reset ${label} to default"]`)!;
    }

    function isEnabled(button: HTMLButtonElement): boolean {
        return !button.disabled;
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

    function type(label: string, text: string): void {
        const input = numberInput(label);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function leave(label: string): void {
        numberInput(label).dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
        fixture.detectChanges();
    }

    function savedBody(): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url: AI_URL });
        save.flush({ ...NO_AI_DEFAULTS, ...(save.request.body as Partial<AiDefaults>) });
        fixture.detectChanges();
        return save.request.body;
    }

    it("saves the picked LLM config under the active org's id", () => {
        render();

        expect(isShown(headerReset())).toBe(false);

        pickLlm(MAIN, 'gpt-small');

        expect(savedBody()).toEqual({ agent_llm_config_id: { [ORGANIZATION_A.id]: 5 } });
        expect(isShown(headerReset())).toBe(true);
    });

    it("Clear brings the org default back, removing only the active org's agent_llm_config_id entry", () => {
        render({ agent_llm_config_id: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 9 } }, 4);

        pickerTrigger(MAIN).click();
        fixture.detectChanges();
        expect(document.querySelector('.empty-option')).toBeNull();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.dropdown-footer button'))
            .find((button) => button.textContent?.trim() === 'Clear')!
            .click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ agent_llm_config_id: { [ORGANIZATION_A.id]: null } });
        expect(pickerTrigger(MAIN).textContent?.trim()).toBe('Org default · gpt-large (Team)');
    });

    it('Clear removes only the active org\'s fallback, from under the list that offers no "None"', () => {
        render({ agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 9 } });

        pickerTrigger(FALLBACK).click();
        fixture.detectChanges();
        expect(document.querySelector('.empty-option')).toBeNull();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.dropdown-footer button'))
            .find((button) => button.textContent?.trim() === 'Clear')!
            .click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: null } });
        expect(pickerTrigger(FALLBACK).textContent?.trim()).toBe('None');
    });

    it.each([
        { orgDefault: 4, shown: 'Org default · gpt-large (Team)' },
        { orgDefault: null, shown: 'None' },
    ])('the LLM picker names the org default config: $shown', ({ orgDefault, shown }) => {
        render({}, orgDefault);

        expect(pickerTrigger(MAIN).textContent?.trim()).toBe(shown);
    });

    it('shows the app default described as Default, and a changed value with a reset button that brings it back', () => {
        render();

        expect(numberInput('Temperature').value).toBe('0.7');
        expect(description('Temperature')).toBe('Default');
        expect(isEnabled(resetButton('Temperature'))).toBe(false);

        type('Temperature', '0.3');
        expect(savedBody()).toEqual({ temperature: 0.3 });
        expect(description('Temperature')).toBeUndefined();
        expect(isEnabled(resetButton('Temperature'))).toBe(true);

        resetButton('Temperature').click();
        expect(savedBody()).toEqual({ temperature: null });
        expect(numberInput('Temperature').value).toBe('0.7');
        expect(description('Temperature')).toBe('Default');
        expect(isEnabled(resetButton('Temperature'))).toBe(false);
    });

    it('moves the focus to the field after a reset, as its reset button is disabled', () => {
        render({ temperature: 1 });

        resetButton('Temperature').focus();
        resetButton('Temperature').click();
        fixture.detectChanges();

        expect(document.activeElement).toBe(numberInput('Temperature'));
        savedBody();
    });

    it('shows the stored value again when saving a typed one fails', () => {
        render({ temperature: 1 });

        type('Temperature', '0.3');
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectOne({ method: 'PATCH', url: AI_URL }).flush(
            { temperature: ['Invalid.'] },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(numberInput('Temperature').value).toBe('1');
    });

    it('"Reset to defaults" clears every setting and only the active org\'s LLMs, in one save', () => {
        render({
            agent_llm_config_id: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 9 },
            agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: 5 },
            temperature: 1,
            timeout: 30,
        });

        headerReset().click();

        expect(savedBody()).toEqual({
            agent_llm_config_id: { [ORGANIZATION_A.id]: null },
            agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: null },
            temperature: null,
            max_tokens: null,
            top_p: null,
            timeout: null,
        });
        expect(numberInput('Temperature').value).toBe('0.7');
        expect(pickerTrigger(MAIN).textContent?.trim()).toBe('Org default · gpt-large (Team)');
        expect(isShown(headerReset())).toBe(false);
    });

    it('moves the focus to the LLM picker after "Reset to defaults", as the button hides', () => {
        render({ temperature: 1 });

        headerReset().focus();
        headerReset().click();
        fixture.detectChanges();

        expect(isShown(headerReset())).toBe(false);
        expect(document.activeElement).toBe(pickerTrigger(MAIN));
        savedBody();
    });

    it.each([
        { key: 'agent_llm_config_id', picker: MAIN, shown: 'Org default · gpt-large (Team)' },
        { key: 'agent_fallback_llm_config_id', picker: FALLBACK, shown: 'None' },
    ] as const)(
        'an LLM the org no longer has in $key shows the default and offers no "Reset to defaults"',
        ({ key, picker, shown }) => {
            render({ [key]: { [ORGANIZATION_A.id]: 99 } });

            expect(pickerTrigger(picker).textContent?.trim()).toBe(shown);
            expect(isShown(headerReset())).toBe(false);
        }
    );

    it('picking the stored fallback as the LLM clears the fallback in the same save', () => {
        render({ agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: 5, [ORGANIZATION_B.id]: 9 } });

        pickLlm(MAIN, 'gpt-small');

        expect(savedBody()).toEqual({
            agent_llm_config_id: { [ORGANIZATION_A.id]: 5 },
            agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: null },
        });
        expect(pickerTrigger(FALLBACK).textContent?.trim()).toBe('None');
    });

    it('"Reset to defaults" changes nothing when the user cancels', () => {
        render({ temperature: 1 });
        confirmsReset = false;

        headerReset().click();
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        http.expectNone({ method: 'PATCH', url: AI_URL });
        expect(numberInput('Temperature').value).toBe('1');
    });

    it('leaves the main LLM out of the fallback picker', () => {
        render({ agent_llm_config_id: { [ORGANIZATION_A.id]: 5 } });

        pickerTrigger(FALLBACK).click();
        fixture.detectChanges();

        const options = Array.from(document.querySelectorAll('.model-item')).map((item) => item.textContent ?? '');
        expect(options.some((text) => text.includes('gpt-small'))).toBe(false);
        expect(options.some((text) => text.includes('gpt-large'))).toBe(true);
    });

    it.each([
        { text: '0.7', saved: null, shown: '0.7' },
        { text: '', saved: null, shown: '0.7' },
    ])('typing "$text" over a stored value saves $saved and shows $shown', ({ text, saved, shown }) => {
        render({ temperature: 1 });

        type('Temperature', text);
        leave('Temperature');

        expect(savedBody()).toEqual({ temperature: saved });
        expect(numberInput('Temperature').value).toBe(shown);
    });

    describe('Top P in percent, as the LLM config dialog shows it', () => {
        it.each([
            { stored: 0.25, shown: '25', described: undefined },
            { stored: 0.29, shown: '29', described: undefined },
            { stored: 0.01, shown: '1', described: undefined },
            { stored: null, shown: '100', described: 'Default' },
        ])('shows a stored $stored as $shown', ({ stored, shown, described }) => {
            render({ top_p: stored });

            expect(numberInput('Top P (%)').value).toBe(shown);
            expect(description('Top P (%)')).toBe(described);
        });

        it.each([
            { text: '50', saved: 0.5 },
            { text: '29', saved: 0.29 },
            { text: '100', saved: null },
        ])('typing $text stores $saved', ({ text, saved }) => {
            render({ top_p: 0.25 });

            type('Top P (%)', text);

            expect(savedBody()).toEqual({ top_p: saved });
        });

        it('says the range in percent and saves nothing out of it', () => {
            render();

            type('Top P (%)', '0');
            vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

            http.expectNone({ method: 'PATCH', url: AI_URL });
            expect(numberField('Top P (%)').querySelector('.input__message')?.textContent?.trim()).toBe(
                'Enter a value from 1% to 100%'
            );
        });
    });

    it('marks a value below the minimum inline and saves nothing until it is in range', () => {
        render();

        type('Max tokens', '499');
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        http.expectNone({ method: 'PATCH', url: AI_URL });
        expect(numberInput('Max tokens').getAttribute('aria-invalid')).toBe('true');
        expect(element().querySelector('.input__message')?.textContent?.trim()).toBe('Enter 500 or more');

        type('Max tokens', '500');

        expect(savedBody()).toEqual({ max_tokens: 500 });
    });
});
