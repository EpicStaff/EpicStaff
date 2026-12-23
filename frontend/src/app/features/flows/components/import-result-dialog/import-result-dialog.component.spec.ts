import { DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ImportResult, SkippedImportEntry } from '../../../../core/models/import-result.model';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { ImportResultDialogComponent } from './import-result-dialog.component';

/** jsdom has no ResizeObserver; the dialog watches its summary strip with one. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

const VOICE_CONFIG_LEFT_OUT: SkippedImportEntry = {
    entity_type: 'OpenAIRealtimeConfig',
    entity_id: 4,
    name: 'Voice assistant',
    reason: 'disabled',
};

function render(importResult: ImportResult): HTMLElement {
    TestBed.configureTestingModule({
        imports: [ImportResultDialogComponent],
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
            provideFakeDialogRef(),
            { provide: DIALOG_DATA, useValue: { importResult } },
        ],
    });
    const fixture = TestBed.createComponent(ImportResultDialogComponent);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function text(host: HTMLElement, selector: string): string | undefined {
    return host.querySelector(selector)?.textContent?.trim();
}

const ELEVENLABS_CONFIG_LEFT_OUT: SkippedImportEntry = {
    entity_type: 'ElevenLabsRealtimeConfig',
    entity_id: 9,
    name: 'Phone line',
    reason: 'disabled',
};

function legacyEntry(entityType: string, entityId: number): SkippedImportEntry {
    return { entity_type: entityType, entity_id: entityId, name: null, reason: 'unsupported' };
}

describe('ImportResultDialogComponent', () => {
    it.each([
        { skippedEntries: 'none', skipped: undefined, skippedCounts: null },
        { skippedEntries: 'an empty list', skipped: [], skippedCounts: null },
        {
            skippedEntries: 'a voice config',
            skipped: [VOICE_CONFIG_LEFT_OUT],
            skippedCounts: ['1 OpenAI Realtime Model Configuration'],
        },
        {
            skippedEntries: 'voice configs of two types',
            skipped: [
                ELEVENLABS_CONFIG_LEFT_OUT,
                VOICE_CONFIG_LEFT_OUT,
                { ...ELEVENLABS_CONFIG_LEFT_OUT, entity_id: 10, name: 'Front desk' },
            ],
            skippedCounts: ['2 ElevenLabs Realtime Model Configuration', '1 OpenAI Realtime Model Configuration'],
        },
    ])(
        'counts and lists only the imported entities when the server reports $skippedEntries skipped',
        ({ skipped, skippedCounts }) => {
            const host = render({
                Flow: {
                    total: 2,
                    created: { count: 1, items: [{ id: 1, name: 'Billing' }] },
                    reused: { count: 1, items: [{ id: 2, name: 'Support' }] },
                },
                PythonCodeTool: {
                    total: 3,
                    created: {
                        count: 3,
                        items: [
                            { id: 3, name: 'Writer' },
                            { id: 4, name: 'Editor' },
                            { id: 5, name: 'Reviewer' },
                        ],
                    },
                    reused: { count: 0, items: [] },
                },
                skipped,
            });

            expect(text(host, '.summary-title .summary-count')).toBe('5');
            expect(text(host, '.created-count')).toBe('4');
            expect(text(host, '.reused-count')).toBe('1');
            expect(host.querySelectorAll('.summary-list .summary-item')).toHaveLength(2);
            expect(host.querySelectorAll('.entity-group')).toHaveLength(2);
            // What was left out is counted per entity type, in the order the file lists them.
            const skippedNote = text(host, '[data-test="import-result-skipped"]');
            if (skippedCounts === null) {
                expect(skippedNote).toBeUndefined();
            } else {
                const positions = skippedCounts.map((count) => skippedNote!.indexOf(count));
                expect(positions.every((position) => position >= 0)).toBe(true);
                expect(positions).toEqual([...positions].sort((left, right) => left - right));
            }
        }
    );

    it.each([
        {
            skippedEntries: 'none',
            skipped: [],
            disabledLine: undefined,
            unsupportedLine: undefined,
        },
        {
            skippedEntries: 'legacy entries only',
            skipped: [legacyEntry('Agent', 1), legacyEntry('Project', 2), legacyEntry('Agent', 3)],
            disabledLine: undefined,
            unsupportedLine: 'Not imported (no longer supported): 2 Agent (legacy), 1 Project (legacy)',
        },
        {
            skippedEntries: 'legacy entries and a voice config',
            skipped: [VOICE_CONFIG_LEFT_OUT, legacyEntry('CrewNode', 5), legacyEntry('CrewTag', 6)],
            disabledLine: 'Not imported (voice is off on this server): 1 OpenAI Realtime Model Configuration',
            unsupportedLine: 'Not imported (no longer supported): 1 Crew Node (legacy), 1 Project Tag (legacy)',
        },
    ])(
        'groups what the server left out by reason when it reports $skippedEntries',
        ({ skipped, disabledLine, unsupportedLine }) => {
            const host = render({ skipped });

            expect(text(host, '[data-test="import-result-skipped"]')).toBe(disabledLine);
            expect(text(host, '[data-test="import-result-unsupported"]')).toBe(unsupportedLine);
        }
    );

    it.each([
        { reported: 'no warnings', warnings: undefined, shown: [] },
        { reported: 'an empty list', warnings: [], shown: [] },
        {
            reported: 'two warnings',
            warnings: ['Approvers of "Sign-off" were removed.', 'Approvers of "Legal" were removed.'],
            shown: ['Approvers of "Sign-off" were removed.', 'Approvers of "Legal" were removed.'],
        },
    ])('shows each warning the server reports as its own note when it reports $reported', ({ warnings, shown }) => {
        const host = render({ warnings });

        const notes = Array.from(host.querySelectorAll('app-warning-note'), (note) => note.textContent?.trim());
        expect(notes).toEqual(shown);
    });
});
