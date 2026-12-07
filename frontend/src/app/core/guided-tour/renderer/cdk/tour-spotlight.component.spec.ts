import { TestBed } from '@angular/core/testing';

import { TourSpotlightComponent } from './tour-spotlight.component';
import { TourRect } from './tour-target-geometry';

interface Bounds {
    readonly left: number;
    readonly top: number;
    readonly right: number;
    readonly bottom: number;
}

const VIEWPORT = { width: 1000, height: 800 };
const TARGET_RECT: TourRect = { top: 100, left: 200, width: 120, height: 40 };

function renderSpotlight(target: Element | null, targetRect: TourRect | null): SVGPathElement {
    return renderSpotlightWith(target, targetRect, true).dim;
}

function renderSpotlightWith(
    target: Element | null,
    targetRect: TourRect | null,
    interactive: boolean
): { dim: SVGPathElement; holeShield: SVGPathElement | null } {
    const fixture = TestBed.createComponent(TourSpotlightComponent);
    fixture.componentRef.setInput('target', target);
    fixture.componentRef.setInput('targetRect', targetRect);
    fixture.componentRef.setInput('viewport', VIEWPORT);
    fixture.componentRef.setInput('interactive', interactive);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    const dim = host.querySelector<SVGPathElement>('.tour-spotlight__dim');
    if (!dim) {
        throw new Error('No spotlight path');
    }
    return { dim, holeShield: host.querySelector<SVGPathElement>('.tour-spotlight__hole-shield') };
}

/**
 * The box of each closed shape in an SVG path made of absolute M, H, V and A commands, so the specs check where the
 * dimmed area and its hole are rather than how the path is spelled.
 */
function shapeBounds(path: SVGPathElement): Bounds[] {
    return (path.getAttribute('d') ?? '')
        .split('Z')
        .filter((shape) => shape.trim())
        .map((shape) => {
            const xs: number[] = [];
            const ys: number[] = [];
            for (const [, command, rawArguments] of shape.matchAll(/([MHVA])([^MHVA]*)/g)) {
                const values = rawArguments
                    .trim()
                    .split(/[\s,]+/)
                    .map(Number);
                if (command === 'M') {
                    xs.push(values[0]);
                    ys.push(values[1]);
                } else if (command === 'H') {
                    xs.push(values[0]);
                } else if (command === 'V') {
                    ys.push(values[0]);
                } else {
                    xs.push(values[5]);
                    ys.push(values[6]);
                }
            }
            return { left: Math.min(...xs), top: Math.min(...ys), right: Math.max(...xs), bottom: Math.max(...ys) };
        });
}

function createTarget(container?: HTMLElement): HTMLElement {
    const target = document.createElement('button');
    container?.appendChild(target);
    return target;
}

type BackdropKind = 'solid' | 'transparent' | 'none';

/**
 * Builds the CDK overlay DOM shape: `.cdk-overlay-container` holding an optional backdrop sibling and a wrapper around
 * the pane. The returned pane is detached-but-rooted so `closest()` walks up through the real ancestors.
 */
function createOverlayPane(backdrop: BackdropKind): HTMLElement {
    const container = document.createElement('div');
    container.className = 'cdk-overlay-container';
    if (backdrop !== 'none') {
        const backdropElement = document.createElement('div');
        backdropElement.className = 'cdk-overlay-backdrop';
        if (backdrop === 'transparent') {
            backdropElement.classList.add('cdk-overlay-transparent-backdrop');
        }
        container.appendChild(backdropElement);
    }
    const wrapper = document.createElement('div');
    wrapper.className = 'cdk-global-overlay-wrapper';
    const pane = document.createElement('div');
    pane.className = 'cdk-overlay-pane';
    wrapper.appendChild(pane);
    container.appendChild(wrapper);
    return pane;
}

describe('TourSpotlightComponent', () => {
    it('dims the whole viewport with no hole when there is no target', () => {
        const path = renderSpotlight(null, null);

        expect(shapeBounds(path)).toEqual([{ left: 0, top: 0, right: 1000, bottom: 800 }]);
    });

    it('cuts a hole around a target on the page, with room around it, that clicks pass through', () => {
        const path = renderSpotlight(createTarget(), TARGET_RECT);

        expect(shapeBounds(path)).toEqual([
            { left: 0, top: 0, right: 1000, bottom: 800 },
            { left: 192, top: 92, right: 328, bottom: 148 },
        ]);
        // Even-odd: the hole is not filled, so it is not hit-tested and clicks reach the target.
        expect(path.getAttribute('fill-rule')).toBe('evenodd');
    });

    it('pads the hole around a target inside a MatDialog pane (solid backdrop), matching plain page targets', () => {
        const pane = createOverlayPane('solid');

        const path = renderSpotlight(createTarget(pane), TARGET_RECT);

        // 8-px padding on every side — the dialog's own backdrop handles modality, so there is nothing to protect.
        expect(shapeBounds(path)[1]).toEqual({ left: 192, top: 92, right: 328, bottom: 148 });
    });

    it('fits the hole exactly to a target inside a dropdown pane (transparent backdrop), so no click closes it', () => {
        const pane = createOverlayPane('transparent');

        const path = renderSpotlight(createTarget(pane), TARGET_RECT);

        expect(shapeBounds(path)[1]).toEqual({ left: 200, top: 100, right: 320, bottom: 140 });
    });

    it('fits the hole exactly to a target inside a dropdown pane with no backdrop, so no click closes it', () => {
        const pane = createOverlayPane('none');

        const path = renderSpotlight(createTarget(pane), TARGET_RECT);

        expect(shapeBounds(path)[1]).toEqual({ left: 200, top: 100, right: 320, bottom: 140 });
    });

    it('still cuts the hole in the dim on a non-interactive step, so the spotlight area reads as a hole, not a wash', () => {
        const { dim } = renderSpotlightWith(createTarget(), TARGET_RECT, false);

        // Viewport + hole, same as the interactive case — the hole-shield above swallows clicks over the target.
        // If the dim were uncut, the shield would stack on top of the full dim and darken the highlighted area.
        expect(shapeBounds(dim)).toEqual([
            { left: 0, top: 0, right: 1000, bottom: 800 },
            { left: 192, top: 92, right: 328, bottom: 148 },
        ]);
    });

    it('draws a transparent hole-shield over the hole on a non-interactive step so clicks are swallowed', () => {
        const { holeShield } = renderSpotlightWith(createTarget(), TARGET_RECT, false);

        expect(holeShield).not.toBeNull();
        // Same bounds as the hole, padded like the interactive case.
        expect(shapeBounds(holeShield!)).toEqual([{ left: 192, top: 92, right: 328, bottom: 148 }]);
        // The shield carries the class that opts it into `pointer-events: fill` (see SCSS), so a click on it is taken
        // by the shield rather than reaching the target in the hole below.
        expect(holeShield!.classList.contains('tour-spotlight__hole-shield')).toBe(true);
    });

    it('does not draw the hole-shield when a step is interactive', () => {
        const { holeShield } = renderSpotlightWith(createTarget(), TARGET_RECT, true);

        expect(holeShield).toBeNull();
    });

    it('does not draw the hole-shield on a non-interactive step with no target', () => {
        const { holeShield } = renderSpotlightWith(null, null, false);

        expect(holeShield).toBeNull();
    });
});
