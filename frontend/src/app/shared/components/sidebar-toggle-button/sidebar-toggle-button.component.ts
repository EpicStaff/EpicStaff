import {
    afterNextRender,
    ApplicationRef,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

/** The clicked toggle and where it was drawn. Set by a click and dropped at the end of the render that follows it. */
let handoff: { host: HTMLElement; position: DOMRect } | null = null;

/**
 * Square icon button that opens or closes a sidebar.
 *
 * `pane` (default): a page's own sidebar. Open, the page shows it in the sidebar's header; closed, in the main pane's
 * header. After a click the toggle that shows up in the other place takes over: it takes the focus, so keyboard users
 * keep their spot, and travels there from the old one's place while the sidebar slides, so it reads as one button.
 * The main pane's toggle stays in the template with `shown` off while the sidebar is open, so that its place in the
 * header grows and shrinks with the slide. The header sets its flex gap in `--sidebar-toggle-gap` for that.
 * `sidenav`: the app's navigation sidebar, where one button stays put.
 */
@Component({
    selector: 'app-sidebar-toggle-button',
    imports: [AppSvgIconComponent, MatTooltipModule],
    template: `
        @if (shown()) {
            <button
                #button
                type="button"
                class="sidebar-toggle-button"
                [class.sidebar-toggle-button--pane]="variant() === 'pane'"
                [class.sidebar-toggle-button--sidenav]="variant() === 'sidenav'"
                [class.sidebar-toggle-button--active]="expanded()"
                [class.sidebar-toggle-button--travelling]="travelling()"
                [attr.aria-label]="accessibleName()"
                [attr.aria-expanded]="expanded() ?? null"
                [matTooltip]="accessibleName()"
                [matTooltipPosition]="variant() === 'pane' ? 'below' : 'right'"
                (click)="onClick(button)"
            >
                <app-svg-icon
                    icon="expand-sidebar"
                    [size]="variant() === 'pane' ? '0.85rem' : '1rem'"
                />
            </button>
        }
    `,
    styleUrl: './sidebar-toggle-button.component.scss',
    host: {
        '[class.sidebar-toggle-place]': "variant() === 'pane'",
        '[class.sidebar-toggle-place--empty]': '!shown()',
    },
})
export class SidebarToggleButtonComponent {
    /** Whether the sidebar is open; sets aria-expanded and the default name. */
    readonly expanded = input<boolean>();
    /** Overrides the "Hide sidebar" / "Show sidebar" name. Say what a click does; it is also the tooltip. */
    readonly label = input<string>();
    readonly variant = input<'pane' | 'sidenav'>('pane');
    /** Off, there is no button and its place takes no room. */
    readonly shown = input(true);
    readonly toggled = output<void>();

    private readonly button = viewChild<ElementRef<HTMLButtonElement>>('button');

    protected readonly accessibleName = computed(
        () => this.label() ?? (this.expanded() ? 'Hide sidebar' : 'Show sidebar')
    );
    /** On its way from the old toggle's place, drawn out of the flow. */
    protected readonly travelling = signal(false);

    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly injector = inject(Injector);
    private readonly applicationInjector = inject(ApplicationRef).injector;
    private travel: Animation | null = null;

    constructor() {
        // Runs when this toggle appears or its state changes: right after a click, that makes it the one now in view.
        effect(() => {
            this.expanded();
            this.shown();
            untracked(() => afterNextRender(() => this.takeOver(), { injector: this.injector }));
        });
        inject(DestroyRef).onDestroy(() => this.travel?.cancel());
    }

    focus(): void {
        this.button()?.nativeElement.focus();
    }

    protected onClick(button: HTMLButtonElement): void {
        handoff = { host: this.host.nativeElement, position: button.getBoundingClientRect() };
        // The read phase runs after every default-phase callback of the same render, so a new toggle claims it first.
        afterNextRender({ read: () => (handoff = null) }, { injector: this.applicationInjector });
        this.toggled.emit();
    }

    private takeOver(): void {
        this.travel?.cancel();
        this.travelling.set(false);

        const host = this.host.nativeElement;
        const button = this.button()?.nativeElement;
        // A closing sidebar slides out still painted, but inert at once (SidebarSlideComponent): its toggle can't take it.
        if (!handoff || !button || !host.checkVisibility() || host.closest('[inert]')) return;
        const previous = handoff;
        handoff = null;
        if (previous.host !== host) this.travelFrom(previous, button);
        // No scrolling: the button may still be on its way in from outside the page.
        button.focus({ preventScroll: true });
    }

    /**
     * Starts the button where the previous one was drawn and lets the offset run out with the slide. One of the two
     * toggles is the main pane's, whose place is growing or shrinking now; that transition gives the timing, also when
     * a click mid-slide shortened it. None is running with reduced motion, so the button then just appears.
     */
    private travelFrom(previous: { host: HTMLElement; position: DOMRect }, button: HTMLButtonElement): void {
        const host = this.host.nativeElement;
        const timing = [previous.host, host].flatMap((place) => place.getAnimations?.() ?? [])[0]?.effect?.getTiming();
        if (!timing) return;

        const place = host.getBoundingClientRect();
        const top = previous.position.top - place.top;
        const left = previous.position.left - place.left;
        this.travelling.set(true);
        // A margin, not a transform: it runs in step with the layout the slide animates, not ahead of it.
        this.travel = button.animate([{ margin: `${top}px 0 0 ${left}px` }, { margin: '0' }], {
            duration: timing.duration,
            easing: timing.easing,
        });
        this.travel.onfinish = () => this.travelling.set(false);
    }
}
