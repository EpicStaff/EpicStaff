import { Injectable, signal } from '@angular/core';

/**
 * Thin facade between the Create Agent tour and the Agents page. The tour's steps (and its `welcome` step's `onEnter`)
 * are plain data and have no way to reach into the page's components directly; this service lets each side of the pair
 * register a callback the other may call, and goes to a no-op when nothing has registered — so unit tests that don't
 * stand up the whole page stay green.
 *
 * Current registrations:
 * - `agentNameBlurrer`: blurs the draft agent's Name input (the `name` step's Next calls it, so a user who prefers the
 *   tour's own navigation gets the same autosave side effect as clicking outside the field).
 * - `draftDiscarder`: discards any draft agent the user had already opened on the Agents page before starting the tour.
 *   The tour's `welcome` step calls it so the `add-agent` step can open a fresh draft instead of operating on one that
 *   already exists (which would double-open the Name field and corrupt state).
 * - `agentNameState`: a writable signal the agent detail keeps in sync with its Name field; the `name` step's Next
 *   button reads it through `canCreateAgent()` (an `enabledWhen` predicate) and re-renders when the predicate flips.
 *
 * The callback-style registrations are held as plain fields rather than signals: the registration side runs from an
 * `afterRenderEffect` in the components, and a signal written from there would trigger NG0103 (infinite change
 * detection). The name-state signal is safe because the agent detail writes it from a plain `effect()` that reads
 * form-value signals, not from render-phase code.
 */
@Injectable({ providedIn: 'root' })
export class CreateAgentTourActions {
    private agentNameBlurrer: (() => void) | null = null;
    private draftDiscarder: (() => void) | null = null;
    private readonly agentNameStateSignal = signal<AgentNameState | null>(null);

    /**
     * Called from the Agents page component once the draft Name input is in the view; the returned function must be run
     * when the input leaves (component destroyed, draft discarded). Only the most recent registration wins — the draft
     * is a singleton on the page.
     */
    registerAgentNameBlurrer(blur: () => void): () => void {
        // Overwriting any previous registration is expected: the draft Name input is a singleton on the page, and a
        // re-render (new draft id) registers before the previous `onCleanup` runs.
        this.agentNameBlurrer = blur;
        return () => {
            if (this.agentNameBlurrer === blur) {
                this.agentNameBlurrer = null;
            }
        };
    }

    /** Blurs the draft agent's Name input if one is registered, which triggers its autosave and creates the agent. */
    blurAgentNameInput(): void {
        this.agentNameBlurrer?.();
    }

    /**
     * Called from the Agents page component for as long as it is mounted; the returned function unregisters on destroy.
     * The callback itself decides whether there is a draft to drop (a no-op when there isn't), so the tour can call
     * `discardDraftAgent()` unconditionally on entry.
     */
    registerDraftDiscarder(discard: () => void): () => void {
        // Overwriting any previous registration is expected: the Agents page component is a singleton, and HMR or a
        // re-mount registers before the previous `onCleanup` runs.
        this.draftDiscarder = discard;
        return () => {
            if (this.draftDiscarder === discard) {
                this.draftDiscarder = null;
            }
        };
    }

    /**
     * Drops any in-progress Create agent draft on the Agents page, so the tour's `add-agent` step can open a fresh one.
     * A no-op when nothing is registered (the Agents page isn't mounted yet) or when there is no draft open.
     */
    discardDraftAgent(): void {
        this.draftDiscarder?.();
    }

    /**
     * Updates the draft Name field's state the tour observes. The agent detail component calls this from an `effect()`
     * that reads the form's name-value signal and the list of existing agent names; passing `null` clears the state
     * when no draft is in the view.
     */
    setAgentNameState(state: AgentNameState | null): void {
        this.agentNameStateSignal.set(state);
    }

    /**
     * Whether the draft can be created from the name typed so far: a non-empty name that does not collide with an
     * existing agent in the org. Returns `false` while no state has been registered so the tour's Next stays disabled
     * rather than firing a save that cannot succeed. Reads the backing signal so `enabledWhen` tracks it reactively.
     */
    canCreateAgent(): boolean {
        const state = this.agentNameStateSignal();
        return state !== null && state.hasName && !state.isDuplicate;
    }
}

/** What the Create Agent tour needs to know about the draft's Name field to decide whether Next may fire. */
export interface AgentNameState {
    /** True once the user typed at least one non-whitespace character. */
    readonly hasName: boolean;
    /** True when the trimmed name case-insensitively matches another agent already in the org. */
    readonly isDuplicate: boolean;
}
