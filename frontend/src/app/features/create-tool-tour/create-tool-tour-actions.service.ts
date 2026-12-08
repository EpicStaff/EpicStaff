import { computed, effect, inject, Injectable, Injector, Signal, signal, untracked } from '@angular/core';
import { Router } from '@angular/router';

import { GuidedTourService } from '../../core/guided-tour/engine/guided-tour.service';
import {
    NAME_MAX_LENGTH,
    PYTHON_IDENTIFIER_PATTERN,
} from '../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/parameters/tool-variable.model';
import { CREATE_TOOL_TOUR_KEY } from './create-tool-tour-anchors';

/** The URL of the Tools page's Custom tab — the destination the `open-tools` step forces to. */
const TOOLS_CUSTOM_TAB_URL = '/tools/custom';

/**
 * Tour steps inside the Create Custom Tool dialog. If the dialog closes (Cancel or the X) while the tour sits on one
 * of these, the tour steps back so the user is not stranded on a step whose spotlighted surface is gone. Mirrors
 * `confirmIndexingCloser` in the Create Knowledge tour.
 */
const IN_DIALOG_STEP_IDS: ReadonlySet<string> = new Set([
    'name',
    'description',
    'user-input-section',
    'add-user-input',
    'row-name',
    'row-type-open',
    'row-type-pick-object',
    'define-fields',
    'add-child-user-input',
    'child-row-name',
    'child-row-value',
    'breadcrumbs-overview',
    'drill-home',
    'row-description',
    'row-required',
    'agent-input-section',
    'mixed-section',
    'table-toggle',
    'json-editor',
    'python-editor',
    'save',
]);

/**
 * Registration bundle the Create Custom Tool dialog hands to {@link CreateCustomToolTourActions.register}. Each handle
 * is optional: a component may register only what it owns (the dialog owns most; the parameters-table-view owns the
 * breadcrumb-home click and the open-type-dropdown close). `register` returns one teardown that reverses the whole
 * bundle, so the caller runs it once in its destroy phase.
 */
export interface CreateCustomToolTourHandles {
    /** Closes the Create Custom Tool dialog if it is open. */
    readonly dialogCloser?: () => void;
    /** Count of user-input rows at the top level. */
    readonly userInputRowCount?: Signal<number>;
    /** The first user-input row's `name` field — null when there is no such row. */
    readonly firstUserInputRowName?: Signal<string | null>;
    /** Count of child rows under the first user-input row. */
    readonly firstChildUserInputRowCount?: Signal<number>;
    /** The first child row's `name` field — null when there is no such row. */
    readonly firstChildUserInputRowName?: Signal<string | null>;
    /** The first child row's `default_value` — null when there is no such row. */
    readonly firstChildUserInputRowDefaultValue?: Signal<string | null>;
    /** The dialog's Name field value, only when the control is VALID (async uniqueness check passed). */
    readonly nameValue?: Signal<string | null>;
    /** The dialog's Description field value. */
    readonly descriptionValue?: Signal<string | null>;
    /** Flips the Parameters section between Table and JSON modes. */
    readonly parametersTableModeSetter?: (on: boolean) => void;
    /** Un-drills the parameters-table-view to the top level (clicks the breadcrumb home crumb). */
    readonly backToTopLevel?: () => void;
    /** Closes the currently open Type dropdown on a user-input row, if any is open. No-op otherwise. */
    readonly closeOpenTypeDropdown?: () => void;
}

/**
 * Thin facade between the Create Tool tour and the two places it has to reach into:
 *
 * - the Create Custom Tool dialog (to close it on Finish, and to drive the tour back when the dialog is closed
 *   while the tour sits on an in-dialog step),
 * - the parameters-table-view (to read the user-input row count, drill state, and to drive un-drill / dropdown-close
 *   actions the tour's Back handlers need).
 *
 * The signal registration pattern lets the tour read dialog-local state (which lives in short-lived components)
 * without the dialog having to know about the tour engine. Same shape as `CreateKnowledgeTourActions`.
 */
@Injectable({ providedIn: 'root' })
export class CreateCustomToolTourActions {
    /** True while the user-input section has at least one row. Read by the add-user-input step's advance. */
    readonly hasFirstUserInputRow: Signal<boolean>;
    /** True while the dialog's Name field holds a non-empty value. Read by the `name` step Next gate. */
    readonly hasName: Signal<boolean>;
    /** True while the dialog's Description field holds a non-empty value. Read by the `description` step Next gate. */
    readonly hasDescription: Signal<boolean>;
    /**
     * True while the first user-input row's `name` is a valid Python identifier within length limits. Read by the
     * `row-name` step Next gate — an invalid name must not let the tour advance, because the dialog itself would
     * refuse the row on save.
     */
    readonly firstUserInputRowNameIsValid: Signal<boolean>;
    /** True while the first user-input row has at least one nested child row. Read by `add-child-user-input`'s next. */
    readonly hasFirstChildUserInputRow: Signal<boolean>;
    /**
     * True while the first child row's `name` is a valid Python identifier within length limits. Read by the
     * `child-row-name` step Next gate.
     */
    readonly firstChildUserInputRowNameIsValid: Signal<boolean>;
    /**
     * True while the first child row's `default_value` holds a non-empty string. Read by the `child-row-value`
     * step Next gate — the tour asks for a concrete value to make the nested structure feel real.
     */
    readonly firstChildUserInputRowDefaultValueHasValue: Signal<boolean>;

    private readonly userInputRowCount = signal<Signal<number> | null>(null);
    private readonly firstUserInputRowName = signal<Signal<string | null> | null>(null);
    private readonly firstChildUserInputRowCount = signal<Signal<number> | null>(null);
    private readonly firstChildUserInputRowName = signal<Signal<string | null> | null>(null);
    private readonly firstChildUserInputRowDefaultValue = signal<Signal<string | null> | null>(null);
    private readonly nameValue = signal<Signal<string | null> | null>(null);
    private readonly descriptionValue = signal<Signal<string | null> | null>(null);
    private readonly createToolDialogCloser = signal<(() => void) | null>(null);
    private readonly parametersTableModeSetter = signal<((on: boolean) => void) | null>(null);
    private readonly backToTopLevelHandler = signal<(() => void) | null>(null);
    private readonly closeOpenTypeDropdownHandler = signal<(() => void) | null>(null);

    private readonly router = inject(Router);

    constructor() {
        this.hasFirstUserInputRow = computed(() => (this.userInputRowCount()?.() ?? 0) > 0);
        this.hasName = computed(() => (this.nameValue()?.() ?? '').trim().length > 0);
        this.hasDescription = computed(() => (this.descriptionValue()?.() ?? '').trim().length > 0);
        this.firstUserInputRowNameIsValid = computed(() => {
            const raw = this.firstUserInputRowName()?.() ?? '';
            if (!raw.trim()) return false;
            if (raw.length > NAME_MAX_LENGTH) return false;
            return PYTHON_IDENTIFIER_PATTERN.test(raw);
        });
        this.hasFirstChildUserInputRow = computed(() => (this.firstChildUserInputRowCount()?.() ?? 0) > 0);
        this.firstChildUserInputRowNameIsValid = computed(() => {
            const raw = this.firstChildUserInputRowName()?.() ?? '';
            if (!raw.trim()) return false;
            if (raw.length > NAME_MAX_LENGTH) return false;
            return PYTHON_IDENTIFIER_PATTERN.test(raw);
        });
        this.firstChildUserInputRowDefaultValueHasValue = computed(() => {
            const raw = this.firstChildUserInputRowDefaultValue()?.() ?? '';
            return raw.trim().length > 0;
        });

        // GuidedTourService depends on the tour definitions, which inject this facade — resolving it eagerly in the
        // constructor would form a circular DI edge. Resolve it lazily once, on first signal read.
        const injector = inject(Injector);
        let guidedTour: GuidedTourService | null = null;
        const getTour = () => (guidedTour ??= injector.get(GuidedTourService));

        // Cancel (or the dialog's X) closes the Create Custom Tool dialog without moving the tour, which would strand
        // the user on a step whose spotlighted dialog is gone. This effect re-runs only when `createToolDialogCloser`
        // changes (the only tracked read); on the clearing transition, if the tour sits on an in-dialog step, step back.
        effect(() => {
            const hasDialog = this.createToolDialogCloser() !== null;
            if (hasDialog) return;
            if (untracked(() => getTour().activeTour()?.key) !== CREATE_TOOL_TOUR_KEY) return;
            const stepId = untracked(() => getTour().activeStepId());
            if (stepId && IN_DIALOG_STEP_IDS.has(stepId)) {
                getTour().back();
            }
        });
    }

    /** Closes the Create Custom Tool dialog if it is open. No-op otherwise. */
    closeCreateToolDialog(): void {
        this.createToolDialogCloser()?.();
    }

    /** Switches the Parameters section between Table and JSON modes. No-op when the dialog is not mounted. */
    setParametersTableMode(on: boolean): void {
        this.parametersTableModeSetter()?.(on);
    }

    /**
     * Un-drills the parameters-table-view back to the top level. Used by the drilled steps' Back handlers: going back
     * one drilled step at a time is blocked by `add-child-user-input`'s anchor-appears advance (an existing child row
     * would make it auto-advance forward again), so Back from the earliest drilled steps simply un-drills.
     *
     * Logs a dev warning when the parameters-table-view is not registered (e.g. dialog not mounted) — the back handler
     * still fires and the tour continues, but the view the user sees will not have changed.
     */
    backToTopLevel(): void {
        const handler = this.backToTopLevelHandler();
        if (!handler) {
            console.warn(
                '[CreateCustomToolTourActions] backToTopLevel called while no parameters-table-view is registered.'
            );
            return;
        }
        handler();
    }

    /**
     * Closes the currently open Type dropdown on a user-input row, if any is open. The dropdown's transparent backdrop
     * is a CDK overlay whose click handler calls the select's close(); routing the close through the registered handler
     * keeps the DOM query in feature code instead of leaking it into the tour definition.
     */
    closeOpenTypeDropdown(): void {
        this.closeOpenTypeDropdownHandler()?.();
    }

    /**
     * Forces navigation to the Tools page's Custom tab. The `open-tools` step's Next button calls this because
     * `/tools` redirects to the last visited tab (which may be `/tools/mcp`), and the step's `arriveAt` advance
     * matches the URL exactly. Without this, a user whose last tab was MCP would see the tour stuck on `open-tools`.
     */
    openToolsCustomTab(): void {
        void this.router.navigateByUrl(TOOLS_CUSTOM_TAB_URL);
    }

    // --- Registration surface — package-internal. ----------------------------------------------------

    /**
     * Registers the handles the tour reads during the Create Custom Tool dialog's lifetime, returning one teardown
     * that reverses the whole bundle. Each field is optional so partial registrations (e.g. parameters-table-view
     * contributing just its view-local handlers) work the same way as the dialog's full bundle. Only the most recent
     * registration for each handle wins — the dialog and the parameters-table-view are singletons under it.
     */
    register(handles: CreateCustomToolTourHandles): () => void {
        const teardowns: Array<() => void> = [];
        if (handles.dialogCloser) teardowns.push(this.setHandle(this.createToolDialogCloser, handles.dialogCloser));
        if (handles.userInputRowCount)
            teardowns.push(this.setHandle(this.userInputRowCount, handles.userInputRowCount));
        if (handles.firstUserInputRowName)
            teardowns.push(this.setHandle(this.firstUserInputRowName, handles.firstUserInputRowName));
        if (handles.firstChildUserInputRowCount)
            teardowns.push(this.setHandle(this.firstChildUserInputRowCount, handles.firstChildUserInputRowCount));
        if (handles.firstChildUserInputRowName)
            teardowns.push(this.setHandle(this.firstChildUserInputRowName, handles.firstChildUserInputRowName));
        if (handles.firstChildUserInputRowDefaultValue)
            teardowns.push(
                this.setHandle(this.firstChildUserInputRowDefaultValue, handles.firstChildUserInputRowDefaultValue)
            );
        if (handles.nameValue) teardowns.push(this.setHandle(this.nameValue, handles.nameValue));
        if (handles.descriptionValue) teardowns.push(this.setHandle(this.descriptionValue, handles.descriptionValue));
        if (handles.parametersTableModeSetter)
            teardowns.push(this.setHandle(this.parametersTableModeSetter, handles.parametersTableModeSetter));
        if (handles.backToTopLevel) teardowns.push(this.setHandle(this.backToTopLevelHandler, handles.backToTopLevel));
        if (handles.closeOpenTypeDropdown)
            teardowns.push(this.setHandle(this.closeOpenTypeDropdownHandler, handles.closeOpenTypeDropdown));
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
