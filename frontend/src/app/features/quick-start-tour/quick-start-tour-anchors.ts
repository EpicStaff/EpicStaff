/**
 * The DOM contract between the Quick Start tour and the templates it walks through. Dependency-free on purpose, so any
 * template can import it.
 *
 * 1. `data-tour` anchors: templates bind these values with `[attr.data-tour]`; the tour's steps name them as their
 *    targets (quick-start-tour.definition.ts).
 * 2. The result card's status attribute (`QUICK_START_RESULT_STATUS_ATTRIBUTE`), from which the done step picks its
 *    copy. Angular cannot bind an attribute name from a constant, so the template spells it out as
 *    `[attr.data-quickstart-status]` — keep the two in sync.
 */
export const QUICK_START_TOUR_ANCHORS = {
    sidenavSettings: 'sidenav-settings',
    quickstartTab: 'quickstart-tab',
    quickstartProvider: 'quickstart-provider',
    quickstartProviderList: 'quickstart-provider-list',
    quickstartApiKey: 'quickstart-api-key',
    quickstartActivate: 'quickstart-activate',
    /** Present only after Activate succeeded on the current visit to the Quickstart tab — the tour waits for it. */
    quickstartResult: 'quickstart-result',
} as const;

export const QUICK_START_RESULT_STATUS_ATTRIBUTE = 'data-quickstart-status';

/**
 * Which result card Activate produced. Activate always fills the empty default models. 'activated': nothing is left to
 * apply. 'updated': defaults chosen earlier still use other models; they change only after "Update default models".
 */
export type QuickStartResultStatus = 'activated' | 'updated';
