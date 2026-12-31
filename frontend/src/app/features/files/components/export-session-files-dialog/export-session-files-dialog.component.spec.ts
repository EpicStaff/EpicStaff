import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { SessionOutputFile } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { ExportSessionFilesDialogComponent } from './export-session-files-dialog.component';

// A file the run wrote that the user cannot view comes with its name only: no id, no path.
const OUTPUT_FILES: SessionOutputFile[] = [
    { id: 1, path: 'out/report.txt', name: 'report.txt', added_at: '2026-12-01T10:00:00Z' },
    { id: 2, path: 'out/data.json', name: 'data.json', added_at: '2026-12-01T10:00:01Z' },
    { id: null, path: null, name: 'salaries.csv', added_at: '2026-12-01T10:00:02Z' },
];

function render(): {
    fixture: ComponentFixture<ExportSessionFilesDialogComponent>;
    host: HTMLElement;
    downloadZip: ReturnType<typeof vi.fn>;
    warning: ReturnType<typeof vi.fn>;
} {
    const downloadZip = vi.fn(() => of({ blob: new Blob(['zip']), skipped: { count: 0, names: [] } }));
    const warning = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            provideFakeDialogRef(),
            { provide: DIALOG_DATA, useValue: { sessionId: 's-1', outputFiles: OUTPUT_FILES } },
            { provide: StorageApiService, useValue: { downloadZip } },
            { provide: ToastService, useValue: { warning, error: vi.fn() } },
        ],
    });
    const fixture = TestBed.createComponent(ExportSessionFilesDialogComponent);
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, downloadZip, warning };
}

function rowNamed(host: HTMLElement, name: string): HTMLElement {
    return Array.from(host.querySelectorAll<HTMLElement>('.files-dialog__item')).find((row) =>
        row.textContent?.includes(name)
    )!;
}

function clickDownload(host: HTMLElement): void {
    Array.from(host.querySelectorAll<HTMLElement>('app-button'))
        .find((button) => button.textContent?.trim() === 'Download')!
        .querySelector('button')!
        .click();
}

/** jsdom has no ResizeObserver, which the overflow tooltip on the shell title needs. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ExportSessionFilesDialogComponent', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // jsdom has no object URLs; the download itself is not what these check.
        Object.assign(URL, { createObjectURL: () => 'blob:zip', revokeObjectURL: () => undefined });
    });
    afterEach(() => vi.unstubAllGlobals());

    it('lists a file the user cannot view by name with a lock, with nothing to pick or open', () => {
        const { host } = render();

        const hidden = rowNamed(host, 'salaries.csv');
        expect(hidden.querySelector(`[aria-label="You don't have access to this file"]`)).not.toBeNull();
        expect(hidden.querySelector('[role="checkbox"]')).toBeNull();
        expect(hidden.querySelector('[aria-label="Open in storage"]')).toBeNull();
        expect(rowNamed(host, 'report.txt').querySelector('[aria-label="Open in storage"]')).not.toBeNull();
    });

    it('downloads only the files the user can view', () => {
        const { host, downloadZip } = render();

        clickDownload(host);

        expect(downloadZip).toHaveBeenCalledExactlyOnceWith(['out/report.txt', 'out/data.json']);
    });

    it('tells the user which files the download left out', () => {
        const { host, downloadZip, warning } = render();
        downloadZip.mockReturnValueOnce(
            of({ blob: new Blob(['zip']), skipped: { count: 1, names: ['out/data.json'] } })
        );

        clickDownload(host);

        expect(warning).toHaveBeenCalledExactlyOnceWith(
            "1 file was left out of the download because you can't export it: out/data.json."
        );
    });
    it('filters the files the user cannot view by the search too', () => {
        const { fixture, host } = render();

        const search = host.querySelector<HTMLInputElement>('.files-dialog__search-input')!;
        search.value = 'report';
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(host.textContent).toContain('report.txt');
        expect(host.textContent).not.toContain('salaries.csv');
    });
});
