import { afterNextRender, computed, DestroyRef, Directive, ElementRef, inject, input, signal } from '@angular/core';

// The last two shown lines fade out, so a cut text reads as one that goes on. A mask uses only the gradient's opacity.
const CLAMP_FADE = 'linear-gradient(to bottom, black calc(100% - 2lh), transparent)';

// Lines a text may run past the clamp and still show whole: a Show more that hides one or two lines saves nothing.
const CLAMP_SLACK_LINES = 2;

/**
 * Shows only the first `appChatTextClamp` lines of its host's text, fading out at the bottom, while the text is
 * longer than that by more than a couple of lines and not expanded. Measured, not counted in characters: the number
 * of lines depends on the host's width, so the text is measured again whenever the host is resized.
 */
@Directive({
    selector: '[appChatTextClamp]',
    exportAs: 'chatTextClamp',
    host: {
        '[style.max-height]': 'isClamped() ? maxLines() + "lh" : null',
        '[style.overflow]': 'isClamped() ? "hidden" : null',
        '[style.mask-image]': 'isClamped() ? fade : null',
    },
})
export class ChatTextClampDirective {
    /** How many lines the text shows while clamped. */
    readonly maxLines = input.required<number>({ alias: 'appChatTextClamp' });
    readonly expanded = input(false, { alias: 'appChatTextClampExpanded' });

    /** The text takes more than `maxLines` plus the slack lines at the host's current width. */
    readonly overflows = signal(false);
    readonly isClamped = computed(() => this.overflows() && !this.expanded());

    protected readonly fade = CLAMP_FADE;

    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        // Measured once before the first paint, so a long text never shows whole for a frame; then on every resize.
        afterNextRender(() => {
            if (typeof ResizeObserver === 'undefined') return;
            this.measure();
            const observer = new ResizeObserver(() => this.measure());
            observer.observe(this.host);
            this.destroyRef.onDestroy(() => observer.disconnect());
        });
    }

    // scrollHeight is the whole text's height, clamped or not; whole pixels, hence a pixel's tolerance.
    private measure(): void {
        const lineHeight = parseFloat(getComputedStyle(this.host).lineHeight);
        this.overflows.set(this.host.scrollHeight > lineHeight * (this.maxLines() + CLAMP_SLACK_LINES) + 1);
    }
}
