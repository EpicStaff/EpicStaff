import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';

import { RoleAccessCell, RoleAccessCellState, RoleAccessRowComponent } from './role-access-row.component';

function cell(action: ActionCode, state: RoleAccessCellState, disabled = false): RoleAccessCell {
    return { action, state, disabled, tooltip: null, ariaLabel: `Payroll: ${action}` };
}

@Component({
    imports: [RoleAccessRowComponent],
    template: `
        <app-role-access-row
            [cells]="cells()"
            [readonly]="readonly()"
            [resettable]="resettable()"
            resetLabel="Reset Payroll to default"
            (cellToggle)="toggles.push($event)"
            (resetClick)="resetClicks.push($event)"
        >
        </app-role-access-row>
    `,
})
class HostComponent {
    readonly cells = signal<readonly RoleAccessCell[]>([]);
    readonly readonly = signal(false);
    readonly resettable = signal(false);
    readonly toggles: { action: ActionCode; on: boolean }[] = [];
    readonly resetClicks: HTMLElement[] = [];
}

function render(
    cells: readonly RoleAccessCell[],
    options: { readonly?: boolean; resettable?: boolean } = {}
): ComponentFixture<HostComponent> {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.componentInstance.cells.set(cells);
    fixture.componentInstance.readonly.set(options.readonly ?? false);
    fixture.componentInstance.resettable.set(options.resettable ?? false);
    fixture.detectChanges();
    return fixture;
}

function row(fixture: ComponentFixture<HostComponent>): HTMLElement {
    return (fixture.nativeElement as HTMLElement).querySelector('app-role-access-row')!;
}

function box(fixture: ComponentFixture<HostComponent>, action: ActionCode): HTMLInputElement | null {
    return row(fixture).querySelector<HTMLInputElement>(`app-checkbox input[aria-label="Payroll: ${action}"]`);
}

function resetButton(fixture: ComponentFixture<HostComponent>): HTMLButtonElement | null {
    return row(fixture).querySelector<HTMLButtonElement>('button[aria-label="Reset Payroll to default"]');
}

describe('RoleAccessRowComponent', () => {
    it.each([
        ['off', true],
        ['on', false],
        ['some', true],
    ] as const)('emits the action and the new value when a %s box is clicked', (state, on) => {
        const fixture = render([cell(ActionCode.Read, 'off'), cell(ActionCode.Update, state)]);

        box(fixture, ActionCode.Update)!.click();

        expect(fixture.componentInstance.toggles).toEqual([{ action: ActionCode.Update, on }]);
    });

    it.each(['on', 'some'] as const)(
        'shows a %s box disabled in a read-only row and emits nothing when it is clicked',
        (state) => {
            const fixture = render([cell(ActionCode.Read, state)], { readonly: true });
            const readBox = box(fixture, ActionCode.Read)!;

            readBox.click();

            expect(readBox.disabled).toBe(true);
            expect(fixture.componentInstance.toggles).toEqual([]);
        }
    );

    it('emits resetClick with the element of the clicked reset icon', () => {
        const fixture = render([cell(ActionCode.Read, 'on')], { resettable: true });
        const button = resetButton(fixture)!;

        button.click();

        const clicks = fixture.componentInstance.resetClicks;
        expect(clicks).toHaveLength(1);
        expect(clicks[0].contains(button)).toBe(true);
    });
});
