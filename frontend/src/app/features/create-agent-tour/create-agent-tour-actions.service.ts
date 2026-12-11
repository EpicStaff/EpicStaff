import { Injectable } from '@angular/core';

/**
 * Thin facade between the Create Agent tour and the Agents page. Currently exposes a blur handler for the draft agent's
 * Name input — the tour's `name` step calls it from its Next button so a user who prefers the tour's own navigation gets
 * the same side effect as clicking outside the field (which creates the agent).
 *
 * The handler is registered by whichever component holds the input (`AgentDetailComponent`) and unregistered on destroy.
 * Calls become no-ops when nothing is registered, which keeps editor unit tests that do not stand up the tour green.
 *
 * Storage is a plain field, not a signal: nothing reactive reads it (only the imperative `blurAgentNameInput()` does),
 * and the registration side of the pair runs from an `afterRenderEffect` in the Agents page. If this ever became a
 * signal again, that effect would write-on-render and trigger NG0103 (infinite change detection).
 */
@Injectable({ providedIn: 'root' })
export class CreateAgentTourActions {
    private agentNameBlurrer: (() => void) | null = null;

    /**
     * Called from the Agents page component once the draft Name input is in the view; the returned function must be run
     * when the input leaves (component destroyed, draft discarded). Only the most recent registration wins — the draft
     * is a singleton on the page.
     */
    registerAgentNameBlurrer(blur: () => void): () => void {
        if (this.agentNameBlurrer !== null) {
            console.warn('[CreateAgentTourActions] agentNameBlurrer registered twice; overwriting the previous one.');
        }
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
}
