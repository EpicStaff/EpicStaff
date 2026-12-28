import { Overlay, OverlayRef } from '@angular/cdk/overlay';
import { ComponentPortal } from '@angular/cdk/portal';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { linkOverlayToModalDialog } from './modal-dialog-owns-overlay.util';

@Component({ template: 'Options' })
class ListComponent {}

/** The ids a dialog's `aria-owns` lists. */
function ownedIds(dialog: Element): string[] {
    return (dialog.getAttribute('aria-owns') ?? '').split(' ').filter(Boolean);
}

describe('linkOverlayToModalDialog', () => {
    const createdElements: HTMLElement[] = [];
    const overlayRefs: OverlayRef[] = [];

    afterEach(() => {
        overlayRefs.splice(0).forEach((overlayRef) => overlayRef.dispose());
        createdElements.splice(0).forEach((element) => element.remove());
    });

    /** A dialog (modal or not) in the page, with a trigger inside it. */
    function dialogWithTrigger(ariaModal: 'true' | null): { dialog: HTMLElement; trigger: HTMLButtonElement } {
        const dialog = document.createElement('div');
        if (ariaModal) dialog.setAttribute('aria-modal', ariaModal);
        const trigger = document.createElement('button');
        dialog.appendChild(trigger);
        document.body.appendChild(dialog);
        createdElements.push(dialog);
        return { dialog, trigger };
    }

    function linkedOverlay(trigger: Element): OverlayRef {
        const overlayRef = TestBed.inject(Overlay).create();
        overlayRefs.push(overlayRef);
        linkOverlayToModalDialog(overlayRef, trigger);
        return overlayRef;
    }

    function attach(overlayRef: OverlayRef): void {
        overlayRef.attach(new ComponentPortal(ListComponent));
    }

    it('lists the pane in the dialog only while the overlay is attached, across openings', () => {
        const { dialog, trigger } = dialogWithTrigger('true');
        const overlayRef = linkedOverlay(trigger);
        const paneId = overlayRef.overlayElement.id;
        expect(ownedIds(dialog)).toEqual([]);

        attach(overlayRef);
        expect(ownedIds(dialog)).toEqual([paneId]);

        overlayRef.detach();
        expect(ownedIds(dialog)).toEqual([]);

        attach(overlayRef);
        expect(ownedIds(dialog)).toEqual([paneId]);
    });

    it('takes the pane out of the dialog when the overlay is disposed while open', () => {
        const { dialog, trigger } = dialogWithTrigger('true');
        const overlayRef = linkedOverlay(trigger);
        attach(overlayRef);

        overlayRef.dispose();

        expect(ownedIds(dialog)).toEqual([]);
    });

    // A picker inside another picker's panel: the panel renders outside the dialog, yet belongs to it.
    it('gives an overlay opened from inside another overlay to the dialog that owns that overlay', () => {
        const { dialog, trigger } = dialogWithTrigger('true');
        const outerOverlay = linkedOverlay(trigger);
        attach(outerOverlay);
        const innerTrigger = document.createElement('button');
        outerOverlay.overlayElement.appendChild(innerTrigger);
        const innerOverlay = linkedOverlay(innerTrigger);

        attach(innerOverlay);

        expect(ownedIds(dialog)).toEqual([outerOverlay.overlayElement.id, innerOverlay.overlayElement.id]);
    });

    it('changes nothing for an overlay opened outside a modal dialog', () => {
        const { trigger } = dialogWithTrigger(null);
        const overlayRef = linkedOverlay(trigger);

        attach(overlayRef);

        expect(document.querySelectorAll('[aria-owns]')).toHaveLength(0);
    });
});
