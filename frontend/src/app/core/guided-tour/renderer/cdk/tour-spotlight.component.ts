import { Component, computed, input } from '@angular/core';

import { TourRect, TourViewportSize } from './tour-target-geometry';

const HOLE_PADDING = 8;
const HOLE_RADIUS = 8;
const CDK_OVERLAY_PANE_SELECTOR = '.cdk-overlay-pane';
const CDK_OVERLAY_CONTAINER_SELECTOR = '.cdk-overlay-container';
const CDK_OVERLAY_SOLID_BACKDROP_SELECTOR = '.cdk-overlay-backdrop:not(.cdk-overlay-transparent-backdrop)';

/** Corner radius used for the spotlight hole. Exported so the in-pane shield can match it. */
export const TOUR_HOLE_RADIUS = HOLE_RADIUS;

export function tourHolePadding(target: Element): number {
    const pane = target.closest(CDK_OVERLAY_PANE_SELECTOR);
    if (!pane) {
        return HOLE_PADDING;
    }
    const container = pane.closest(CDK_OVERLAY_CONTAINER_SELECTOR);
    const hasSolidBackdrop = !!container?.querySelector(CDK_OVERLAY_SOLID_BACKDROP_SELECTOR);
    return hasSolidBackdrop ? HOLE_PADDING : 0;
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
        return roundedRectPath(
            rect.left - padding,
            rect.top - padding,
            rect.width + padding * 2,
            rect.height + padding * 2
        );
    });
}

function roundedRectPath(left: number, top: number, width: number, height: number): string {
    const radius = Math.min(HOLE_RADIUS, width / 2, height / 2);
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
