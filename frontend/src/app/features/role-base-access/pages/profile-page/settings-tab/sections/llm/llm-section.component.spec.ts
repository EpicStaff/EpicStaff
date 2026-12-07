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
        Array.from(document.querySelectorAll<HTMLButtonElement>('.model-item'))
            .find((option) => option.textContent?.includes(label))!
            .click();
        fixture.detectChanges();
    }

    /** "Clear" under the open list: the picker offers no empty option of its own. */
    function clearLlm(picker: number): void {
        pickerTrigger(picker).click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.dropdown-footer button'))
            .find((button) => button.textContent?.trim() === 'Clear')!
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

    function resetButton(label: string): HTMLButtonElement {
        return numberField(label).querySelector<HTMLButtonElement>(`button[aria-label="Reset ${label} to default"]`)!;
    }

    function headerReset(): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.settings-section__actions button')).find(
            (button) => button.textContent?.includes('Reset to defaults')
        )!;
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

    function expectNoSave(): void {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectNone({ method: 'PATCH', url: AI_URL });
    }

    it("saves the picked LLM config under the active org's id", () => {
        render();

        pickLlm(MAIN, 'gpt-small');

        expect(savedBody()).toEqual({ agent_llm_config_id: { [ORGANIZATION_A.id]: 5 } });
    });

    it.each([
        { picker: MAIN, key: 'agent_llm_config_id' },
        { picker: FALLBACK, key: 'agent_fallback_llm_config_id' },
    ] as const)("Clear removes only the active org's $key entry", ({ picker, key }) => {
        render({ [key]: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 9 } });

        clearLlm(picker);

        expect(savedBody()).toEqual({ [key]: { [ORGANIZATION_A.id]: null } });
    });

    it('saves a typed temperature, and its reset saves none of mine', () => {
        render();

        type('Temperature', '0.3');
        expect(savedBody()).toEqual({ temperature: 0.3 });

        resetButton('Temperature').click();
        expect(savedBody()).toEqual({ temperature: null });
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

    it("'Reset to defaults' clears every setting and only the active org's LLMs, in one save", () => {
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
    });

    it('picking the stored fallback as the LLM clears the fallback in the same save', () => {
        render({ agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: 5, [ORGANIZATION_B.id]: 9 } });

        pickLlm(MAIN, 'gpt-small');

        expect(savedBody()).toEqual({
            agent_llm_config_id: { [ORGANIZATION_A.id]: 5 },
            agent_fallback_llm_config_id: { [ORGANIZATION_A.id]: null },
        });
    });

    it('"Reset to defaults" changes nothing when the user cancels', () => {
        render({ temperature: 1 });
        confirmsReset = false;

        headerReset().click();

        expectNoSave();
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

    it.each([{ text: '0.7' }, { text: '' }])('typing "$text" over a stored value saves none of mine', ({ text }) => {
        render({ temperature: 1 });

        type('Temperature', text);
        leave('Temperature');

        expect(savedBody()).toEqual({ temperature: null });
    });

    describe('Top P in percent, as the LLM config dialog shows it', () => {
        it.each([
            { stored: 0.25, shown: '25' },
            { stored: 0.29, shown: '29' },
            { stored: 0.01, shown: '1' },
            { stored: null, shown: '100' },
        ])('shows a stored $stored as $shown', ({ stored, shown }) => {
            render({ top_p: stored });

            expect(numberInput('Top P (%)').value).toBe(shown);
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

        it('saves nothing below 1%', () => {
            render();

            type('Top P (%)', '0');

            expectNoSave();
        });
    });

    it('saves no max tokens below the minimum until it is in range', () => {
        render();

        type('Max tokens', '499');
        expectNoSave();

        type('Max tokens', '500');

        expect(savedBody()).toEqual({ max_tokens: 500 });
    });
});
