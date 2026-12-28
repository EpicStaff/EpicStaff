import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, input, output } from '@angular/core';
import { ButtonComponent } from '@shared/components';

import { LabelCheckState, LabelScope } from '../../services/label-scope';
import { LabelPopoverShellComponent } from './label-popover-shell.component';
import { LabelTreeListComponent } from './label-tree-list.component';

/**
 * Below the anchor, right-aligned, when the whole popover fits there. Otherwise CDK's flexible dimensions take the
 * side with the most room (each side has both alignments, so the height decides) and bound the popover to it.
 */
export const LABEL_POPOVER_POSITIONS: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
];

/**
 * The least room (px) a side needs for the popover to open there shrunk: search, a row and the footer. Below it on
 * both sides, CDK pushes the popover onto the screen instead.
 */
export const LABEL_POPOVER_MIN_HEIGHT = 200;

/**
 * Whether an outside click landed in a dialog other than the one holding the popover's `origin` (the delete
 * confirmation over the popover), which keeps the popover open. A click elsewhere in the popover's own dialog (the
 * flow editor's Local Surface dialog) still closes it.
 */
export function isClickInOtherDialog(event: MouseEvent, origin: Element | null): boolean {
    const dialog = (event.target as Element | null)?.closest('.cdk-dialog-container');
    return !!dialog && dialog !== origin?.closest('.cdk-dialog-container');
}

/**
 * The labels of one item or a multi-selection, in a popover at `anchor` (open while it is set): a tri-state box per
 * label (on all, some or none of the items), creating, editing and deleting labels inline, and Deselect, which takes
 * every label off the items. Every change applies at once (see `LabelScope`).
 */
@Component({
    selector: 'app-label-picker',
    imports: [ButtonComponent, LabelPopoverShellComponent, LabelTreeListComponent, OverlayModule],
    templateUrl: './label-picker.component.html',
})
export class LabelPickerComponent {
    readonly scope = input.required<LabelScope>();
    readonly keys = input.required<readonly string[]>();
    readonly anchor = input<HTMLElement | null>(null);
    readonly closed = output<void>();

    protected readonly states = computed<ReadonlyMap<number, LabelCheckState>>(() =>
        this.scope().checkStates(this.keys())
    );
    /** Deselect has something to take off: a label other than the built-in ones, which stay. */
    protected readonly hasLabels = computed<boolean>(() => {
        const rowsById = this.scope().rowsById();
        return [...this.states().keys()].some((id) => !rowsById.get(id)?.builtIn);
    });
    protected readonly positions = LABEL_POPOVER_POSITIONS;
    protected readonly minHeight = LABEL_POPOVER_MIN_HEIGHT;

    protected toggle(labelId: number): void {
        this.scope().setLabel(this.keys(), labelId, this.states().get(labelId) !== 'all');
    }

    /** A label created here goes on the items. */
    protected onCreated(tempId: number): void {
        this.scope().setLabel(this.keys(), tempId, true);
    }

    protected deselect(): void {
        this.scope().clearLabels(this.keys());
    }

    protected onOutsideClick(event: MouseEvent): void {
        if (isClickInOtherDialog(event, this.anchor())) return;
        this.closed.emit();
    }
}
