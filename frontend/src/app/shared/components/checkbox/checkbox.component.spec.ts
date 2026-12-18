import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { CheckboxComponent } from './checkbox.component';

/** A table row that reacts to clicks inside it (a row that opens, a cell that selects), around one checkbox. */
@Component({
    imports: [CheckboxComponent],
    template: `
        <div (click)="parentClicks = parentClicks + 1">
            <app-checkbox
                ariaLabel="Scripts: Run"
                [tooltip]="tooltip()"
                [disabled]="disabled()"
                (changed)="emitted.push($event)"
            />
        </div>
    `,
})
class RowStandInComponent {
    readonly tooltip = signal<string | undefined>(undefined);
    readonly disabled = signal(false);
    readonly emitted: boolean[] = [];
    parentClicks = 0;
}

function render(inputs: { tooltip?: string; disabled?: boolean }): ComponentFixture<RowStandInComponent> {
    const fixture = TestBed.createComponent(RowStandInComponent);
    fixture.componentInstance.tooltip.set(inputs.tooltip);
    fixture.componentInstance.disabled.set(inputs.disabled ?? false);
    fixture.detectChanges();
    return fixture;
}

function box(fixture: ComponentFixture<RowStandInComponent>): HTMLInputElement {
    return (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('input[aria-label="Scripts: Run"]')!;
}

describe('CheckboxComponent', () => {
    it.each([
        { case: 'an enabled box', disabled: false, outcome: { emitted: [true], parentClicks: 1 } },
        { case: 'a disabled box', disabled: true, outcome: { emitted: [], parentClicks: 0 } },
    ])('a click on $case: what it emits and whether the click reaches the parent', ({ disabled, outcome }) => {
        const fixture = render({ disabled });

        box(fixture).click();
        // The pointer passes through a disabled box and lands on the element around it.
        if (disabled) box(fixture).parentElement!.click();

        const host = fixture.componentInstance;
        expect({ emitted: host.emitted, parentClicks: host.parentClicks }).toEqual(outcome);
    });

    it.each([
        {
            case: 'the tooltip when one is given',
            tooltip: 'Lets members run the scripts',
            shown: 'Lets members run the scripts',
        },
        { case: 'the label when no tooltip is given', tooltip: undefined, shown: 'Scripts: Run' },
    ])('shows $case as its hover text', ({ tooltip, shown }) => {
        const fixture = render({ tooltip });

        const hovers = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .map((tooltipHost) => tooltipHost.injector.get(MatTooltip).message);
        expect(hovers).toEqual([shown]);
    });
});

/** A labelled checkbox with a hint it may be described by. */
@Component({
    imports: [CheckboxComponent],
    template: `
        <label>
            <app-checkbox [ariaDescribedBy]="describedBy()" />
            Remember me
        </label>
        <p id="remember-hint">Keeps you signed in on this device.</p>
    `,
})
class DescribedHostComponent {
    readonly describedBy = signal<string | null>(null);
}

describe('CheckboxComponent description', () => {
    let fixture: ComponentFixture<DescribedHostComponent>;

    function describedBox(): HTMLInputElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    beforeEach(() => {
        TestBed.configureTestingModule({ imports: [DescribedHostComponent] });
        fixture = TestBed.createComponent(DescribedHostComponent);
        fixture.detectChanges();
    });

    it('has no description unless given one', () => {
        expect(describedBox().hasAttribute('aria-describedby')).toBe(false);
    });

    it('is described by the elements it is given, and by none once they are taken away', () => {
        fixture.componentInstance.describedBy.set('remember-hint');
        fixture.detectChanges();

        const describedBy = describedBox().getAttribute('aria-describedby')!;
        expect((fixture.nativeElement as HTMLElement).querySelector(`#${describedBy}`)!.textContent).toBe(
            'Keeps you signed in on this device.'
        );

        fixture.componentInstance.describedBy.set(null);
        fixture.detectChanges();
        expect(describedBox().hasAttribute('aria-describedby')).toBe(false);
    });
});
