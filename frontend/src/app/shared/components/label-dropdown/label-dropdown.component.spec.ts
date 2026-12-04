import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LabelColor, LabelTreeNode } from '@shared/models';
import { LABELS_STORE } from '@shared/services';
import { of } from 'rxjs';

import { LabelDropdownComponent } from './label-dropdown.component';

function label(id: number, name: string): LabelTreeNode {
    return {
        id,
        name,
        parent: null,
        full_path: name,
        created_at: '',
        metadata: { color: LabelColor.Purple },
        children: [],
    };
}

// The trigger's overflow tooltip and the multi-mode footer buttons use ResizeObserver, which jsdom lacks.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const SALES = label(1, 'Sales');
const SUPPORT = label(2, 'Support');

function open(
    mode: 'multi' | 'single',
    selectedLabelIds: number[] = [],
    labels: LabelTreeNode[] = [SALES, SUPPORT]
): { fixture: ComponentFixture<LabelDropdownComponent>; panel: HTMLElement; emitted: number[][] } {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: LABELS_STORE,
                useValue: {
                    labels: signal(labels),
                    labelTree: signal(labels),
                    loadLabels: () => of([]),
                    createLabel: (name: string) => of(label(3, name)),
                },
            },
        ],
    });
    const fixture = TestBed.createComponent(LabelDropdownComponent);
    fixture.componentRef.setInput('mode', mode);
    fixture.componentRef.setInput('emptyOptionLabel', 'Ungrouped');
    fixture.componentRef.setInput('selectedLabelIds', selectedLabelIds);
    const emitted: number[][] = [];
    fixture.componentInstance.selectionChange.subscribe((ids) => emitted.push(ids));
    fixture.detectChanges();
    fixture.componentInstance.open();
    fixture.detectChanges();
    return { fixture, panel: TestBed.inject(OverlayContainer).getContainerElement(), emitted };
}

function click(panel: HTMLElement, selector: string, text: string): void {
    const element = Array.from(panel.querySelectorAll<HTMLElement>(selector)).find(
        (candidate) => candidate.textContent?.trim() === text
    );
    if (!element) throw new Error(`No "${text}" in ${selector}`);
    element.click();
}

describe('LabelDropdownComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    describe('single mode', () => {
        it('emits exactly the clicked label and closes', () => {
            const { fixture, panel, emitted } = open('single', [SUPPORT.id]);

            click(panel, '.tree-row', 'Sales');
            fixture.detectChanges();

            expect(emitted).toEqual([[SALES.id]]);
            expect(fixture.componentInstance.isOpen()).toBe(false);
        });

        it('emits no label for the empty option', () => {
            const { fixture, panel, emitted } = open('single', [SALES.id]);

            click(panel, '.tree-row', 'Ungrouped');
            fixture.detectChanges();

            expect(emitted).toEqual([[]]);
        });

        it('creates a label from the "+ New" button and picks it', () => {
            const { fixture, panel, emitted } = open('single');

            click(panel, '.add-root-btn', 'New label');
            fixture.detectChanges();
            const input = panel.querySelector<HTMLInputElement>('.add-label-row input')!;
            input.value = 'Ops';
            input.dispatchEvent(new Event('input'));
            input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter' }));
            fixture.detectChanges();

            expect(emitted).toEqual([[3]]);
            expect(fixture.componentInstance.isOpen()).toBe(false);
        });
    });

    describe('multi mode', () => {
        it('emits nothing while labels are toggled, then every checked label on Save', () => {
            const { fixture, panel, emitted } = open('multi', [SALES.id]);

            click(panel, '.tree-row .label-name', 'Support');
            fixture.detectChanges();
            expect(emitted).toEqual([]);

            click(panel, 'app-button', 'Save changes');
            fixture.detectChanges();

            expect(emitted).toEqual([[SALES.id, SUPPORT.id]]);
        });
    });
});
