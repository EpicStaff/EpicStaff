import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { LabelDto } from '@shared/models';

import { TOOL_LABELS } from '../../../tools/utils/builtin-tool-labels.testing';
import { UNLABELED_FILTER_VALUE } from '../../services/label-scope';
import {
    ENTERPRISE,
    LabelScopeHarness,
    labelScopeHarness,
    SALES,
    stubResizeObserver,
    SUPPORT,
} from '../../services/label-scope.testing';
import { ExplorerFilterComponent, ExplorerFilterTab } from './explorer-filter.component';

/** A "Type" tab of plain options next to Labels, with "python" ticked. */
function typeTab(): ExplorerFilterTab & { ticked: ReturnType<typeof signal<string[]>> } {
    const ticked = signal<string[]>(['python']);
    return {
        id: 'type',
        label: 'Type',
        ticked,
        get options() {
            return ['python', 'mcp'].map((value) => ({ value, label: value, checked: ticked().includes(value) }));
        },
        get activeCount() {
            return ticked().length;
        },
        toggle: (value: string) =>
            ticked.update((values) =>
                values.includes(value) ? values.filter((v) => v !== value) : [...values, value]
            ),
        clear: () => ticked.set([]),
    };
}

function render(labels?: LabelDto[]): {
    fixture: ComponentFixture<ExplorerFilterComponent>;
    harness: LabelScopeHarness;
    tab: ReturnType<typeof typeTab>;
    overlay: HTMLElement;
} {
    const harness = labelScopeHarness([], labels, [{ provide: ConfirmationDialogService, useValue: {} }]);
    const tab = typeTab();
    const fixture = TestBed.createComponent(ExplorerFilterComponent);
    fixture.componentRef.setInput('scope', harness.scope);
    fixture.componentRef.setInput('noun', 'tools');
    fixture.componentRef.setInput('tabs', [tab]);
    fixture.detectChanges();
    // A user's click focuses the button first; the popover hands the focus back to it when it closes.
    const trigger = filterButton(fixture);
    trigger.focus();
    trigger.click();
    fixture.detectChanges();
    return { fixture, harness, tab, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
}

function filterButton(fixture: ComponentFixture<ExplorerFilterComponent>): HTMLButtonElement {
    return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
        'button[aria-label^="Filter tools"]'
    )!;
}

function buttonByName(overlay: HTMLElement, text: string): HTMLButtonElement | undefined {
    return Array.from(overlay.querySelectorAll<HTMLButtonElement>('button')).find(
        (button) => button.textContent?.trim() === text
    );
}

function expandLabel(fixture: ComponentFixture<ExplorerFilterComponent>, overlay: HTMLElement, path: string): void {
    overlay.querySelector<HTMLButtonElement>(`button[aria-label="Expand ${path}"]`)!.click();
    fixture.detectChanges();
}

function clickButton(fixture: ComponentFixture<ExplorerFilterComponent>, overlay: HTMLElement, text: string): void {
    Array.from(overlay.querySelectorAll<HTMLElement>('button, [role="tab"]'))
        .find((button) => button.textContent?.trim() === text)!
        .click();
    fixture.detectChanges();
}

describe('ExplorerFilterComponent', () => {
    stubResizeObserver();

    it('keeps Unlabeled and the labels apart: ticking one clears the other', () => {
        const { fixture, harness, overlay } = render();
        clickButton(fixture, overlay, 'Labels');

        const checkboxOf = (name: string) =>
            Array.from(overlay.querySelectorAll('.list__row'))
                .find((row) => row.querySelector('.list__name')?.textContent?.trim() === name)!
                .querySelector<HTMLInputElement>('input[type="checkbox"]')!;
        checkboxOf('Sales').click();
        checkboxOf('Support').click();
        expect(harness.scope.filter()).toEqual([String(SALES), String(SUPPORT)]);

        checkboxOf('Unlabeled').click();
        expect(harness.scope.filter()).toEqual([UNLABELED_FILTER_VALUE]);

        checkboxOf('Support').click();
        expect(harness.scope.filter()).toEqual([String(SUPPORT)]);
    });

    it('closes on Apply, the last footer button, with the ticked filters kept, giving the focus back to the filter button', () => {
        const { fixture, harness, tab, overlay } = render();
        harness.scope.filter.set([String(SUPPORT)]);
        fixture.detectChanges();
        const footerButtons = Array.from(overlay.querySelectorAll('[labelPopoverFooter] button'));
        expect(footerButtons.map((button) => button.textContent?.trim())).toEqual(['Reset All', 'Deselect', 'Apply']);
        const apply = buttonByName(overlay, 'Apply');
        expect(apply?.disabled).toBe(false);

        apply!.click();
        fixture.detectChanges();

        expect(overlay.querySelector('[role="dialog"]')).toBeNull();
        expect(filterButton(fixture).getAttribute('aria-expanded')).toBe('false');
        expect(document.activeElement).toBe(filterButton(fixture));
        expect([harness.scope.filter(), tab.ticked()]).toEqual([[String(SUPPORT)], ['python']]);
    });

    it('keeps Apply enabled with nothing ticked', () => {
        const { fixture, tab, overlay } = render();
        tab.clear();
        fixture.detectChanges();

        expect(buttonByName(overlay, 'Apply')?.disabled).toBe(false);
    });

    it('shows each label by its name alone, with no item count', () => {
        const { fixture, harness, overlay } = render();
        harness.items.set([{ key: '7', labelIds: [ENTERPRISE] }]);
        clickButton(fixture, overlay, 'Labels');
        expandLabel(fixture, overlay, 'Sales');

        expect(
            Array.from(overlay.querySelectorAll('.list__row')).map((row) =>
                row.textContent?.replace(/\s+/g, ' ').trim()
            )
        ).toEqual(['Unlabeled', 'Sales', 'Enterprise', 'Support']);
    });

    it('marks each tab with filters applied, in its accessible name', () => {
        const { fixture, harness, overlay } = render();
        const tabNames = () =>
            Array.from(overlay.querySelectorAll<HTMLElement>('[role="tab"]')).map(
                (tab) => tab.getAttribute('aria-label') ?? tab.textContent?.trim()
            );
        expect(tabNames()).toEqual(['Type, filters applied', 'Labels']);

        harness.scope.filter.set([String(SUPPORT)]);
        fixture.detectChanges();

        expect(tabNames()).toEqual(['Type, filters applied', 'Labels, filters applied']);
    });

    it('clears only the tab shown on Deselect', () => {
        const { fixture, harness, tab, overlay } = render();
        harness.scope.filter.set([String(SUPPORT)]);
        clickButton(fixture, overlay, 'Labels');

        clickButton(fixture, overlay, 'Deselect');

        expect(harness.scope.filter()).toEqual([]);
        expect(tab.ticked()).toEqual(['python']);
    });

    it('clears every tab on Reset All', () => {
        const { fixture, harness, tab, overlay } = render();
        harness.scope.filter.set([String(SUPPORT)]);

        clickButton(fixture, overlay, 'Reset All');

        expect(harness.scope.filter()).toEqual([]);
        expect(tab.ticked()).toEqual([]);
    });

    it('lists the built-in labels first, in the order the server sends them, above the organization labels', () => {
        const { fixture, overlay } = render(TOOL_LABELS);
        clickButton(fixture, overlay, 'Labels');
        expandLabel(fixture, overlay, 'Storage');

        const rows = Array.from(overlay.querySelectorAll('[role="group"][aria-label="Labels"] label'));
        const names = rows.map((label) => label.querySelector('.list__name')?.textContent?.trim());
        const announcedBuiltIn = rows
            .filter((label) => label.textContent?.includes(', built-in label'))
            .map((label) => label.querySelector('.list__name')?.textContent?.trim());

        expect(names).toEqual(['Unlabeled', 'Storage', 'Read', 'Write', 'Web', 'Alpha', 'Zeta']);
        expect(announcedBuiltIn).toEqual(['Storage', 'Read', 'Write', 'Web']);
    });
});
