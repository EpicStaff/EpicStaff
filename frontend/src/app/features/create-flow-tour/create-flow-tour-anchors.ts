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
    /** The `<f-flow>` canvas host — the right-click surface the tour tells users to open the node palette on. */
    canvas: 'flow-tour-canvas',
    /** The context-menu container (`.context-menu.dark-theme`) once the node palette is open. */
    contextMenu: 'flow-tour-context-menu',
    /** The Python entry inside the core-menu list — the row the tour highlights to add a Python node. */
    pythonNodeMenuItem: 'flow-tour-python-menu-item',
    /** An `app-flow-base-node` host whose node is a Python node — all Python nodes carry it; the tour reads the latest. */
    pythonNodeOnCanvas: 'flow-tour-python-node',
    /** The `app-node-panel-shell` host — the side panel container when a node's settings are open. */
    nodeSettingsPanel: 'flow-tour-node-settings-panel',
    /** The close (X) button in the node settings panel header. */
    nodeSettingsClose: 'flow-tour-node-settings-close',
    /** The Node Name field block in the Python node settings panel. */
    nodeSettingsName: 'flow-tour-node-settings-name',
    /** The Input List block in the Python node settings panel. */
    nodeSettingsInputList: 'flow-tour-node-settings-input-list',
    /** The Output Variable Path field block in the Python node settings panel. */
    nodeSettingsOutputPath: 'flow-tour-node-settings-output-path',
    /** The Python code editor block in the Python node settings panel. */
    nodeSettingsCodeEditor: 'flow-tour-node-settings-code-editor',
} as const;
