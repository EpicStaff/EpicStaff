import { DialogRef } from '@angular/cdk/dialog';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { EnterSubmitDirective } from '@shared/directives';
import { Subject } from 'rxjs';

import { StringListComponent } from './string-list.component';

const NOT_HTTPS = 'Use an https address';

@Component({
    imports: [StringListComponent, ReactiveFormsModule, EnterSubmitDirective],
    template: `<div (appEnterSubmit)="submits = submits + 1">
        <app-string-list
            [formControl]="control"
            addButtonText="+ Add origin"
            rowLabel="Origin"
            [splitPattern]="splitPattern"
            [itemError]="itemError"
            [maxItems]="maxItems"
            [maxItemsText]="maxItemsText"
            [itemKey]="itemKey"
        />
    </div>`,
})
class HostComponent {
    readonly control = new FormControl<string[]>([], { nonNullable: true });
    splitPattern: RegExp | null = null;
    itemError: ((value: string) => string | null) | null = null;
    maxItems: number | null = null;
    maxItemsText = '';
    itemKey: ((value: string) => string) | null = null;
    submits = 0;
}

interface Options {
    split?: boolean;
    httpsOnly?: boolean;
    maxItems?: number;
    /** Counts values that differ only in case once against the cap. */
    countIgnoringCase?: boolean;
}

describe('StringListComponent', () => {
    let fixture: ComponentFixture<HostComponent>;
    let control: FormControl<string[]>;
    // The dialog hands keys to its content after they have passed the focused element, as the CDK overlay does.
    const dialogKeys = new Subject<KeyboardEvent>();

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [{ provide: DialogRef, useValue: { keydownEvents: dialogKeys } }],
        });
    });

    function setup(value: string[] | null, options: Options = {}): void {
        fixture = TestBed.createComponent(HostComponent);
        const host = fixture.componentInstance;
        host.splitPattern = options.split ? /[\s,]+/ : null;
        host.itemError = options.httpsOnly ? (text) => (text.startsWith('https://') ? null : NOT_HTTPS) : null;
        host.maxItems = options.maxItems ?? null;
        host.maxItemsText = options.maxItems ? `Up to ${options.maxItems} origins` : '';
        host.itemKey = options.countIgnoringCase ? (text) => text.toLowerCase() : null;
        control = host.control;
        control.setValue(value as string[]);
        fixture.detectChanges();
    }

    function rows(): HTMLInputElement[] {
        return Array.from(fixture.nativeElement.querySelectorAll('input'));
    }

    function values(): string[] {
        return rows().map((row) => row.value);
    }

    function type(row: number, text: string): void {
        const input = rows()[row];
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** Puts the cursor in the row, the text from `start` to `end` selected. */
    function select(row: number, start: number, end = start): HTMLInputElement {
        const input = rows()[row];
        input.focus();
        input.setSelectionRange(start, end);
        return input;
    }

    /** Pastes over the selection, as the browser does unless the list takes the paste. */
    async function paste(row: number, text: string, start: number, end = start): Promise<void> {
        const input = select(row, start, end);
        const event = new Event('paste', { bubbles: true, cancelable: true });
        Object.defineProperty(event, 'clipboardData', { value: { getData: () => text } });
        input.dispatchEvent(event);
        if (!event.defaultPrevented) {
            input.value = input.value.slice(0, start) + text + input.value.slice(end);
            input.dispatchEvent(new Event('input'));
        }
        fixture.detectChanges();
        await fixture.whenStable();
    }

    /** Types one character at the cursor, as the browser does unless the list takes it. */
    async function typeCharacter(row: number, character: string, caret: number): Promise<void> {
        const input = select(row, caret);
        const event = new InputEvent('beforeinput', {
            bubbles: true,
            cancelable: true,
            data: character,
            inputType: 'insertText',
        });
        input.dispatchEvent(event);
        if (!event.defaultPrevented) {
            input.value = input.value.slice(0, caret) + character + input.value.slice(caret);
            input.dispatchEvent(new Event('input'));
        }
        fixture.detectChanges();
        await fixture.whenStable();
    }

    /** Leaves the row, as tabbing out of it does (a row never focused cannot lose focus). */
    function blur(row: number): void {
        const input = rows()[row];
        input.focus();
        input.blur();
        fixture.detectChanges();
    }

    async function pressEnter(row: number): Promise<void> {
        const input = rows()[row];
        input.focus();
        const event = new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true });
        input.dispatchEvent(event);
        dialogKeys.next(event);
        fixture.detectChanges();
        await fixture.whenStable();
    }

    function removeButton(row: number): HTMLButtonElement {
        const button = fixture.nativeElement.querySelector(`[aria-label="Remove origin, row ${row + 1}"]`);
        if (!button) throw new Error(`No remove button on row ${row + 1}`);
        return button;
    }

    function clickAdd(): void {
        Array.from<HTMLButtonElement>(fixture.nativeElement.querySelectorAll('button'))
            .find((button) => button.textContent?.trim() === '+ Add origin')!
            .click();
        fixture.detectChanges();
    }

    it('sends the typed values trimmed, without blank rows, and drops a removed row', () => {
        setup([]);
        type(0, '  https://a.example ');
        clickAdd();
        type(1, '   ');
        clickAdd();
        type(2, 'https://b.example');
        expect(control.value).toEqual(['https://a.example', 'https://b.example']);

        removeButton(0).click();
        fixture.detectChanges();
        expect(control.value).toEqual(['https://b.example']);
    });

    it('splits a paste at separators, without blank pieces or repeats within it', async () => {
        setup(['https://a.example', ''], { split: true });

        await paste(1, ' ,, https://a.example https://b.example ,\n\n, https://b.example https://c.example', 0);

        expect(control.value).toEqual([
            'https://a.example',
            'https://a.example',
            'https://b.example',
            'https://c.example',
        ]);
    });

    it.each([
        {
            name: 'at the cursor in the middle of a row, the text after the cursor ending the last piece',
            value: ['https://a.examplehttps://d.example'],
            split: true,
            pasted: 'X https://b.example ',
            at: [0, 17, 17],
            sent: ['https://a.exampleX', 'https://b.example', 'https://d.example'],
        },
        {
            name: 'over the selection',
            value: ['https://old.example', 'https://z.example'],
            split: true,
            pasted: 'https://a.example,https://b.example',
            at: [0, 0, 19],
            sent: ['https://a.example', 'https://b.example', 'https://z.example'],
        },
        {
            name: 'without a separator, into the row as typed',
            value: ['https://a.example'],
            split: true,
            pasted: '/x',
            at: [0, 17, 17],
            sent: ['https://a.example/x'],
        },
        {
            name: 'with separators but no split pattern, into one row',
            value: [''],
            split: false,
            pasted: 'https://a.example, https://b.example',
            at: [0, 0, 0],
            sent: ['https://a.example, https://b.example'],
        },
    ])('pastes $name', async ({ value, split, pasted, at, sent }) => {
        setup(value, { split });
        const [row, start, end] = at;

        await paste(row, pasted, start, end);

        expect(control.value).toEqual(sent);
    });

    it.each<[string, string[], number, number, string[], string[]]>([
        [
            'ends the row there, the text after it going to a new row',
            ['https://a.examplehttps://b.example', 'https://c.example'],
            0,
            17,
            ['https://a.example', 'https://b.example', 'https://c.example'],
            ['https://a.example', 'https://b.example', 'https://c.example'],
        ],
        [
            'adds no row between a value and its repeat',
            ['https://a.examplehttps://a.example'],
            0,
            17,
            ['https://a.example'],
            ['https://a.example'],
        ],
        ['is dropped in an empty row', [''], 0, 0, [''], ['']],
        ['is dropped at the start of a row', ['https://a.example'], 0, 0, ['https://a.example'], ['https://a.example']],
        ['is dropped in a row of blanks', ['   '], 0, 3, ['   '], ['   ']],
    ])('a typed separator %s', async (_case, value, row, caret, shown, sent) => {
        setup(value, { split: true });

        await typeCharacter(row, ',', caret);

        expect(values()).toEqual(shown);
        expect(control.value).toEqual(sent);
    });

    it('keeps a row that repeats another one at a typed separator', async () => {
        setup(['https://a.example', ''], { split: true });
        type(1, 'https://a.example');

        await typeCharacter(1, ' ', 17);

        expect(control.value).toEqual(['https://a.example', 'https://a.example']);
    });

    it('splits on leaving a row what is still separated, without blanks or repeats within it', () => {
        setup(['https://a.example', ''], { split: true });
        // As autofill does: no paste, no typed key.
        type(1, 'https://b.example, https://a.example  https://b.example');

        blur(1);

        expect(control.value).toEqual(['https://a.example', 'https://b.example', 'https://a.example']);
    });

    it('keeps a saved value with a separator in one row until the row is edited', () => {
        setup(['https://a.example, https://b.example'], { split: true });
        blur(0);
        expect(control.value).toEqual(['https://a.example, https://b.example']);

        type(0, 'https://a.example, https://b.example/');
        blur(0);
        expect(control.value).toEqual(['https://a.example', 'https://b.example/']);
    });

    it('does not submit the enclosing form on Enter in a row', async () => {
        setup(['https://a.example']);

        await pressEnter(0);

        expect(fixture.componentInstance.submits).toBe(0);
        expect(control.value).toEqual(['https://a.example']);
    });

    it('is invalid while a row fails its check, and valid once it is fixed', () => {
        setup(['http://a.example', ''], { httpsOnly: true });
        expect(control.invalid).toBe(true);

        type(0, 'https://a.example');

        expect(control.valid).toBe(true);
    });

    it('keeps rows a paste puts over the cap, invalid until one is removed', async () => {
        setup(['https://a.example', ''], { split: true, maxItems: 2 });

        await paste(1, 'https://b.example https://c.example', 0);
        expect(control.value).toEqual(['https://a.example', 'https://b.example', 'https://c.example']);
        expect(control.errors).toEqual({ stringListMaxItems: { max: 2, actual: 3 } });

        removeButton(2).click();
        fixture.detectChanges();
        expect(control.valid).toBe(true);
    });

    it.each<[string, boolean, boolean]>([
        ['counts every filled row without a key', false, false],
        ['counts values with the same key once', true, true],
    ])('the cap %s', (_case, countIgnoringCase, isValid) => {
        setup(['https://a.example', 'HTTPS://A.example', 'https://b.example'], { maxItems: 2, countIgnoringCase });

        expect(control.valid).toBe(isValid);
    });

    it('counts only the filled rows against the cap', () => {
        setup(['https://a.example', '', ''], { maxItems: 2 });

        type(2, 'https://b.example');

        expect(control.value).toEqual(['https://a.example', 'https://b.example']);
        expect(control.valid).toBe(true);
    });
});

@Component({
    imports: [StringListComponent, ReactiveFormsModule],
    template: `<app-string-list
        [formControl]="control"
        rowLabel="Origin"
        [itemNote]="itemNote"
    />`,
})
class NoteHostComponent {
    readonly control = new FormControl<string[]>([], { nonNullable: true });
    readonly itemNote = (value: string, valuesAbove: readonly string[]): string | null =>
        valuesAbove.includes(value) ? 'Already listed above.' : null;
}

describe('StringListComponent notes', () => {
    it('keeps the control valid and sends a value its note flags', () => {
        const fixture = TestBed.createComponent(NoteHostComponent);
        const control = fixture.componentInstance.control;
        control.setValue(['https://a.example', '']);
        fixture.detectChanges();
        const input = (fixture.nativeElement as HTMLElement).querySelectorAll('input')[1];

        input.value = 'https://a.example';
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();

        expect(control.valid).toBe(true);
        expect(control.value).toEqual(['https://a.example', 'https://a.example']);
    });
});
