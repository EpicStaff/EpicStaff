import { AbstractControl, FormGroup } from '@angular/forms';

import { Issue } from './issues-panel.model';

/**
 * Formatters for the validator keys shared across dialogs. A host form may extend this map by passing
 * its own `errorMessages` to `collectControlIssues`; the host-supplied map is merged on top of the defaults.
 */
export const DEFAULT_ERROR_MESSAGES: Record<string, (error: unknown) => string> = {
    required: () => 'This field is required.',
    min: (e) => `Min value is ${(e as { min: number }).min}.`,
    max: (e) => `Max value is ${(e as { max: number }).max}.`,
};

/** The first user-facing validation message for `control`, or null when the control is valid. */
export function controlErrorMessage(
    control: AbstractControl,
    errorMessages: Record<string, (error: unknown) => string>
): string | null {
    const errors = control.errors;
    if (!errors) return null;
    const server = errors['server'];
    if (Array.isArray(server) && server.length > 0 && typeof server[0] === 'string') return server[0];
    for (const key of Object.keys(errors)) {
        if (key === 'server') continue;
        const formatter = errorMessages[key];
        if (formatter) return formatter(errors[key]);
        const value = errors[key];
        if (typeof value === 'string' && value.trim()) return value;
        return `${key} is invalid.`;
    }
    return null;
}

/**
 * Lists every errored control under `form` as an issue the panel can scroll to. Walks into nested
 * `FormGroup`s so a group-level cross-field error (e.g. the pricing pair check) is listed as well.
 *
 * Assumption: leaf control names are unique within one form. The host's `findControl` falls back to
 * `[formcontrolname="<leaf>"]` when nothing matches `[data-field-path="<dotted>"]`, so two sibling
 * groups that reuse the same leaf name would collide in the DOM lookup.
 */
export function collectControlIssues(
    form: FormGroup,
    labels: Record<string, string>,
    errorMessages: Record<string, (error: unknown) => string> = DEFAULT_ERROR_MESSAGES
): Issue[] {
    const merged = { ...DEFAULT_ERROR_MESSAGES, ...errorMessages };
    const out: Issue[] = [];
    walk(form, '', labels, merged, out);
    return out;
}

function walk(
    control: AbstractControl,
    path: string,
    labels: Record<string, string>,
    errorMessages: Record<string, (error: unknown) => string>,
    out: Issue[]
): void {
    const message = controlErrorMessage(control, errorMessages);
    const name = path.split('.').pop() ?? '';
    if (message && name) {
        out.push({
            id: `error:${path || name}`,
            type: 'error',
            label: labels[name] ?? name,
            title: message,
            path,
        });
    }
    if (control instanceof FormGroup) {
        for (const [childName, child] of Object.entries(control.controls)) {
            walk(child, path ? `${path}.${childName}` : childName, labels, errorMessages, out);
        }
    }
}

/** Smooth-scrolls `element` into view and focuses the first form control inside it (or itself when it is one). */
export function scrollAndFocusControl(element: HTMLElement): void {
    // A field's label may hold a help icon, a button too, before the control itself.
    const focusTarget = element.matches('input, textarea, select, button')
        ? element
        : element.querySelector<HTMLElement>('input, textarea, select, button:not(.help-icon-wrapper)');
    element.scrollIntoView({ behavior: 'smooth', block: 'center' });
    focusTarget?.focus({ preventScroll: true });
}
