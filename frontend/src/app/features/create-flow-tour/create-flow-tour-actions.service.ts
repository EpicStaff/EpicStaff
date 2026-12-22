import { computed, effect, inject, Injectable, Injector, Signal, signal, untracked } from '@angular/core';

import { GuidedTourService } from '../../core/guided-tour/engine/guided-tour.service';
import { CREATE_FLOW_TOUR_KEY } from './create-flow-tour.definition';

/**
 * Registration bundle the flow editor hands to {@link CreateFlowTourActions.registerFlowEditor}. Each field is
 * optional: a component may register only what it owns. `registerFlowEditor` returns one teardown that reverses the
 * whole bundle, so the caller runs it once in its destroy phase.
 */
export interface CreateFlowEditorHandles {
    /** Closes the right-click node palette if it is open. */
    readonly closeContextMenu?: () => void;
    /**
     * Opens the context menu at the default position (centre of the visible canvas). Used by the tour's Back from
     * `open-node-settings` / `node-settings-fields` when the user needs the menu again.
     */
    readonly openContextMenuAtDefaultPosition?: () => void;
    /** Deletes the most recently created Python node (also removes its connections). */
    readonly removeLatestPythonNode?: () => void;
    /** Closes the side panel if open. */
    readonly closeNodeSettingsPanel?: () => void;
    /** Opens the settings panel for the latest Python node — used by Back from `connect-nodes`. */
    readonly openLatestPythonNodePanel?: () => void;
    /** Removes the connection between Start and the latest Python node, if one exists. */
    readonly removeConnectionStartToLatestPython?: () => void;
    readonly isContextMenuOpen?: Signal<boolean>;
    readonly isNodeSettingsPanelOpen?: Signal<boolean>;
    readonly hasPythonNode?: Signal<boolean>;
    readonly hasConnectionStartToLatestPython?: Signal<boolean>;
}

/**
 * Thin facade between the Create Flow tour and the places it has to reach into:
 *
 * - the Create New Flow dialog (close on Finish, drive the tour back on Cancel),
 * - the flow editor (close/open the context menu, add or remove the Python node, open/close its settings panel,
 *   remove the Start → Python connection — plus the signals the tour steps advance on).
 *
 * Signals and methods become no-ops/false when nothing is registered.
 */
@Injectable({ providedIn: 'root' })
export class CreateFlowTourActions {
    /**
     * True while the Create New Flow dialog's Name field holds a non-empty value. Read by the `create-flow-dialog`
     * step's Next gate so the button mirrors the dialog's own submit requirement — the sync `Validators.required`
     * is the only name rule; duplicate detection happens on submit and is surfaced inline, not via this gate.
     */
    readonly flowNameIsValid: Signal<boolean>;

    /** True while the right-click node palette is open on the canvas. False when nothing is registered. */
    readonly isContextMenuOpen: Signal<boolean>;
    /** True while the side node-settings panel is open. False when nothing is registered. */
    readonly isNodeSettingsPanelOpen: Signal<boolean>;
    /** True while the canvas holds at least one Python node. False when nothing is registered. */
    readonly hasPythonNode: Signal<boolean>;
    /** True while a Start → latest-Python connection exists. False when nothing is registered. */
    readonly hasConnectionStartToLatestPython: Signal<boolean>;

    /**
     * True while the Create Flow tour wants the node palette shown but non-selectable (the `explore-node-palette`
     * step: describe what is in the menu without letting a click create a node and skip the next step). The context
     * menu reads this and freezes its inner interactions while it is true. The engine's `interactive: false` shield
     * does not reliably catch clicks on items inside a CDK overlay pane (stacking context vs the in-pane shield), so
     * the block lives at the app surface too.
     */
    readonly paletteSelectionLocked: Signal<boolean>;

    /**
     * True while the Create Flow tour wants the node settings panel shown but non-interactive (the `node-settings-fields`
     * step and its four field-specific sub-steps: describe each area without letting the user edit or close the panel
     * and skip past the walkthrough). The shell reads this and freezes its inner interactions while it is true.
     */
    readonly panelSelectionLocked: Signal<boolean>;

    /**
     * True while the Create Flow tour wants the Python node undeletable (every step from `open-node-settings` through
     * `connect-nodes`). All of them assume the node exists: `anchor-appears` advances point at it, Back side effects
     * reopen its panel, and `connect-nodes` auto-advances on a Start → latest-Python connection. Three paths can take
     * the node away mid-tour and are all gated on this signal: Delete / Backspace on the selection, the per-node trash
     * chip, and Undo (which reverts the node's creation) — plus Redo for symmetry, since a user who just undid during
     * the tour can only do that from a stale history.
     */
    readonly nodeDeletionLocked: Signal<boolean>;

    /**
     * True while the Create Flow tour wants the editor-chrome action buttons (Domain, Keyboard shortcuts,
     * Extract to Subflow, Export & Import nodes, Add files, Flow settings) non-interactive — currently the
     * `connect-nodes` step only, so nothing a user could reach from the chrome navigates away from, closes or
     * mutates the state the step assumes (two nodes on the canvas waiting for a Start → Python connection).
     */
    readonly editorChromeLocked: Signal<boolean>;

    /**
     * True whenever the Create Flow tour is on the screen (any step). Gates toolbar undo/redo so the user cannot roll
     * the flow back to a state the current step does not account for. Keyboard undo/redo is already killed for the
     * whole tour by `KeymapService`; this is the click-path equivalent and lives on the facade rather than per-step so
     * no new step accidentally re-enables it.
     */
    readonly isActive: Signal<boolean>;

    private readonly paletteSelectionLockedSource = signal(false);
    private readonly panelSelectionLockedSource = signal(false);
    private readonly nodeDeletionLockedSource = signal(false);
    private readonly editorChromeLockedSource = signal(false);

    private readonly createFlowDialogCloser = signal<(() => void) | null>(null);
    private readonly createFlowDialogSubmitter = signal<(() => void) | null>(null);
    private readonly isSubmittingCreateFlow = signal(false);
    private readonly flowNameValue = signal<Signal<string> | null>(null);

    private readonly closeContextMenuHandler = signal<(() => void) | null>(null);
    private readonly openContextMenuHandler = signal<(() => void) | null>(null);
    private readonly removeLatestPythonNodeHandler = signal<(() => void) | null>(null);
    private readonly closeNodeSettingsPanelHandler = signal<(() => void) | null>(null);
    private readonly openLatestPythonNodePanelHandler = signal<(() => void) | null>(null);
    private readonly removeConnectionStartToLatestPythonHandler = signal<(() => void) | null>(null);
    private readonly isContextMenuOpenSource = signal<Signal<boolean> | null>(null);
    private readonly isNodeSettingsPanelOpenSource = signal<Signal<boolean> | null>(null);
    private readonly hasPythonNodeSource = signal<Signal<boolean> | null>(null);
    private readonly hasConnectionStartToLatestPythonSource = signal<Signal<boolean> | null>(null);

    private readonly injector = inject(Injector);
    /**
     * Holds `GuidedTourService` once it is safe to resolve — populated from a microtask scheduled in the constructor
     * so the lookup happens after this service's own instantiation finishes. Eagerly resolving in the constructor
     * triggers NG0200 (a circular dependency through the tour registry's instance-members initializer).
     *
     * Exposed as a signal so `isActive` and the effects below wire a reactive dependency the first time they run:
     * their first evaluation sees `null`, subscribes to this source, and re-runs once the microtask sets it.
     */
    private readonly guidedTourSource = signal<GuidedTourService | null>(null);

    /** Step hook (`onEnter`/`onLeave`) sets this to freeze/unfreeze the node palette for the orientation step. */
    setPaletteSelectionLocked(value: boolean): void {
        this.paletteSelectionLockedSource.set(value);
    }

    /** Step hook (`onEnter`/`onLeave`) sets this to freeze/unfreeze the node settings panel for the walkthrough steps. */
    setPanelSelectionLocked(value: boolean): void {
        this.panelSelectionLockedSource.set(value);
    }

    /** Step hook (`onEnter`/`onLeave`) sets this to freeze/unfreeze deletion of the Python node for the canvas-interaction steps. */
    setNodeDeletionLocked(value: boolean): void {
        this.nodeDeletionLockedSource.set(value);
    }

    /** Step hook (`onEnter`/`onLeave`) sets this to freeze/unfreeze the editor-chrome action buttons for the connect-nodes step. */
    setEditorChromeLocked(value: boolean): void {
        this.editorChromeLockedSource.set(value);
    }

    constructor() {
        // Defer the lookup past this constructor so `GuidedTourService` — which transitively instantiates the tour
        // registry that resolves `CreateFlowTourActions` — finds this instance already in the DI cache instead of
        // triggering NG0200. The microtask runs before any template read of `isActive`, and the signal set then
        // re-fires the computed/effects that subscribed to the initial `null`.
        queueMicrotask(() => {
            // `optional: true` only suppresses a missing top-level token — downstream failures (e.g. the service's
            // own `inject(TOUR_PROGRESS_STORE)` in tests that do not stand up the tour chain) still throw. Swallow
            // them so the facade stays in "no tour" mode instead of leaking into unrelated test suites.
            try {
                this.guidedTourSource.set(this.injector.get(GuidedTourService, null, { optional: true }));
            } catch {
                this.guidedTourSource.set(null);
            }
        });

        this.paletteSelectionLocked = this.paletteSelectionLockedSource.asReadonly();
        this.panelSelectionLocked = this.panelSelectionLockedSource.asReadonly();
        this.nodeDeletionLocked = this.nodeDeletionLockedSource.asReadonly();
        this.editorChromeLocked = this.editorChromeLockedSource.asReadonly();
        this.isActive = computed(() => this.guidedTourSource()?.activeTour()?.key === CREATE_FLOW_TOUR_KEY);
        this.flowNameIsValid = computed(() => (this.flowNameValue()?.() ?? '').trim().length > 0);
        this.isContextMenuOpen = computed(() => this.isContextMenuOpenSource()?.() ?? false);
        this.isNodeSettingsPanelOpen = computed(() => this.isNodeSettingsPanelOpenSource()?.() ?? false);
        this.hasPythonNode = computed(() => this.hasPythonNodeSource()?.() ?? false);
        this.hasConnectionStartToLatestPython = computed(
            () => this.hasConnectionStartToLatestPythonSource()?.() ?? false
        );

        effect(() => {
            const hasDialog = this.createFlowDialogCloser() !== null;
            if (hasDialog) return;
            if (untracked(() => this.isSubmittingCreateFlow())) return;
            const tour = this.guidedTourSource();
            if (!tour) return;
            if (untracked(() => tour.activeTour()?.key) !== CREATE_FLOW_TOUR_KEY) return;
            if (untracked(() => tour.activeStepId()) !== 'create-flow-dialog') return;
            tour.back();
        });

        // Auto-advance `connect-nodes` the moment a Start → latest-Python connection exists. The step points at the
        // canvas and tells the user to wire the two nodes — the connection itself is the advance signal, not a Next
        // press. Guard on the step id so a connection drawn outside this step does not jump the tour on.
        effect(() => {
            if (!this.hasConnectionStartToLatestPython()) return;
            const tour = this.guidedTourSource();
            if (!tour) return;
            if (untracked(() => tour.activeStepId()) !== 'connect-nodes') return;
            tour.next();
        });
    }

    /** Closes the Create New Flow dialog if it is open. No-op otherwise. */
    closeCreateFlowDialog(): void {
        this.createFlowDialogCloser()?.();
    }

    /**
     * Triggers the Create New Flow dialog's submit, same as a click on its Create button. No-op when the dialog is not
     * mounted. Used by the tour's Next button so pressing Next confirms the creation instead of only advancing the
     * tour past an open dialog.
     */
    submitCreateFlowDialog(): void {
        this.createFlowDialogSubmitter()?.();
    }

    /**
     * Called by the dialog right before it closes with a successful Create result. Suppresses the back-on-cancel
     * effect so the ensuing navigation to the editor is not treated as a cancel, and advances the tour straight to
     * the next step so the user sees the editor copy while the flow loads instead of lingering on "Name your flow".
     * Cleared on the next dialog registration.
     */
    notifyCreateFlowSubmitting(): void {
        this.isSubmittingCreateFlow.set(true);
        // The tour's `create-flow-dialog` step pins itself through a goto-to-self `advance`, so a Next press does not
        // move it on until the backend confirms — the dialog's success path drives the real advance here. Guard on
        // the step id so a race (e.g. the user closed the tour mid-flight) does not jump an unrelated step on.
        const tour = this.guidedTourSource();
        if (tour?.activeStepId() === 'create-flow-dialog') {
            tour.next();
        }
    }

    /**
     * Called from the Create New Flow dialog's constructor; the returned function must be called when the dialog
     * is destroyed. Only the most recent registration wins — the dialog is a singleton overlay, so overlap is not
     * expected.
     */
    registerCreateFlowDialog(close: () => void, submit: () => void): () => void {
        this.isSubmittingCreateFlow.set(false);
        this.createFlowDialogCloser.set(close);
        this.createFlowDialogSubmitter.set(submit);
        return () => {
            if (this.createFlowDialogCloser() === close) {
                this.createFlowDialogCloser.set(null);
            }
            if (this.createFlowDialogSubmitter() === submit) {
                this.createFlowDialogSubmitter.set(null);
            }
        };
    }

    /**
     * Called from the Create New Flow dialog's constructor to let the tour read the current Name field value while
     * the dialog is mounted. The returned function must be called when the dialog is destroyed. Only the most recent
     * registration wins — the dialog is a singleton overlay.
     */
    registerFlowNameValue(value: Signal<string>): () => void {
        this.flowNameValue.set(value);
        return () => {
            if (this.flowNameValue() === value) {
                this.flowNameValue.set(null);
            }
        };
    }

    /** Closes the context menu if it is open. No-op when no editor is registered or the menu is already closed. */
    closeContextMenu(): void {
        this.closeContextMenuHandler()?.();
    }

    /** Opens the context menu at the default canvas position (centre of the visible area). No-op when no editor is registered. */
    openContextMenuAtDefaultPosition(): void {
        this.openContextMenuHandler()?.();
    }

    /** Removes the most recently created Python node from the editor and cleans up its connections. */
    removeLatestPythonNode(): void {
        this.removeLatestPythonNodeHandler()?.();
    }

    /** Closes the node settings side panel if it is open. */
    closeNodeSettingsPanel(): void {
        this.closeNodeSettingsPanelHandler()?.();
    }

    /** Opens the settings panel for the latest Python node — restores the "panel open" state on Back. */
    openLatestPythonNodePanel(): void {
        this.openLatestPythonNodePanelHandler()?.();
    }

    /** Removes the Start → latest-Python connection if it exists. */
    removeConnectionStartToLatestPython(): void {
        this.removeConnectionStartToLatestPythonHandler()?.();
    }

    /**
     * Registers the handles the flow editor exposes to the tour, returning one teardown that reverses the whole
     * bundle. Each field is optional. Only the most recent registration wins — the editor is a singleton inside the
     * flow page.
     */
    registerFlowEditor(handles: CreateFlowEditorHandles): () => void {
        const teardowns: Array<() => void> = [];
        if (handles.closeContextMenu)
            teardowns.push(this.setHandle(this.closeContextMenuHandler, handles.closeContextMenu));
        if (handles.openContextMenuAtDefaultPosition)
            teardowns.push(this.setHandle(this.openContextMenuHandler, handles.openContextMenuAtDefaultPosition));
        if (handles.removeLatestPythonNode)
            teardowns.push(this.setHandle(this.removeLatestPythonNodeHandler, handles.removeLatestPythonNode));
        if (handles.closeNodeSettingsPanel)
            teardowns.push(this.setHandle(this.closeNodeSettingsPanelHandler, handles.closeNodeSettingsPanel));
        if (handles.openLatestPythonNodePanel)
            teardowns.push(this.setHandle(this.openLatestPythonNodePanelHandler, handles.openLatestPythonNodePanel));
        if (handles.removeConnectionStartToLatestPython)
            teardowns.push(
                this.setHandle(
                    this.removeConnectionStartToLatestPythonHandler,
                    handles.removeConnectionStartToLatestPython
                )
            );
        if (handles.isContextMenuOpen)
            teardowns.push(this.setHandle(this.isContextMenuOpenSource, handles.isContextMenuOpen));
        if (handles.isNodeSettingsPanelOpen)
            teardowns.push(this.setHandle(this.isNodeSettingsPanelOpenSource, handles.isNodeSettingsPanelOpen));
        if (handles.hasPythonNode) teardowns.push(this.setHandle(this.hasPythonNodeSource, handles.hasPythonNode));
        if (handles.hasConnectionStartToLatestPython)
            teardowns.push(
                this.setHandle(this.hasConnectionStartToLatestPythonSource, handles.hasConnectionStartToLatestPython)
            );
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
