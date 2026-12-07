import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';

import { InputNumberComponent } from './input-number.component';

@Component({
    imports: [ReactiveFormsModule, InputNumberComponent],
    template: `<app-input-number
        [formControl]="control"
        [allowDecimal]="allowDecimal()"
        [max]="max()"
    />`,
})
class HostComponent {
    readonly allowDecimal = signal(false);
    readonly max = signal<number | null>(null);
    readonly control = new FormControl<number | null>(null);
}

describe('InputNumberComponent', () => {
    let fixture: ComponentFixture<HostComponent>;

    function createHost(allowDecimal: boolean): HostComponent {
        fixture = TestBed.createComponent(HostComponent);
        fixture.componentInstance.allowDecimal.set(allowDecimal);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    function nativeInput(): HTMLInputElement {
        return fixture.debugElement.query(By.css('input')).nativeElement as HTMLInputElement;
    }

    function pressKey(key: string): KeyboardEvent {
        const event = new KeyboardEvent('keydown', { key, cancelable: true });
        nativeInput().dispatchEvent(event);
        return event;
    }

    function typeNumber(text: string): void {
        const input = nativeInput();
        input.focus();
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    it.each([
        // Pasted thousands commas are dropped from a whole number.
        { allowDecimal: false, typed: '1,500', value: 1500 },
        { allowDecimal: true, typed: '2.5', value: 2.5 },
        { allowDecimal: false, typed: '', value: null },
        // A trailing decimal point is kept while typed, not dropped from the value.
        { allowDecimal: true, typed: '1234.', value: 1234 },
    ])(
        'passes typed "$typed" (allowDecimal $allowDecimal) to the form as $value without errors',
        ({ allowDecimal, typed, value }) => {
            const host = createHost(allowDecimal);

            typeNumber(typed);

            expect(host.control.value).toBe(value);
            expect(host.control.errors).toBeNull();
        }
    );

    it('flags malformed text as invalidNumber keeping the last value, until the text is valid again', () => {
        const host = createHost(true);
        typeNumber('2.5');

        typeNumber('1.2.3');
        expect(host.control.hasError('invalidNumber')).toBe(true);
        expect(host.control.value).toBe(2.5);

        typeNumber('1.5');
        expect(host.control.hasError('invalidNumber')).toBe(false);
        expect(host.control.value).toBe(1.5);
    });

    it('clears the invalidNumber error when the form sets a new value', () => {
        const host = createHost(true);
        typeNumber('1.2.3');

        host.control.setValue(3);

        expect(host.control.valid).toBe(true);
    });

    it.each([
        { allowDecimal: false, key: '.', blocked: true },
        { allowDecimal: false, key: '7', blocked: false },
        { allowDecimal: true, key: '.', blocked: false },
        { allowDecimal: true, key: ',', blocked: true },
    ])('with allowDecimal $allowDecimal, blocks key "$key": $blocked', ({ allowDecimal, key, blocked }) => {
        createHost(allowDecimal);

        expect(pressKey(key).defaultPrevented).toBe(blocked);
    });

    it('steps up with ArrowUp no further than max and dirties the form', () => {
        const host = createHost(false);
        host.max.set(5);
        host.control.setValue(4);
        fixture.detectChanges();

        pressKey('ArrowUp');
        pressKey('ArrowUp');

        expect(host.control.value).toBe(5);
        expect(host.control.dirty).toBe(true);
    });
});

describe('InputNumberComponent step buttons', () => {
    it.each<[string, number, number, 'plus' | 'minus', number[]]>([
        ['adds the step to a value off the step grid', 15, 10, 'plus', [25]],
        ['subtracts the step from a value off the step grid', 25, 10, 'minus', [15]],
        ['clamps to min', 15, 10, 'minus', [10]],
        ['clamps to max', 95, 10, 'plus', [100]],
        ['emits nothing stepping up at max', 100, 10, 'plus', []],
        ['emits nothing stepping down at min', 10, 10, 'minus', []],
        ['steps a decimal by a decimal step without binary rounding noise', 10.7, 0.1, 'plus', [10.8]],
    ])('%s', (_case, value, stepSize, direction, expected) => {
        const stepped = TestBed.createComponent(InputNumberComponent);
        stepped.componentRef.setInput('alwaysShowSteps', true);
        stepped.componentRef.setInput('min', 10);
        stepped.componentRef.setInput('max', 100);
        stepped.componentRef.setInput('stepSize', stepSize);
        stepped.componentRef.setInput('value', value);
        stepped.detectChanges();
        const emitted: (number | null)[] = [];
        stepped.componentInstance.changed.subscribe((changed) => emitted.push(changed));

        (stepped.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`.input__step--${direction}`)!.click();

        expect(emitted).toEqual(expected);
    });
});
