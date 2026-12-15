import { Component, computed, input } from '@angular/core';

import { TourRect, TourViewportSize } from './tour-target-geometry';

const HOLE_PADDING = 8;
const HOLE_RADIUS = 8;
const CDK_OVERLAY_PANE_SELECTOR = '.cdk-overlay-pane';
const CDK_OVERLAY_CONTAINER_SELECTOR = '.cdk-overlay-container';
const CDK_OVERLAY_BACKDROP_CLASS = 'cdk-overlay-backdrop';
const CDK_OVERLAY_TRANSPARENT_BACKDROP_CLASS = 'cdk-overlay-transparent-backdrop';
const LOCAL_TRANSPARENT_BACKDROP_CLASS = 'transparent-backdrop';
const TOUR_NO_PADDING_ATTR = 'data-tour-no-padding';
const TOUR_FORCE_PADDING_ATTR = 'data-tour-force-padding';
const TOUR_MATCH_RADIUS_ATTR = 'data-tour-match-radius';

/** Corner radius for a target's spotlight hole. The default radius is used unless the target opts into matching its
 *  own `border-radius` via `data-tour-match-radius` — then the hole hugs the exact rectangle with the computed radius
 *  (zero on a square element, rounded on an element with its own corner radius). The opt-in is independent of
 *  `data-tour-no-padding`: a target that only wants to drop the padding keeps the default radius. */
export function tourHoleRadius(target: Element): number {
    if (!target.hasAttribute(TOUR_MATCH_RADIUS_ATTR)) {
        return HOLE_RADIUS;
    }
    const computed = parseFloat(getComputedStyle(target).borderTopLeftRadius);
    return Number.isFinite(computed) ? computed : 0;
}

export function tourHolePadding(target: Element): number {
    if (target.hasAttribute(TOUR_NO_PADDING_ATTR)) {
        return 0;
    }
    // Opt-in override for targets inside a transparent-backdrop CDK overlay (dropdowns, context menus) that
    // normally hug the hole to the pane. A tour step that treats such an overlay as its main surface — rather
    // than as a floating widget — wants the usual breathing room between the dim and the panel edge.
    if (target.hasAttribute(TOUR_FORCE_PADDING_ATTR)) {
        return HOLE_PADDING;
    }
    const pane = target.closest(CDK_OVERLAY_PANE_SELECTOR);
    if (!pane) {
        return HOLE_PADDING;
    }
    const container = pane.closest(CDK_OVERLAY_CONTAINER_SELECTOR);
    if (!container) {
        return HOLE_PADDING;
    }

    let ownBackdrop: Element | null = null;
    for (const backdrop of Array.from(container.querySelectorAll(`.${CDK_OVERLAY_BACKDROP_CLASS}`))) {
        const nextSibling = backdrop.nextElementSibling;
        if (nextSibling && nextSibling.contains(pane)) {
            ownBackdrop = backdrop;
            break;
        }
    }
    if (!ownBackdrop) {
        return 0;
    }
    const isTransparent =
        ownBackdrop.classList.contains(CDK_OVERLAY_TRANSPARENT_BACKDROP_CLASS) ||
        ownBackdrop.classList.contains(LOCAL_TRANSPARENT_BACKDROP_CLASS);
    return isTransparent ? 0 : HOLE_PADDING;
}

/**
 * Dims the viewport except a rounded hole around the target. The dimmed area takes clicks (and drops them); the hole
 * takes none, so they reach the target under it.
 */
@Component({
    selector: 'app-tour-spotlight',
    template: `
        <svg
            class="tour-spotlight"
            aria-hidden="true"
            [attr.width]="viewport().width"
            [attr.height]="viewport().height"
        >
            <path
                class="tour-spotlight__dim"
                fill-rule="evenodd"
                [attr.d]="path()"
            />
            @if (holeShieldPath(); as shield) {
                <path
                    class="tour-spotlight__hole-shield"
                    [attr.d]="shield"
                />
            }
        </svg>
    `,
    styleUrl: './tour-spotlight.component.scss',
})
export class TourSpotlightComponent {
    /** The highlighted element; null for no hole. */
    readonly target = input<Element | null>(null);
    /** The target's box in viewport coordinates; null for no hole. */
    readonly targetRect = input<TourRect | null>(null);
    readonly viewport = input.required<TourViewportSize>();
    readonly interactive = input<boolean>(true);

    /** The viewport, then the hole: with the even-odd rule the second shape cuts the first. */
    protected readonly path = computed<string>(() => {
        const { width, height } = this.viewport();
        const viewportPath = `M0 0H${width}V${height}H0Z`;
        const holePath = this.holePath();
        if (!holePath) {
            return viewportPath;
        }
        return `${viewportPath}${holePath}`;
    });

    protected readonly holeShieldPath = computed<string | null>(() => {
        if (this.interactive()) {
            return null;
        }
        return this.holePath();
    });

    private readonly holePath = computed<string | null>(() => {
        const target = this.target();
        const rect = this.targetRect();
        if (!target || !rect) {
            return null;
        }
        const padding = tourHolePadding(target);
        const radius = tourHoleRadius(target);
        return roundedRectPath(
            rect.left - padding,
            rect.top - padding,
            rect.width + padding * 2,
            rect.height + padding * 2,
            radius
        );
    });
}

function roundedRectPath(left: number, top: number, width: number, height: number, maxRadius: number): string {
    const radius = Math.min(maxRadius, width / 2, height / 2);
    const right = left + width;
    const bottom = top + height;
    const arc = `A${radius} ${radius} 0 0 1`;
    return [
        `M${left + radius} ${top}`,
        `H${right - radius}`,
        `${arc} ${right} ${top + radius}`,
        `V${bottom - radius}`,
        `${arc} ${right - radius} ${bottom}`,
        `H${left + radius}`,
        `${arc} ${left} ${bottom - radius}`,
        `V${top + radius}`,
        `${arc} ${left + radius} ${top}`,
        'Z',
    ].join('');
}
