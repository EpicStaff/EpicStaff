import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, inject, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { CollapseOnOverflowDirective } from '../../directives/collapse-on-overflow.directive';
import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { TooltipWhenCollapsedDirective } from '../../directives/tooltip-when-collapsed.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { StatusBadgeTone, StatusBadgeVariant } from './status-badge.model';

/**
 * The one status chip of the app: a short label in its status colour, on an 8% tint of it (`chip`) or alone
 * (`text`); or its icon alone on a small disc (`marker`). Its leading mark is the `icon`, else a `dot`, else whatever
 * is projected (a spinning icon, a stop square).
 */
@Component({
    selector: 'app-status-badge',
    imports: [
        NgTemplateOutlet,
        AppSvgIconComponent,
        CollapseOnOverflowDirective,
        MatTooltip,
        TooltipOnOverflowDirective,
        TooltipWhenCollapsedDirective,
    ],
    templateUrl: './status-badge.component.html',
    styleUrl: './status-badge.component.scss',
    host: {
        '[class.status-badge-host--truncate]': 'truncate()',
        '[attr.role]': "isMarker() ? 'img' : null",
        '[attr.aria-label]': 'isMarker() ? label() : null',
    },
})
export class StatusBadgeComponent {
    readonly label = input.required<string>();
    readonly tone = input<StatusBadgeTone>('neutral');
    readonly variant = input<StatusBadgeVariant>('chip');
    readonly icon = input<string | null>(null);
    /** A small dot in the status colour before the label; ignored when there is an `icon`. */
    readonly dot = input(false);
    /**
     * Hides the label, keeping the icon, when the badge has no room (a header that narrows). A projected mark counts
     * as the icon when it carries the `status-badge-mark` class. The hidden label stays the accessible name and shows
     * in a tooltip, unless the badge's host has a tooltip of its own.
     */
    readonly collapseOnOverflow = input(false);
    /**
     * Lets the badge shrink below its label's width, cutting the label with an ellipsis, when its container is
     * narrower (a node header). Off by default: elsewhere the badge keeps its whole label and its neighbours give way.
     * A cut label shows whole in a tooltip, unless the badge's host has a tooltip of its own.
     */
    readonly truncate = input(false);
    /** Off when what wraps the badge (a link) shows the cut label in its own tooltip, so the hint can take focus. */
    readonly overflowTooltip = input(true);
    /** A 1px line in the status colour around the chip, for a chip that is a link (the flow that started a run). */
    readonly outlined = input(false);

    protected readonly isMarker = computed(() => this.variant() === 'marker');
    protected readonly iconSize = computed(() => (this.isMarker() ? '8px' : '14px'));
    protected readonly hasOverflowTooltip = computed(
        () => this.truncate() && this.overflowTooltip() && !this.hostTooltip
    );
    protected readonly collapsedTooltip = computed(() => (this.hostTooltip ? '' : this.label()));
    protected readonly badgeClasses = computed(
        () =>
            `status-badge status-badge--${this.tone()} status-badge--${this.variant()}` +
            (this.truncate() ? ' status-badge--truncate' : '') +
            (this.outlined() ? ' status-badge--outlined' : '')
    );

    /** One hint per element: a consumer's tooltip on the host wins over the cut label's. */
    private readonly hostTooltip = inject(MatTooltip, { self: true, optional: true });
}
