import { computed, Signal, signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { tourAnchorSelector } from '../../core/guided-tour';
import { TourIntent, TourStepView } from '../../core/guided-tour/renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CREATE_KNOWLEDGE_TOUR_KEY, createCreateKnowledgeTour } from './create-knowledge-tour.definition';
import { CreateKnowledgeTourActions } from './create-knowledge-tour-actions.service';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from './create-knowledge-tour-anchors';

// The /storage route redirects to the last-visited / first-permissioned tab; in this testbed it lands on the Knowledge
// tab (/storage/knowledge-sources). Step 2's `navigation` advance relies on this exact redirect.
const STORAGE_KNOWLEDGE_URL = '/storage/knowledge-sources';

/**
 * Stand-in for CreateKnowledgeTourActions. The real facade is thin indirection to dialogs and a configure-step
 * toggle; here we expose spies the spec asserts on, and a writable `hasPickedFiles` so step 4's `goto.resolve()` can
 * be steered.
 */
class FakeCreateKnowledgeTourActions {
    readonly hasPickedFilesSignal: WritableSignal<boolean> = signal(false);
    readonly hasPickedFiles: Signal<boolean> = computed(() => this.hasPickedFilesSignal());
    readonly hasInvalidPickedFilesSignal: WritableSignal<boolean> = signal(false);
    readonly hasInvalidPickedFiles: Signal<boolean> = computed(() => this.hasInvalidPickedFilesSignal());
    readonly hasSelectedRagSignal: WritableSignal<boolean> = signal(false);
    readonly hasSelectedRag: Signal<boolean> = computed(() => this.hasSelectedRagSignal());
    readonly hasSelectedEmbedderSignal: WritableSignal<boolean> = signal(false);
    readonly hasSelectedEmbedder: Signal<boolean> = computed(() => this.hasSelectedEmbedderSignal());

    readonly removeInvalidPickedFiles = vi.fn();
    readonly closeCreateCollectionDialog = vi.fn();
    readonly closeConfirmIndexingDialog = vi.fn();

    private readonly configureStepTourModeActiveSignal: WritableSignal<boolean> = signal(false);
    readonly isConfigureStepTourModeActive: Signal<boolean> = this.configureStepTourModeActiveSignal.asReadonly();
    readonly setConfigureStepTourMode = vi.fn<(active: boolean) => void>((active) =>
        this.configureStepTourModeActiveSignal.set(active)
    );
}

describe('Create Knowledge Collection tour definition', () => {
    let testbed: GuidedTourTestbed;
    let router: Router;
    let knowledgeActions: WritableSignal<readonly ActionCode[]>;
    let fakeTourActions: FakeCreateKnowledgeTourActions;

    beforeEach(() => {
        knowledgeActions = signal([ActionCode.Read, ActionCode.Create, ActionCode.Update]);
        fakeTourActions = new FakeCreateKnowledgeTourActions();
        testbed = setUpGuidedTourTestbed({
            tours: [createCreateKnowledgeTour],
            routes: [
                { path: 'storage', redirectTo: 'storage/knowledge-sources', pathMatch: 'full' },
                { path: 'storage/knowledge-sources', children: [] },
                { path: '**', children: [] },
            ],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.KnowledgeSources && knowledgeActions().includes(action),
                    },
                },
                { provide: CreateKnowledgeTourActions, useValue: fakeTourActions },
            ],
        });
        // Quick Start gates this tour: every test starts from a profile that already completed it.
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        router = TestBed.inject(Router);
    });

    afterEach(() => testbed.cleanUp());

    function view(): TourStepView {
        const shown = testbed.renderer().view;
        if (!shown) {
            throw new Error('No step is shown.');
        }
        return shown;
    }

    function press(...intents: TourIntent[]): void {
        intents.forEach((intent) => testbed.renderer().press(intent));
    }

    async function routerSettled(): Promise<void> {
        await vi.waitFor(() => expect(router.currentNavigation()).toBeNull());
    }

    /** Lets a MutationObserver see a DOM change. */
    async function domObserved(): Promise<void> {
        await Promise.resolve();
        await Promise.resolve();
    }

    // -----------------------------------------------------------------------------------------------------------------
    // Shared walker: starts the tour from the agents page, lands on the Knowledge tab, opens the wizard and marches up
    // to the end of step 3. Every happy-path test from step 4 on reuses this as its runway.
    // -----------------------------------------------------------------------------------------------------------------
    async function startAndOpenWizard(): Promise<{
        sidenav: HTMLElement;
        headerButton: HTMLElement;
        collectionNameField: HTMLElement;
    }> {
        const sidenav = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.sidenavStorage);
        const headerButton = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.headerCreateCollectionButton);
        await router.navigateByUrl('/agents');
        await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);
        // Step 1 welcome → press Next, which proxies a click onto the header button. The header button is already
        // on-screen here (it is also the step-3 anchor), so the proxy click will no-op from the tour's perspective and
        // we move on manually by appending the wizard-basics anchor after step 2.
        // Instead of proxying the click (which jumps us into step 3's advance if anchorAppears fires), press Next to
        // move 1 → 2 by advancing step 1 via its target-click: the click lands on the header button.
        press('next');
        await domObserved();
        // Step 2 open-files: pressing tour Next calls the navigation advance directly.
        press('next');
        await routerSettled();
        await domObserved();
        // Step 3 header-create-collection: user clicks the header button; wizardBasics anchor appears → advance to 4.
        const collectionNameField = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardCollectionNameField);
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardBasics);
        await domObserved();
        return { sidenav, headerButton, collectionNameField };
    }

    // =================================================================================================================
    // Registration and shape
    // =================================================================================================================

    it('is registered under create-knowledge, labelled "Create Knowledge Collection" with the sources icon', async () => {
        await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);
        const tour = testbed.service.activeTour();

        expect(tour?.key).toBe('create-knowledge');
        expect(tour?.label).toBe('Create Knowledge Collection');
        expect(tour?.icon).toBe('sources');
        expect(tour?.autoStart).toBe('manual');
    });

    it('defines sixteen steps in order', async () => {
        await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);

        expect(testbed.service.activeTour()?.steps.map((step) => step.id)).toEqual([
            'welcome',
            'open-files',
            'header-create-collection',
            'wizard-name',
            'wizard-drop',
            'wizard-files',
            'wizard-next-to-rag',
            'wizard-rag-naive',
            'wizard-rag-embedder',
            'wizard-next-to-configure',
            'wizard-configure-files',
            'wizard-save',
            'confirm-indexing',
            'collection-rag-types',
            'collection-list',
            'finale',
        ]);
    });

    // =================================================================================================================
    // Guard: QuickStart + permissions
    // =================================================================================================================

    it('is hidden until Quick Start has been completed', () => {
        testbed.progressStore.signIn(1, []);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-knowledge')).toBe(false);
    });

    it('is available once Quick Start is complete and the user has Read + Create + Update on knowledge sources', () => {
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        knowledgeActions.set([ActionCode.Read, ActionCode.Create, ActionCode.Update]);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-knowledge')).toBe(true);
    });

    it('is unavailable when any one knowledge-sources permission is missing (here: Update)', () => {
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        knowledgeActions.set([ActionCode.Read, ActionCode.Create]);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-knowledge')).toBe(false);
    });

    // =================================================================================================================
    // Welcome (step 1) — titles, buttons, progress, proxy Next, Skip
    // =================================================================================================================

    describe('step 1 (welcome)', () => {
        it('shows the welcome title, no target (the step floats at centre), the right button shape and no progress', async () => {
            await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);

            expect(view().content.title).toContain('Create your first knowledge collection');
            expect(view().target).toBeNull();
            expect(view().buttons).toEqual({
                next: 'Get started',
                nextProxiesTarget: false,
                nextDisabled: false,
                back: false,
                skip: 'Skip',
                skipTo: false,
                skipToPrimary: false,
                close: true,
            });
            expect(view().progress).toBeNull();
        });

        it('Get started advances to the open-files step without clicking anything on the page', async () => {
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.sidenavStorage);
            await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);

            press('next');
            await domObserved();

            expect(view().content.title).toBe('Open Files');
        });

        it('Skip ends the tour and saves it as completed', async () => {
            await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);

            press('skip');

            expect(testbed.renderer().isDisposed).toBe(true);
            expect(testbed.progressStore.savedTourKeys).toEqual(['create-knowledge']);
        });
    });

    // =================================================================================================================
    // Linear happy path — 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 → 11 → 12 → 13 → 14 → 15 → 16
    // =================================================================================================================

    it('walks the full linear path (hasPickedFiles=false), asserting each title, target, button shape and progress, and finishes saving the tour', async () => {
        const sidenav = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.sidenavStorage);
        const headerButton = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.headerCreateCollectionButton);
        await router.navigateByUrl('/agents');
        await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);

        // --- Step 1 welcome -----------------------------------------------------------------------------------------
        expect(view().content.title).toContain('Create your first knowledge collection');
        expect(view().target).toBeNull();
        expect(view().progress).toBeNull();
        // Floating welcome — Get started just advances to step 2, nothing on the page is clicked.
        press('next');
        await domObserved();

        // --- Step 2 open-files --------------------------------------------------------------------------------------
        expect(view().content.title).toBe('Open Files');
        expect(view().target).toBe(sidenav);
        expect(view().buttons).toMatchObject({ next: 'Next', back: 'Back' });
        expect(view().progress).toEqual({ current: 1, total: 14 });
        // Pressing Next on step 2 triggers the navigation advance directly (the step also supports onTargetClick, but
        // a `.click()` on a jsdom div does not trigger the router — pressing Next goes through TourNavigation).
        press('next');
        await routerSettled();
        await domObserved();
        expect(router.url).toBe(STORAGE_KNOWLEDGE_URL);

        // --- Step 3 header-create-collection ------------------------------------------------------------------------
        expect(view().content.title).toBe('Create a collection');
        expect(view().target).toBe(headerButton);
        // Next proxies the real Create-collection button click so tour-side Next and a real click behave identically.
        expect(view().buttons).toMatchObject({ next: 'Next', nextProxiesTarget: true, back: 'Back' });
        expect(view().progress).toEqual({ current: 2, total: 14 });
        // The wizard opens: wizardBasics appearing drives the advance to step 4.
        const collectionNameField = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardCollectionNameField);
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardBasics);
        await domObserved();

        // --- Step 4 wizard-name (branch: hasPickedFiles=false → wizard-drop) ----------------------------------------
        expect(view().content.title).toBe('Name your collection');
        expect(view().target).toBe(collectionNameField);
        expect(view().buttons).toMatchObject({ next: 'Next', back: false });
        expect(view().progress).toEqual({ current: 3, total: 14 });
        press('next');
        await domObserved();

        // --- Step 5 wizard-drop -------------------------------------------------------------------------------------
        const dropZone = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone);
        await domObserved();
        expect(view().content.title).toBe('Drop in your files');
        expect(view().target).toBe(dropZone);
        expect(view().buttons).toMatchObject({ next: false, back: 'Back' });
        expect(view().progress).toEqual({ current: 4, total: 14 });
        // The user drops files: the files list appears → advance to step 6.
        const filesList = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);
        await domObserved();

        // --- Step 6 wizard-files ------------------------------------------------------------------------------------
        expect(view().content.title).toBe('Review your files');
        expect(view().target).toBe(filesList);
        expect(view().targetInteractive).toBe(false);
        expect(view().buttons).toMatchObject({ next: 'Next', back: 'Back' });
        expect(view().progress).toEqual({ current: 5, total: 14 });
        press('next');
        await domObserved();

        // --- Step 7 wizard-next-to-rag (proxy Next → click the wizard's Next) ---------------------------------------
        const wizardNextTopRag = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
        await domObserved();
        expect(view().content.title).toBe('Continue to RAG selection');
        expect(view().target).toBe(wizardNextTopRag);
        expect(view().buttons).toMatchObject({ next: 'Next', nextProxiesTarget: true, back: 'Back' });
        expect(view().progress).toEqual({ current: 6, total: 14 });
        const nextToRagSpy = vi.spyOn(wizardNextTopRag, 'click');
        press('next');
        expect(nextToRagSpy).toHaveBeenCalledTimes(1);
        await domObserved();

        // --- Step 8 wizard-rag-naive --------------------------------------------------------------------------------
        wizardNextTopRag.remove();
        const naiveCard = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard);
        await domObserved();
        expect(view().content.title).toBe('Press Naive RAG');
        expect(view().target).toBe(naiveCard);
        // No RAG registered in this testbed, so Next is shown but disabled. Back is hidden on this step.
        expect(view().buttons).toMatchObject({ next: 'Next', nextDisabled: true, back: false });
        expect(view().progress).toEqual({ current: 7, total: 14 });
        // target-click advance: a real click on the Naive card advances to step 9.
        naiveCard.click();
        await domObserved();

        // --- Step 9 wizard-rag-embedder -----------------------------------------------------------------------------
        const embedderRow = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderRow);
        await domObserved();
        expect(view().content.title).toBe('Pick an embedder');
        expect(view().target).toBe(embedderRow);
        // No embedder registered in this testbed, so Next is shown but disabled.
        expect(view().buttons).toMatchObject({ next: 'Next', nextDisabled: true, back: 'Back' });
        expect(view().progress).toEqual({ current: 8, total: 14 });
        // The hidden "selected" marker rendering drives the advance to step 10.
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderSelected);
        await domObserved();

        // --- Step 10 wizard-next-to-configure (proxy Next) ----------------------------------------------------------
        const wizardNextToConfigure = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
        await domObserved();
        expect(view().content.title).toBe('Continue to configuration');
        expect(view().target).toBe(wizardNextToConfigure);
        expect(view().buttons).toMatchObject({ next: 'Next', nextProxiesTarget: true, back: 'Back' });
        expect(view().progress).toEqual({ current: 9, total: 14 });
        const nextToConfigureSpy = vi.spyOn(wizardNextToConfigure, 'click');
        press('next');
        expect(nextToConfigureSpy).toHaveBeenCalledTimes(1);
        await domObserved();

        // --- Step 11 wizard-configure-files -------------------------------------------------------------------------
        wizardNextToConfigure.remove();
        const configureFiles = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardConfigureFilesTable);
        await domObserved();
        expect(view().content.title).toBe('Pick what to index');
        expect(view().target).toBe(configureFiles);
        expect(view().targetInteractive).toBe(false);
        expect(view().buttons).toMatchObject({ next: 'Next', back: false });
        expect(view().progress).toEqual({ current: 10, total: 14 });
        // onEnter fired configure-step tour mode on; the toggle is called with true.
        expect(fakeTourActions.setConfigureStepTourMode).toHaveBeenLastCalledWith(true);
        const callsBeforeLeave = fakeTourActions.setConfigureStepTourMode.mock.calls.length;
        press('next');
        await domObserved();
        // Step 11 has no onLeave; step 12's onEnter fires with true (tour mode stays on across both configure-page
        // steps so the "all files checked" state and the Index selected button remain live).
        expect(fakeTourActions.setConfigureStepTourMode.mock.calls.length).toBe(callsBeforeLeave + 1);
        expect(fakeTourActions.setConfigureStepTourMode).toHaveBeenLastCalledWith(true);

        // --- Step 12 wizard-save (the real header Save button opens the Confirm indexing dialog) --------------------
        configureFiles.remove();
        const saveButton = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardSaveIndexingButton);
        await domObserved();
        expect(view().content.title).toBe('Save and start indexing');
        expect(view().target).toBe(saveButton);
        // Next is hidden on the popover; the user is directed to press the header Index selected button.
        // skipTo is the primary action — the main popover CTA is to skip indexing for now.
        expect(view().buttons).toMatchObject({
            next: false,
            back: 'Back',
            skipTo: 'Skip indexing',
            skipToPrimary: true,
        });
        expect(view().progress).toEqual({ current: 11, total: 14 });
        const callsBeforeSaveLeave = fakeTourActions.setConfigureStepTourMode.mock.calls.length;
        // Pressing the real header Save button opens the confirmation dialog; that anchor appearing advances the tour.
        const confirmDialog = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog);
        await domObserved();
        // Step 12 has no onLeave — the configure-step tour mode stays on past this step; the toggle is not re-invoked.
        expect(fakeTourActions.setConfigureStepTourMode.mock.calls.length).toBe(callsBeforeSaveLeave);
        expect(fakeTourActions.setConfigureStepTourMode).toHaveBeenLastCalledWith(true);

        // --- Step 13 confirm-indexing --------------------------------------------------------------------------------
        expect(view().content.title).toBe('Confirm indexing');
        expect(view().target).toBe(confirmDialog);
        // Next is hidden; Back and Skip-to are shown. skipTo is not primary on this step.
        expect(view().buttons).toMatchObject({
            next: false,
            back: 'Back',
            skipTo: 'Skip indexing',
            skipToPrimary: true,
        });
        expect(view().progress).toEqual({ current: 12, total: 14 });
        // Target-click advance watches the Start button anchor specifically; clicking it advances the tour.
        const startButton = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingStartButton);
        startButton.click();
        // The dialog closes; the RAG Types section renders on the collection-details page.
        startButton.remove();
        confirmDialog.remove();
        saveButton.remove();
        const ragTypes = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.ragTypesSection);
        await router.navigateByUrl(STORAGE_KNOWLEDGE_URL);
        await domObserved();

        // --- Step 14 collection-rag-types ---------------------------------------------------------------------------
        expect(view().content.title).toBe('RAG types in this collection');
        expect(view().target).toBe(ragTypes);
        expect(view().targetInteractive).toBe(false);
        expect(view().buttons).toMatchObject({ next: 'Next', back: false });
        expect(view().progress).toEqual({ current: 13, total: 14 });
        const collectionList = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.collectionListItems);
        press('next');
        await domObserved();

        // --- Step 15 collection-list --------------------------------------------------------------------------------
        expect(view().content.title).toBe('All your collections');
        expect(view().target).toBe(collectionList);
        expect(view().targetInteractive).toBe(false);
        expect(view().buttons).toMatchObject({ next: 'Next', back: 'Back' });
        expect(view().progress).toEqual({ current: 14, total: 14 });
        press('next');
        await domObserved();

        // --- Step 16 finale (centred, no target) ---------------------------------------------------------------------
        expect(view().content.title).toBe('Your collection is ready');
        expect(view().target).toBeNull();
        expect(view().floating).toBe('center');
        expect(view().buttons).toMatchObject({ next: 'Finish', back: 'Back' });
        expect(view().progress).toBeNull();

        press('next');

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['create-knowledge']);
    });

    // =================================================================================================================
    // Branch: hasPickedFiles=true on step 4 — skips step 5 and lands on step 6 (wizard-files)
    // =================================================================================================================

    it('on step 4 with hasPickedFiles=true, Next jumps to step 6 (wizard-files), skipping wizard-drop', async () => {
        await startAndOpenWizard();
        // We are on step 4 (wizard-name).
        expect(view().content.title).toBe('Name your collection');
        fakeTourActions.hasPickedFilesSignal.set(true);
        // Files list must be on the page so step 6 can resolve its target.
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);

        press('next');
        await domObserved();

        expect(view().content.title).toBe('Review your files');
    });

    // =================================================================================================================
    // Back behaviour — one test per non-trivial Back jump
    // =================================================================================================================

    describe('Back behaviour', () => {
        it('step 6 Back jumps to step 4 (wizard-name), not step 5 (wizard-drop)', async () => {
            await startAndOpenWizard();
            // Step 4 → step 5 (append dropZone) → files → step 6.
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone);
            press('next');
            await domObserved();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);
            await domObserved();
            expect(view().content.title).toBe('Review your files');

            press('back');
            await domObserved();

            expect(view().content.title).toBe('Name your collection');
        });

        it('step 8 Back jumps to step 7 (wizard-next-to-rag)', async () => {
            await startAndOpenWizard();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone);
            press('next');
            await domObserved();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);
            await domObserved();
            press('next');
            await domObserved();
            const wizardNext = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
            await domObserved();
            expect(view().content.title).toBe('Continue to RAG selection');
            // Step 7 → step 8 via proxy Next (clicking the wizard's Next and the target-click watcher on the same
            // anchor firing).
            wizardNext.click();
            await domObserved();
            // Since step 7's target-click advance moved us to step 8, the test now expects step 8.
            // Manually, because target-click is wired on the same anchor, we have landed in step 8 already.
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard);
            await domObserved();
            expect(view().content.title).toBe('Press Naive RAG');

            press('back');
            await domObserved();

            expect(view().content.title).toBe('Continue to RAG selection');
        });

        it('step 13 Back closes the Confirm indexing dialog and returns to step 12 (wizard-save)', async () => {
            await walkToStep13();
            expect(view().content.title).toBe('Confirm indexing');
            // The onPress for Back closes the confirm dialog in production — simulate that by removing its anchor so
            // step 12's `anchor-appears: confirmIndexingDialog` watcher cannot immediately jump us back to step 13.
            fakeTourActions.closeConfirmIndexingDialog.mockImplementation(() => {
                document
                    .querySelector(tourAnchorSelector(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog))
                    ?.remove();
            });

            press('back');
            await domObserved();

            expect(fakeTourActions.closeConfirmIndexingDialog).toHaveBeenCalledTimes(1);
            expect(view().content.title).toBe('Save and start indexing');
            // Re-entering step 12 flips configure-step tour mode back on so the Index selected button stays live.
            expect(fakeTourActions.setConfigureStepTourMode).toHaveBeenLastCalledWith(true);
        });

        it('step 15 Back jumps to step 14 (collection-rag-types)', async () => {
            await walkToStep15();
            expect(view().content.title).toBe('All your collections');

            press('back');
            await domObserved();

            expect(view().content.title).toBe('RAG types in this collection');
        });
    });

    // =================================================================================================================
    // Steps 8 and 9 — the enabledWhen Next gate
    // =================================================================================================================

    describe('Next gate on steps 8 and 9', () => {
        /** Walks 1 → 8 (wizard-rag-naive). */
        async function walkToStep8(): Promise<HTMLElement> {
            await startAndOpenWizard();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone);
            press('next');
            await domObserved();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);
            await domObserved();
            press('next');
            await domObserved();
            const wizardNext = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
            await domObserved();
            wizardNext.click();
            wizardNext.remove();
            const naiveCard = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard);
            await domObserved();
            return naiveCard;
        }

        it('step 8: Next is disabled until a RAG is selected; pressing Next is a no-op; a card click advances the tour', async () => {
            const naiveCard = await walkToStep8();
            expect(view().content.title).toBe('Press Naive RAG');
            expect(view().buttons).toMatchObject({ next: 'Next', nextDisabled: true });

            // Pressing Next while disabled does nothing.
            press('next');
            await domObserved();
            expect(view().content.title).toBe('Press Naive RAG');

            // The real selection comes from clicking the card: the target-click advance moves the tour on.
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderRow);
            naiveCard.click();
            await domObserved();
            expect(view().content.title).toBe('Pick an embedder');
        });

        it('step 8: once hasSelectedRag turns true, Next is enabled when the step shows next', async () => {
            fakeTourActions.hasSelectedRagSignal.set(true);
            await walkToStep8();

            expect(view().buttons).toMatchObject({ next: 'Next', nextDisabled: false });
        });

        it('step 9: Next is disabled until an embedder is selected; pressing Next is a no-op; the embedder-selected anchor advances the tour', async () => {
            const naiveCard = await walkToStep8();
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderRow);
            naiveCard.click();
            await domObserved();
            expect(view().content.title).toBe('Pick an embedder');
            expect(view().buttons).toMatchObject({ next: 'Next', nextDisabled: true });

            press('next');
            await domObserved();
            expect(view().content.title).toBe('Pick an embedder');

            // The real selection renders the hidden marker, which drives the advance.
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderSelected);
            await domObserved();
            expect(view().content.title).toBe('Continue to configuration');
        });
    });

    // =================================================================================================================
    // Skip-to — the two "Skip indexing" paths
    // =================================================================================================================

    describe('Skip indexing', () => {
        it('step 12 skip-to closes the Create collection dialog and lands on step 14 (collection-rag-types)', async () => {
            await walkToStep12();
            expect(view().content.title).toBe('Save and start indexing');
            // Make the RAG types anchor available so step 14 resolves its target.
            await router.navigateByUrl(STORAGE_KNOWLEDGE_URL);
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.ragTypesSection);

            press('skip-to');
            await domObserved();

            expect(fakeTourActions.closeCreateCollectionDialog).toHaveBeenCalledTimes(1);
            expect(fakeTourActions.closeConfirmIndexingDialog).not.toHaveBeenCalled();
            // Step 12 has no onLeave — configure-step tour mode stays on after the skip; the toggle keeps its last value.
            expect(fakeTourActions.setConfigureStepTourMode).toHaveBeenLastCalledWith(true);
            expect(view().content.title).toBe('RAG types in this collection');
        });

        it('step 13 skip-to closes both dialogs and lands on step 14 (collection-rag-types)', async () => {
            await walkToStep13();
            expect(view().content.title).toBe('Confirm indexing');
            await router.navigateByUrl(STORAGE_KNOWLEDGE_URL);
            testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.ragTypesSection);

            press('skip-to');
            await domObserved();

            expect(fakeTourActions.closeConfirmIndexingDialog).toHaveBeenCalledTimes(1);
            expect(fakeTourActions.closeCreateCollectionDialog).toHaveBeenCalledTimes(1);
            expect(view().content.title).toBe('RAG types in this collection');
        });
    });

    // =================================================================================================================
    // Progress counter
    // =================================================================================================================

    it('counts steps marked showProgress and reports the same total on every counted step', async () => {
        await testbed.service.start(CREATE_KNOWLEDGE_TOUR_KEY);
        const steps = testbed.service.activeTour()?.steps ?? [];
        const countedTotal = steps.filter((step) => step.showProgress).length;

        expect(countedTotal).toBeGreaterThan(0);
        // The last counted step is `collection-list`; walk to it and assert current == total.
        await walkToStep15();

        expect(view().progress).toEqual({ current: countedTotal, total: countedTotal });
    });

    // =================================================================================================================
    // Helpers — walks to a specific late step so the Back / Skip / progress tests don't duplicate the long path.
    // =================================================================================================================

    async function walkToStep12(): Promise<void> {
        await startAndOpenWizard();
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardDropZone);
        press('next');
        await domObserved();
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardFilesList);
        await domObserved();
        press('next');
        await domObserved();
        const wizardNextA = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
        await domObserved();
        // Step 7 → step 8 (click the wizard Next; target-click advance uses the same anchor).
        wizardNextA.click();
        wizardNextA.remove();
        const naiveCard = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard);
        await domObserved();
        // Step 8 → step 9: user clicks the Naive card.
        const embedderRow = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderRow);
        naiveCard.click();
        await domObserved();
        // Step 9 → step 10: the hidden marker renders.
        const wizardNextB = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNextButton);
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardEmbedderSelected);
        await domObserved();
        // Step 10 → step 11: user clicks the wizard's Next, configure files anchor appears.
        wizardNextB.click();
        embedderRow.remove();
        wizardNextB.remove();
        const configureFiles = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardConfigureFilesTable);
        await domObserved();
        // Step 11 → step 12: tour-side Next.
        press('next');
        configureFiles.remove();
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardSaveIndexingButton);
        await domObserved();
    }

    async function walkToStep13(): Promise<void> {
        await walkToStep12();
        // Step 12 → step 13: proxy Next clicks the save button; the confirm dialog appearing advances.
        press('next');
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog);
        await domObserved();
    }

    async function walkToStep15(): Promise<void> {
        await walkToStep13();
        // Step 13 → step 14 via target-click on the Start button inside the dialog (the step's advance anchor).
        const startButton = testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingStartButton);
        startButton.click();
        startButton.remove();
        const confirmDialog = document.querySelector<HTMLElement>(
            tourAnchorSelector(CREATE_KNOWLEDGE_TOUR_ANCHORS.confirmIndexingDialog)
        );
        confirmDialog?.remove();
        await router.navigateByUrl(STORAGE_KNOWLEDGE_URL);
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.ragTypesSection);
        await domObserved();
        // Step 14 → step 15.
        testbed.appendAnchor(CREATE_KNOWLEDGE_TOUR_ANCHORS.collectionListItems);
        press('next');
        await domObserved();
    }
});
