import { Component, computed, ElementRef, input, output, signal, viewChild } from '@angular/core';
import { AppSvgIconComponent, ButtonComponent, IconButtonComponent } from '@shared/components';

import { TourContent, TourTextRun } from '../../model/tour-content';
import { TourIntent, TourProgress, TourStepButtons } from '../tour-renderer';

/** In CSS pixels. */
export interface TourPopoverMaxSize {
    readonly width: number;
    readonly height: number;
}

interface ProgressBar extends TourProgress {
    /** One entry per step, in order; true for the first `current` segments (completed, including the current step). */
    readonly segments: readonly boolean[];
    /** Screen-reader label on the progressbar role ("Step N of M"). */
    readonly label: string;
    /** Visible counter text ("N of M steps completed"), aria-hidden to avoid double-announcement. */
    readonly counter: string;
}

let nextPopoverId = 0;

/**
 * The step card: optional image, title, text and the tour's buttons. A non-modal dialog labelled by its title. Within
 * its `maxSize` the image shrinks first, then the text scrolls; the buttons always show.
 */
@Component({
    selector: 'app-tour-popover',
    imports: [AppSvgIconComponent, ButtonComponent, IconButtonComponent],
    templateUrl: './tour-popover.component.html',
    styleUrl: './tour-popover.component.scss',
})
export class TourPopoverComponent {
    readonly content = input.required<TourContent>();
    readonly buttons = input.required<TourStepButtons>();
    readonly progress = input<TourProgress | null>(null);
    /**
     * The tour has moved on and waits to show the next step: Next and Back are aria-disabled, so they look disabled and
     * swallow clicks but keep the focus (a disabled button would drop it). The tour also ignores them meanwhile, in
     * case a renderer lets one through.
     */
    readonly pending = input(false);
    /** The most of the viewport the card may take where it is placed; null for no limit. */
    readonly maxSize = input<TourPopoverMaxSize | null>(null);
    readonly intent = output<TourIntent>();

    private readonly card = viewChild.required<ElementRef<HTMLElement>>('card');
    private readonly contentRegion = viewChild.required<ElementRef<HTMLElement>>('contentRegion');

    /** The content does not fit the card and scrolls: it is then a Tab stop, so a keyboard can scroll it too. */
    protected readonly contentScrolls = signal(false);
    protected readonly paragraphs = computed<readonly (readonly TourTextRun[])[]>(() =>
        this.content().body.map((paragraph) => (typeof paragraph === 'string' ? [{ text: paragraph }] : paragraph))
    );
    protected readonly progressBar = computed<ProgressBar | null>(() => {
        const progress = this.progress();
        if (!progress) {
            return null;
        }
        return {
            ...progress,
            segments: Array.from({ length: progress.total }, (_, index) => index < progress.current),
            label: `Step ${progress.current} of ${progress.total}`,
            counter: `${progress.current} of ${progress.total} steps completed`,
        };
    });
    protected readonly hasFooter = computed<boolean>(() => {
        const { next, back, skip, skipTo } = this.buttons();
        return next !== false || back !== false || skip !== false || skipTo !== false;
    });

    protected readonly titleId = `app-tour-popover-title-${nextPopoverId}`;
    protected readonly bodyId = `app-tour-popover-body-${nextPopoverId++}`;

    /** Moves the focus to the card, so a screen reader reads the step as a dialog with its title and text. */
    focusCard(): void {
        this.card().nativeElement.focus({ preventScroll: true });
    }

    /**
     * Checks whether the content scrolls. Layout decides it, not the inputs, so the renderer calls this once the card is
     * rendered at a new size or with new content, then renders it again.
     */
    updateContentScrolls(): void {
        const region = this.contentRegion().nativeElement;
        this.contentScrolls.set(region.scrollHeight > region.clientHeight);
    }
}
