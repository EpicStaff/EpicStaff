import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ImportResult, SkippedImportEntry } from '../../../../core/models/import-result.model';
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
};

function render(importResult: ImportResult): HTMLElement {
    TestBed.configureTestingModule({
        imports: [ImportResultDialogComponent],
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: DialogRef, useValue: { close: vi.fn() } },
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

describe('ImportResultDialogComponent', () => {
    it.each([
        { skippedEntries: 'none', skipped: [] },
        { skippedEntries: 'a voice config', skipped: [VOICE_CONFIG_LEFT_OUT] },
    ])('counts and lists only the imported entities when the server reports $skippedEntries skipped', ({ skipped }) => {
        const host = render({
            Flow: {
                total: 2,
                created: { count: 1, items: [{ id: 1, name: 'Billing' }] },
                reused: { count: 1, items: [{ id: 2, name: 'Support' }] },
            },
            Agent: {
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
    });
});
