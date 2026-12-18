import { InjectionToken, Signal } from '@angular/core';

/**
 * What differs when the canvas shows a catalog example rather than a stored flow. An example is read-only like a
 * version preview (FLOW_EDITOR_PREVIEW), but there is no preview to exit, no flow whose settings could change, and
 * its references to other entries are nulled, so the warnings they would raise are noise.
 */
export interface FlowEditorExample {
    /** The message shown when a write is blocked. */
    readonly readOnlyMessage: string;
    /** Agent and task nodes name their agent from here, by node uuid: their agent ids mean nothing in the organization. */
    readonly agentNamesByNodeUuid: Signal<ReadonlyMap<string, string>>;
    /** The canvas draws the nodes with these uuids highlighted, e.g. those of the agent the page points at. */
    readonly highlightedNodeUuids: Signal<ReadonlySet<string>>;
}

/** The example the canvas shows; `null` in the live editor and the version preview. */
export const FLOW_EDITOR_EXAMPLE = new InjectionToken<FlowEditorExample | null>('FLOW_EDITOR_EXAMPLE', {
    providedIn: 'root',
    factory: () => null,
});
