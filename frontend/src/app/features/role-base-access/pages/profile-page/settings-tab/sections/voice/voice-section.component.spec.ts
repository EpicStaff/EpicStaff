import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { GetMeResponse, VoiceDefaults } from '@shared/models';
import { RealtimeVoicesMap } from '@shared/services';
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
import { VoiceSectionComponent } from './voice-section.component';

const VOICE_URL = '/api/profile/preferences/voice/';
const VOICES_URL = '/api/realtime-voices/';

const NO_VOICE_DEFAULTS: VoiceDefaults = {
    provider: null,
    voice_by_provider: {},
    language: null,
    stop_prompt: null,
};

const VOICES: RealtimeVoicesMap = {
    openai: [
        { id: 'alloy', name: 'Alloy' },
        { id: 'echo', name: 'Echo' },
    ],
    gemini: [
        { id: 'Kore', name: 'Kore', description: 'Firm' },
        { id: 'Puck', name: 'Puck', description: 'Upbeat' },
    ],
};

// jsdom has no ResizeObserver; the pickers' overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('VoiceSectionComponent', () => {
    let fixture: ComponentFixture<VoiceSectionComponent>;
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

    function render(voice: Partial<VoiceDefaults> = {}): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: { ...user.preferences, voice: { ...NO_VOICE_DEFAULTS, ...voice } },
        });
        fixture = TestBed.createComponent(VoiceSectionComponent);
        fixture.detectChanges();
        http.expectOne({ method: 'GET', url: VOICES_URL }).flush(VOICES);
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    /** The control box of the row labelled `label`. */
    /** A settings row by its label, or a provider's voice in the Voice row by the provider's name. */
    function row(label: string): HTMLElement {
        return Array.from(element().querySelectorAll<HTMLElement>('app-settings-row, .voice-default')).find(
            (candidate) =>
                candidate
                    .querySelector(':scope > .settings-row__text .settings-row__label, :scope > .voice-default__name')
                    ?.textContent?.trim() === label
        )!;
    }

    function provider(label: string): HTMLButtonElement {
        return Array.from(row('Voice provider').querySelectorAll<HTMLButtonElement>('.segmented__option')).find(
            (option) => option.textContent?.trim() === label
        )!;
    }

    function pickerTrigger(label: string): HTMLButtonElement {
        return row(label).querySelector<HTMLButtonElement>('app-select .selector__btn')!;
    }

    function picked(label: string): string {
        return pickerTrigger(label).textContent!.trim();
    }

    function pick(label: string, option: string): void {
        pickerTrigger(label).click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
            .find((candidate) => candidate.textContent?.includes(option))!
            .click();
        fixture.detectChanges();
    }

    function textInput(label: string): HTMLInputElement {
        return row(label).querySelector<HTMLInputElement>('app-settings-text-input input')!;
    }

    function type(label: string, text: string): void {
        const input = textInput(label);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** The voice a voice row shows: the picked option, or the typed ElevenLabs voice ID. */
    function shownVoice(label: string): string {
        return label === 'ElevenLabs' ? textInput(label).value : picked(label);
    }

    function fieldError(label: string): string | undefined {
        return row(label).querySelector('.error-message')?.textContent?.trim();
    }

    /** The field's reset button: always there, so the row keeps its width, but disabled while the default applies. */
    function resetButton(label: string): HTMLButtonElement {
        return row(label).querySelector<HTMLButtonElement>('.settings-resettable-field__reset button')!;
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

    function savedBody(): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url: VOICE_URL });
        save.flush({ ...NO_VOICE_DEFAULTS, ...(save.request.body as Partial<VoiceDefaults>) });
        fixture.detectChanges();
        return save.request.body;
    }

    function expectNoSave(): void {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectNone({ method: 'PATCH', url: VOICE_URL });
    }

    it('shows the app defaults while nothing is stored, with nothing to reset', () => {
        render();

        expect(provider('OpenAI').getAttribute('aria-pressed')).toBe('true');
        expect(picked('OpenAI')).toBe('Alloy');
        expect(textInput('ElevenLabs').value).toBe('');
        expect(picked('Gemini')).toBe('Puck');
        expect(picked('Language')).toBe('Auto');
        expect(textInput('Stop word').value).toBe('stop');
        for (const label of ['OpenAI', 'ElevenLabs', 'Gemini', 'Stop word']) {
            expect(isEnabled(resetButton(label))).toBe(false);
        }
        expect(isShown(headerReset())).toBe(false);
    });

    // A row is labelled with the provider alone; its field and reset button say whose voice they are.
    it('names each voice field after its provider, all in the one Voice row', () => {
        render();

        expect(row('Voice').querySelectorAll('.voice-default').length).toBe(3);
        expect(pickerTrigger('OpenAI')).not.toBeNull();
        expect(textInput('ElevenLabs').getAttribute('aria-label')).toBe('ElevenLabs voice ID');
        expect(pickerTrigger('Gemini')).not.toBeNull();
        expect(resetButton('OpenAI').getAttribute('aria-label')).toBe('Reset OpenAI voice to default');
        expect(resetButton('ElevenLabs').getAttribute('aria-label')).toBe('Reset ElevenLabs voice ID to default');
        expect(resetButton('Gemini').getAttribute('aria-label')).toBe('Reset Gemini voice to default');
    });

    it.each([
        { stored: null, picked: 'Gemini', saved: 'gemini' },
        { stored: 'elevenlabs', picked: 'OpenAI', saved: null },
    ] as const)('picking provider $picked over $stored saves $saved', ({ stored, picked: label, saved }) => {
        render({ provider: stored });

        provider(label).click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ provider: saved });
        expect(provider(label).getAttribute('aria-pressed')).toBe('true');
    });

    it.each([
        {
            stored: { gemini: 'Kore' },
            label: 'OpenAI',
            option: 'Echo',
            saved: { gemini: 'Kore', openai: 'echo' },
        },
        {
            stored: { openai: 'echo', gemini: 'Kore' },
            label: 'OpenAI',
            option: 'Alloy',
            saved: { gemini: 'Kore' },
        },
        {
            stored: { openai: 'echo', gemini: 'Kore' },
            label: 'Gemini',
            option: 'Puck',
            saved: { openai: 'echo' },
        },
    ])(
        'picking $option as the $label over $stored saves every voice kept: $saved',
        ({ stored, label, option, saved }) => {
            render({ voice_by_provider: stored });

            pick(label, option);

            expect(savedBody()).toEqual({ voice_by_provider: saved });
            expect(picked(label)).toBe(option);
        }
    );

    it('picking the voice already in effect saves nothing', () => {
        render();

        pick('OpenAI', 'Alloy');

        expectNoSave();
    });

    it('saves a typed ElevenLabs voice ID without the spaces around it, keeping the other voices', () => {
        render({ voice_by_provider: { openai: 'echo' } });

        type('ElevenLabs', '  21m00Tcm4TlvDq8ikWAM ');

        expect(savedBody()).toEqual({ voice_by_provider: { openai: 'echo', elevenlabs: '21m00Tcm4TlvDq8ikWAM' } });
        expect(isEnabled(resetButton('ElevenLabs'))).toBe(true);
    });

    it.each([
        { label: 'OpenAI', saved: { elevenlabs: 'voice-id', gemini: 'Kore' }, shows: 'Alloy' },
        { label: 'ElevenLabs', saved: { openai: 'echo', gemini: 'Kore' }, shows: '' },
        { label: 'Gemini', saved: { openai: 'echo', elevenlabs: 'voice-id' }, shows: 'Puck' },
    ])(
        "the $label reset sends every other voice, without that provider's, and shows $shows",
        ({ label, saved, shows }) => {
            render({ voice_by_provider: { openai: 'echo', elevenlabs: 'voice-id', gemini: 'Kore' } });

            resetButton(label).click();
            fixture.detectChanges();

            expect(savedBody()).toEqual({ voice_by_provider: saved });
            expect(shownVoice(label)).toBe(shows);
            expect(isEnabled(resetButton(label))).toBe(false);
        }
    );

    it.each([
        { stored: null, option: 'Ukrainian', saved: 'uk' },
        { stored: 'uk', option: 'Auto', saved: null },
    ])('picking language $option over $stored saves $saved', ({ stored, option, saved }) => {
        render({ language: stored });

        pick('Language', option);

        expect(savedBody()).toEqual({ language: saved });
        expect(picked('Language')).toBe(option);
    });

    it('shows the stored language again when the server rejects the picked one', () => {
        render({ language: 'uk' });

        pick('Language', 'French');
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectOne({ method: 'PATCH', url: VOICE_URL }).flush(
            { language: ["Language must be a lowercase ISO-639-1 code, e.g. 'en'."] },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(picked('Language')).toBe('Ukrainian');
    });

    it.each([
        { case: 'a stop word', stored: null, text: 'halt', saved: 'halt' },
        { case: 'the app default stop word', stored: 'halt', text: 'stop', saved: null },
        { case: 'a blank stop word', stored: 'halt', text: '   ', saved: null },
    ])('typing $case saves $saved', ({ stored, text, saved }) => {
        render({ stop_prompt: stored });

        type('Stop word', text);

        expect(savedBody()).toEqual({ stop_prompt: saved });
    });

    it('the stop word reset brings back the app default', () => {
        render({ stop_prompt: 'halt' });

        resetButton('Stop word').click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ stop_prompt: null });
        expect(textInput('Stop word').value).toBe('stop');
        expect(document.activeElement).toBe(textInput('Stop word'));
    });

    it.each([
        { label: 'Stop word', length: 256, error: 'Enter at most 255 characters' },
        { label: 'ElevenLabs', length: 101, error: 'Enter at most 100 characters' },
    ])('a $label of $length characters is marked and not saved', ({ label, length, error }) => {
        render();

        type(label, 'a'.repeat(length));

        expectNoSave();
        expect(textInput(label).getAttribute('aria-invalid')).toBe('true');
        expect(fieldError(label)).toBe(error);
    });

    it.each([
        { label: 'Stop word', length: 255 },
        { label: 'ElevenLabs', length: 100 },
    ])('a $label of $length characters is saved', ({ label, length }) => {
        render();

        type(label, 'a'.repeat(length));

        expect(fieldError(label)).toBeUndefined();
        expect(JSON.stringify(savedBody())).toContain('a'.repeat(length));
    });

    it('"Reset to defaults" clears every setting in one save and moves the focus to the provider', () => {
        render({
            provider: 'gemini',
            voice_by_provider: { openai: 'echo', gemini: 'Kore' },
            language: 'uk',
            stop_prompt: 'halt',
        });

        headerReset().focus();
        headerReset().click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ provider: null, voice_by_provider: {}, language: null, stop_prompt: null });
        expect(document.activeElement).toBe(provider('OpenAI'));
        expect(picked('OpenAI')).toBe('Alloy');
        expect(picked('Language')).toBe('Auto');
        expect(textInput('Stop word').value).toBe('stop');
        expect(isShown(headerReset())).toBe(false);
    });

    it('"Reset to defaults" changes nothing when the user cancels', () => {
        render({ stop_prompt: 'halt' });
        confirmsReset = false;

        headerReset().click();

        expectNoSave();
        expect(textInput('Stop word').value).toBe('halt');
    });
});
