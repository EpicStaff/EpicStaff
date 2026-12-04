import { ComponentFixture, TestBed } from '@angular/core/testing';

import { NumberStepperComponent } from './number-stepper.component';

function blurEmptyField(allowEmpty: boolean): number | null {
    const fixture = TestBed.createComponent(NumberStepperComponent);
    fixture.componentRef.setInput('integer', true);
    fixture.componentRef.setInput('min', 5);
    fixture.componentRef.setInput('allowEmpty', allowEmpty);
    fixture.componentRef.setInput('value', null);
    fixture.detectChanges();

    (fixture.nativeElement as HTMLElement).querySelector('input')!.dispatchEvent(new Event('blur'));
    return fixture.componentInstance.value();
}

describe('NumberStepperComponent blur in integer mode', () => {
    it.each<[string, boolean, number | null]>([
        ['keeps a cleared field empty when allowEmpty is set', true, null],
        ['fills a cleared field with min by default', false, 5],
    ])('%s', (_case, allowEmpty, expected) => {
        expect(blurEmptyField(allowEmpty)).toBe(expected);
    });
});

function renderStepper(value: number | null): ComponentFixture<NumberStepperComponent> {
    const fixture = TestBed.createComponent(NumberStepperComponent);
    fixture.componentRef.setInput('alwaysShowButtons', true);
    fixture.componentRef.setInput('min', 0);
    fixture.componentRef.setInput('max', 10);
    fixture.componentRef.setInput('step', 2);
    fixture.componentRef.setInput('value', value);
    fixture.detectChanges();
    return fixture;
}

/** Clicks the button and returns what the stepper emitted. */
function clickStep(
    fixture: ComponentFixture<NumberStepperComponent>,
    name: 'Increase' | 'Decrease'
): (number | null)[] {
    const emitted: (number | null)[] = [];
    fixture.componentInstance.changed.subscribe((value) => emitted.push(value));
    (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`button[aria-label="${name}"]`)!.click();
    fixture.detectChanges();
    return emitted;
}

describe('NumberStepperComponent step buttons', () => {
    it.each<[string, number, 'Increase' | 'Decrease', (number | null)[]]>([
        ['Increase steps up', 4, 'Increase', [6]],
        ['Decrease steps down', 4, 'Decrease', [2]],
        ['Increase at max emits nothing', 10, 'Increase', []],
        ['Decrease at min emits nothing', 0, 'Decrease', []],
    ])('%s', (_case, value, name, expected) => {
        expect(clickStep(renderStepper(value), name)).toEqual(expected);
    });
});

describe('NumberStepperComponent arrow keys', () => {
    it('leave the value alone at the bound, emitting nothing', () => {
        const fixture = renderStepper(10);
        const emitted: (number | null)[] = [];
        fixture.componentInstance.changed.subscribe((value) => emitted.push(value));

        (fixture.nativeElement as HTMLElement)
            .querySelector('input')!
            .dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', cancelable: true }));

        expect(emitted).toEqual([]);
        expect(fixture.componentInstance.value()).toBe(10);
    });
});
