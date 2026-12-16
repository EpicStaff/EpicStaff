import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';

import { LabelCheckState } from '../../services/label-scope';
import { ENTERPRISE, LabelScopeHarness, labelScopeHarness, SALES, SUPPORT } from '../../services/label-scope.testing';
import { LabelTreeListComponent } from './label-tree-list.component';

function render(inputs: {
    states?: ReadonlyMap<number, LabelCheckState>;
    unlabeled?: LabelCheckState | null;
    editable?: boolean;
}): { fixture: ComponentFixture<LabelTreeListComponent>; harness: LabelScopeHarness; host: HTMLElement } {
    const harness = labelScopeHarness([], undefined, [{ provide: ConfirmationDialogService, useValue: {} }]);
    const fixture = TestBed.createComponent(LabelTreeListComponent);
    fixture.componentRef.setInput('scope', harness.scope);
    fixture.componentRef.setInput('states', inputs.states ?? new Map());
    fixture.componentRef.setInput('unlabeled', inputs.unlabeled ?? null);
    fixture.componentRef.setInput('editable', inputs.editable ?? false);
    fixture.detectChanges();
    return { fixture, harness, host: fixture.nativeElement as HTMLElement };
}

const rowNames = (host: HTMLElement): string[] =>
    Array.from(host.querySelectorAll('.list__row .list__name')).map((name) => name.textContent?.trim() ?? '');

const checkboxOf = (host: HTMLElement, name: string): HTMLInputElement =>
    Array.from(host.querySelectorAll('.list__row'))
        .find((row) => row.querySelector('.list__name')?.textContent?.trim() === name)!
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!;

function search(fixture: ComponentFixture<LabelTreeListComponent>, term: string): void {
    fixture.componentRef.setInput('search', term);
    fixture.detectChanges();
}

function typeAndEnter(fixture: ComponentFixture<LabelTreeListComponent>, value: string): void {
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('.list__editor-name')!;
    input.value = value;
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    fixture.detectChanges();
}

function click(fixture: ComponentFixture<LabelTreeListComponent>, ariaLabel: string): void {
    (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`[aria-label="${ariaLabel}"]`)!.click();
    fixture.detectChanges();
}

describe('LabelTreeListComponent', () => {
    it('ticks a label on all the items, half-ticks one on some, and reports a click on a label', () => {
        const { fixture, host } = render({
            states: new Map<number, LabelCheckState>([
                [SALES, 'all'],
                [ENTERPRISE, 'some'],
            ]),
        });
        const toggled: number[] = [];
        fixture.componentInstance.toggle.subscribe((id) => toggled.push(id));

        expect(
            ['Sales', 'Enterprise', 'Support'].map((name) => {
                const box = checkboxOf(host, name);
                return [name, box.checked, box.indeterminate];
            })
        ).toEqual([
            ['Sales', true, false],
            ['Enterprise', false, true],
            ['Support', false, false],
        ]);

        checkboxOf(host, 'Support').click();

        expect(toggled).toEqual([SUPPORT]);
    });

    it('hides child labels under a collapsed label, and shows a matching child with its parent while searching', () => {
        const { fixture, host } = render({});

        click(fixture, 'Collapse Sales');
        expect(rowNames(host)).toEqual(['Sales', 'Support']);

        search(fixture, 'enter');
        expect(rowNames(host)).toEqual(['Sales', 'Enterprise']);
    });

    it('creates a child label inline under its parent and reports its temporary id', () => {
        const { fixture, harness } = render({ editable: true });
        const created: number[] = [];
        fixture.componentInstance.created.subscribe((id) => created.push(id));

        click(fixture, 'Create a child label of Sales');
        typeAndEnter(fixture, 'Renewals');

        expect(created).toHaveLength(1);
        expect(harness.scope.rowsById().get(created[0])?.path).toBe('Sales / Renewals');
        expect(harness.api.createBodies.map((body) => [body.name, body.parent])).toEqual([['Renewals', SALES]]);
    });

    it('renames a label inline', () => {
        const { fixture, harness } = render({ editable: true });

        click(fixture, 'Edit label Support');
        typeAndEnter(fixture, 'Helpdesk');

        expect(harness.api.patchBodies.map(([id, body]) => [id, body.name])).toEqual([[SUPPORT, 'Helpdesk']]);
    });

    it.each([
        ['nothing', 'zzz', false, true],
        ['only Unlabeled', 'unl', true, false],
    ])('a search matching %s ("%s")', (_case, term, unlabeledShown, emptyShown) => {
        const { fixture, host } = render({ unlabeled: 'none' });

        search(fixture, term);

        const names = Array.from(host.querySelectorAll('.list__name')).map((name) => name.textContent?.trim());
        expect(names.includes('Unlabeled')).toBe(unlabeledShown);
        expect(host.querySelector('.list__empty') !== null).toBe(emptyShown);
    });
});
