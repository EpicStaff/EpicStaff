import { Overlay, OverlayKeyboardDispatcher, OverlayRef } from '@angular/cdk/overlay';
import { ComponentPortal } from '@angular/cdk/portal';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { TOOLTIP_PANEL_CLASS } from '@angular/material/tooltip';

import { TooltipOverlayDispatcher } from './tooltip-overlay-dispatcher';

@Component({ template: 'overlay' })
class OverlayContentComponent {}

/** Attached overlays as the app opens them: a tooltip's carries the Material tooltip panel class. */
function setup(): { open: (kind: 'tooltip' | 'dialog') => { ref: OverlayRef; escapes: () => number } } {
    TestBed.configureTestingModule({
        providers: [{ provide: OverlayKeyboardDispatcher, useClass: TooltipOverlayDispatcher }],
    });
    const overlay = TestBed.inject(Overlay);
    return {
        open: (kind) => {
            const ref = overlay.create(kind === 'tooltip' ? { panelClass: TOOLTIP_PANEL_CLASS } : {});
            let escapes = 0;
            ref.keydownEvents().subscribe((event) => {
                if (event.key === 'Escape') escapes++;
            });
            ref.attach(new ComponentPortal(OverlayContentComponent));
            return { ref, escapes: () => escapes };
        },
    };
}

const pressEscape = () => document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

describe('TooltipOverlayDispatcher', () => {
    it('detaches the other tooltips when a tooltip attaches', () => {
        const { open } = setup();
        const first = open('tooltip');
        const second = open('tooltip');

        const third = open('tooltip');

        expect([first.ref.hasAttached(), second.ref.hasAttached(), third.ref.hasAttached()]).toEqual([
            false,
            false,
            true,
        ]);
    });

    it('detaches nothing when a dialog or menu attaches', () => {
        const { open } = setup();
        const tooltip = open('tooltip');
        const dialog = open('dialog');

        expect([tooltip.ref.hasAttached(), dialog.ref.hasAttached()]).toEqual([true, true]);
    });

    it('leaves a dialog attached when tooltips attach over it', () => {
        const { open } = setup();
        const dialog = open('dialog');
        open('tooltip');

        open('tooltip');

        expect(dialog.ref.hasAttached()).toBe(true);
    });

    it('gives Escape to the dialog under a tooltip, and to a tooltip on its own', () => {
        const { open } = setup();
        const dialog = open('dialog');
        const tooltip = open('tooltip');

        pressEscape();
        expect([dialog.escapes(), tooltip.escapes()]).toEqual([1, 0]);

        dialog.ref.detach();
        pressEscape();
        expect([dialog.escapes(), tooltip.escapes()]).toEqual([1, 1]);
    });
});
