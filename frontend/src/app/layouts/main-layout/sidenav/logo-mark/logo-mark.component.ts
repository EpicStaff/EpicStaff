import { DOCUMENT } from '@angular/common';
import { Component, DestroyRef, ElementRef, inject, input, NgZone } from '@angular/core';

/**
 * How far the eyes move at most, in units of the logo's 36-unit viewBox (a CSS px inside the SVG is one unit). Further
 * sideways they would merge into the head's outline. They only ever look up: the drawn position is the lowest, since the
 * logo sits in the top corner and the pointer is nearly always below it.
 */
export const EYE_MAX_OFFSET_X = 0.8;
export const EYE_MAX_LIFT = 1.5;
/** CSS pixels sideways from the logo for the full sideways look: the further the pointer goes, the more they move. */
export const EYE_FULL_SIDEWAYS_DISTANCE = 600;

/** Pause before the next blink, in ms, picked at random in the range. */
const BLINK_PAUSE = { min: 5000, max: 11000 };
const DOUBLE_BLINK_CHANCE = 0.25;

type BlinkKind = 'single' | 'double';

/** Where the eyes look: their offset in viewBox units. */
export interface EyeLook {
    x: number;
    y: number;
}

const LOOK_AHEAD: EyeLook = { x: 0, y: 0 };

/**
 * Where the eyes look for a pointer `deltaX` CSS pixels sideways from the logo's centre and at `heightInWindow` of the
 * window's height (0 at the top, 1 at the bottom). Sideways they follow up to `EYE_FULL_SIDEWAYS_DISTANCE`; upwards
 * they rise evenly from the bottom of the window to the top, since the pointer is rarely above the logo itself.
 */
export function eyeLookTowards(deltaX: number, heightInWindow: number): EyeLook {
    const sideways = Math.max(-1, Math.min(deltaX / EYE_FULL_SIDEWAYS_DISTANCE, 1));
    const lift = 1 - Math.max(0, Math.min(heightInWindow, 1));
    return { x: sideways * EYE_MAX_OFFSET_X, y: -lift * EYE_MAX_LIFT };
}

/**
 * The product logo, whose eyes follow the pointer while the window has the focus and blink now and then. The offset is
 * written to CSS variables on the host, outside the zone, so a pointer move never runs change detection. With reduced
 * motion the stylesheet ignores the offset and drops the blink.
 */
@Component({
    selector: 'app-logo-mark',
    templateUrl: './logo-mark.component.html',
    styleUrl: './logo-mark.component.scss',
})
export class LogoMarkComponent {
    /** The logo's accessible name; empty when something next to it already names it, which makes it decorative. */
    readonly label = input('');

    private readonly host: ElementRef<HTMLElement> = inject(ElementRef);
    private readonly document = inject(DOCUMENT);
    private blinkTimer?: ReturnType<typeof setTimeout>;

    constructor() {
        const window = this.document.defaultView;
        const lookAt = (event: PointerEvent): void => this.lookAt(event);
        const lookAheadWhenPointerLeaves = (event: PointerEvent): void => this.lookAheadWhenPointerLeaves(event);
        const lookAhead = (): void => this.lookAhead();

        inject(NgZone).runOutsideAngular(() => {
            this.document.addEventListener('pointermove', lookAt, { passive: true });
            this.document.addEventListener('pointerout', lookAheadWhenPointerLeaves, { passive: true });
            window?.addEventListener('blur', lookAhead);
            this.scheduleBlink();
        });
        inject(DestroyRef).onDestroy(() => {
            clearTimeout(this.blinkTimer);
            this.document.removeEventListener('pointermove', lookAt);
            this.document.removeEventListener('pointerout', lookAheadWhenPointerLeaves);
            window?.removeEventListener('blur', lookAhead);
        });
    }

    private lookAt(event: PointerEvent): void {
        if (!this.document.hasFocus()) {
            this.lookAhead();
            return;
        }
        const box = this.host.nativeElement.getBoundingClientRect();
        const windowHeight = this.document.documentElement.clientHeight || 1;
        this.setLook(eyeLookTowards(event.clientX - (box.left + box.width / 2), event.clientY / windowHeight));
    }

    /** A pointer leaving for nothing (no related target) has left the window. */
    private lookAheadWhenPointerLeaves(event: PointerEvent): void {
        if (!event.relatedTarget) {
            this.lookAhead();
        }
    }

    private lookAhead(): void {
        this.setLook(LOOK_AHEAD);
    }

    private setLook(look: EyeLook): void {
        const style = this.host.nativeElement.style;
        style.setProperty('--eye-offset-x', `${look.x}px`);
        style.setProperty('--eye-offset-y', `${look.y}px`);
    }

    private scheduleBlink(): void {
        const pause = BLINK_PAUSE.min + Math.random() * (BLINK_PAUSE.max - BLINK_PAUSE.min);
        this.blinkTimer = setTimeout(() => {
            this.blink(Math.random() < DOUBLE_BLINK_CHANCE ? 'double' : 'single');
            this.scheduleBlink();
        }, pause);
    }

    /** The stylesheet plays the blink for `data-blink`; dropping it and forcing a layout restarts the animation. */
    private blink(kind: BlinkKind): void {
        const host = this.host.nativeElement;
        host.removeAttribute('data-blink');
        void host.getBoundingClientRect();
        host.setAttribute('data-blink', kind);
    }
}
