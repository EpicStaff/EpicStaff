import { CdkConnectedOverlay, OverlayRef } from '@angular/cdk/overlay';
import { Directive, ElementRef, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

import { linkOverlayToModalDialog } from '../utils/modal-dialog-owns-overlay.util';

/**
 * `linkOverlayToModalDialog` for a template overlay: put it on the `<ng-template cdkConnectedOverlay>` of a picker
 * that can sit inside a modal dialog, so screen readers reach its list.
 */
@Directive({
    selector: 'ng-template[cdkConnectedOverlay][appLinkToModalDialog]',
})
export class LinkOverlayToModalDialogDirective {
    private readonly connectedOverlay = inject(CdkConnectedOverlay);
    // The template's anchor comment stays where the template is declared, next to the trigger inside the dialog.
    private readonly templateAnchor = inject<ElementRef<Comment>>(ElementRef);
    private linkedOverlayRef: OverlayRef | null = null;

    // The overlay ref exists only from the first attach; the CDK keeps the same one for later openings.
    private readonly linkOnFirstAttach = this.connectedOverlay.attach.pipe(takeUntilDestroyed()).subscribe(() => {
        const overlayRef = this.connectedOverlay.overlayRef;
        const origin = this.templateAnchor.nativeElement.parentElement;
        if (overlayRef === this.linkedOverlayRef || !origin) return;
        this.linkedOverlayRef = overlayRef;
        linkOverlayToModalDialog(overlayRef, origin);
    });
}
