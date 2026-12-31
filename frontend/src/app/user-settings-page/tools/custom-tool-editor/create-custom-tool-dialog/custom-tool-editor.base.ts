import { HttpErrorResponse } from '@angular/common/http';
import { computed, DestroyRef, Directive, effect, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    AbstractControl,
    AsyncValidatorFn,
    NonNullableFormBuilder,
    ValidationErrors,
    Validators,
} from '@angular/forms';
import { ConfirmationDialogService, ExecutionTimeoutFormField, JsonError, SelectItem } from '@shared/components';
import { executionTimeoutMinimumRule } from '@shared/form-validators';
import {
    ActionCode,
    CreatePythonCodeToolPayload,
    GetPythonCodeToolRequest,
    ResourceCode,
    toSecretIds,
    toSecretNames,
} from '@shared/models';
import { ExecutionTimeoutLimitsStorageService, SecretsStorageService } from '@shared/services';
import {
    canOnEntity,
    codeSuggestionKeyLabel,
    extractHttpErrorMessage,
    isClientError,
    isSecretCodeLocked,
    SECRET_CODE_COPY_NEEDS_USE_MESSAGE,
    SECRET_CODE_NEEDS_USE_MESSAGE,
    showCopyWarnings,
} from '@shared/utils';
import type { editor as MonacoEditor } from 'monaco-editor';
import { EMPTY, Observable, of, timer } from 'rxjs';
import { catchError, finalize, map, switchMap, tap } from 'rxjs/operators';

import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';
import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { ToolSaveOutcome } from '../../../../features/tools/models/tool-save-outcome.model';
import { CustomToolsService } from '../../../../features/tools/services/custom-tools/custom-tools.service';
import { ToolsEventsService } from '../../../../features/tools/services/tools-events.service';
import { BUILDING_STATUSES, Venv } from '../../../../features/virtual-environments/models/venv.model';
import { VenvsApiService } from '../../../../features/virtual-environments/services/venvs-api.service';
import { confirmBuildingVenv } from '../../../../features/virtual-environments/utils/confirm-building-venv';
import { toVenvSelectItems } from '../../../../features/virtual-environments/utils/venv-select-items';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import {
    brokenConnectionsOf,
    BrokenToolConnections,
    buildBrokenConnectionsDialog,
} from './broken-connections-dialog.util';
import {
    DrillStep,
    ParametersTableViewComponent,
} from './components/parameters-table-view/parameters-table-view.component';
import { toCreatePayload } from './models/create-custom-tool-form.model';
import { parseToolVariablesJson, serializeVariables, ToolVariable } from './parameters';
import {
    isToolJsonSchemaValid,
    objectDefaultDataMarkers,
    TOOL_VARIABLES_JSON_SCHEMA,
} from './schema/tool-variables-schema';

export enum ActiveEditor {
    None = 'none',
    Python = 'python',
    Json = 'json',
}

/** `fork` is the built-in path: a POST that leaves the immutable original alone. */
export type SaveAction = 'create' | 'update' | 'fork';

/** A fork is announced by {@link CustomToolEditorBase.adoptForkedCopy} instead, which names the copy. */
const SAVE_SUCCESS_MESSAGES: Record<Exclude<SaveAction, 'fork'>, string> = {
    create: 'Custom tool created successfully!',
    update: 'Custom tool updated successfully!',
};

const SAVE_FAILURE_MESSAGES: Record<SaveAction, string> = {
    create: 'Failed to create custom tool. Please try again.',
    update: 'Failed to update custom tool. Please try again.',
    fork: 'Failed to save your copy of this built-in tool. Please try again.',
};

const DEFAULT_PYTHON_CODE = `# Replace this comment with your implementation.
#
# Logic     : <how it should work - algorithm steps, external services/APIs it calls>
# Inputs    : defined via this dialog's Parameters fields
# Output    : <what the return value should contain>
# Library   : list any pip packages this code needs in the Library field
# Secrets   : declare secrets in the Secrets field, then read them via get_secret('name')
#
# Required signature:
#   def main(<parameters matching this tool's Parameters>) -> ...:
#       ...
#       return ...  # value returned to the agent that called this tool
`;

/** Explains why the built-in header button offers "Create Editable Copy" instead of editing in place. */
const BUILT_IN_SAVE_TOOLTIP =
    'Built-in tools are read-only. Create an editable copy to make changes; the original stays untouched.';

const VARIABLES_SCHEMA_TOOLTIP =
    'Variables must be a JSON array. Each item defines one parameter: name, type, description, input_type, required, and default_value. input_type can be agent_input (agent supplies it), user_input (configured value, hidden from the agent; it may be left empty and set per surface connection), or mixed (agent may override configured/default value).';

/** The user's last Parameters mode (table or JSON), stored as 'true' (table) or 'false' (JSON). */
const PARAMETERS_TABLE_MODE_STORAGE_KEY = 'tools:parametersTableMode';

function readParametersTableModeFromStorage(): boolean {
    try {
        return localStorage.getItem(PARAMETERS_TABLE_MODE_STORAGE_KEY) !== 'false';
    } catch {
        return true;
    }
}

function writeParametersTableModeToStorage(enabled: boolean): void {
    try {
        localStorage.setItem(PARAMETERS_TABLE_MODE_STORAGE_KEY, String(enabled));
    } catch {
        /* ignore storage errors (e.g. private mode / quota) */
    }
}

let nextDialogId = 0;

/**
 * Form state, validation and saving of a Python code tool, shared by the Create/Edit Custom Tool dialog and the
 * Agents page tool pane. Subclasses add the layout (template) and what happens around a save.
 */
@Directive()
export abstract class CustomToolEditorBase {
    protected readonly fb = inject(NonNullableFormBuilder);
    protected readonly destroyRef = inject(DestroyRef);
    protected readonly customToolsService = inject(CustomToolsService);
    protected readonly toast = inject(ToastService);
    protected readonly confirmDialog = inject(ConfirmationDialogService);
    protected readonly toolsEvents = inject(ToolsEventsService);
    private readonly secretsStorageService = inject(SecretsStorageService);
    protected readonly permissionsService = inject(PermissionsService);
    private readonly venvsApiService = inject(VenvsApiService);
    private readonly executionTimeoutLimits = inject(ExecutionTimeoutLimitsStorageService);
    private readonly isMac = inject(PLATFORM_IS_MAC);

    /** Rebound to the forked copy once a built-in tool is saved, so later saves update that copy. */
    public readonly selectedTool = signal<GetPythonCodeToolRequest | null>(this.initialTool());
    public readonly isEditMode = computed(() => this.selectedTool() !== null);
    public readonly isBuiltIn = computed(() => this.selectedTool()?.built_in === true);

    private readonly baseJsonEditorOptions: MonacoEditor.IStandaloneEditorConstructionOptions = {
        theme: 'vs-dark',
        language: 'json',
        automaticLayout: true,
        minimap: { enabled: false },
        scrollBeyondLastLine: false,
        wordWrap: 'on',
        wrappingIndent: 'indent',
        wordWrapBreakAfterCharacters: ',',
        wordWrapBreakBeforeCharacters: '}]',
        formatOnPaste: true,
        formatOnType: true,
        tabSize: 2,
    };

    public readonly jsonEditorOptions = computed<MonacoEditor.IStandaloneEditorConstructionOptions>(() => ({
        ...this.baseJsonEditorOptions,
        readOnly: this.areVariablesReadOnly(),
    }));

    public readonly form = this.fb.group({
        name: this.fb.control(this.selectedTool()?.name ?? '', {
            validators: [Validators.required],
            asyncValidators: [this.uniqueNameValidator()],
        }),
        description: this.fb.control({ value: this.selectedTool()?.description ?? '', disabled: this.isBuiltIn() }, [
            Validators.required,
        ]),
        pythonCode: this.fb.control(this.selectedTool()?.python_code?.code ?? DEFAULT_PYTHON_CODE, [
            Validators.required,
        ]),
        variablesJson: this.fb.control(this.initialVariablesJson(), [Validators.required]),
        venvId: this.fb.control<number | null>(this.selectedTool()?.python_code?.venv_id ?? null),
    });

    public readonly ActiveEditor = ActiveEditor;
    public readonly variablesSchemaTooltip = VARIABLES_SCHEMA_TOOLTIP;
    public readonly builtInSaveTooltip = BUILT_IN_SAVE_TOOLTIP;
    protected readonly secretCodeLockedMessage = SECRET_CODE_NEEDS_USE_MESSAGE;
    /** Ties the copy button to its blocked reason for keyboard and screen-reader users, who never see the tooltip. */
    protected readonly copyBlockedReasonId = `custom-tool-dialog-${nextDialogId++}-copy-blocked`;

    private readonly parametersTableView = viewChild(ParametersTableViewComponent);

    public readonly tableVariables = signal<ToolVariable[]>([]);
    public readonly tableDrillStack = signal<DrillStep[]>([]);
    /**
     * Saving changes the tool: a new one needs Create on tools, an edited one Edit on it. The secrets picker follows:
     * it offers only the secrets the user may use, and the backend keeps the hidden ones whatever is sent.
     */
    public readonly canSaveTool = computed(() => {
        const tool = this.selectedTool();
        return tool
            ? canOnEntity(tool, ActionCode.Update, this.permissionsService, ResourceCode.Tools)
            : this.permissionsService.can(ResourceCode.Tools, ActionCode.Create);
    });
    public readonly secretsTooltip = computed(() =>
        this.canSaveTool()
            ? `Secrets this tool's code can access at runtime — create and manage secrets under Settings → Secrets. Press ${codeSuggestionKeyLabel(this.isMac)} in the code editor to insert get_secret('name').`
            : "Secrets already assigned to this tool's code. You don't have permission to change which secrets are selected."
    );
    /** Decided on the saved tool: the backend checks the secrets its code reads now, not the ones picked here. */
    protected readonly isSecretCodeLocked = computed(() =>
        isSecretCodeLocked(
            (this.selectedTool()?.python_code?.secrets ?? []).map((secret) => secret.id),
            (secretId) => this.secretsStorageService.canUseSecret(secretId)
        )
    );
    /** Nothing in the form can be edited: a built-in tool, or a user who may not save it (see `canSave`). */
    protected readonly isReadOnly = computed(() => this.isBuiltIn() || !this.canSave());
    /** The code, its venv and the tool's variables (the values the code runs with) share one lock. */
    protected readonly isCodeReadOnly = computed(() => this.isReadOnly() || this.isSecretCodeLocked());
    /**
     * Why the user may not change what the tool runs because of the file access it runs with (its code, entrypoint,
     * venv and global kwargs), or null when they may. Only the tool's detail says it, so it is loaded on edit.
     */
    protected readonly codeEditLockedReason = signal<string | null>(null);
    /** Any edited tool that is not built-in may be locked; until its detail answers, it is treated as locked. */
    private readonly isEditLockLoading = signal(this.isEditMode() && !this.isBuiltIn());
    /**
     * The file access lock on the code covers the code and its venv, not the variables: those change nothing the code
     * runs. Any edited tool may run with file access (its surfaces grant it), so each one waits for its detail here.
     */
    protected readonly isCodeAndVenvReadOnly = computed(
        () => this.isCodeReadOnly() || this.isEditLockLoading() || this.codeEditLockedReason() !== null
    );
    /**
     * Why the user may not change what the model is told about the tool (its name, description and variables) because
     * of the file access a node that allows it runs with, or null when they may. Only the tool's detail says it.
     */
    protected readonly modelFacingFieldsLockedReason = signal<string | null>(null);
    protected readonly areModelFacingFieldsReadOnly = computed(
        () => this.isEditLockLoading() || this.modelFacingFieldsLockedReason() !== null
    );
    protected readonly areVariablesReadOnly = computed(
        () => this.isCodeReadOnly() || this.areModelFacingFieldsReadOnly()
    );
    /** Either lock's reason, shown once: the model-facing one first, as it covers the fields above the code. */
    protected readonly lockedReason = computed(
        () => this.modelFacingFieldsLockedReason() ?? this.codeEditLockedReason()
    );
    protected readonly copyBlockedReason = computed(() =>
        this.isSecretCodeLocked() ? SECRET_CODE_COPY_NEEDS_USE_MESSAGE : null
    );
    public readonly selectedSecretIds = signal<number[]>(toSecretIds(this.selectedTool()?.python_code?.secrets));
    private readonly selectedSecretNames = signal<string[]>(toSecretNames(this.selectedTool()?.python_code?.secrets));
    public readonly secretNames = computed(() =>
        this.canSaveTool()
            ? [
                  ...this.secretsStorageService.namesForIds(this.selectedSecretIds()),
                  ...hiddenSecretNamesOf(this.selectedTool()),
              ]
            : this.selectedSecretNames()
    );

    public readonly venvs = signal<Venv[]>([]);
    public readonly loadingVenvs = signal<boolean>(false);
    /** Reloaded when the picker opens: a build that finished since the dialog was opened
     *  must not still be shown as running. */
    public onVenvDropdownOpened(): void {
        this.loadVenvs();
    }

    public onVenvChanged(value: unknown): void {
        const venv = this.venvs().find((item) => item.id === value);
        if (!venv || !BUILDING_STATUSES.has(venv.status)) {
            this.acceptedVenvId = (value as number | null) ?? null;
            this.afterVenvAccepted();
            return;
        }
        confirmBuildingVenv(this.confirmDialog, venv.name)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((confirmed) => {
                // The picker has written the value already, so declining puts the previous
                // one back rather than preventing anything.
                if (confirmed) {
                    this.acceptedVenvId = venv.id;
                    this.afterVenvAccepted();
                } else this.form.controls.venvId.setValue(this.acceptedVenvId);
            });
    }

    private loadVenvs(): void {
        this.loadingVenvs.set(true);
        this.venvsApiService
            .getVenvs()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (list) => {
                    this.venvs.set(list);
                    this.loadingVenvs.set(false);
                },
                error: () => this.loadingVenvs.set(false),
            });
    }

    public readonly venvItems = computed<SelectItem[]>(() => [
        // Outside the groups, so it stays the first row rather than sinking under a heading.
        { name: 'No virtual environment', value: null },
        ...toVenvSelectItems(this.venvs()),
    ]);

    /** The venv the user last settled on, to go back to when a warning is declined. */
    private acceptedVenvId: number | null = this.selectedTool()?.python_code?.venv_id ?? null;

    public readonly activeEditor = signal<ActiveEditor>(ActiveEditor.Python);
    public readonly pythonSectionExpanded = signal(false);
    public readonly descriptionExpanded = signal(true);
    /** A new tool always starts in table mode; an existing one opens in the mode the user last picked. */
    public readonly parametersTableMode = signal(this.isEditMode() ? readParametersTableModeFromStorage() : true);
    public readonly parametersSwitchOn = signal(this.parametersTableMode());
    public readonly jsonSectionExpanded = signal(!this.parametersTableMode());
    public readonly isJsonValid = signal(true);
    public readonly jsonIssues = signal<JsonError[]>([]);
    public readonly lastValidJson = signal('');
    public readonly toolVariablesSchema = TOOL_VARIABLES_JSON_SCHEMA;
    public readonly objectDefaultMarkers = objectDefaultDataMarkers;
    public readonly pythonHasError = signal(false);
    public readonly isSaving = signal(false);
    public readonly isCopying = signal(false);
    /** What the server said when it refused a save or a copy; shown in the banner under the header. */
    public readonly errorMessage = signal<string | null>(null);
    /**
     * The code's execution timeout, once the limits it is shown and checked against are loaded. Null until then (or
     * when they cannot be loaded): the field is not shown, and a save sends the stored timeout back, or none for a
     * new tool, which then gets the backend default.
     */
    protected readonly executionTimeout = signal<ExecutionTimeoutFormField | null>(null);
    private tableImportWasInvalid = false;

    /** The snapshot the editor started from (or last saved); `isDirty` compares the live state against it. */
    protected readonly initialSnapshot = signal('');
    /** Bumped on every form value change, so `isDirty` re-reads the non-signal form state. */
    private readonly formChangeTick = signal(0);
    /** Whether anything differs from the loaded (or last saved) tool. */
    public readonly isDirty = computed(() => {
        this.formChangeTick();
        return this.computeSnapshot() !== this.initialSnapshot();
    });

    private monacoJsonEditor: MonacoEditor.IStandaloneCodeEditor | null = null;

    constructor() {
        // The code lock is judged on each secret's own Use, so the secrets must be known.
        this.secretsStorageService
            .getSecrets()
            .pipe(takeUntilDestroyed())
            .subscribe({ error: () => {} });

        effect(() => {
            const active = this.activeEditor();
            if (active === ActiveEditor.Json) {
                queueMicrotask(() => this.monacoJsonEditor?.layout());
            }
        });

        effect(() => {
            const control = this.form.controls.description;
            if (this.isReadOnly()) {
                control.disable({ emitEvent: false });
            } else {
                control.enable({ emitEvent: false });
            }
        });

        this.loadVenvs();
        this.loadEditLocks();

        const parsedDefault = parseToolVariablesJson(this.form.controls.variablesJson.value);
        this.tableVariables.set(parsedDefault.valid ? parsedDefault.variables : []);

        this.initialSnapshot.set(this.computeSnapshot());
        const initialJson = this.form.controls.variablesJson.value;
        if (isToolJsonSchemaValid(initialJson)) {
            this.lastValidJson.set(initialJson);
        }

        this.loadExecutionTimeout();

        this.form.valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.formChangeTick.update((tick) => tick + 1));
        effect((onCleanup) => {
            const subscription = this.executionTimeout()?.control.valueChanges.subscribe(() =>
                this.formChangeTick.update((tick) => tick + 1)
            );
            onCleanup(() => subscription?.unsubscribe());
        });
    }

    public toggleEditor(target: ActiveEditor.Python | ActiveEditor.Json): void {
        const next = this.activeEditor() === target ? ActiveEditor.None : target;
        this.activeEditor.set(next);
        if (next === ActiveEditor.Python) {
            this.pythonSectionExpanded.set(false);
        }
        if (next === ActiveEditor.Json) {
            this.jsonSectionExpanded.set(false);
        }
    }

    public isEditorActive(target: ActiveEditor.Python | ActiveEditor.Json): boolean {
        return this.activeEditor() === target;
    }

    public togglePythonSection(): void {
        const expanded = !this.pythonSectionExpanded();
        this.pythonSectionExpanded.set(expanded);
        if (expanded && this.activeEditor() === ActiveEditor.Python) {
            this.activeEditor.set(ActiveEditor.None);
        }
    }

    public toggleJsonSection(): void {
        const expanded = !this.jsonSectionExpanded();
        this.jsonSectionExpanded.set(expanded);
        if (expanded && this.activeEditor() === ActiveEditor.Json) {
            this.activeEditor.set(ActiveEditor.None);
        }
    }

    public setParametersTableMode(enabled: boolean): void {
        this.parametersSwitchOn.set(enabled);

        if (this.parametersTableMode() === enabled) {
            return;
        }

        if (enabled) {
            const value = this.form.controls.variablesJson.value;
            if (!isToolJsonSchemaValid(value)) {
                this.confirmDialog
                    .confirm({
                        title: 'Invalid Code Detected',
                        message: 'The code contains errors and cannot be validated.',
                        caution:
                            'If you switch to table mode now, your <strong>progress will be lost</strong> and the <strong>table will be empty</strong>.',
                        confirmText: 'Stay and Fix',
                        cancelText: 'Switch anyway',
                        type: 'warning',
                    })
                    .pipe(takeUntilDestroyed(this.destroyRef))
                    .subscribe((result) => {
                        if (result === false) {
                            this.applyEnableTableMode([]);
                            this.tableImportWasInvalid = true;
                            return;
                        }
                        this.revertParametersSwitch();
                    });
                return;
            }

            this.applyEnableTableMode(parseToolVariablesJson(value).variables);
            this.tableImportWasInvalid = false;
            return;
        }

        const tableView = this.parametersTableView();
        if (tableView && !this.areVariablesReadOnly() && !tableView.isValid()) {
            tableView.validate();
            this.confirmDialog
                .confirm({
                    title: 'Incomplete Fields',
                    message: 'Some fields have errors and cannot be fully represented in JSON.',
                    caution: 'If you switch to JSON now, incomplete fields may be <strong>dropped</strong>.',
                    confirmText: 'Stay and Fix',
                    cancelText: 'Switch anyway',
                    type: 'warning',
                })
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((result) => {
                    if (result === false) {
                        this.applyDisableTableMode();
                        return;
                    }
                    this.revertParametersSwitch();
                });
            return;
        }

        this.applyDisableTableMode();
    }

    private revertParametersSwitch(): void {
        this.parametersSwitchOn.set(this.parametersTableMode());
    }

    private applyDisableTableMode(): void {
        writeParametersTableModeToStorage(false);
        this.parametersTableMode.set(false);
        this.parametersSwitchOn.set(false);
        if (!this.areVariablesReadOnly()) {
            this.form.controls.variablesJson.setValue(
                JSON.stringify(serializeVariables(this.tableVariables()), null, 2)
            );
            this.form.controls.variablesJson.markAsDirty();
        }
        this.isJsonValid.set(true);
        this.tableImportWasInvalid = false;
        this.jsonSectionExpanded.set(true);
        const serialized = this.form.controls.variablesJson.value;
        if (isToolJsonSchemaValid(serialized)) {
            this.lastValidJson.set(serialized);
        }
    }

    private applyEnableTableMode(variables: ToolVariable[]): void {
        writeParametersTableModeToStorage(true);
        this.tableVariables.set(variables);
        this.parametersTableMode.set(true);
        this.parametersSwitchOn.set(true);
        this.jsonSectionExpanded.set(false);
        this.jsonIssues.set([]);
        if (this.activeEditor() === ActiveEditor.Json) {
            this.activeEditor.set(ActiveEditor.Python);
        }
    }

    public copyPythonCode(): void {
        this.copyToClipboard(this.form.controls.pythonCode.value, 'Python code copied');
    }

    public copyJsonConfiguration(): void {
        this.copyToClipboard(this.form.controls.variablesJson.value, 'JSON configuration copied');
    }

    public onJsonChange(json: string): void {
        this.form.controls.variablesJson.setValue(json);
        this.form.controls.variablesJson.markAsDirty();
        if (isToolJsonSchemaValid(json)) {
            this.lastValidJson.set(json);
        }
    }

    public onJsonValidationChange(isValid: boolean): void {
        this.isJsonValid.set(isValid);
    }

    public onJsonErrorsChange(errors: JsonError[]): void {
        this.jsonIssues.set(errors);
    }

    public revertToLastValidJson(): void {
        const snapshot = this.lastValidJson();
        if (!snapshot) {
            return;
        }
        this.form.controls.variablesJson.setValue(snapshot);
        this.form.controls.variablesJson.markAsDirty();
        this.jsonIssues.set([]);
        this.isJsonValid.set(true);
    }

    public onJsonEditorReady(editor: MonacoEditor.IStandaloneCodeEditor): void {
        this.monacoJsonEditor = editor;
    }

    public onPythonCodeChange(code: string): void {
        this.form.controls.pythonCode.setValue(code);
        this.form.controls.pythonCode.markAsDirty();
    }

    public onPythonErrorChange(hasError: boolean): void {
        this.pythonHasError.set(hasError);
    }

    public onVariablesChange(vars: ToolVariable[]): void {
        this.tableVariables.set(vars);
        this.form.controls.variablesJson.markAsDirty();
    }

    public onDrillStackChange(stack: DrillStep[]): void {
        this.tableDrillStack.set(stack);
    }

    public onSecretsChange(values: number[]): void {
        this.selectedSecretIds.set(values);
    }

    public closeEditorPane(): void {
        this.activeEditor.set(ActiveEditor.None);
    }

    public makeCopy(): void {
        const original = this.selectedTool();
        if (!original || this.isCopying() || this.copyBlockedReason()) {
            return;
        }

        this.isCopying.set(true);
        this.errorMessage.set(null);
        this.customToolsService
            .copyPythonCodeTool(original.id)
            .pipe(
                tap((created) => {
                    this.toolsEvents.emitCustomToolCreated(created);
                    this.toast.success(`Tool copied as "${created.name}"`);
                    showCopyWarnings(this.toast, created.warnings);
                    this.afterCopied(created);
                }),
                catchError((err: HttpErrorResponse) => {
                    console.error('Error copying tool:', err);
                    this.showSaveError(err, 'Failed to copy custom tool. Please try again.');
                    return EMPTY;
                }),
                finalize(() => this.isCopying.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    private copyToClipboard(value: string, successMessage: string): void {
        navigator.clipboard
            .writeText(value)
            .then(() => this.toast.success(successMessage))
            .catch(() => this.toast.error('Failed to copy to clipboard'));
    }

    public submit(): void {
        // A built-in tool's save is a copy: Enter must not start one the copy button refuses, nor a save the hidden
        // Save button would.
        if (this.isSaving() || (this.isBuiltIn() ? this.copyBlockedReason() : !this.canSaveTool())) {
            return;
        }

        this.syncTableToJson();

        this.form.markAllAsTouched();

        const error = this.getValidationError();
        if (error) {
            this.toast.warning(error);
            return;
        }

        let payload: CreatePythonCodeToolPayload;
        try {
            payload = this.buildPayload();
        } catch {
            this.toast.error('Failed to parse JSON Configuration');
            return;
        }

        const editingTool = this.selectedTool();
        const action: SaveAction = editingTool === null ? 'create' : editingTool.built_in ? 'fork' : 'update';

        this.save(action, editingTool, payload);
    }

    /**
     * Saves the tool as `submit()` does, without its toasts: for autosave. A new tool is created by its first such
     * save. `name` is sent in place of the form's (the caller keeps the stored name while the typed one is invalid or
     * taken; a new tool has none to keep, so it waits for a valid one). False, and nothing sent, when the tool is
     * read-only, has no name yet, or another field is invalid; the outcome of a save that was sent comes to
     * `onSaveSettled`.
     */
    protected saveQuietly(name: string): boolean {
        const editingTool = this.selectedTool();
        if (this.isReadOnly() || this.isSaving()) return false;
        if (!editingTool && !name) return false;
        this.syncTableToJson();
        const otherFieldInvalid = Object.entries(this.form.controls).some(
            ([key, control]) => key !== 'name' && control.invalid
        );
        if (this.getValidationError(otherFieldInvalid)) return false;
        let payload: CreatePythonCodeToolPayload;
        try {
            payload = this.buildPayload();
        } catch {
            return false;
        }
        this.save(editingTool ? 'update' : 'create', editingTool, { ...payload, name });
        return true;
    }

    /** Read-only variables go back exactly as loaded: a re-serialized table could differ from what is stored. */
    private syncTableToJson(): void {
        if (!this.parametersTableMode() || this.areVariablesReadOnly()) return;
        this.parametersTableView()?.validate();
        this.form.controls.variablesJson.setValue(JSON.stringify(serializeVariables(this.tableVariables()), null, 2));
        this.form.controls.variablesJson.markAsDirty();
        this.isJsonValid.set(true);
        this.tableImportWasInvalid = false;
    }

    /**
     * Sends the save. An update that would leave some of the tool's surface connections without a required setting is
     * refused with the list of them; once the user confirms, it is sent again with that confirmation.
     */
    private save(
        action: SaveAction,
        editingTool: GetPythonCodeToolRequest | null,
        payload: CreatePythonCodeToolPayload,
        confirmBrokenConnections = false
    ): void {
        this.isSaving.set(true);
        this.errorMessage.set(null);
        let outcome: ToolSaveOutcome | null = null;

        const request$ =
            action === 'fork' && editingTool
                ? this.customToolsService
                      .copyPythonCodeTool(editingTool.id)
                      .pipe(tap((copy) => showCopyWarnings(this.toast, copy.warnings)))
                : editingTool
                  ? this.customToolsService.updatePythonCodeToolV2(editingTool.id, payload, {
                        confirmBrokenConnections,
                    })
                  : this.customToolsService.createPythonCodeToolV2(payload);

        request$
            .pipe(
                tap((result) => {
                    if (action === 'fork') {
                        this.adoptForkedCopy(result);
                        outcome = 'saved';
                        return;
                    }
                    if (!this.quietSaves) this.toast.success(SAVE_SUCCESS_MESSAGES[action]);
                    this.afterSaved(result);
                    outcome = 'saved';
                }),
                catchError((err: HttpErrorResponse) => {
                    // Once the editor is gone there is nobody to ask.
                    const brokenConnections =
                        action === 'update' && !this.destroyRef.destroyed ? brokenConnectionsOf(err) : null;
                    if (brokenConnections) {
                        this.confirmBrokenConnections(brokenConnections, () =>
                            this.save(action, editingTool, payload, true)
                        );
                        return EMPTY;
                    }
                    console.error(`Error on tool ${action}:`, err);
                    this.showSaveError(err, SAVE_FAILURE_MESSAGES[action]);
                    outcome = 'failed';
                    return EMPTY;
                }),
                // Reported only now: the save queued behind this one starts from it. Not stopped with the editor, so
                // leaving never aborts a save.
                finalize(() => {
                    this.isSaving.set(false);
                    if (outcome) this.onSaveSettled(outcome);
                })
            )
            .subscribe();
    }

    private confirmBrokenConnections(brokenConnections: BrokenToolConnections, saveAnyway: () => void): void {
        this.confirmDialog
            .confirm(buildBrokenConnectionsDialog(brokenConnections))
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) saveAnyway();
                else this.onSaveSettled('declined');
            });
    }

    /** Any edited tool that is not built-in can have its code or its model-facing fields locked. */
    private loadEditLocks(): void {
        const tool = this.selectedTool();
        if (!tool || tool.built_in) return;
        this.customToolsService
            .getPythonCodeToolById(tool.id)
            .pipe(
                finalize(() => this.isEditLockLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            // Unlocked when the detail cannot be loaded: the backend still refuses a change it does not allow.
            .subscribe({
                next: (detail) => {
                    this.codeEditLockedReason.set(detail.code_edit_locked_reason ?? null);
                    this.modelFacingFieldsLockedReason.set(detail.model_facing_fields_locked_reason ?? null);
                },
                error: () => {},
            });
    }

    /**
     * Builds the execution timeout field once the limits are loaded. The dialog opens from many screens (the tools
     * list, an agent, a secret's usages), none of which resolves the limits first, so it loads them itself; they are
     * cached for the session, so only the first dialog asks the backend.
     */
    private loadExecutionTimeout(): void {
        this.executionTimeoutLimits
            .load()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (limits) =>
                    this.executionTimeout.set(
                        new ExecutionTimeoutFormField(this.selectedTool()?.python_code?.execution_timeout, limits)
                    ),
                error: () =>
                    this.toast.error('Could not load the code timeout limits, so the timeout cannot be edited.'),
            });
    }

    private uniqueNameValidator(): AsyncValidatorFn {
        return (control: AbstractControl): Observable<ValidationErrors | null> => {
            const value = (control.value ?? '').trim();
            if (!value) {
                return of(null);
            }

            // If in edit mode and name hasn't changed, skip validation
            if (this.isEditMode() && value === this.selectedTool()?.name) {
                return of(null);
            }

            return timer(500).pipe(
                switchMap(() =>
                    this.customToolsService.getPythonCodeTools({ name: value }).pipe(
                        map((tools) => (tools.some((tool) => tool.name === value) ? { uniqueName: true } : null)),
                        catchError(() => of(null))
                    )
                )
            );
        };
    }

    /**
     * A refusal of what was sent (4xx, e.g. a duplicate name or a secret the user may not use) goes to the banner with
     * the server's words; anything else keeps the generic toast.
     */
    private showSaveError(err: HttpErrorResponse, fallback: string): void {
        // A refusal the app's 403 handling has told already (e.g. file access the user lacks) is not told twice.
        if (wasHandledByForbiddenInterceptor(err)) return;
        if (isClientError(err)) {
            this.errorMessage.set(extractHttpErrorMessage(err, fallback));
            return;
        }
        this.toast.error(fallback);
    }

    private adoptForkedCopy(created: GetPythonCodeToolRequest): void {
        this.selectedTool.set(created);
        this.form.controls.name.setValue(created.name);
        this.form.markAsPristine();
        this.initialSnapshot.set(this.computeSnapshot());
        this.toolsEvents.emitCustomToolCreated(created);
        this.toast.success(`Editable copy "${created.name}" created`);
        this.afterCopied(created);
    }

    protected computeSnapshot(): string {
        const { name, description, pythonCode, venvId } = this.form.getRawValue();
        return JSON.stringify({
            name,
            description,
            pythonCode,
            venvId,
            variables: this.snapshotVariables(),
            secretIds: [...this.selectedSecretIds()].sort(),
            executionTimeout: this.executionTimeoutSeconds() ?? null,
        });
    }

    private snapshotVariables(): string {
        if (this.parametersTableMode()) {
            return JSON.stringify(serializeVariables(this.tableVariables()));
        }
        const parsed = parseToolVariablesJson(this.form.controls.variablesJson.value);
        return parsed.valid
            ? JSON.stringify(serializeVariables(parsed.variables))
            : `invalid:${this.form.controls.variablesJson.value.trim()}`;
    }

    private initialVariablesJson(): string {
        const variables = this.selectedTool()?.variables;
        return JSON.stringify(Array.isArray(variables) ? variables : [], null, 2);
    }

    private getValidationError(formInvalid = this.form.invalid): string | null {
        if (formInvalid) {
            return 'Please fill in all required fields';
        }
        if (
            this.parametersTableMode() &&
            !this.areVariablesReadOnly() &&
            !(this.parametersTableView()?.isValid() ?? true)
        ) {
            return 'Please fix the parameter errors before saving';
        }
        if (!this.isJsonValid()) {
            return 'JSON Configuration is invalid';
        }
        if (this.pythonHasError()) {
            return 'Fix Python syntax errors before saving';
        }
        // A built-in tool's save forks it unchanged: its read-only timeout is neither sent nor fixable here.
        const executionTimeout = this.executionTimeout();
        if (!this.isBuiltIn() && executionTimeout?.control.invalid) {
            return `Code timeout must be ${executionTimeoutMinimumRule(executionTimeout.limits.minSeconds)}`;
        }
        return null;
    }

    private buildPayload(): CreatePythonCodeToolPayload {
        const source = this.selectedTool();
        return toCreatePayload(
            { ...this.form.getRawValue(), executionTimeout: this.executionTimeoutSeconds() },
            this.selectedSecretIds(),
            { entrypoint: source?.python_code?.entrypoint, globalKwargs: source?.python_code?.global_kwargs }
        );
    }

    /** The timeout the tool keeps: the edited one, else the stored one (also while the limits are loading). */
    private executionTimeoutSeconds(): number | undefined {
        const executionTimeout = this.executionTimeout();
        return executionTimeout ? executionTimeout.value : this.selectedTool()?.python_code?.execution_timeout;
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    /** The tool the editor opens with; null creates a new one. Called once, during construction: it may use `inject()`. */
    protected abstract initialTool(): GetPythonCodeToolRequest | null;

    /** A create or update succeeded (its toast is shown already). */
    protected abstract afterSaved(result: GetPythonCodeToolRequest): void;

    /** Whether the user may save this tool. The dialog leaves it to its Save button. */
    protected canSave(): boolean {
        return true;
    }

    /** Whether a save skips its success toast (autosave shows its own status instead). */
    protected readonly quietSaves: boolean = false;

    /** How a save sent by `submit()` or `saveQuietly()` ended. Nothing by default. */
    protected onSaveSettled(outcome: ToolSaveOutcome): void {
        void outcome;
    }

    /** The picked venv stands: picked directly, or confirmed while it is still building. Nothing by default. */
    protected afterVenvAccepted(): void {}

    /** A copy was made, by Make Copy or by saving a built-in tool (its toast is shown already). Nothing by default. */
    protected afterCopied(created: GetPythonCodeToolRequest): void {
        void created;
    }
}

/** Secrets the tool's code reads that the user can't see: named only, and kept by the backend whatever is saved. */
function hiddenSecretNamesOf(tool: GetPythonCodeToolRequest | null): string[] {
    return (tool?.python_code?.secrets ?? []).filter((secret) => secret.id === null).map((secret) => secret.name);
}
