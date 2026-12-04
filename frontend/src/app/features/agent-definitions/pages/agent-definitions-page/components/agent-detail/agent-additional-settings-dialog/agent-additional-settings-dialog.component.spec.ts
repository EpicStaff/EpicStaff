import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NEVER } from 'rxjs';

import {
    AgentAdditionalSettingsData,
    AgentAdditionalSettingsDialogComponent,
} from './agent-additional-settings-dialog.component';

const DATA: AgentAdditionalSettingsData = {
    openai_config: null,
    elevenlabs_config: null,
    gemini_config: null,
    voice: null,
    max_iter: 20,
    max_rpm: 10,
    max_execution_time: 60,
    max_retry_limit: 2,
    cache: false,
    max_tool_calls: 15,
    tool_timeout: 300,
    max_consecutive_failures: 3,
    schema_max_retries: 2,
};

function render(): ComponentFixture<AgentAdditionalSettingsDialogComponent> {
    TestBed.configureTestingModule({
        imports: [AgentAdditionalSettingsDialogComponent],
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: DIALOG_DATA, useValue: DATA },
            { provide: DialogRef, useValue: { close: () => undefined, keydownEvents: NEVER } },
        ],
    });
    const fixture = TestBed.createComponent(AgentAdditionalSettingsDialogComponent);
    fixture.detectChanges();
    return fixture;
}

function tabButtons(fixture: ComponentFixture<AgentAdditionalSettingsDialogComponent>): HTMLButtonElement[] {
    return Array.from(fixture.nativeElement.querySelectorAll('.tabs app-tab-button button'));
}

// jsdom has no ResizeObserver; the selects in the voice tab show their tooltip only on overflow.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentAdditionalSettingsDialogComponent', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it('shows the tabs Voice, Execution, Advanced in that order', () => {
        const fixture = render();

        expect(tabButtons(fixture).map((button) => button.textContent?.trim())).toEqual([
            'Voice',
            'Execution',
            'Advanced',
        ]);
    });

    it('opens on the Voice tab: the first tab button is active and only the voice panel is visible', () => {
        const fixture = render();
        const host: HTMLElement = fixture.nativeElement;

        expect(tabButtons(fixture).map((button) => button.getAttribute('aria-pressed'))).toEqual([
            'true',
            'false',
            'false',
        ]);
        expect(host.querySelector('app-voice-tab')?.classList.contains('visible-tab')).toBe(true);
        expect(host.querySelector('app-execution-tab')?.classList.contains('visible-tab')).toBe(false);
        expect(host.querySelector('app-advanced-tab')?.classList.contains('visible-tab')).toBe(false);
    });
});
