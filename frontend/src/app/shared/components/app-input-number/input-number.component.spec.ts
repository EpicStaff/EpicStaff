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

    function typeMalformedNumber(): void {
        typeNumber('1.2.3');
    }

    function typeNumber(text: string, caret?: number): void {
        const input = nativeInput();
        input.focus();
        input.value = text;
        if (caret !== undefined) input.setSelectionRange(caret, caret);
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    describe('ArrowUp at max', () => {
        it('leaves the value and the form untouched', () => {
            const host = createHost(false);
            host.max.set(5);
            host.control.setValue(5);
            fixture.detectChanges();

            pressKey('ArrowUp');

            expect(host.control.value).toBe(5);
            expect(host.control.dirty).toBe(false);
        });

        it('still steps, and dirties the form, below max', () => {
            const host = createHost(false);
            host.max.set(5);
            host.control.setValue(4);
            fixture.detectChanges();

            pressKey('ArrowUp');

            expect(host.control.value).toBe(5);
            expect(host.control.dirty).toBe(true);
        });
    });

    describe('without allowDecimal', () => {
        it('blocks the decimal point, as before', () => {
            createHost(false);

            expect(pressKey('.').defaultPrevented).toBe(true);
        });

        it('still lets digits through', () => {
            createHost(false);

            expect(pressKey('7').defaultPrevented).toBe(false);
        });

        it('does not report a validation error for an empty value', () => {
            const host = createHost(false);

            typeNumber('');

            expect(host.control.errors).toBeNull();
            expect(host.control.value).toBeNull();
        });
    });

    describe('thousands grouping', () => {
        it('groups a value set by the form', () => {
            const host = createHost(false);

            host.control.setValue(4096);
            fixture.detectChanges();

            expect(nativeInput().value).toBe('4 096');
        });

        it('groups the digits while they are typed and passes the number on', () => {
            const host = createHost(false);

            typeNumber('4096');

            expect(nativeInput().value).toBe('4 096');
            expect(host.control.value).toBe(4096);
        });

        it('keeps the caret after the same digits when a separator is added', () => {
            createHost(false);

            typeNumber('40961', 2);

            expect(nativeInput().value).toBe('40 961');
            expect(nativeInput().selectionStart).toBe(2);
        });

        it('moves the caret over a separator on Backspace, so a digit is deleted', () => {
            const host = createHost(false);
            host.control.setValue(4096);
            fixture.detectChanges();
            nativeInput().focus();
            nativeInput().setSelectionRange(2, 2);

            pressKey('Backspace');

            expect(nativeInput().selectionStart).toBe(1);
        });

        it('keeps a trailing decimal point while it is typed', () => {
            const host = createHost(true);

            typeNumber('1234.');

            expect(nativeInput().value).toBe('1 234.');
            expect(host.control.value).toBe(1234);
        });

        it('drops pasted thousands commas from a whole number', () => {
            const host = createHost(false);

            typeNumber('1,500');

            expect(host.control.value).toBe(1500);
        });

        it('leaves numbers under a thousand ungrouped', () => {
            createHost(false);

            typeNumber('512');

            expect(nativeInput().value).toBe('512');
        });

        it('opens the numeric keyboard on touch devices', () => {
            createHost(false);

            expect(nativeInput().getAttribute('inputmode')).toBe('numeric');
        });
    });

    describe('with allowDecimal', () => {
        it('lets the decimal point through', () => {
            createHost(true);

            expect(pressKey('.').defaultPrevented).toBe(false);
        });

        it('still blocks other non-digit keys', () => {
            createHost(true);

            expect(pressKey(',').defaultPrevented).toBe(true);
        });

        it('passes a typed decimal to the control', () => {
            const host = createHost(true);

            typeNumber('2.5');

            expect(host.control.value).toBe(2.5);
            expect(host.control.valid).toBe(true);
        });

        it('flags malformed text as invalidNumber instead of clearing the value', () => {
            const host = createHost(true);
            typeNumber('2.5');

            typeMalformedNumber();

            expect(host.control.hasError('invalidNumber')).toBe(true);
            expect(host.control.value).toBe(2.5);
        });

        it('clears the error once the text is a valid number again', () => {
            const host = createHost(true);
            typeMalformedNumber();

            typeNumber('1.5');

            expect(host.control.hasError('invalidNumber')).toBe(false);
            expect(host.control.value).toBe(1.5);
        });

        it('clears the error when the form sets a new value', () => {
            const host = createHost(true);
            typeMalformedNumber();

            host.control.setValue(3);

            expect(host.control.valid).toBe(true);
        });
    });
});

function render(value: number): ComponentFixture<InputNumberComponent> {
    const fixture = TestBed.createComponent(InputNumberComponent);
    fixture.componentRef.setInput('alwaysShowSteps', true);
    fixture.componentRef.setInput('min', 10);
    fixture.componentRef.setInput('max', 100);
    fixture.componentRef.setInput('stepSize', 10);
    fixture.componentRef.setInput('value', value);
    fixture.detectChanges();
    return fixture;
}

function renderWithError(value: number): HTMLElement {
    const fixture = TestBed.createComponent(InputNumberComponent);
    fixture.componentRef.setInput('max', 10);
    fixture.componentRef.setInput('errorMessage', 'At most 10');
    fixture.componentRef.setInput('value', value);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function stepButton(fixture: ComponentFixture<InputNumberComponent>, direction: 'plus' | 'minus'): HTMLButtonElement {
    return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`.input__step--${direction}`)!;
}

// The step buttons step on click, so a keyboard user can Tab to them and press Enter or Space.
function step(fixture: ComponentFixture<InputNumberComponent>, direction: 'plus' | 'minus'): number | null {
    const emitted: (number | null)[] = [];
    fixture.componentInstance.changed.subscribe((value) => emitted.push(value));
    stepButton(fixture, direction).click();
    fixture.detectChanges();
    return emitted.at(-1) ?? null;
}

describe('InputNumberComponent stepping', () => {
    it('adds the step to a typed value that is not a multiple of the step', () => {
        expect(step(render(15), 'plus')).toBe(25);
        expect(step(render(25), 'minus')).toBe(15);
    });

    it('steps a decimal by a decimal step without binary rounding noise', () => {
        const fixture = render(0.7);
        fixture.componentRef.setInput('min', 0);
        fixture.componentRef.setInput('stepSize', 0.1);
        fixture.detectChanges();

        expect(step(fixture, 'plus')).toBe(0.8);
    });

    it('clamps the stepped value to min and max', () => {
        expect(step(render(15), 'minus')).toBe(10);
        expect(step(render(95), 'plus')).toBe(100);
    });

    it.each<[string, number, 'plus' | 'minus']>([
        ['up at max', 100, 'plus'],
        ['down at min', 10, 'minus'],
    ])('emits nothing when stepping %s, where the value cannot change', (_case, value, direction) => {
        const fixture = render(value);
        const emitted: (number | null)[] = [];
        fixture.componentInstance.changed.subscribe((next) => emitted.push(next));

        stepButton(fixture, direction).click();

        expect(emitted).toEqual([]);
    });

    it('keeps focus in the input when a step button is pressed with the mouse', () => {
        const mousedown = new MouseEvent('mousedown', { bubbles: true, cancelable: true });

        stepButton(render(15), 'plus').dispatchEvent(mousedown);

        expect(mousedown.defaultPrevented).toBe(true);
    });

    it('names the field for assistive technology', () => {
        const fixture = render(10);
        fixture.componentRef.setInput('ariaLabel', 'Sessions to display');
        fixture.detectChanges();
        const field = (fixture.nativeElement as HTMLElement).querySelector('input');
        expect(field?.getAttribute('aria-label')).toBe('Sessions to display');
    });

    it('marks the input invalid and points it at the error text', () => {
        const host = renderWithError(11);
        const input = host.querySelector('input') as HTMLInputElement;
        const describedBy = input.getAttribute('aria-describedby') ?? '';

        expect(input.getAttribute('aria-invalid')).toBe('true');
        expect(host.querySelector(`#${describedBy}`)?.textContent?.trim()).toBe('At most 10');
    });

    it('leaves a valid input without an error description', () => {
        const input = renderWithError(5).querySelector('input') as HTMLInputElement;

        expect(input.getAttribute('aria-invalid')).toBe('false');
        expect(input.hasAttribute('aria-describedby')).toBe(false);
    });
});
