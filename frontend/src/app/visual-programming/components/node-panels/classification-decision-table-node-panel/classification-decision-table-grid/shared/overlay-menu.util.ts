import { Overlay, OverlayRef, ScrollStrategy } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { TemplateRef, ViewContainerRef } from '@angular/core';
import { isFocusWithinOrLost, linkOverlayToModalDialog } from '@shared/utils';
import { Subscription } from 'rxjs';

export interface OverlayMenuConfig {
    /** Escape on an item closes the menu and goes no further (the menu's focus trap gives the focus back). */
    closeOnEscape?: boolean;
    /**
     * Panel CSS class(es) applied to the overlay pane.
     * Defaults to no panelClass (none set).
     */
    panelClass?: string | string[];
    /**
     * Y offset (px) for the primary downward position.
     * Defaults to 4.
     */
    offsetY?: number;
    /**
     * Whether to add a second fallback position that flips the menu above the
     * anchor when there is insufficient space below.
     * Defaults to true (matching column-header-menu / params-group-header).
     * Set to false to match enable-filter-header's single-position behaviour.
     */
    withFlipFallback?: boolean;
    /**
     * When true, calls .withPush(false) on the position strategy so the overlay
     * is never pushed into the viewport.
     * Defaults to true (matching column-header-menu / params-group-header).
     * Set to false to match enable-filter-header (which omits withPush entirely,
     * keeping the CDK default of allowing push).
     */
    withPush?: boolean;
    /**
     * Custom scroll strategy factory.  When omitted the controller uses
     * overlay.scrollStrategies.close() — the strategy shared by all three
     * original components.
     */
    scrollStrategy?: () => ScrollStrategy;
    /**
     * Which horizontal edge of the anchor the panel lines up with. Defaults to
     * 'end'. Use 'start' when the anchor can be clipped on its right: an 'end'
     * alignment then lines the panel up with an edge the user cannot see.
     */
    alignX?: 'start' | 'end';
    /**
     * Gap kept between the panel and the viewport edge. CDK's flexible dimensions
     * shrink the panel to fit within it, so a non-zero value is what keeps a tall
     * panel's footer on screen. Defaults to 0.
     */
    viewportMargin?: number;
    /**
     * Where the focus goes when a backdrop click closes the panel, if it was inside
     * the panel or lost: it would otherwise fall to `<body>` with the pane. A focus
     * already outside the panel stays where it is.
     */
    returnFocusTo?: () => HTMLElement | null | undefined;
}

const DEFAULT_CONFIG: Required<
    Omit<OverlayMenuConfig, 'panelClass' | 'scrollStrategy' | 'closeOnEscape' | 'returnFocusTo'>
> = {
    offsetY: 4,
    withFlipFallback: true,
    withPush: true,
    alignX: 'end',
    viewportMargin: 0,
};

/**
 * OverlayMenuController
 *
 * A small, composable helper that encapsulates the CDK Overlay dropdown-menu
 * pattern shared by the CDT header components.  Instantiate it once per
 * component (in the constructor or as a field) and delegate open/close/toggle
 * calls to it.  Call dispose() from ngOnDestroy.
 *
 * Usage:
 *   private menuCtrl = new OverlayMenuController(
 *     inject(Overlay),
 *     inject(ViewContainerRef),
 *   );
 */
export class OverlayMenuController {
    private overlayRef: OverlayRef | null = null;
    private backdropSub: Subscription | null = null;

    constructor(
        private readonly overlay: Overlay,
        private readonly vcr: ViewContainerRef
    ) {}

    /** Returns true when the menu panel is currently open. */
    isOpen(): boolean {
        return this.overlayRef?.hasAttached() ?? false;
    }

    /**
     * Toggle: closes if open, opens if closed.
     * Pass the anchor element (typically event.currentTarget).
     */
    toggle(anchor: HTMLElement, template: TemplateRef<unknown>, cfg?: OverlayMenuConfig): void {
        if (this.isOpen()) {
            this.close();
        } else {
            this.open(anchor, template, cfg);
        }
    }

    /** Open the menu anchored to the given element. No-ops if already open. */
    open(anchor: HTMLElement, template: TemplateRef<unknown>, cfg?: OverlayMenuConfig): void {
        if (this.isOpen()) {
            return;
        }

        const offsetY = cfg?.offsetY ?? DEFAULT_CONFIG.offsetY;
        const withFlip = cfg?.withFlipFallback ?? DEFAULT_CONFIG.withFlipFallback;
        // disablePush: when true, call .withPush(false) on the strategy.
        // Default is true to match column-header-menu / params-group-header.
        // enable-filter-header passes false to preserve its original omission of withPush.
        const disablePush = cfg?.withPush ?? DEFAULT_CONFIG.withPush;
        const alignX = cfg?.alignX ?? DEFAULT_CONFIG.alignX;
        const viewportMargin = cfg?.viewportMargin ?? DEFAULT_CONFIG.viewportMargin;

        let posBuilder = this.overlay
            .position()
            .flexibleConnectedTo(anchor)
            .withViewportMargin(viewportMargin)
            .withPositions([
                {
                    originX: alignX,
                    originY: 'bottom',
                    overlayX: alignX,
                    overlayY: 'top',
                    offsetY,
                },
                ...(withFlip
                    ? [
                          {
                              originX: alignX,
                              originY: 'top' as const,
                              overlayX: alignX,
                              overlayY: 'bottom' as const,
                              offsetY: -offsetY,
                          },
                      ]
                    : []),
            ]);

        if (disablePush) {
            posBuilder = posBuilder.withPush(false);
        }

        const scrollStrategy = cfg?.scrollStrategy ? cfg.scrollStrategy() : this.overlay.scrollStrategies.close();

        // The transparent backdrop takes the outside click, so it only closes the menu.
        const overlayRef = this.overlay.create({
            positionStrategy: posBuilder,
            hasBackdrop: true,
            backdropClass: 'cdk-overlay-transparent-backdrop',
            scrollStrategy,
            ...(cfg?.panelClass ? { panelClass: cfg.panelClass } : {}),
        });
        this.overlayRef = overlayRef;
        // Opened from a modal dialog, the pane joins it for screen readers; elsewhere this does nothing.
        linkOverlayToModalDialog(overlayRef, anchor);

        this.backdropSub = overlayRef.backdropClick().subscribe(() => {
            const returnFocus = isFocusWithinOrLost(anchor.ownerDocument, overlayRef.overlayElement);
            this.close();
            if (returnFocus) cfg?.returnFocusTo?.()?.focus();
        });

        overlayRef.attach(new TemplatePortal(template, this.vcr));
        if (cfg?.closeOnEscape) {
            // On the pane, ahead of the tooltip of the focused item, which would take the first Escape on the body.
            overlayRef.overlayElement.addEventListener('keydown', this.closeOnEscape);
        }
    }

    private readonly closeOnEscape = (event: KeyboardEvent): void => {
        if (event.key !== 'Escape' || event.defaultPrevented) return;
        event.preventDefault();
        event.stopPropagation();
        this.close();
    };

    /** Close and dispose the overlay panel. Safe to call when already closed. */
    close(): void {
        this.backdropSub?.unsubscribe();
        this.backdropSub = null;
        this.overlayRef?.detach();
        this.overlayRef?.dispose();
        this.overlayRef = null;
    }

    /**
     * Full cleanup — call from ngOnDestroy.
     * Currently identical to close() but kept as a separate entry-point so
     * callers read as self-documenting and future teardown logic (e.g. removing
     * global listeners) has a natural home.
     */
    dispose(): void {
        this.close();
    }
}
