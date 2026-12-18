import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { ConfirmationDialogComponent, ConfirmationDialogData } from './confirmation-dialog.component';

const BASE_DATA: ConfirmationDialogData = {
    title: 'Delete organization',
    message: '<strong>Acme</strong> will be deleted.',
    type: 'danger',
};

/** jsdom has no ResizeObserver, which the dialog's buttons use to collapse their labels. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

let dialogRef: { close: ReturnType<typeof vi.fn>; keydownEvents: Subject<KeyboardEvent>; config: object };

function render(data: ConfirmationDialogData): ComponentFixture<ConfirmationDialogComponent> {
    dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>(), config: {} };
    TestBed.configureTestingModule({
        imports: [ConfirmationDialogComponent],
        providers: [
            // The dialog's icons load their SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: DIALOG_DATA, useValue: data },
            { provide: DialogRef, useValue: dialogRef },
        ],
    });
    const fixture = TestBed.createComponent(ConfirmationDialogComponent);
    fixture.detectChanges();
    return fixture;
}

function query(fixture: ComponentFixture<ConfirmationDialogComponent>, selector: string): HTMLElement | null {
    return (fixture.nativeElement as HTMLElement).querySelector(selector);
}

describe('ConfirmationDialogComponent', () => {
    it('keeps a long breakdown collapsed until asked, then shows each value in place of its count', () => {
        const items = Array.from({ length: 20 }, (_, index) => ({
            label: `library-${index}`,
            count: 1,
            value: `1.0.${index} → 1.1.${index}`,
        }));
        const fixture = render({ ...BASE_DATA, type: 'warning', breakdown: { title: 'Libraries to update', items } });

        expect(query(fixture, '.breakdown-total')?.textContent?.trim()).toBe('20');
        expect(query(fixture, '.grid-collapsible.expanded')).toBeNull();
        query(fixture, '.breakdown-header')!.click();
        fixture.detectChanges();

        expect(query(fixture, '.grid-collapsible.expanded')).not.toBeNull();
        const values = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.breakdown-item-count'));
        expect(values).toHaveLength(20);
        expect(values[3].textContent?.trim()).toBe('1.0.3 → 1.1.3');
    });

    it('shows the count of a breakdown item that has no value', () => {
        const fixture = render({
            ...BASE_DATA,
            breakdown: { title: 'Flows', items: [{ label: 'flows', count: 4 }] },
        });

        expect(query(fixture, '.breakdown-item-count')?.textContent?.trim()).toBe('4');
    });

    it('answers "cancel" from its Cancel button', () => {
        const fixture = render(BASE_DATA);

        query(fixture, '.cancel-button button')!.click();

        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'cancel' });
    });

    it('leaves only Cancel when the caller cannot proceed', () => {
        const fixture = render({ ...BASE_DATA, hideConfirm: true });

        expect(query(fixture, '.confirm-button')).toBeNull();
        expect(query(fixture, '.cancel-button')).not.toBeNull();
    });

    it.each<[ConfirmationDialogData['type'], number]>([
        ['warning', 1],
        ['danger', 0],
    ])('lets Enter confirm a %s dialog %i time(s): a destructive action needs a click', (type, closes) => {
        render({ ...BASE_DATA, type });

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));

        expect(dialogRef.close).toHaveBeenCalledTimes(closes);
    });

    describe('verification', () => {
        const PHRASE = 'delete-Acme';

        function typePhrase(fixture: ComponentFixture<ConfirmationDialogComponent>, value: string): void {
            const input = query(fixture, '.verification-input') as HTMLInputElement;
            input.value = value;
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
        }

        function confirmButton(fixture: ComponentFixture<ConfirmationDialogComponent>): HTMLButtonElement {
            return query(fixture, '.confirm-button button') as HTMLButtonElement;
        }

        /** A click on the host reaches the dialog even while the inner native button is disabled. */
        function clickConfirmHost(fixture: ComponentFixture<ConfirmationDialogComponent>): void {
            query(fixture, '.confirm-button')!.click();
        }

        it('confirms once the exact phrase is typed', () => {
            const fixture = render({ ...BASE_DATA, verification: { phrase: PHRASE } });
            expect(confirmButton(fixture).disabled).toBe(true);

            typePhrase(fixture, PHRASE);
            confirmButton(fixture).click();

            expect(dialogRef.close).toHaveBeenCalledWith({ action: 'confirm', checked: false });
        });

        it.each([
            ['a trailing space', `${PHRASE} `],
            ['a leading space', ` ${PHRASE}`],
            ['different case', 'delete-acme'],
            ['a partial phrase', 'delete-Acm'],
        ])('does not confirm for %s', (_description, typed) => {
            const fixture = render({ ...BASE_DATA, verification: { phrase: PHRASE } });

            typePhrase(fixture, typed);
            clickConfirmHost(fixture);

            expect(confirmButton(fixture).disabled).toBe(true);
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        it('shows the phrase to type as text, never as markup', () => {
            const phrase = 'delete-<img src=x onerror=alert(1)>';
            const fixture = render({ ...BASE_DATA, verification: { phrase } });

            const label = query(fixture, '.verification-label') as HTMLLabelElement;
            expect(label.querySelector('img')).toBeNull();
            expect(label.textContent).toContain(phrase);
        });
    });
});
