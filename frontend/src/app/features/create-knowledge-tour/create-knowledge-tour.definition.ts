import { inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourDefinition } from '../../core/guided-tour';
import { TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CreateKnowledgeTourActions } from './create-knowledge-tour-actions.service';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from './create-knowledge-tour-anchors';

export const CREATE_KNOWLEDGE_TOUR_KEY = 'create-knowledge';

const STORAGE_URL = '/storage';
const STORAGE_KNOWLEDGE_URL = '/storage/knowledge-sources';

/**
 * Time to wait for a target that appears only after a user action (the Storage page loading, the wizard opening, the
 * created collection rendering). Past this, the step shows in the centre with nothing highlighted.
 */
const TARGET_WAIT_MS = 1500;

/**
 * The Create Knowledge Collection tour: from the app header's "Create collection" button to a filled collection,
 * its RAG types and the files inside. Sixteen steps with one branch at step 4 — if the user has already picked
 * files in the wizard (uncommon, but possible if they dropped files on the page before launching the tour), the
 * tour jumps past the drop step. Indexing needs an embedder and an AI model, which Quick Start sets up — this
 * tour is only offered once Quick Start is complete.
 *
 * Progress bar: counts the user-visible wizard-flow steps the user acts on (open-files through collection-list
 * and finale), including `wizard-name` — its popover shows while the user types the collection name, and the
 * goto only runs on Next. Registered with provideGuidedTours(), which runs this in an injection context.
 */
export function createCreateKnowledgeTour(): TourDefinition {
    const permissionsService = inject(PermissionsService);
    const tourProgressStore = inject(TOUR_PROGRESS_STORE);
    const tourActions = inject(CreateKnowledgeTourActions);

    return {
        key: CREATE_KNOWLEDGE_TOUR_KEY,
        label: 'Create Knowledge Collection',
        // Matches the Storage sidenav item's `sources` icon.
        icon: 'sources',
        autoStart: 'manual',
        // The tour opens the Knowledge tab, creates a collection there and edits it. Indexing requires models that
        // Quick Start configures, so wait until Quick Start is done before offering this.
        isAvailable: () =>
            permissionsService.can(ResourceCode.KnowledgeSources, ActionCode.Read) &&
            permissionsService.can(ResourceCode.KnowledgeSources, ActionCode.Create) &&
            permissionsService.can(ResourceCode.KnowledgeSources, ActionCode.Update) &&
            tourProgressStore.completedTourKeys().has(QUICK_START_TOUR_KEY),
        steps: [
            {
                id: 'welcome',
                floating: 'center',
                content: {
                    title: 'Create your first knowledge collection',
                    titleEmoji: '🗂️',
                    body: [
                        "Collections hold the files your agents can search. We'll create one together — give it a name, drop in your files and pick how it's indexed.",
                        "Indexing needs an AI model. Finish the Quick Start first if you haven't already.",
                    ],
                    width: 460,
                },
                buttons: {
                    next: 'Get started',
                    back: false,
                    skip: 'Skip',
                },
            },
            {
                id: 'open-files',
                target: { anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.sidenavStorage, side: 'right' },
                content: {
                    title: 'Open Files',
                    body: [
                        'Click Files in the navigation. All your knowledge collections live under the Knowledge tab.',
                    ],
                },
                fallbackContent: { title: 'Open Files', body: ['Press Next to open Files.'] },
                advance: {
                    kind: 'navigation',
                    url: STORAGE_KNOWLEDGE_URL,
                    followNavigationsInto: STORAGE_URL,
                    onTargetClick: true,
                },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'header-create-collection',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.headerCreateCollectionButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Create a collection',
                    body: [
                        'Click Create collection to open the wizard. It walks you through naming the collection, picking files and choosing how they are indexed.',
                    ],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardBasics },
                back: { toStep: 'open-files' },
                buttons: { back: 'Back', next: { label: 'Next', clicksTarget: true } },
                showProgress: true,
            },
            {
                id: 'wizard-name',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardCollectionNameField,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Name your collection',
                    body: [
                        'Give the collection a clear name, then press Next. The guidance field below tells your agents when to search this collection.',
                    ],
                },
                advance: {
                    kind: 'goto',
                    resolve: () => (tourActions.hasPickedFiles() ? 'wizard-files' : 'wizard-drop'),
                },
                buttons: { next: 'Next', back: false },
                showProgress: true,
            },
            {
                id: 'wizard-drop',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone,
                    side: 'top',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Drop in your files',
                    body: ['Drag files here, or click to pick them. You can drop more than one at a time.'],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList },
                back: { toStep: 'wizard-name' },
                buttons: { back: 'Back', next: false },
                showProgress: true,
            },
            {
                id: 'wizard-files',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList,
                    side: 'top',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                // Content and the Next button both resolve at step-show time so the wizard header's validation gate
                // (which blocks advancing while any file is invalid) does not leave the tour stranded: when invalid
                // files are present, the step tells the user and swaps Next for a button that drops them and moves on.
                content: () =>
                    tourActions.hasInvalidPickedFiles()
                        ? {
                              title: 'Review your files',
                              body: [
                                  'Some files failed validation (wrong type or too large) and the wizard will not let you continue with them. Press Remove invalid files to drop them and move on.',
                              ],
                          }
                        : {
                              title: 'Review your files',
                              body: [
                                  'These are the files you picked. You can preview each file, drop in more or remove the ones you did not mean to add.',
                              ],
                          },
                back: { toStep: 'wizard-name' },
                buttons: {
                    next: () =>
                        tourActions.hasInvalidPickedFiles()
                            ? { label: 'Remove invalid files', onPress: () => tourActions.removeInvalidPickedFiles() }
                            : 'Next',
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'wizard-next-to-rag',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Continue to RAG selection',
                    body: ['Click Next to move to the step where you choose how your files are indexed.'],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'wizard-files' },
                buttons: {
                    next: { label: 'Next', clicksTarget: true },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'wizard-rag-naive',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Press Naive RAG',
                    body: [
                        'Naive RAG is the simplest to set up and works well for most collections. Click the Naive RAG card to select it. Graph and Hybrid are for more advanced retrieval — you can try them later.',
                    ],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'wizard-next-to-rag' },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.hasSelectedRag() },
                    back: false,
                },
                showProgress: true,
            },
            {
                id: 'wizard-rag-embedder',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderRow,
                    side: 'top',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Pick an embedder',
                    body: [
                        'The embedder turns your text into vectors for retrieval. Open the dropdown and pick one. The models in the list come from your Quick Start setup.',
                    ],
                },
                advance: {
                    kind: 'anchor-appears',
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderSelected,
                    requireTransition: true,
                },
                back: { toStep: 'wizard-rag-naive' },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.hasSelectedEmbedder() },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'wizard-next-to-configure',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Continue to configuration',
                    body: ['Click Next to move to the final step, where you tune the parameters and run indexing.'],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'wizard-rag-embedder' },
                buttons: {
                    next: { label: 'Next', clicksTarget: true },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'wizard-configure-files',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardConfigureFilesTable,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'Pick what to index',
                    body: [
                        'Check the files you want to index. Adjust the chunk strategy, size and overlap per file if you need to.',
                    ],
                },
                onEnter: () => tourActions.setConfigureStepTourMode(true),
                buttons: { next: 'Next', back: false },
                showProgress: true,
            },
            {
                id: 'wizard-save',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardSaveIndexingButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Save and start indexing',
                    body: [
                        'Press Index selected to open the confirmation dialog. You can skip indexing for now — the collection is already saved.',
                    ],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog },
                back: { toStep: 'wizard-configure-files' },
                onEnter: () => tourActions.setConfigureStepTourMode(true),
                buttons: {
                    next: false,
                    back: 'Back',
                    skipTo: {
                        label: 'Skip indexing',
                        toStep: 'collection-rag-types',
                        onPress: () => tourActions.closeCreateCollectionDialog(),
                        primary: true,
                    },
                },
                showProgress: true,
            },
            {
                id: 'confirm-indexing',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Confirm indexing',
                    body: [
                        'Press Start indexing to kick off the first indexing run, or step back to change the configuration.',
                    ],
                },
                // Spotlight the whole dialog, but only the Start button advances — a click on dialog text otherwise
                // transitions to `collection-rag-types`, whose effect would then close the wizard underneath.
                advance: {
                    kind: 'target-click',
                    timing: 'after-target',
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingStartButton,
                },
                back: {
                    toStep: 'wizard-save',
                    onPress: () => tourActions.closeConfirmIndexingDialog(),
                },
                buttons: {
                    back: 'Back',
                    skipTo: {
                        label: 'Skip indexing',
                        toStep: 'collection-rag-types',
                        primary: true,
                        onPress: () => {
                            tourActions.closeConfirmIndexingDialog();
                            tourActions.closeCreateCollectionDialog();
                        },
                    },
                    next: false,
                },
                showProgress: true,
            },
            {
                id: 'collection-rag-types',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.ragTypesSection,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'RAG types in this collection',
                    body: [
                        'Each RAG is one way of chunking and embedding the files. A collection can have several, so an agent can search the same files in different ways.',
                    ],
                },
                buttons: { next: 'Next', back: false },
                showProgress: true,
                routeScope: STORAGE_KNOWLEDGE_URL,
            },
            {
                id: 'collection-list',
                target: {
                    anchor: CREATE_KNOWLEDGE_TOUR_ANCHORS.collectionListItems,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'All your collections',
                    body: [
                        'Every collection you create shows up here. Pick one to see its details, RAG types and files.',
                    ],
                },
                back: { toStep: 'collection-rag-types' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
                routeScope: STORAGE_KNOWLEDGE_URL,
            },
            {
                id: 'finale',
                floating: 'center',
                content: {
                    title: 'Your collection is ready',
                    body: [
                        'Agents reach it through a Knowledge Retriever node in a flow, or through a Surface that lists it as a resource.',
                        'You can replay this tour from Help in the sidebar.',
                    ],
                },
                back: { toStep: 'collection-list' },
                buttons: { next: 'Finish', back: 'Back' },
                routeScope: STORAGE_KNOWLEDGE_URL,
            },
        ],
    };
}
