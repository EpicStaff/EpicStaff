import { computed, Injectable, Signal, signal } from '@angular/core';

/**
 * Registration bundle the Agents page hands to {@link CreateCustomToolTourActions.register}. Each handle is optional:
 * a component registers only what it owns (the page reveals the Tools section, the explorer closes its menu, the
 * custom tool pane reports its form). `register` returns one teardown that reverses the whole bundle.
 */
export interface CreateCustomToolTourHandles {
    /** Shows and expands the Tools section of the Agents page explorer. */
    readonly revealToolsSection?: () => void;
    /** Closes the explorer's open "+" / ⋮ menu, if any. */
    readonly closeExplorerMenu?: () => void;
    /** The pane's Name value, only while the control is VALID (async uniqueness check passed). */
    readonly validName?: Signal<string | null>;
    /** How many Agent values the pane's tool has. */
    readonly agentValueCount?: Signal<number>;
}

/**
 * Thin facade between the Create Tool tour and the Agents page it walks through. The tour's steps are plain data; the
 * page's short-lived components register handles here, and every call is a no-op while nothing is registered.
 */
@Injectable({ providedIn: 'root' })
export class CreateCustomToolTourActions {
    private readonly revealToolsSectionHandler = signal<(() => void) | null>(null);
    private readonly closeExplorerMenuHandler = signal<(() => void) | null>(null);
    private readonly validName = signal<Signal<string | null> | null>(null);
    private readonly agentValueCount = signal<Signal<number> | null>(null);

    /** True while the pane's Name is non-empty and valid. Gates the `name` step's Next. */
    readonly hasName = computed(() => (this.validName()?.() ?? '').trim().length > 0);
    /** True while the tool has at least one Agent value. Lets the tour skip the "+" step when a row exists. */
    readonly hasAgentValue = computed(() => (this.agentValueCount()?.() ?? 0) > 0);

    revealToolsSection(): void {
        this.revealToolsSectionHandler()?.();
    }

    closeExplorerMenu(): void {
        this.closeExplorerMenuHandler()?.();
    }

    /**
     * Registers the handles the tour reads, returning one teardown that reverses the whole bundle. Only the most
     * recent registration for each handle wins — each owner is a singleton on the page.
     */
    register(handles: CreateCustomToolTourHandles): () => void {
        const teardowns: Array<() => void> = [];
        if (handles.revealToolsSection)
            teardowns.push(this.setHandle(this.revealToolsSectionHandler, handles.revealToolsSection));
        if (handles.closeExplorerMenu)
            teardowns.push(this.setHandle(this.closeExplorerMenuHandler, handles.closeExplorerMenu));
        if (handles.validName) teardowns.push(this.setHandle(this.validName, handles.validName));
        if (handles.agentValueCount) teardowns.push(this.setHandle(this.agentValueCount, handles.agentValueCount));
        return () => {
            for (const teardown of teardowns) {
                teardown();
            }
        };
    }

    private setHandle<T>(holder: { set(value: T | null): void; (): T | null }, value: T): () => void {
        holder.set(value);
        return () => {
            if (holder() === value) {
                holder.set(null);
            }
        };
    }
}
