import { OverlayKeyboardDispatcher, OverlayRef } from '@angular/cdk/overlay';
import { Injectable } from '@angular/core';
import { TOOLTIP_PANEL_CLASS } from '@angular/material/tooltip';
import { Subject } from 'rxjs';

function isTooltip(overlayRef: OverlayRef): boolean {
    return overlayRef.overlayElement.classList.contains(TOOLTIP_PANEL_CLASS);
}

/**
 * The app-wide rules for `matTooltip` (and so `app-tooltip`, `app-help-tooltip` and `app-button`), applied where every
 * overlay passes on attach: Material has no global "tooltip shown" hook, and a directive matching `[matTooltip]` would
 * have to be imported next to `MatTooltipModule` in every component.
 *
 * **One tooltip at a time.** A tooltip attaches its overlay when its show starts (on pointer enter or keyboard focus,
 * before the show delay), so the newest attach detaches every other tooltip, shown or still waiting. Nested hosts (a
 * row with a tooltip around a button with its own) get `mouseenter` outermost first, so the innermost one wins; a
 * tooltip left on a focused control goes as soon as the pointer starts another. Detaching runs the tooltip's own
 * cleanup (`MatTooltip` listens to `detachments()`), so its next pointer enter or focus shows it again. Runs only on
 * attach: no pointer listeners.
 *
 * **Tooltips take keys last.** A tooltip shows whenever its control has keyboard focus and sits on top of every
 * overlay, so Material let it take the first Escape and a dialog or menu needed a second press. A tooltip still takes
 * Escape when no other overlay wants it, so it stays dismissible on its own. Every other key already passes a tooltip
 * by (its predicate accepts Escape only) and reaches the overlay below it: Enter reaches a dialog's `keydownEvents`,
 * which `EnterSubmitDirective` submits on, while a tooltip shows.
 *
 * Relies on the CDK's internal `_attachedOverlays`, `OverlayRef` calling `add` on every attach, and
 * `OverlayRef._keydownEvents` (the stream `canReceiveEvent` is asked about): check this class when upgrading
 * `@angular/cdk`.
 */
@Injectable()
export class TooltipOverlayDispatcher extends OverlayKeyboardDispatcher {
    override add(overlayRef: OverlayRef): void {
        super.add(overlayRef);
        if (!isTooltip(overlayRef)) return;
        // filter copies the list: each detach removes its overlay from it.
        this._attachedOverlays
            .filter((other) => other !== overlayRef && isTooltip(other))
            .forEach((other) => other.detach());
    }

    protected override canReceiveEvent<T>(overlayRef: OverlayRef, event: Event, stream: Subject<T>): boolean {
        if (!super.canReceiveEvent(overlayRef, event, stream)) return false;
        if (!isTooltip(overlayRef)) return true;
        return !this._attachedOverlays.some(
            (other) => !isTooltip(other) && super.canReceiveEvent(other, event, other._keydownEvents)
        );
    }
}
