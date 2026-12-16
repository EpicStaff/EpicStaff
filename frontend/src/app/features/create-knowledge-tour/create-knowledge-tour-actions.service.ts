import { computed, effect, inject, Injectable, Injector, Signal, signal, untracked } from '@angular/core';

import { GuidedTourService } from '../../core/guided-tour/engine/guided-tour.service';

// Duplicated (not imported) from create-knowledge-tour.definition.ts to avoid a module-level circular
// dependency: the definition injects this facade, and importing the key the other way would close the loop.
const CREATE_KNOWLEDGE_TOUR_KEY = 'create-knowledge';

/**
 * Tour steps during which the configure (step 3) component stays in "all files checked" tour mode. The window
 * covers the configure-files explain, the Save step, and the Confirm indexing dialog — all three render while
 * the wizard dialog is open and show the configure component under the overlay, so flipping tour mode off
 * between them would briefly uncheck the files behind the dialog.
 */
const CONFIGURE_STEP_TOUR_MODE_STEPS: ReadonlySet<string> = new Set([
    'wizard-configure-files',
    'wizard-save',
    'confirm-indexing',
]);

/** Tour steps during which the wizard header's Next button must not advance the step. */
const HEADER_NEXT_LOCKED_STEPS: ReadonlySet<string> = new Set([
    'wizard-name',
    'wizard-drop',
    'wizard-files',
    'wizard-rag-naive',
    'wizard-rag-embedder',
    'wizard-configure-files',
]);

/** Tour steps during which the wizard header's Back button must not retreat the step. */
const HEADER_BACK_LOCKED_STEPS: ReadonlySet<string> = new Set([
    'wizard-drop',
    'wizard-files',
    'wizard-next-to-rag',
    'wizard-rag-naive',
    'wizard-rag-embedder',
    'wizard-next-to-configure',
    'wizard-configure-files',
    'wizard-save',
]);

/** Tour steps during which the Graph and Hybrid RAG cards must be non-interactive — only Naive is allowed. */
const NAIVE_RAG_LOCKED_STEPS: ReadonlySet<string> = new Set([
    'wizard-rag-naive',
    'wizard-rag-embedder',
    'wizard-next-to-configure',
]);

/**
 * Thin indirection between the Create Knowledge Collection tour and the three places it has to reach into:
 *
 * - the Create New Collection wizard (to close it after the wizard-save step),
 * - the Confirm indexing dialog (to close it after the confirmation step),
 * - the configure (step 3) component (to put it in "tour mode" — all files checked, clicks ignored).
 *
 * Also owns the tour-step-id vocabulary that decides which wizard controls to lock while the tour drives — see
 * {@link isHeaderNextLockedByTour}, {@link isHeaderBackLockedByTour} and {@link isNaiveRagCardLockedByTour}.
 * Consumers read those signals instead of knowing the step ids themselves.
 */
@Injectable({ providedIn: 'root' })
export class CreateKnowledgeTourActions {
    /** Signal the tour reads to decide the step-4 branch: true while there is at least one picked file. */
    readonly hasPickedFiles: Signal<boolean>;
    /** True while any picked file fails validation (bad type or size). Read by the wizard-files step. */
    readonly hasInvalidPickedFiles: Signal<boolean>;
    /** True while the wizard's RAG selection signal holds a non-empty value. Read by the wizard-rag-naive Next gate. */
    readonly hasSelectedRag: Signal<boolean>;
    /** True while the wizard's embedder selection signal holds a non-null value. Read by the wizard-rag-embedder Next gate. */
    readonly hasSelectedEmbedder: Signal<boolean>;

    readonly isConfigureStepTourModeActive: Signal<boolean>;

    /** True when the Create Knowledge tour sits on a step that must disable the wizard header's Next button. */
    readonly isHeaderNextLockedByTour: Signal<boolean>;
    /** True when the Create Knowledge tour sits on a step that must disable the wizard header's Back button. */
    readonly isHeaderBackLockedByTour: Signal<boolean>;
    /** True when the Create Knowledge tour sits on a step that must disable the Graph and Hybrid RAG cards. */
    readonly isNaiveRagCardLockedByTour: Signal<boolean>;

    private readonly pickedFileCount = signal<Signal<number> | null>(null);
    private readonly invalidPickedFileCount = signal<Signal<number> | null>(null);
    private readonly invalidFilesRemover = signal<(() => void) | null>(null);
    private readonly selectedRag = signal<Signal<string | null> | null>(null);
    private readonly selectedEmbedder = signal<Signal<number | null> | null>(null);
    private readonly createCollectionCloser = signal<(() => void) | null>(null);
    private readonly confirmIndexingCloser = signal<(() => void) | null>(null);
    private readonly configureStepTourModeActive = signal(false);
    private readonly guidedTourSource = signal<GuidedTourService | null>(null);

    constructor() {
        this.hasPickedFiles = computed(() => (this.pickedFileCount()?.() ?? 0) > 0);
        this.hasInvalidPickedFiles = computed(() => (this.invalidPickedFileCount()?.() ?? 0) > 0);
        this.hasSelectedRag = computed(() => {
            const value = this.selectedRag()?.();
            return value != null && value !== '';
        });
        this.hasSelectedEmbedder = computed(() => this.selectedEmbedder()?.() != null);
        this.isConfigureStepTourModeActive = this.configureStepTourModeActive.asReadonly();

        // Defer the lookup past this constructor so `GuidedTourService` — which transitively instantiates the tour
        // registry that resolves this facade — finds this instance already in the DI cache instead of triggering
        // NG0200. The microtask runs before any template read; the signal set then re-fires the subscribed
        // computeds and effects. `optional: true` plus the null-guard keep tests without the tour chain green.
        const injector = inject(Injector);
        queueMicrotask(() => {
            // `optional: true` only suppresses a missing top-level token — downstream failures (e.g. the service's
            // own `inject(TOUR_PROGRESS_STORE)` in tests that do not stand up the tour chain) still throw. Swallow
            // them so the facade stays in "no tour" mode instead of leaking into unrelated test suites.
            try {
                this.guidedTourSource.set(injector.get(GuidedTourService, null, { optional: true }));
            } catch {
                this.guidedTourSource.set(null);
            }
        });

        const isActive = computed(() => this.guidedTourSource()?.activeTour()?.key === CREATE_KNOWLEDGE_TOUR_KEY);
        const stepId = computed(() => this.guidedTourSource()?.activeStepId() ?? '');

        this.isHeaderNextLockedByTour = computed(() => isActive() && HEADER_NEXT_LOCKED_STEPS.has(stepId()));
        this.isHeaderBackLockedByTour = computed(() => isActive() && HEADER_BACK_LOCKED_STEPS.has(stepId()));
        this.isNaiveRagCardLockedByTour = computed(() => isActive() && NAIVE_RAG_LOCKED_STEPS.has(stepId()));

        effect(() => {
            const tour = this.guidedTourSource();
            if (!tour) return;
            const id = tour.activeStepId();
            if (!id || !CONFIGURE_STEP_TOUR_MODE_STEPS.has(id)) {
                if (this.configureStepTourModeActive()) {
                    this.configureStepTourModeActive.set(false);
                }
            }
        });

        // When the tour advances from the indexing steps straight to collection-rag-types (the user confirmed
        // indexing), close the Create New Collection dialog. The explicit `skipTo` paths call
        // `closeCreateCollectionDialog()` in their own onPress handlers; this effect handles the implicit path
        // where `confirm-indexing` advances via target-click.
        let previousStepId: string | null = null;
        effect(() => {
            const tour = this.guidedTourSource();
            if (!tour) return;
            const id = tour.activeStepId();
            const was = previousStepId;
            previousStepId = id;
            if (id === 'collection-rag-types' && (was === 'wizard-save' || was === 'confirm-indexing')) {
                this.closeCreateCollectionDialog();
            }
        });

        // Cancel (or the dialog's X) closes the Confirm indexing dialog without moving the tour, which would strand
        // the user on a step whose spotlighted dialog is gone. Watch for the closer being cleared while the tour is
        // still on `confirm-indexing` and drive the tour back to `wizard-save`. The step's own Back handler closes
        // the dialog, so the back-driven unregistration lands when stepId has already changed and skips this.
        effect(() => {
            const hasConfirmDialog = this.confirmIndexingCloser() !== null;
            const tour = this.guidedTourSource();
            if (!tour) return;
            if (!hasConfirmDialog && untracked(() => tour.activeStepId()) === 'confirm-indexing') {
                tour.back();
            }
        });
    }

    /** Closes the Create New Collection dialog if it is open. No-op otherwise. */
    closeCreateCollectionDialog(): void {
        this.createCollectionCloser()?.();
    }

    /** Closes the Confirm indexing dialog if it is open. No-op otherwise. */
    closeConfirmIndexingDialog(): void {
        this.confirmIndexingCloser()?.();
    }

    /**
     * Toggles the configure-step's tour mode. The configure component reads
     * {@link isConfigureStepTourModeActive} through an effect, so firing this before the component mounts is
     * safe: the effect's first run will see the current value.
     */
    setConfigureStepTourMode(active: boolean): void {
        this.configureStepTourModeActive.set(active);
    }

    // --- Registration surface — package-internal. ----------------------------------------------------

    /**
     * Called from the Create New Collection dialog's constructor; the returned function must be called
     * when the dialog is destroyed. Only the most recent registration wins — the wizard is a singleton
     * dialog, so overlap is not expected.
     */
    registerCreateCollectionDialog(close: () => void): () => void {
        this.createCollectionCloser.set(close);
        return () => {
            if (this.createCollectionCloser() === close) {
                this.createCollectionCloser.set(null);
            }
        };
    }

    /** Same shape as {@link registerCreateCollectionDialog}, for the Confirm indexing dialog. */
    registerConfirmIndexingDialog(close: () => void): () => void {
        this.confirmIndexingCloser.set(close);
        return () => {
            if (this.confirmIndexingCloser() === close) {
                this.confirmIndexingCloser.set(null);
            }
        };
    }

    /**
     * Called from the create-collection dialog's constructor with the dialog's own picked-files count
     * signal. The facade reads it through on every `hasPickedFiles()` call, so the tour sees the latest
     * value synchronously — no effect in between. The returned function clears the registration; call it
     * from the dialog's destroy phase.
     */
    registerPickedFileCount(count: Signal<number>): () => void {
        this.pickedFileCount.set(count);
        return () => {
            if (this.pickedFileCount() === count) {
                this.pickedFileCount.set(null);
            }
        };
    }

    /**
     * Drops any invalid files the user picked, synchronously. No-op if none are registered or none are invalid.
     * Called by the wizard-files step's Next-press onPress so the user can continue past the validation gate the
     * wizard header enforces.
     */
    removeInvalidPickedFiles(): void {
        this.invalidFilesRemover()?.();
    }

    /**
     * Same shape as {@link registerPickedFileCount}, for a count of currently invalid picked files, plus a remover
     * the tour calls on Next. Both are owned by the create-collection dialog, which holds the picked-files signal.
     */
    registerInvalidPickedFiles(count: Signal<number>, remove: () => void): () => void {
        this.invalidPickedFileCount.set(count);
        this.invalidFilesRemover.set(remove);
        return () => {
            if (this.invalidPickedFileCount() === count) {
                this.invalidPickedFileCount.set(null);
            }
            if (this.invalidFilesRemover() === remove) {
                this.invalidFilesRemover.set(null);
            }
        };
    }

    /**
     * Same shape as {@link registerPickedFileCount}. The facade reads through the registered signal on every
     * `hasSelectedRag()` call, so the tour sees the latest value synchronously — no effect in between.
     */
    registerSelectedRag(rag: Signal<string | null>): () => void {
        this.selectedRag.set(rag);
        return () => {
            if (this.selectedRag() === rag) {
                this.selectedRag.set(null);
            }
        };
    }

    /** Same shape as {@link registerSelectedRag}, for the embedder selection the wizard holds. */
    registerSelectedEmbedder(embedder: Signal<number | null>): () => void {
        this.selectedEmbedder.set(embedder);
        return () => {
            if (this.selectedEmbedder() === embedder) {
                this.selectedEmbedder.set(null);
            }
        };
    }
}
