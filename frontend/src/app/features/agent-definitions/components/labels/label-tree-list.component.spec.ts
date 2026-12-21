import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService } from '@shared/components';
import { LabelDto } from '@shared/models';

import { STORAGE, TOOL_LABELS } from '../../../tools/utils/builtin-tool-labels.testing';
import { LabelCheckState } from '../../services/label-scope';
import { ENTERPRISE, LabelScopeHarness, labelScopeHarness, SALES, SUPPORT } from '../../services/label-scope.testing';
import { LabelTreeListComponent } from './label-tree-list.component';

function render(inputs: {
    states?: ReadonlyMap<number, LabelCheckState>;
    unlabeled?: LabelCheckState | null;
    editable?: boolean;
    labels?: LabelDto[];
}): { fixture: ComponentFixture<LabelTreeListComponent>; harness: LabelScopeHarness; host: HTMLElement } {
    const harness = labelScopeHarness([], inputs.labels, [{ provide: ConfirmationDialogService, useValue: {} }]);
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
        click(fixture, 'Expand Sales');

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

    it('starts with parent labels collapsed, shows a matching child while searching, and expands on demand', () => {
        const { fixture, host } = render({});
        expect(rowNames(host)).toEqual(['Sales', 'Support']);

        search(fixture, 'enter');
        expect(rowNames(host)).toEqual(['Sales', 'Enterprise']);

        search(fixture, '');
        expect(rowNames(host)).toEqual(['Sales', 'Support']);
        click(fixture, 'Expand Sales');
        expect(rowNames(host)).toEqual(['Sales', 'Enterprise', 'Support']);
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

    describe('built-in labels', () => {
        /** The name of the label row an element sits in: the nearest ancestor holding a checkbox. */
        function rowNameOf(element: HTMLElement): string | undefined {
            for (let current: HTMLElement | null = element; current; current = current.parentElement) {
                const box = current.querySelector('input[type="checkbox"]');
                if (box) return box.closest('label')?.querySelector('.list__name')?.textContent?.trim();
            }
            return undefined;
        }

        const accessibleName = (button: HTMLElement) =>
            button.getAttribute('aria-label') ?? button.textContent?.trim() ?? '';

        it('locks a built-in label row: a "Built-in label" lock, no edit or child-label actions, still tickable', () => {
            const { fixture, host } = render({ editable: true, labels: TOOL_LABELS });
            const toggled: number[] = [];
            fixture.componentInstance.toggle.subscribe((id) => toggled.push(id));
            click(fixture, 'Expand Storage');

            const locked = fixture.debugElement
                .queryAll(By.directive(MatTooltip))
                .filter((element) => element.injector.get(MatTooltip).message === 'Built-in label')
                .map((element) => rowNameOf(element.nativeElement as HTMLElement));
            expect(locked).toEqual(['Storage', 'Read', 'Write', 'Web']);
            const announcedBuiltIn = Array.from(host.querySelectorAll('.list__row label'))
                .filter((label) => label.textContent?.includes(', built-in label'))
                .map((label) => label.querySelector('.list__name')?.textContent?.trim());
            expect(announcedBuiltIn).toEqual(['Storage', 'Read', 'Write', 'Web']);

            const actions = Array.from(host.querySelectorAll<HTMLButtonElement>('button'))
                .map(accessibleName)
                .filter((name) => !/^(Collapse|Expand) /.test(name));
            expect(actions.filter((name) => /Storage|Web/.test(name))).toEqual([]);
            expect(actions.filter((name) => name.includes('Alpha'))).not.toEqual([]);

            checkboxOf(host, 'Storage').click();
            expect(toggled).toEqual([STORAGE]);
        });
    });
});
