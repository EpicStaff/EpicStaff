import { effect, inject, Injectable, Injector, signal, untracked } from '@angular/core';

import { GuidedTourService } from '../../core/guided-tour/engine/guided-tour.service';

// Duplicated (not imported) from create-flow-tour.definition.ts to avoid a module-level circular dependency:
// the definition injects this facade, and importing the key the other way would close the loop.
const CREATE_FLOW_TOUR_KEY = 'create-flow';

/**
 * Thin facade between the Create Flow tour and the Create New Flow dialog. The dialog registers its close callback
 * on mount; the tour reads it to drive the step back (on Cancel) or forward (on successful Create) when the natural
 * step advance would otherwise strand the user — the editor's Run button only renders after the flow finishes
 * loading, which is too late to keep the dialog step on screen with its old copy.
 */
@Injectable({ providedIn: 'root' })
export class CreateFlowTourActions {
    private readonly createFlowDialogCloser = signal<(() => void) | null>(null);
    private readonly isSubmittingCreateFlow = signal(false);

    private readonly injector = inject(Injector);
    private cachedGuidedTour: GuidedTourService | null = null;
    private get guidedTour(): GuidedTourService {
        return (this.cachedGuidedTour ??= this.injector.get(GuidedTourService));
    }

    constructor() {
        effect(() => {
            const hasDialog = this.createFlowDialogCloser() !== null;
            if (hasDialog) return;
            if (untracked(() => this.isSubmittingCreateFlow())) return;
            if (untracked(() => this.guidedTour.activeTour()?.key) !== CREATE_FLOW_TOUR_KEY) return;
            if (untracked(() => this.guidedTour.activeStepId()) !== 'create-flow-dialog') return;
            this.guidedTour.back();
        });
    }

    /** Closes the Create New Flow dialog if it is open. No-op otherwise. */
    closeCreateFlowDialog(): void {
        this.createFlowDialogCloser()?.();
    }

    /**
     * Called by the dialog right before it closes with a successful Create result. Suppresses the back-on-cancel
     * effect so the ensuing navigation to the editor is not treated as a cancel, and advances the tour straight to
     * the next step so the user sees the editor copy while the flow loads instead of lingering on "Name your flow".
     * Cleared on the next dialog registration.
     */
    notifyCreateFlowSubmitting(): void {
        this.isSubmittingCreateFlow.set(true);
        this.guidedTour.next();
    }

    /**
     * Called from the Create New Flow dialog's constructor; the returned function must be called when the dialog
     * is destroyed. Only the most recent registration wins — the dialog is a singleton overlay, so overlap is not
     * expected.
     */
    registerCreateFlowDialog(close: () => void): () => void {
        this.isSubmittingCreateFlow.set(false);
        this.createFlowDialogCloser.set(close);
        return () => {
            if (this.createFlowDialogCloser() === close) {
                this.createFlowDialogCloser.set(null);
            }
        };
    }
}
