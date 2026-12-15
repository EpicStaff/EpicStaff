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
    /** The Tools row in the sidenav (the Tools tab of the Tools page). */
    sidenavTools: 'create-tool-sidenav',
    /** The "Create tool" button in the Tools page header. */
    createToolButton: 'create-tool-button',
    /** The root of the Create Custom Tool dialog, spotlighted as a whole on the dialog-welcome step. */
    dialog: 'create-tool-dialog',
    /** The Name input in the dialog. */
    nameField: 'create-tool-name',
    /** The Description collapse section (header + textarea when expanded). */
    descriptionToggle: 'create-tool-description',
    /** The User Input `app-variable-section` header. */
    userInputSection: 'create-tool-user-input-section',
    /** The "+" add-row button in the User Input section header. */
    userInputAddButton: 'create-tool-user-input-add',
    /** The Name cell of the first User Input row. Set only on `rowIndex === 0`. */
    userInputRowName: 'create-tool-user-input-row-name',
    /** The Type cell of the first User Input row. */
    userInputRowType: 'create-tool-user-input-row-type',
    /** The open Type dropdown panel of the first User Input row. Lets the tour detect that the picker opened. */
    userInputRowTypeDropdown: 'create-tool-user-input-row-type-dropdown',
    /** The `object` option inside the Type dropdown. Set only on that one option, so the tour's shield covers every
     *  other option and leaves only `object` clickable. */
    userInputRowTypeObject: 'create-tool-user-input-row-type-object',
    /** The "Define fields" navigate cell of the first User Input row (the `default_value` column in user_input). */
    userInputRowFields: 'create-tool-user-input-row-fields',
    /** The "+" add-row button inside the drilled-in nested table (first drill level from the user-input object row). */
    childUserInputAddButton: 'create-tool-child-user-input-add',
    /** The Name cell of the first child row inside the drilled-in nested table. */
    childUserInputRowName: 'create-tool-child-user-input-row-name',
    /** The Default Value cell of the first child row inside the drilled-in nested table. */
    childUserInputRowDefaultValue: 'create-tool-child-user-input-row-default-value',
    /** The whole breadcrumb `<nav>` in the parameters-table-view, spotlighted as a single level overview. */
    breadcrumbNav: 'create-tool-breadcrumb-nav',
    /** The home icon in the parameters-table-view breadcrumb (goes back up to the top level from a nested object). */
    breadcrumbHome: 'create-tool-breadcrumb-home',
    /** The Description cell of the first User Input row. */
    userInputRowDesc: 'create-tool-user-input-row-desc',
    /** The Required checkbox cell of the first User Input row. */
    userInputRowRequired: 'create-tool-user-input-row-required',
    /** The Agent Input `app-variable-section` header. */
    agentInputSection: 'create-tool-agent-input-section',
    /** The Mixed Input `app-variable-section` header. */
    mixedSection: 'create-tool-mixed-section',
    /** The Table mode toggle in the Parameters section header. */
    tableToggle: 'create-tool-table-toggle',
    /** The inline JSON card shown when Table mode is off. */
    jsonEditor: 'create-tool-json-editor',
    /** The right-pane Python editor (`section.editor-pane`) shown when the Python editor is open. */
    pythonEditor: 'create-tool-python-editor',
    /** The check (save) button in the dialog header. */
    saveButton: 'create-tool-save',
} as const;
