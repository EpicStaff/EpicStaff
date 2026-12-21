import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService } from '@shared/components';

import { FILE_CREATE, PYTHON_TOOLS, TOOL_LABELS } from '../../../tools/utils/builtin-tool-labels.testing';
import { toolKey } from '../../services/explorer-tools-store.service';
import { loadedToolsStore, pythonToolRows } from '../../services/explorer-tools-store.testing';
import { ENTERPRISE, labelScopeHarness, stubResizeObserver, SUPPORT } from '../../services/label-scope.testing';
import { LabelsFieldComponent } from './labels-field.component';

function render(labelIds: number[]) {
    const harness = labelScopeHarness([{ key: '7', labelIds }], undefined, [
        { provide: ConfirmationDialogService, useValue: {} },
    ]);
    const fixture = TestBed.createComponent(LabelsFieldComponent);
    fixture.componentRef.setInput('scope', harness.scope);
    fixture.componentRef.setInput('itemKey', '7');
    fixture.componentRef.setInput('editable', true);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    return {
        fixture,
        host,
        chips: () =>
            fixture.debugElement.queryAll(By.css('.labels__chip')).map((chip) => ({
                text: (chip.nativeElement as HTMLElement).textContent?.trim(),
                tooltip: chip.injector.get(MatTooltip).message,
            })),
        buttons: () => Array.from(host.querySelectorAll('button')).map((button) => button.textContent?.trim()),
    };
}

describe('LabelsFieldComponent', () => {
    stubResizeObserver();

    it('offers "+ Add Label" while the item has no labels', () => {
        const { chips, buttons } = render([]);

        expect(chips()).toEqual([]);
        expect(buttons()).toEqual(['+ Add Label']);
    });

    it('shows a chip per label and "Manage Labels"; a child label as "/Child" with its full path as tooltip', () => {
        const { chips, buttons } = render([ENTERPRISE, SUPPORT]);

        expect(chips()).toEqual([
            { text: '/Enterprise', tooltip: 'Sales / Enterprise' },
            { text: 'Support', tooltip: '' },
        ]);
        expect(buttons()).toEqual(['Manage Labels']);
    });

    // The first label turns "+ Add Label" into "Manage Labels" while the popover is open at it.
    it('gives the focus back to its button after the popover that added the first label closes', async () => {
        const { fixture, host, buttons } = render([]);
        const settle = async () => {
            await fixture.whenStable();
            fixture.detectChanges();
        };
        const button = host.querySelector('button')!;
        button.focus();
        button.click();
        await settle();
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        const checkbox = overlay.querySelector<HTMLInputElement>('.list__row input')!;
        checkbox.focus();
        checkbox.click();
        await settle();
        expect(buttons()).toEqual(['Manage Labels']);

        checkbox.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
        await settle();

        expect(overlay.querySelector('[role="dialog"]')).toBeNull();
        expect(document.activeElement).toBe(host.querySelector('button'));
    });

    it("shows a built-in tool's built-in label as a locked chip before the organization's labels", async () => {
        const { store } = await loadedToolsStore(pythonToolRows(PYTHON_TOOLS), TOOL_LABELS, {}, [
            { provide: ConfirmationDialogService, useValue: {} },
        ]);
        const fixture = TestBed.createComponent(LabelsFieldComponent);
        fixture.componentRef.setInput('scope', store.labels);
        fixture.componentRef.setInput('itemKey', toolKey('custom', FILE_CREATE.id));
        fixture.componentRef.setInput('editable', true);
        fixture.detectChanges();

        const chipNames = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('[role="listitem"]')).map(
            (chip) => chip.getAttribute('aria-label') ?? chip.textContent?.trim()
        );

        expect(chipNames).toEqual(['Storage/Write, built-in label', 'Alpha']);
    });
});
