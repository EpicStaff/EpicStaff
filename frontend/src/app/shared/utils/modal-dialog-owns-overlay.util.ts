import { addAriaReferencedId, removeAriaReferencedId } from '@angular/cdk/a11y';
import { OverlayRef } from '@angular/cdk/overlay';

const MODAL_DIALOG_SELECTOR = '[aria-modal="true"]';
const OVERLAY_PANE_SELECTOR = '.cdk-overlay-pane';

/**
 * Puts an overlay opened from inside a modal dialog into that dialog for screen readers, as Angular Material's select
 * and autocomplete do. A dialog with `aria-modal="true"` hides everything outside it, and an overlay pane renders
 * outside the dialog, so the options in it would be unreachable. While the overlay is attached, its pane id sits in
 * the dialog's `aria-owns`; it is removed again on detach and on dispose.
 *
 * Call it once per `OverlayRef`, right after creating it, with the element the overlay opens from (the trigger).
 * It follows every later attach and detach; its subscriptions end when the overlay is disposed.
 * Outside a modal dialog it does nothing.
 */
export function linkOverlayToModalDialog(overlayRef: OverlayRef, origin: Element): void {
    const paneId = overlayRef.overlayElement.id;
    let ownerDialog: Element | null = null;

    const unlink = (): void => {
        if (ownerDialog) removeAriaReferencedId(ownerDialog, 'aria-owns', paneId);
        ownerDialog = null;
    };
    // Looked up on every attach: the trigger may have moved to another dialog since the overlay was created.
    const link = (): void => {
        unlink();
        ownerDialog = findOwnerModalDialog(origin);
        if (ownerDialog) addAriaReferencedId(ownerDialog, 'aria-owns', paneId);
    };

    overlayRef.attachments().subscribe(link);
    overlayRef.detachments().subscribe(unlink);
    if (overlayRef.hasAttached()) link();
}

/**
 * The modal dialog around `origin`. A trigger inside another overlay (a picker within a picker's panel) has none in
 * its DOM ancestry; it belongs to the dialog that already owns that overlay's pane.
 */
function findOwnerModalDialog(origin: Element): Element | null {
    const dialog = origin.closest(MODAL_DIALOG_SELECTOR);
    if (dialog) return dialog;

    const pane = origin.closest(OVERLAY_PANE_SELECTOR);
    if (!pane?.id) return null;
    // CDK pane ids are `cdk-overlay-<number>`, safe inside a quoted attribute selector.
    return origin.ownerDocument.querySelector(`${MODAL_DIALOG_SELECTOR}[aria-owns~="${pane.id}"]`);
}
