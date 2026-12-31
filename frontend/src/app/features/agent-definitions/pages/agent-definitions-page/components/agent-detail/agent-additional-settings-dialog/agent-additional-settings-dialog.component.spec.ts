import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../../../../../services/config';
import { createFakeDialogRef } from '../../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import {
    AgentAdditionalSettingsData,
    AgentAdditionalSettingsDialogComponent,
    AgentAdditionalSettingsResult,
} from './agent-additional-settings-dialog.component';

// jsdom has no ResizeObserver; the buttons' collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const STORED: AgentAdditionalSettingsData = {
    openai_config: null,
    elevenlabs_config: null,
    gemini_config: null,
    voice: null,
    max_iter: 20,
    max_rpm: 10,
    max_execution_time: 60,
    max_retry_limit: 2,
    max_tool_calls: 15,
    tool_timeout: 300,
    max_consecutive_failures: 3,
    schema_max_retries: 2,
};

describe('AgentAdditionalSettingsDialogComponent voice', () => {
    let fixture: ComponentFixture<AgentAdditionalSettingsDialogComponent>;
    let closedWith: (AgentAdditionalSettingsResult | undefined)[];
    let http: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // The settings lists load over HTTP and stay unanswered unless a test answers them.
    function open(data: AgentAdditionalSettingsData, isRealtimeEnabled = true): HTMLElement {
        closedWith = [];
        TestBed.configureTestingModule({
            imports: [AgentAdditionalSettingsDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DialogRef,
                    useValue: {
                        ...createFakeDialogRef(),
                        close: (result?: AgentAdditionalSettingsResult) => closedWith.push(result),
                    },
                },
                { provide: DIALOG_DATA, useValue: data },
                { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AgentAdditionalSettingsDialogComponent);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function clickSave(host: HTMLElement): void {
        Array.from(host.querySelectorAll<HTMLElement>('app-button'))
            .find((button) => button.textContent!.includes('Save changes'))!
            .click();
    }

    /** Opens the select labelled `label` and picks the option named `option`, as a user would. */
    function pickOption(host: HTMLElement, label: string, option: string): void {
        Array.from(host.querySelectorAll<HTMLElement>('app-select'))
            .find((select) => select.textContent!.includes(label))!
            .querySelector<HTMLButtonElement>('[data-test="select-trigger"]')!
            .click();
        fixture.detectChanges();
        // The options render in a CDK overlay attached to the document body, outside the dialog's host.
        Array.from(document.querySelectorAll<HTMLButtonElement>('[data-test="select-option"]'))
            .find((button) => button.textContent!.trim() === option)!
            .click();
        fixture.detectChanges();
    }

    // The server checks the voice only when the save changes the voice or a provider config, so a stored voice
    // the provider does not offer blocks Save only then.
    it.each([
        {
            given: 'an OpenAI agent switched to Gemini, which does not offer its voice',
            stored: { openai_config: 4, voice: 'alloy' },
            switchTo: 'Gemini',
            pickGeminiConfig: null,
            savedVoices: [''],
        },
        {
            given: 'a Gemini agent keeping, untouched, a stored voice Gemini does not offer',
            stored: { gemini_config: 3, voice: 'alloy' },
            switchTo: null,
            pickGeminiConfig: null,
            savedVoices: ['alloy'],
        },
        {
            given: 'a Gemini agent with a voice Gemini does not offer, moved to another Gemini config',
            stored: { gemini_config: 3, voice: 'alloy' },
            switchTo: null,
            pickGeminiConfig: 'Gemini Five',
            savedVoices: [],
        },
    ])(
        'blocks a voice the provider does not offer only when the save would send it: $given',
        ({ stored, switchTo, pickGeminiConfig, savedVoices }) => {
            const host = open({ ...STORED, ...stored });
            http.expectOne('/api/realtime-voices/').flush({
                openai: [{ id: 'alloy', name: 'Alloy' }],
                gemini: [{ id: 'Puck', name: 'Puck' }],
            });
            fixture.detectChanges();
            if (switchTo) {
                Array.from(host.querySelectorAll<HTMLButtonElement>('button'))
                    .find((button) => button.textContent!.trim() === switchTo)!
                    .click();
                fixture.detectChanges();
            }
            if (pickGeminiConfig) {
                http.expectOne('/api/gemini-realtime-configs/').flush({
                    results: [
                        { id: 3, custom_name: 'Gemini Three' },
                        { id: 5, custom_name: 'Gemini Five' },
                    ],
                });
                fixture.detectChanges();
                pickOption(host, 'Gemini model configuration', pickGeminiConfig);
            }

            clickSave(host);

            expect(closedWith.map((result) => result!.voice)).toEqual(savedVoices);
        }
    );

    it('keeps the link to a provider config in the recycle bin when other settings are saved', () => {
        const host = open({ ...STORED, gemini_config: 3, voice: 'Puck' });
        http.expectOne('/api/gemini-realtime-configs/').flush({ results: [] });
        http.expectOne((request) => request.url === '/api/gemini-realtime-configs/recycle-bin/').flush({
            count: 1,
            next: null,
            previous: null,
            results: [{ id: 3, name: 'Old line' }],
        });
        fixture.detectChanges();

        clickSave(host);

        expect(closedWith).toEqual([expect.objectContaining({ gemini_config: 3, voice: 'Puck' })]);
    });

    /** The dialog's buttons by name, and the names of those shown pressed (the open tab). */
    function buttons(host: HTMLElement): { names: string[]; pressed: string[] } {
        const all = Array.from(host.querySelectorAll<HTMLButtonElement>('button'));
        const name = (button: HTMLButtonElement): string =>
            button.getAttribute('aria-label') ?? button.textContent!.trim();
        return {
            names: all.map(name),
            pressed: all.filter((button) => button.getAttribute('aria-pressed') === 'true').map(name),
        };
    }

    it('opens on the Voice tab while voice is on', () => {
        const { names, pressed } = buttons(open(STORED, true));

        expect(names).toContain('Voice');
        expect(pressed).toContain('Voice');
    });

    it('has no Voice tab and opens on Execution while voice is off', () => {
        const { names, pressed } = buttons(open(STORED, false));

        expect(names).not.toContain('Voice');
        expect(pressed).toContain('Execution');
    });
});
