/**
 * The DOM contract between the Create Flow tour and the templates it walks through: templates bind these values with
 * `[attr.data-tour]`, the tour's steps name them as their targets (create-flow-tour.definition.ts). Dependency-free
 * on purpose, so any template can import it.
 */
export const CREATE_FLOW_TOUR_ANCHORS = {
    sidenavFlows: 'flow-tour-sidenav-flows',
    createFlow: 'flow-tour-create',
    createFlowDialog: 'flow-tour-create-flow-dialog',
    domainButton: 'flow-tour-domain',
    flowSettingsButton: 'flow-tour-settings',
    saveButton: 'flow-tour-save',
    saveStatus: 'flow-tour-save-status',
    runButton: 'flow-tour-run',
    sessionsButton: 'flow-tour-sessions',
    backToList: 'flow-tour-back',
} as const;
