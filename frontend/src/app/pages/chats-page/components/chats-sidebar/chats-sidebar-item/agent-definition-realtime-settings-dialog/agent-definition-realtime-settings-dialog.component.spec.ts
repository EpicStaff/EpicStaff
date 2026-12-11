import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { PartialUpdateRealtimeAgentDefinitionRequest } from '../../../../../../features/agent-definitions/models/realtime-agent-definition.model';
import { ConfigService } from '../../../../../../services/config';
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
                { provide: DialogRef, useValue: { close: () => undefined, keydownEvents: new Subject() } },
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
});
