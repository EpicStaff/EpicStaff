import { DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from '../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CDT_SECTION_COLOR_OPTIONS } from '../../../../core/models/cdt-section.model';
import { CdtGroupDialogComponent, CdtGroupDialogData } from './cdt-group-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('CdtGroupDialogComponent', () => {
    let fixture: ComponentFixture<CdtGroupDialogComponent>;
    let dialogRef: FakeDialogRef;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
    });

    afterEach(() => vi.unstubAllGlobals());

    function open(
        data: CdtGroupDialogData = { mode: 'edit', name: 'Billing', color: CDT_SECTION_COLOR_OPTIONS[0].hex }
    ): void {
        TestBed.configureTestingModule({
            imports: [CdtGroupDialogComponent],
            // Icons load their SVG over HTTP.
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideFakeDialogRef(dialogRef),
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        fixture = TestBed.createComponent(CdtGroupDialogComponent);
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function button(label: string): HTMLButtonElement {
        return Array.from(host().querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        )!;
    }

    function typeName(text: string): HTMLInputElement {
        const input = host().querySelector<HTMLInputElement>('#cdt-group-name')!;
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        return input;
    }

    it.each<[string, () => void]>([
        ['Esc', () => pressEscape(dialogRef)],
        ['Cancel', () => button('Cancel').click()],
        [
            'the close button',
            () => host().querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!.click(),
        ],
    ])('closes with nothing to save on %s', (_case, dismiss) => {
        open();
        typeName('Refunds');

        dismiss();

        expect(closeResults(dialogRef.close)).toEqual([undefined]);
    });

    // A stray click next to it must not lose the typed name.
    it('stays open on a backdrop click', () => {
        open();
        typeName('Refunds');

        clickBackdrop(dialogRef);

        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it.each<[string, (input: HTMLInputElement) => void]>([
        ['Save', () => button('Save changes').click()],
        [
            'Enter in the name',
            (input) => input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true })),
        ],
    ])('closes with the trimmed name and the picked colour on %s', (_case, submit) => {
        open({ mode: 'create' });
        const input = typeName('  Refunds  ');
        const colour = CDT_SECTION_COLOR_OPTIONS[2];
        host().querySelector<HTMLButtonElement>(`[aria-label="Colour: ${colour.id}"]`)!.click();
        fixture.detectChanges();

        submit(input);

        expect(closeResults(dialogRef.close)).toEqual([{ name: 'Refunds', color: colour.hex }]);
    });
});
