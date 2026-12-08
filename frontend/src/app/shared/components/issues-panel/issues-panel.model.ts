/**
 * A problem to show in the issues side panel: a validation error that stops a save, or a warning the user should
 * see before saving. The host owns DOM lookup: when `path` is set the panel emits `scrollTo` and the host resolves
 * the control itself; purely informational issues have no `path` and render without the arrow button.
 */
export interface Issue {
    /** Stable across re-computations, used for `@for` tracking. */
    id: string;
    type: 'info' | 'warning' | 'error';
    /** Small top label naming the field or section the issue belongs to. */
    label?: string;
    /** Bold reason line: what kind of problem this is. */
    title: string;
    /** Longer description of the problem; may be empty when the title is self-explanatory. */
    message?: string;
    /** Dotted FormGroup path (e.g. `pricing.input_price_per_million`) the host uses to locate the control. */
    path?: string;
}
