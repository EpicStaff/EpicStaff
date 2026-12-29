/**
 * Single source of truth for the Create Tool tour's identifier. Lives here (next to the DOM contract) rather than in
 * the definition so the actions-facade can read it without forming a circular import.
 */
export const CREATE_TOOL_TOUR_KEY = 'create-tool';

/**
 * The DOM contract between the Create Tool tour and the templates it walks through: templates bind these values with
 * `[attr.data-tour]`, the tour's steps name them as their targets (create-tool-tour.definition.ts). Dependency-free
 * on purpose, so any template can import it.
 */
export const CREATE_TOOL_TOUR_ANCHORS = {
    /** The Agents row in the sidenav, while this tour runs (the Create Agent tour anchors it otherwise). */
    sidenavAgents: 'create-tool-sidenav-agents',
    /** The "+" in the Agents page's Tools section header. */
    addTool: 'create-tool-add-tool',
    /** The "Python" item of the menu that "+" opens. */
    addPythonTool: 'create-tool-add-python',
    /** The Name input of the custom tool pane. */
    nameField: 'create-tool-name',
    /** The Description field (toggle + textarea when expanded) of the custom tool pane. */
    description: 'create-tool-description',
    /** The "Agent values" section header. */
    agentValuesSection: 'create-tool-agent-values',
    /** The "+" add-row button in the Agent values section header. */
    agentValuesAddButton: 'create-tool-agent-values-add',
    /** The Name cell of the first Agent values row. */
    agentValueName: 'create-tool-agent-value-name',
    /** The Type cell of the first Agent values row. */
    agentValueType: 'create-tool-agent-value-type',
    /** The Required cell of the first Agent values row. */
    agentValueRequired: 'create-tool-agent-value-required',
    /** The Python code section of the custom tool pane. */
    pythonEditor: 'create-tool-python-editor',
} as const;
