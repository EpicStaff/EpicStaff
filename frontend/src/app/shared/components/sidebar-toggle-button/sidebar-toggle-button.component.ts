import {
    afterNextRender,
    ApplicationRef,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    untracked,
    viewChild,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

/** Raised by a click and dropped at the end of the render that follows it. */
let focusHandoffPending = false;

/**
 * Square icon button that opens or closes a sidebar.
 *
 * `pane` (default): a page's own sidebar. Open, the page shows it in the sidebar's header; closed, in the main pane's
 * header. After a click the toggle that shows up in the other place takes the focus, so keyboard users keep their spot.
 * `sidenav`: the app's navigation sidebar, where one button stays put.
 */
@Component({
    selector: 'app-sidebar-toggle-button',
    imports: [AppSvgIconComponent, MatTooltipModule],
    template: `
        <button
            #button
            type="button"
            class="sidebar-toggle-button"
            [class.sidebar-toggle-button--pane]="variant() === 'pane'"
            [class.sidebar-toggle-button--sidenav]="variant() === 'sidenav'"
            [class.sidebar-toggle-button--active]="expanded()"
            [attr.aria-label]="accessibleName()"
            [attr.aria-expanded]="expanded() ?? null"
            [matTooltip]="accessibleName()"
            [matTooltipPosition]="variant() === 'pane' ? 'below' : 'right'"
            (click)="onClick()"
        >
            <app-svg-icon
                icon="expand-sidebar"
                [size]="variant() === 'pane' ? '0.85rem' : '1rem'"
            />
        </button>
    `,
    styleUrl: './sidebar-toggle-button.component.scss',
})
export class SidebarToggleButtonComponent {
    /** Whether the sidebar is open; sets aria-expanded and the default name. */
    readonly expanded = input<boolean>();
    /** Overrides the "Hide sidebar" / "Show sidebar" name. Say what a click does; it is also the tooltip. */
    readonly label = input<string>();
    readonly variant = input<'pane' | 'sidenav'>('pane');
    readonly toggled = output<void>();

    private readonly button = viewChild.required<ElementRef<HTMLButtonElement>>('button');

    protected readonly accessibleName = computed(
        () => this.label() ?? (this.expanded() ? 'Hide sidebar' : 'Show sidebar')
    );

    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly injector = inject(Injector);
    private readonly applicationInjector = inject(ApplicationRef).injector;

    constructor() {
        // Runs when this toggle appears or its state changes: right after a click, that makes it the one now in view.
        effect(() => {
            this.expanded();
            untracked(() => afterNextRender(() => this.takeHandedOffFocus(), { injector: this.injector }));
        });
    }

    focus(): void {
        this.button().nativeElement.focus();
    }

    protected onClick(): void {
        focusHandoffPending = true;
        // The read phase runs after every default-phase callback of the same render, so a new toggle claims it first.
        afterNextRender({ read: () => (focusHandoffPending = false) }, { injector: this.applicationInjector });
        this.toggled.emit();
    }

    private takeHandedOffFocus(): void {
        const host = this.host.nativeElement;
        // A closing sidebar slides out still painted, but inert at once (SidebarSlideComponent): its toggle can't take it.
        if (!focusHandoffPending || !host.checkVisibility() || host.closest('[inert]')) return;
        focusHandoffPending = false;
        this.focus();
    }
}
