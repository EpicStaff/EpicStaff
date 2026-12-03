import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ReactiveFormsModule } from '@angular/forms';
import { ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { VoiceDefaults } from '@shared/models';
import { FullLLMConfigService, RealtimeVoicesMap } from '@shared/services';
import { EMPTY, of } from 'rxjs';

import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    AgentAdditionalSettingsData,
    AgentAdditionalSettingsDialogComponent,
    AgentAdditionalSettingsResult,
} from './agent-additional-settings-dialog.component';
import { VoiceTabComponent } from './tabs';

const VOICES: RealtimeVoicesMap = {
    openai: [
        { id: 'alloy', name: 'Alloy' },
        { id: 'echo', name: 'Echo' },
    ],
    gemini: [
        { id: 'Kore', name: 'Kore' },
        { id: 'Puck', name: 'Puck' },
    ],
};

/** An agent with no voice settings yet. */
const NEW_VOICE_SETTINGS: AgentAdditionalSettingsData = {
    fcm_llm_config: null,
    openai_config: null,
    elevenlabs_config: null,
    gemini_config: null,
    voice: null,
    newVoiceSettings: true,
    max_iter: 20,
    max_rpm: 10,
    max_execution_time: 600,
    max_retry_limit: 2,
    cache: true,
    max_tool_calls: 15,
    tool_timeout: 300,
    max_consecutive_failures: 3,
    schema_max_retries: 2,
};

const NO_VOICE_DEFAULTS: VoiceDefaults = { provider: null, voice_by_provider: {}, language: null, stop_prompt: null };

// jsdom has no ResizeObserver; the config pickers' overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentAdditionalSettingsDialogComponent voice defaults', () => {
    let fixture: ComponentFixture<AgentAdditionalSettingsDialogComponent>;
    let closedWith: (AgentAdditionalSettingsResult | undefined)[];

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(data: AgentAdditionalSettingsData, myVoice: Partial<VoiceDefaults>): void {
        closedWith = [];
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: DialogRef,
                    useValue: {
                        close: (result?: AgentAdditionalSettingsResult) => closedWith.push(result),
                        keydownEvents: EMPTY,
                    },
                },
                {
                    provide: FullLLMConfigService,
                    useValue: { fullConfigs: signal([]), getFullLLMConfigs: () => of([]) },
                },
                {
                    provide: ProfileService,
                    useValue: {
                        currentUserSignal: signal({
                            id: 7,
                            preferences: { voice: { ...NO_VOICE_DEFAULTS, ...myVoice } },
                        }),
                    },
                },
            ],
        });
        // Only the voice tab and the buttons are under test; the other tabs load data of their own.
        TestBed.overrideComponent(AgentAdditionalSettingsDialogComponent, {
            set: {
                imports: [ReactiveFormsModule, ButtonComponent, EnterSubmitDirective, VoiceTabComponent],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        fixture = TestBed.createComponent(AgentAdditionalSettingsDialogComponent);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('realtime-voices/'))
            .flush(VOICES);
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function provider(label: string): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('app-voice-tab app-radio-button button')).find(
            (option) => option.textContent?.trim() === label
        )!;
    }

    function pickedProvider(): string | undefined {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('app-voice-tab app-radio-button button'))
            .find((option) => option.getAttribute('aria-pressed') === 'true')
            ?.textContent?.trim();
    }

    function switchTo(label: string): void {
        provider(label).click();
        fixture.detectChanges();
    }

    /** The voice the dialog saves with. */
    function savedVoice(): string | undefined {
        Array.from(element().querySelectorAll<HTMLButtonElement>('.actions button'))
            .find((button) => button.textContent?.includes('Save changes'))!
            .click();
        return closedWith.at(-1)?.voice;
    }

    it.each([
        {
            myVoice: { provider: 'elevenlabs', voice_by_provider: { elevenlabs: 'voice-id', gemini: 'Kore' } },
            shown: 'ElevenLabs',
            voice: 'voice-id',
        },
        { myVoice: { provider: null, voice_by_provider: { openai: 'echo' } }, shown: 'OpenAI', voice: 'echo' },
        { myVoice: { provider: 'elevenlabs' }, shown: 'ElevenLabs', voice: '' },
        { myVoice: { provider: 'gemini', voice_by_provider: { openai: 'echo' } }, shown: 'Gemini', voice: 'Puck' },
        { myVoice: {}, shown: 'OpenAI', voice: 'alloy' },
    ] as const)('new realtime settings use my provider and its voice: $myVoice', ({ myVoice, shown, voice }) => {
        render(NEW_VOICE_SETTINGS, myVoice);

        expect(pickedProvider()).toBe(shown);
        expect(savedVoice()).toBe(voice);
    });

    it.each([
        { myVoice: { voice_by_provider: { openai: 'echo', gemini: 'Kore' } }, to: 'Gemini', voice: 'Kore' },
        { myVoice: { provider: 'gemini', voice_by_provider: { gemini: 'Kore' } }, to: 'OpenAI', voice: 'alloy' },
        { myVoice: { voice_by_provider: { openai: 'echo' } }, to: 'ElevenLabs', voice: '' },
    ] as const)('switching provider picks my voice for that provider: $to gets "$voice"', ({ myVoice, to, voice }) => {
        render(NEW_VOICE_SETTINGS, myVoice);

        switchTo(to);

        expect(pickedProvider()).toBe(to);
        expect(savedVoice()).toBe(voice);
    });

    it('existing realtime settings keep their values', () => {
        render(
            { ...NEW_VOICE_SETTINGS, newVoiceSettings: false, gemini_config: 4, voice: 'Puck' },
            { provider: 'elevenlabs', voice_by_provider: { gemini: 'Kore', elevenlabs: 'voice-id' } }
        );

        expect(pickedProvider()).toBe('Gemini');
        expect(savedVoice()).toBe('Puck');
    });
});
