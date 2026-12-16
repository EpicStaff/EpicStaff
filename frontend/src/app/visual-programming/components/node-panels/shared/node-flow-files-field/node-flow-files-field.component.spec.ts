import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';

import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';
import { NodeFlowFilesFieldComponent } from './node-flow-files-field.component';
import {
    FLOW_FILE_ROWS,
    FLOW_FILES_PICKER_TEST_ID,
    flowFileRowControl,
    openFlowFilesPicker,
    provideFlowFiles,
    toggleFlowFile,
} from './node-flow-files-field.testing';

/** A node panel's form holding the field: a code node's (`viewOnly` false) or a File Extractor's (true). */
@Component({
    imports: [ReactiveFormsModule, NodeFlowFilesFieldComponent],
    template: `<app-node-flow-files-field
        [formControl]="picks"
        [viewOnly]="viewOnly()"
    />`,
})
class PanelFormHostComponent {
    readonly picks = new FormControl<(number | null)[]>([], { nonNullable: true });
    readonly viewOnly = signal(false);
}

/** The app's hidden-item lock on a file, as it names itself. */
const HIDDEN_FILE_LOCK = '[aria-label="You don\'t have access to this file"]';

/** The picker's list may observe its size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('NodeFlowFilesFieldComponent', () => {
    let fixture: ComponentFixture<PanelFormHostComponent>;
    let host: PanelFormHostComponent;
    let openFlowFiles: ReturnType<typeof vi.fn>;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** Renders the field over the flow `rows`, holding the picks `value`. */
    function render(
        { value = [], viewOnly = false, rows = FLOW_FILE_ROWS } = {} as {
            value?: (number | null)[];
            viewOnly?: boolean;
            rows?: typeof FLOW_FILE_ROWS;
        }
    ): void {
        openFlowFiles = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FlowFilesDialogService, useValue: { open: openFlowFiles } },
            ],
        });
        provideFlowFiles(rows);
        fixture = TestBed.createComponent(PanelFormHostComponent);
        host = fixture.componentInstance;
        host.picks.setValue(value);
        host.viewOnly.set(viewOnly);
        fixture.detectChanges();
    }

    it.each([
        { item: 'folder', path: 'finance/', reason: 'Your role lacks Edit on "finance/" or on something inside it.' },
        { item: 'file', path: 'budget.xlsx', reason: 'Your role lacks Edit on "budget.xlsx".' },
    ])('greys a $item row whose Edit the reader lacks in a code node, and it cannot be chosen', ({ path, reason }) => {
        render();

        openFlowFilesPicker(fixture, path);
        const control = flowFileRowControl(path)!;
        expect(control.getAttribute('aria-label')).toBe(`${path}. ${reason}`);

        // A click anywhere on the row, then on its control (and Save, when the list asks for it).
        control.parentElement!.click();
        fixture.detectChanges();
        toggleFlowFile(fixture, path);

        expect(host.picks.value).toEqual([]);
    });

    it('lets a File Extractor or Audio node choose a row whose Edit the reader lacks: it needs View only', () => {
        render({ viewOnly: true });

        toggleFlowFile(fixture, 'finance/');

        expect(host.picks.value).toEqual([14]);
    });

    it('keeps a pick of a file the reader cannot see in every value it emits', () => {
        render({ value: [null] });
        const emitted: (number | null)[][] = [];
        host.picks.valueChanges.subscribe((value) => emitted.push(value));

        toggleFlowFile(fixture, 'notes.txt');
        toggleFlowFile(fixture, 'notes.txt');

        expect(emitted).toHaveLength(2);
        expect(emitted[0]).toHaveLength(2);
        expect(emitted[0]).toEqual(expect.arrayContaining([null, 21]));
        expect(emitted[1]).toEqual([null]);
    });

    it('lists a row of a file the reader cannot see by its name with a lock, disabled, and choosing it changes nothing', () => {
        render();
        const emitted: (number | null)[][] = [];
        host.picks.valueChanges.subscribe((value) => emitted.push(value));
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLElement>(`[data-testid="${FLOW_FILES_PICKER_TEST_ID}"]`)!
            .click();
        fixture.detectChanges();

        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        const name = Array.from(overlay.querySelectorAll<HTMLElement>('*')).find(
            (element) => element.children.length === 0 && element.textContent?.trim() === 'salaries.xlsx'
        )!;
        let row: HTMLElement = name;
        while (!row.querySelector(HIDDEN_FILE_LOCK) && row.parentElement && row.parentElement !== overlay) {
            row = row.parentElement;
        }
        expect(row.querySelector(HIDDEN_FILE_LOCK)).not.toBeNull();
        expect(row.querySelector('input:disabled, button:disabled, [aria-disabled="true"]')).not.toBeNull();

        name.click();
        row.querySelector<HTMLElement>('input, button')?.click();
        fixture.detectChanges();
        Array.from(overlay.querySelectorAll<HTMLButtonElement>('button'))
            .find((button) => button.textContent?.trim() === 'Save')
            ?.click();
        fixture.detectChanges();

        expect(emitted).toEqual([]);
        expect(host.picks.value).toEqual([]);
    });

    it('says the flow has no files yet and opens Flow files from its link', () => {
        render({ rows: [] });
        const field = fixture.nativeElement as HTMLElement;

        expect(field.textContent).toContain('This flow has no files yet.');
        const link = Array.from(field.querySelectorAll<HTMLElement>('a, button')).find(
            (element) => element.textContent?.trim() === 'Open flow files'
        );
        link!.click();

        expect(openFlowFiles).toHaveBeenCalledTimes(1);
    });
});
