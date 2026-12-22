/**
 * True when nothing on the page has the focus — typically because the focused element was removed and the focus fell
 * to `<body>`. A component recovering the focus after a removal checks this first, so it never takes the focus from
 * whatever the user (or a dialog closing) moved it to. Pass the injected `DOCUMENT`.
 */
export function isFocusLost(document: Document): boolean {
    const active = document.activeElement;
    return !active || active === document.body;
}

/**
 * True when the focus is inside `container` or lost to `<body>`. A popup closing after a pick or Escape hands the focus
 * back to its trigger only then: it would otherwise fall to `<body>` with the popup, while a field the user already
 * moved to keeps it. Pass the injected `DOCUMENT`.
 */
export function isFocusWithinOrLost(document: Document, container: Element | null | undefined): boolean {
    return isFocusLost(document) || !!container?.contains(document.activeElement);
}
