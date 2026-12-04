import { ComponentFixture, TestBed } from '@angular/core/testing';

import { TEST_EXECUTION_TIMEOUT_LIMITS } from '../../services/execution-timeout-limits/execution-timeout-limits.testing';
import { EXECUTION_TIMEOUT_STEP_SECONDS, ExecutionTimeoutFieldComponent } from './execution-timeout-field.component';
import { ExecutionTimeoutFormField } from './execution-timeout-form-field';

describe('ExecutionTimeoutFieldComponent', () => {
    const NO_MAXIMUM = { ...TEST_EXECUTION_TIMEOUT_LIMITS, maxSeconds: null };
    const THIRTY_MINUTES_MAXIMUM = { ...TEST_EXECUTION_TIMEOUT_LIMITS, maxSeconds: 1800 };
    let fixture: ComponentFixture<ExecutionTimeoutFieldComponent>;

    function render(field: ExecutionTimeoutFormField, inputs: { readonly?: boolean } = {}): void {
        fixture = TestBed.createComponent(ExecutionTimeoutFieldComponent);
        fixture.componentRef.setInput('field', field);
        for (const [name, value] of Object.entries(inputs)) {
            fixture.componentRef.setInput(name, value);
        }
        fixture.detectChanges();
    }

    function input(): HTMLInputElement {
        return (fixture.nativeElement as HTMLElement).querySelector('input')!;
    }

    function select(start: number, end = start): void {
        input().setSelectionRange(start, end);
    }

    /** An edit as the browser announces it before making it; the field makes it itself. */
    function beforeInput(inputType: string, data: string | null = null, clipboard?: string): void {
        const event = new InputEvent('beforeinput', { inputType, data, cancelable: true });
        if (clipboard !== undefined) {
            Object.defineProperty(event, 'dataTransfer', { value: { getData: () => clipboard } });
        }
        input().dispatchEvent(event);
        fixture.detectChanges();
    }

    /** Types each key at the caret, as the browser announces it before making it. */
    function typeKeys(keys: string): void {
        for (const key of keys) beforeInput('insertText', key);
    }

    function backspace(): void {
        beforeInput('deleteContentBackward');
    }

    function pressDelete(): void {
        beforeInput('deleteContentForward');
    }

    function paste(text: string): void {
        beforeInput('insertFromPaste', null, text);
    }

    /** Text written without `beforeinput`, as autofill or a script does. */
    function replaceText(text: string): void {
        input().value = text;
        input().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function blur(): void {
        input().dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function press(name: 'Decrease' | 'Increase'): void {
        const label = `${name} by ${EXECUTION_TIMEOUT_STEP_SECONDS} seconds`;
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!
            .click();
        fixture.detectChanges();
    }

    it('turns the typed hh:mm:ss into the seconds the code keeps', () => {
        const field = new ExecutionTimeoutFormField(600, NO_MAXIMUM);
        render(field);
        select(3);

        typeKeys('304');

        expect(input().value).toBe('00:30:40');
        expect(field.value).toBe(1840);
    });

    it('keeps no timeout on a code without one when the input is touched but not changed', () => {
        const field = new ExecutionTimeoutFormField(undefined, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        select(0);
        typeKeys('x');
        select(4);
        typeKeys('2');
        blur();

        expect(field.value).toBeUndefined();
        expect(field.control.dirty).toBe(false);
    });

    it('steps by 30 seconds with its buttons, never past the minimum or the maximum', () => {
        const field = new ExecutionTimeoutFormField(20, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        press('Increase');
        expect(field.value).toBe(50);

        press('Decrease');
        press('Decrease');
        expect(field.value).toBe(5);

        field.edit(3590);
        press('Increase');
        expect(field.value).toBe(3600);
    });

    it('rejects 6 to 9 in the tens of minutes and of seconds, and any non-digit, editing nothing', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        for (const [position, key] of [
            [3, '6'],
            [6, '9'],
            [0, 'x'],
        ] as const) {
            select(position);
            typeKeys(key);
        }

        expect(input().value).toBe('00:10:00');
        expect(field.control.value).toBe(600);
        expect(field.control.dirty).toBe(false);
    });

    it('takes 6 to 9 in the units of minutes and of seconds', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(4);

        typeKeys('9');
        select(7);
        typeKeys('7');

        expect(field.control.value).toBe(19 * 60 + 7);
    });

    it('replaces every slot when all is selected and digits typed', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(0, 8);

        typeKeys('0');
        expect(field.control.value).toBe(0);

        typeKeys('015');
        expect(field.control.value).toBe(900);
    });

    it.each<[string, number, [number, number], () => void, number]>([
        ['Backspace clears the slot before the caret', 600, [4, 4], () => backspace(), 0],
        ['Delete clears the slot after the caret', 600, [3, 3], () => pressDelete(), 0],
        ['Backspace clears the selected slots', 3725, [3, 8], () => backspace(), 3600],
    ])('%s', (_case, stored, [start, end], act, expected) => {
        const field = new ExecutionTimeoutFormField(stored, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(start, end);

        act();

        expect(field.control.value).toBe(expected);
    });

    it('keeps a stored timeout past 99:59:59 on Backspace and Delete', () => {
        const field = new ExecutionTimeoutFormField(100 * 3600, NO_MAXIMUM);
        render(field);

        select(9);
        backspace();
        select(0);
        pressDelete();

        expect(input().value).toBe('100:00:00');
        expect(field.control.value).toBe(100 * 3600);
        expect(field.control.dirty).toBe(false);
    });

    it('replaces a stored timeout past 99:59:59 whole when typed into, from the first slot', () => {
        const field = new ExecutionTimeoutFormField(100 * 3600, NO_MAXIMUM);
        render(field);
        select(5);

        typeKeys('1');

        expect(field.control.value).toBe(10 * 3600);
    });

    it.each([
        ['digits from the caret on, skipping the other characters', '45:30', 3, 45 * 60 + 30],
        ['up to a digit its slot does not take', '27', 4, 12 * 60],
    ])('pastes %s', (_case, text, caretAt, expected) => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(caretAt);

        paste(text);

        expect(field.control.value).toBe(expected);
    });

    it('makes a non-cancelable digit the field way, at the caret it was typed at, once the browser inserted it', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(3);

        input().dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertText', data: '5' }));
        // The browser inserts the digit, as it could not be cancelled.
        input().value = '00:510:00';
        input().dispatchEvent(new InputEvent('input', { inputType: 'insertText', data: '5' }));
        fixture.detectChanges();

        expect(input().value).toBe('00:50:00');
        expect(field.control.value).toBe(50 * 60);
    });

    it('makes a non-cancelable 7 in the tens of minutes change nothing', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(3);

        input().dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertText', data: '7' }));
        input().value = '00:710:00';
        input().dispatchEvent(new InputEvent('input', { inputType: 'insertText', data: '7' }));
        fixture.detectChanges();

        expect(input().value).toBe('00:10:00');
        expect(field.control.value).toBe(600);
        expect(field.control.dirty).toBe(false);
    });

    it('reads the digits of text written without beforeinput, ignoring text with none', () => {
        const field = new ExecutionTimeoutFormField(600, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        replaceText('00:05:00');
        expect(field.control.value).toBe(300);

        replaceText('abc');
        expect(input().value).toBe('00:05:00');
        expect(field.control.value).toBe(300);
    });

    it('leaves the text alone while an input method composes it, and types it where composing began', () => {
        const field = new ExecutionTimeoutFormField(600, NO_MAXIMUM);
        render(field);
        select(0);
        input().dispatchEvent(new CompositionEvent('compositionstart'));

        input().value = '１00:10:00';
        input().dispatchEvent(new InputEvent('input', { isComposing: true }));
        fixture.detectChanges();

        expect(field.control.value).toBe(600);

        input().dispatchEvent(new CompositionEvent('compositionend', { data: '１' }));
        fixture.detectChanges();

        expect(input().value).toBe('10:10:00');
        expect(field.control.value).toBe(36_600);
    });

    it('keeps a stored timeout above the maximum on a keystroke that does not change it', () => {
        const field = new ExecutionTimeoutFormField(7200, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        select(0);
        typeKeys('x');
        blur();

        expect(field.value).toBe(7200);
        expect(field.control.dirty).toBe(false);
    });

    it('edits nothing on a digit typed at the maximum', () => {
        const field = new ExecutionTimeoutFormField(
            TEST_EXECUTION_TIMEOUT_LIMITS.maxSeconds!,
            TEST_EXECUTION_TIMEOUT_LIMITS
        );
        render(field);
        select(0);

        typeKeys('5');
        blur();

        expect(field.control.dirty).toBe(false);
        expect(field.value).toBe(3600);
    });

    it('holds a typed timeout above the maximum capped, and the control valid', () => {
        const field = new ExecutionTimeoutFormField(300, THIRTY_MINUTES_MAXIMUM);
        render(field);
        select(0);

        typeKeys('1');

        expect(field.value).toBe(1800);
        expect(field.control.valid).toBe(true);
    });

    it('marks a typed timeout below the minimum invalid', () => {
        const field = new ExecutionTimeoutFormField(90, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);
        select(0, 8);

        typeKeys('000003');

        expect(field.control.value).toBe(3);
        expect(field.control.invalid).toBe(true);
    });

    it.each([
        ['below the minimum up', 3, 'Increase', 33],
        ['above the maximum down to it', 7200, 'Decrease', 3600],
    ] as const)('steps a stored timeout %s', (_case, stored, name, expected) => {
        const field = new ExecutionTimeoutFormField(stored, TEST_EXECUTION_TIMEOUT_LIMITS);
        render(field);

        press(name);

        expect(field.value).toBe(expected);
    });

    it('leaves the control untouched when a button at a limit is pressed', () => {
        const field = new ExecutionTimeoutFormField(
            TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds,
            TEST_EXECUTION_TIMEOUT_LIMITS
        );
        render(field);

        press('Decrease');

        expect(field.control.dirty).toBe(false);
        expect(field.value).toBe(5);
    });

    it('offers no input and no step buttons while read-only', () => {
        render(new ExecutionTimeoutFormField(90, NO_MAXIMUM), { readonly: true });
        const host = fixture.nativeElement as HTMLElement;

        expect(host.querySelector('.execution-timeout__readonly-value')?.textContent?.trim()).toBe('00:01:30');
        expect(host.querySelector('input')).toBeNull();
        expect(host.querySelector(`button[aria-label$="by ${EXECUTION_TIMEOUT_STEP_SECONDS} seconds"]`)).toBeNull();
    });
});
