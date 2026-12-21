import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { LabelDto } from '@shared/models';

import {
    ALPHA,
    FILE_CREATE,
    MY_TOOL,
    PYTHON_TOOLS,
    TOOL_LABELS,
    WEB_FETCH,
} from '../../../tools/utils/builtin-tool-labels.testing';
import { toolKey } from '../../services/explorer-tools-store.service';
import { loadedToolsStore, pythonToolRows } from '../../services/explorer-tools-store.testing';
import { ENTERPRISE, labelScopeHarness, stubResizeObserver, SUPPORT } from '../../services/label-scope.testing';
import { isClickInOtherDialog, LabelPickerComponent } from './label-picker.component';

describe('LabelPickerComponent', () => {
    stubResizeObserver();

    it('takes every label off every item on Deselect', () => {
        const harness = labelScopeHarness(
            [
                { key: '7', labelIds: [ENTERPRISE, SUPPORT] },
                { key: '8', labelIds: [SUPPORT] },
                { key: '9', labelIds: [SUPPORT] },
            ],
            undefined,
            [{ provide: ConfirmationDialogService, useValue: {} }]
        );
        const fixture = TestBed.createComponent(LabelPickerComponent);
        fixture.componentRef.setInput('scope', harness.scope);
        fixture.componentRef.setInput('keys', ['7', '8']);
        fixture.componentRef.setInput('anchor', document.body.appendChild(document.createElement('button')));
        fixture.detectChanges();
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();

        const deselect = Array.from(overlay.querySelectorAll('button')).find(
            (button) => button.textContent?.trim() === 'Deselect'
        )!;
        deselect.click();
        fixture.detectChanges();

        expect(harness.items()).toEqual([
            { key: '7', labelIds: [] },
            { key: '8', labelIds: [] },
            { key: '9', labelIds: [SUPPORT] },
        ]);
    });
});

describe('LabelPickerComponent on tools with built-in labels', () => {
    stubResizeObserver();

    /** The picker's label boxes for one tool by the visible name next to each, and the names read out as built-in. */
    async function openFor(
        toolId: number,
        labels: LabelDto[] = TOOL_LABELS
    ): Promise<{ boxes: Map<string, HTMLInputElement>; announcedBuiltIn: string[]; list: Element }> {
        const { store } = await loadedToolsStore(pythonToolRows(PYTHON_TOOLS), labels, {}, [
            { provide: ConfirmationDialogService, useValue: {} },
        ]);
        const fixture = TestBed.createComponent(LabelPickerComponent);
        fixture.componentRef.setInput('scope', store.labels);
        fixture.componentRef.setInput('keys', [toolKey('custom', toolId)]);
        fixture.componentRef.setInput('anchor', document.body.appendChild(document.createElement('button')));
        fixture.detectChanges();
        const list = TestBed.inject(OverlayContainer).getContainerElement().querySelector('[role="group"]')!;
        const rows = Array.from(list.querySelectorAll('label')).map((label) => ({
            name: label.querySelector('.list__name')!.textContent!.trim(),
            label,
        }));
        return {
            boxes: new Map(
                rows.map(({ name, label }) => [name, label.querySelector<HTMLInputElement>('input[type="checkbox"]')!])
            ),
            announcedBuiltIn: rows
                .filter(({ label }) => label.textContent!.includes(', built-in label'))
                .map(({ name }) => name),
            list,
        };
    }

    it("on a built-in tool, lists only the tool's own built-in labels, ticked and locked, above the org labels", async () => {
        const { boxes, announcedBuiltIn } = await openFor(WEB_FETCH.id);

        expect([...boxes.keys()]).toEqual(['Web', 'Alpha', 'Zeta']);
        expect(announcedBuiltIn).toEqual(['Web']);
        expect([boxes.get('Web')!.checked, boxes.get('Web')!.disabled]).toEqual([true, true]);
        expect(boxes.get('Alpha')!.disabled).toBe(false);
    });

    it("on a built-in tool, leaves out the parent of its child built-in label: only the tool's own label shows", async () => {
        const { boxes } = await openFor(FILE_CREATE.id);

        expect([...boxes.keys()]).toEqual(['Write', 'Alpha', 'Zeta']);
        expect([boxes.get('Write')!.checked, boxes.get('Write')!.disabled]).toEqual([true, true]);
    });

    it('on a custom tool, lists no built-in label', async () => {
        const { boxes } = await openFor(MY_TOOL.id);

        expect([...boxes.keys()]).toEqual(['Alpha', 'Zeta']);
    });

    it('keeps the collapse control of an organization label with child labels', async () => {
        const child = {
            ...TOOL_LABELS.find((label) => label.id === ALPHA)!,
            id: 301,
            name: 'Beta',
            parent: ALPHA,
            full_path: 'Alpha/Beta',
        };
        const { list } = await openFor(MY_TOOL.id, [...TOOL_LABELS, child]);

        const toggles = Array.from(list.querySelectorAll('button[aria-expanded]')).map((button) =>
            button.getAttribute('aria-label')
        );
        expect(toggles).toEqual([expect.stringMatching(/^(Collapse|Expand) Alpha$/)]);
    });
});

// An outside click closes a label popover unless it lands in another dialog (the delete confirmation over it); a
// click elsewhere in the dialog the popover was opened from (the flow editor's Local Surface dialog) closes it.
describe('isClickInOtherDialog', () => {
    function dialog(): HTMLElement {
        const container = document.createElement('div');
        container.className = 'cdk-dialog-container';
        container.appendChild(document.createElement('button'));
        return container;
    }
    const clickOn = (target: Element) => ({ target }) as unknown as MouseEvent;

    it.each<[string, () => [Element, Element | null], boolean]>([
        [
            'a click in another dialog keeps it open',
            () => [dialog().firstElementChild!, dialog().firstElementChild],
            true,
        ],
        [
            "a click in the opener's own dialog closes it",
            () => {
                const own = dialog();
                return [own.appendChild(document.createElement('span')), own.firstElementChild];
            },
            false,
        ],
        ['a click outside any dialog closes it', () => [document.createElement('div'), null], false],
        [
            'a click in a dialog over a page popover keeps it open',
            () => [dialog().firstElementChild!, document.createElement('button')],
            true,
        ],
    ])('%s', (_case, build, expected) => {
        const [target, origin] = build();

        expect(isClickInOtherDialog(clickOn(target), origin)).toBe(expected);
    });
});
