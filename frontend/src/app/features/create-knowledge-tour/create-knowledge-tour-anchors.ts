/**
 * The DOM contract between the Create Knowledge Collection tour and the templates it walks through: templates bind
 * these values with `[attr.data-tour]`, the tour's steps name them as their targets (create-knowledge-tour.definition.ts).
 * Dependency-free on purpose, so any template can import it.
 */
export const CREATE_KNOWLEDGE_TOUR_ANCHORS = {
    sidenavStorage: 'knowledge-tour-sidenav-storage',
    /** The drop area on the Knowledge tab; dropping files there opens the Create New Collection wizard. */
    dropZone: 'knowledge-tour-drop-zone',
    /**
     * The Collection Name and Guidance for Agents fields in step 1 of the wizard, taken together: the step points at
     * both at once since they are the "basics" the user sets up front, and the created collection reuses the same two
     * values without a second highlight after the dialog closes. Its appearance also proves the wizard opened.
     */
    wizardBasics: 'knowledge-tour-wizard-basics',
    /** The files list in step 1 of the wizard, shown once the user has dropped at least one file. */
    wizardFilesList: 'knowledge-tour-wizard-files',
    /** The wizard's own Next button in the dialog header on step 1 — its click advances the wizard to step 2. */
    wizardNextButton: 'knowledge-tour-wizard-next',
    /** The RAG type picker in step 2 of the wizard. Its appearance proves the user left the first step. */
    wizardRagTypes: 'knowledge-tour-wizard-rag',
    /** The Naive RAG card, specifically. The tour locks the other cards during the Naive step. */
    wizardNaiveRagCard: 'knowledge-tour-wizard-naive-rag',
    /**
     * The AI Model Configuration section on the RAG step, holding the embedder row (and, when Graph is picked, the
     * AI Model row). Points at the section rather than the row itself: the row uses `display: contents` for grid
     * alignment with the title above, which leaves it without a box the tour can measure or highlight.
     */
    wizardEmbedderRow: 'knowledge-tour-wizard-embedder',
    /** A hidden marker that renders only once an embedder is picked; its appearance advances the embedder step. */
    wizardEmbedderSelected: 'knowledge-tour-wizard-embedder-selected',
    /** The configure/indexing step of the wizard. Its appearance proves a RAG was selected. */
    wizardConfigure: 'knowledge-tour-wizard-configure',
    /**
     * The chunk-configuration table on the configure step — the file rows only, without the search bar and
     * bulk-action buttons above. The spotlight on step 11 points at this so the highlight is scoped to the
     * table the user is told to look at.
     */
    wizardConfigureFilesTable: 'knowledge-tour-wizard-configure-files-table',
    /** The RAG Types section inside a collection's details. */
    ragTypesSection: 'knowledge-tour-rag-section',
    /** The + button that adds more files to a collection. */
    addFileButton: 'knowledge-tour-add-file',
    /**
     * The "Create collection" button in the Storage page header while the Knowledge tab is active. Not
     * the empty-state CTA on the page-level drop zone (that one is covered by `dropZone`).
     */
    headerCreateCollectionButton: 'knowledge-tour-header-create-collection',
    /**
     * The Collection Name input + label in step 1 of the wizard, taken together as one field. Inside
     * `wizardBasics` (which spans Collection Name + Guidance for Agents); this anchor points at the
     * Collection Name row only — the specific field the user types into first.
     */
    wizardCollectionNameField: 'knowledge-tour-wizard-collection-name',
    /**
     * The drag-and-drop area inside step 1 of the wizard, shown while no files have been picked. This
     * is the dialog-local drop surface — distinct from `dropZone`, which covers the Knowledge tab's
     * page-level drop area.
     */
    wizardDropZone: 'knowledge-tour-wizard-drop-zone',
    /**
     * The "Index selected" button in the dialog header on step 3 of the wizard. It is the same
     * physical element as `wizardNextButton` on steps 1–2 — the anchor name swaps when the user lands
     * on step 3 so the tour can target it unambiguously on the save step.
     */
    wizardSaveIndexingButton: 'knowledge-tour-wizard-save-indexing',
    /**
     * The container of the Confirm indexing dialog opened when Index selected is pressed. Points at
     * the dialog's root so the tour can highlight the whole surface.
     */
    confirmIndexingDialog: 'knowledge-tour-confirm-indexing-dialog',
    /** The "Start indexing" / "Re-index" button inside the Confirm indexing dialog. */
    confirmIndexingStartButton: 'knowledge-tour-confirm-indexing-start',
    /**
     * The collections list on the collection-details page — the sidebar container that renders every
     * collection row. Present whenever the sidebar has at least one collection.
     */
    collectionListItems: 'knowledge-tour-collection-list-items',
} as const;
