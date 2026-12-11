import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    input,
    output,
    signal,
    viewChild,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../../features/create-tool-tour/create-tool-tour-anchors';

export interface BreadcrumbItem {
    label: string;
    icon?: string;
}

@Component({
    selector: 'app-variables-breadcrumb',
    imports: [AppSvgIconComponent, MatTooltip],
    templateUrl: './variables-breadcrumb.component.html',
    styleUrls: ['./variables-breadcrumb.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VariablesBreadcrumbComponent {
    private readonly destroyRef = inject(DestroyRef);

    crumbs = input<BreadcrumbItem[]>([]);
    /** `data-tour` anchor the Create Tool tour binds on the whole `<nav>` — null when the tour is not pointing here. */
    navTourAnchor = input<string | null>(null);
    crumbClick = output<number>();

    readonly hasOverflow = signal(false);

    /** The name of the first crumb, which shows only an icon. */
    protected readonly rootLabel = 'All parameters';

    /** Anchor the Create Tool tour spotlights on the home crumb — bound only when `$index === 0`. */
    protected readonly homeCrumbTourAnchor = CREATE_TOOL_TOUR_ANCHORS.breadcrumbHome;

    private readonly track = viewChild<ElementRef<HTMLElement>>('track');
    private readonly crumbButtons = viewChildren<ElementRef<HTMLButtonElement>>('crumbButton');
    private resizeObserver: ResizeObserver | null = null;

    constructor() {
        afterNextRender(() => {
            const el = this.track()?.nativeElement;
            if (!el) return;

            this.resizeObserver = new ResizeObserver(() => this.recomputeOverflow());
            this.resizeObserver.observe(el);
            this.recomputeOverflow();
        });

        effect(() => {
            this.crumbs();
            queueMicrotask(() => this.recomputeOverflow());
        });

        this.destroyRef.onDestroy(() => {
            this.resizeObserver?.disconnect();
            this.resizeObserver = null;
        });
    }

    /** Focuses the crumb of the level shown. */
    focusCurrent(): void {
        this.crumbButtons().at(-1)?.nativeElement.focus();
    }

    scrollToStart(): void {
        const el = this.track()?.nativeElement;
        if (el) {
            el.scrollTo({ left: 0, behavior: 'smooth' });
        }
    }

    private recomputeOverflow(): void {
        const el = this.track()?.nativeElement;
        if (!el) return;
        this.hasOverflow.set(el.scrollWidth > el.clientWidth + 1);
    }
}
