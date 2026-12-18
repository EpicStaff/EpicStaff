import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';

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
