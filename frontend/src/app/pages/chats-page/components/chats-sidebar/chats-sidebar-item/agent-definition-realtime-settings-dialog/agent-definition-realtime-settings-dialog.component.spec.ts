import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PartialUpdateRealtimeAgentDefinitionRequest } from '../../../../../../features/agent-definitions/models/realtime-agent-definition.model';
import { ConfigService } from '../../../../../../services/config';
import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import {
    AgentDefinitionRealtimeSettingsDialogComponent,
    AgentDefinitionRealtimeSettingsDialogData,
} from './agent-definition-realtime-settings-dialog.component';

// jsdom has no ResizeObserver; shared controls only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** An OpenAI agent whose wake word and stop word were chosen by the user. */
const STORED: AgentDefinitionRealtimeSettingsDialogData = {
    definitionId: 7,
    definitionName: 'Concierge',
    realtime: {
        agent_definition: 7,
        openai_config: 4,
        elevenlabs_config: null,
        gemini_config: null,
        voice: 'marin',
        wake_word: 'Jarvis',
        stop_prompt: 'stop',
        language: null,
        voice_recognition_prompt: null,
    },
};

describe('AgentDefinitionRealtimeSettingsDialogComponent wake word for providers without it', () => {
    let fixture: ComponentFixture<AgentDefinitionRealtimeSettingsDialogComponent>;
    let http: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // The provider config lists load over HTTP and stay unanswered: only the form is under test.
    function open(): HTMLElement {
        TestBed.configureTestingModule({
            imports: [AgentDefinitionRealtimeSettingsDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: createFakeDialogRef() },
                { provide: DIALOG_DATA, useValue: STORED },
                { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled: true } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AgentDefinitionRealtimeSettingsDialogComponent);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function clickButton(host: HTMLElement, text: string): void {
        Array.from(host.querySelectorAll<HTMLButtonElement>('button'))
            .find((button) => button.textContent!.trim() === text)!
            .click();
        fixture.detectChanges();
    }

    it.each(['Gemini', 'ElevenLabs'])(
        'hides Wake word and Stop word for %s and keeps their stored values on save',
        (provider) => {
            const host = open();

            clickButton(host, provider);

            expect(host.querySelector('[aria-label="Wake word"]')).toBeNull();
            expect(host.querySelector('[aria-label="Stop word"]')).toBeNull();

            clickButton(host, 'Save');
            const request = http.expectOne({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });
            const body = request.request.body as PartialUpdateRealtimeAgentDefinitionRequest;
            // A PATCH leaves an omitted field as stored: what the row holds after it must be the stored values.
            const saved = { wake_word: 'Jarvis', stop_prompt: 'stop', ...body };
            expect(saved.wake_word).toBe('Jarvis');
            expect(saved.stop_prompt).toBe('stop');
        }
    );

    it('keeps the link to a provider config in the recycle bin', () => {
        const host = open();
        http.expectOne('/api/openai-realtime-configs/').flush({ results: [] });
        http.expectOne((request) => request.url === '/api/openai-realtime-configs/recycle-bin/').flush({
            count: 1,
            next: null,
            previous: null,
            results: [{ id: 4, name: 'Old line' }],
        });
        fixture.detectChanges();

        clickButton(host, 'Save');

        const request = http.expectOne({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });
        expect((request.request.body as PartialUpdateRealtimeAgentDefinitionRequest).openai_config).toBe(4);
    });
});

/** A trimmed `GET /api/realtime-voices/` answer: the picker must list exactly what the server sends per provider. */
const VOICES_RESPONSE = {
    openai: [
        { id: 'marin', name: 'Marin', description: 'Recommended' },
        { id: 'cedar', name: 'Cedar', description: 'Recommended' },
        { id: 'alloy', name: 'Alloy' },
    ],
    gemini: [
        { id: 'Zephyr', name: 'Zephyr' },
        { id: 'Puck', name: 'Puck' },
        { id: 'Sulafat', name: 'Sulafat' },
    ],
};

describe('AgentDefinitionRealtimeSettingsDialogComponent voice picker', () => {
    let fixture: ComponentFixture<AgentDefinitionRealtimeSettingsDialogComponent>;
    let http: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    let dialogRef: FakeDialogRef;
    let voicesResponse: typeof VOICES_RESPONSE;

    // Only the voice catalog is answered; the provider config lists stay unanswered.
    function openWithVoices(
        data: AgentDefinitionRealtimeSettingsDialogData = STORED,
        voices: typeof VOICES_RESPONSE = VOICES_RESPONSE
    ): HTMLElement {
        dialogRef = createFakeDialogRef();
        voicesResponse = voices;
        TestBed.configureTestingModule({
            imports: [AgentDefinitionRealtimeSettingsDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled: true } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AgentDefinitionRealtimeSettingsDialogComponent);
        fixture.detectChanges();
        answerVoices();
        return fixture.nativeElement as HTMLElement;
    }

    // The catalog may be fetched on open or on a provider switch: answer it whenever it is asked for.
    function answerVoices(): void {
        http.match({ method: 'GET', url: '/api/realtime-voices/' }).forEach((request) => request.flush(voicesResponse));
        fixture.detectChanges();
    }

    function clickButton(host: HTMLElement, text: string): void {
        Array.from(host.querySelectorAll<HTMLButtonElement>('button'))
            .find((button) => button.textContent!.trim() === text)!
            .click();
        fixture.detectChanges();
        answerVoices();
    }

    function voiceOptions(host: HTMLElement): HTMLButtonElement[] {
        host.querySelector<HTMLButtonElement>('app-voice-selector button[aria-expanded]')!.click();
        fixture.detectChanges();
        // The list opens in a CDK overlay, outside the dialog host.
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        return Array.from(overlay.querySelectorAll<HTMLButtonElement>('button[aria-pressed]'));
    }

    it.each([
        { provider: 'Gemini', names: ['Default', 'Zephyr', 'Puck', 'Sulafat'], pickedId: 'Sulafat' },
        { provider: 'OpenAI', names: ['Default', 'Marin', 'Cedar', 'Alloy'], pickedId: 'alloy' },
    ])(
        'lists Default, then the $provider voices of the catalog, and saves the picked id',
        ({ provider, names, pickedId }) => {
            const host = openWithVoices();
            clickButton(host, provider);

            const options = voiceOptions(host);
            expect(options.map((option) => option.querySelector('.dropdown-item__name')!.textContent!.trim())).toEqual(
                names
            );

            options[options.length - 1].click();
            fixture.detectChanges();
            clickButton(host, 'Save');

            const request = http.expectOne({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });
            expect((request.request.body as PartialUpdateRealtimeAgentDefinitionRequest).voice).toBe(pickedId);
        }
    );

    it('keeps a free-form voice id for ElevenLabs and saves what was typed', () => {
        const host = openWithVoices();
        clickButton(host, 'ElevenLabs');

        expect(host.querySelector('app-voice-selector')).toBeNull();
        const field = host.querySelector<HTMLInputElement>('input[aria-label="Voice"]')!;
        field.value = '21m00Tcm4TlvDq8ikWAM';
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        clickButton(host, 'Save');

        const request = http.expectOne({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });
        expect((request.request.body as PartialUpdateRealtimeAgentDefinitionRequest).voice).toBe(
            '21m00Tcm4TlvDq8ikWAM'
        );
    });

    function savedVoice(): string | undefined {
        const request = http.expectOne({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });
        const voice = (request.request.body as PartialUpdateRealtimeAgentDefinitionRequest).voice;
        request.flush({ ...STORED.realtime, voice });
        fixture.detectChanges();
        return voice;
    }

    it.each([
        { given: 'Gemini, which does not offer it', switchTo: 'Gemini', voices: VOICES_RESPONSE, savedAfterSwitch: '' },
        {
            given: 'Gemini, which offers it too',
            switchTo: 'Gemini',
            voices: { ...VOICES_RESPONSE, gemini: [...VOICES_RESPONSE.gemini, { id: 'marin', name: 'Marin' }] },
            savedAfterSwitch: 'marin',
        },
        // ElevenLabs takes free-form ids and has no catalog to check one against.
        { given: 'ElevenLabs', switchTo: 'ElevenLabs', voices: VOICES_RESPONSE, savedAfterSwitch: '' },
    ])(
        'saves the voice a switch to $given leaves, and the stored voice on switching back',
        ({ switchTo, voices, savedAfterSwitch }) => {
            const host = openWithVoices(STORED, voices);

            clickButton(host, switchTo);
            clickButton(host, 'Save');
            expect(savedVoice()).toBe(savedAfterSwitch);

            clickButton(host, 'OpenAI');
            clickButton(host, 'Save');
            expect(savedVoice()).toBe('marin');
        }
    );

    it('blocks saving a stored voice the provider does not offer until another voice is picked', () => {
        const host = openWithVoices({
            ...STORED,
            realtime: { ...STORED.realtime, openai_config: null, gemini_config: 3, voice: 'alloy' },
        });
        const saveButton = (): HTMLButtonElement =>
            Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(
                (button) => button.textContent!.trim() === 'Save'
            )!;

        expect(host.querySelector('[role="alert"]')!.textContent).toContain('alloy');
        expect(saveButton().disabled).toBe(true);
        // The keyboard shortcut saves without the button, so it must be blocked too.
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { code: 'KeyS', ctrlKey: true }));
        http.expectNone({ method: 'PATCH', url: '/api/realtime-agent-definitions/7/' });

        voiceOptions(host)
            .find((option) => option.querySelector('.dropdown-item__name')!.textContent!.trim() === 'Default')!
            .click();
        fixture.detectChanges();

        expect(host.querySelector('[role="alert"]')).toBeNull();
        expect(saveButton().disabled).toBe(false);
        clickButton(host, 'Save');
        expect(savedVoice()).toBe('');
    });
});
