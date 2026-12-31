import {
    afterNextRender,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    input,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ErrorBannerComponent,
    ExecutionTimeoutFieldComponent,
    HelpTooltipComponent,
    HintMessageComponent,
    JsonEditorComponent,
    SelectComponent,
    StatusBadgeComponent,
    ToggleSwitchComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { ActionCode, GetPythonCodeToolRequest, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';
import { filter } from 'rxjs/operators';

import { CodeEditorComponent } from '../../../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { ParametersTableViewComponent } from '../../../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/components/parameters-table-view/parameters-table-view.component';
import {
    ActiveEditor,
    CustomToolEditorBase,
} from '../../../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/custom-tool-editor.base';
import { ToolVariable } from '../../../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/parameters';
import { NodeSecretsFieldComponent } from '../../../../../../visual-programming/components/node-secrets-field/node-secrets-field.component';
import { CreateCustomToolTourActions } from '../../../../../create-tool-tour/create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../create-tool-tour/create-tool-tour-anchors';
import { ToolSaveOutcome } from '../../../../../tools/models/tool-save-outcome.model';
import { LabelsFieldComponent } from '../../../../components/labels/labels-field.component';
import { ExplorerToolsStore, toolKey } from '../../../../services/explorer-tools-store.service';
import { ToolAutosave } from '../../../../utils/tool-autosave';
import { DetailCrumb, DetailHeaderComponent } from '../detail-header/detail-header.component';
import { ToolSaveStatusComponent } from './tool-save-status.component';

/** Selects, toggles, secrets and parameters save after this pause. */
const CHANGE_DEBOUNCE_MS = 500;
/** The code saves after this pause in typing (and when the editor loses focus). */
const CODE_DEBOUNCE_MS = 1500;

/**
 * A Python code tool picked in the explorer, edited in place: Settings, then the code, in one scroll, saved as you go
 * (text fields on blur, other fields after a short pause, the code after a longer one). Built-in tools are read-only.
 * Form state, validation and saving are the Custom Tool dialog's (`CustomToolEditorBase`).
 */
@Component({
    selector: 'app-custom-tool-pane',
    host: { '(keydown)': 'onKeydown($event)' },
    imports: [
        ReactiveFormsModule,
        MatTooltipModule,
        AppSvgIconComponent,
        DetailHeaderComponent,
        ErrorBannerComponent,
        ExecutionTimeoutFieldComponent,
        HelpTooltipComponent,
        HintMessageComponent,
        CodeEditorComponent,
        JsonEditorComponent,
        ToggleSwitchComponent,
        SelectComponent,
        ParametersTableViewComponent,
        NodeSecretsFieldComponent,
        LabelsFieldComponent,
        StatusBadgeComponent,
        ToolSaveStatusComponent,
        ValidationErrorsComponent,
    ],
    templateUrl: './custom-tool-pane.component.html',
    styleUrls: ['./custom-tool-pane.component.scss'],
})
export class CustomToolPaneComponent extends CustomToolEditorBase {
    readonly crumbs = input<DetailCrumb[]>([]);
    readonly showSidebar = input<boolean>(true);
    readonly toggleSidebar = output<void>();

    protected readonly settingsExpanded = signal<boolean>(true);
    protected readonly parametersExpanded = signal<boolean>(true);
    protected readonly codeExpanded = signal<boolean>(true);
    /** The code section covers the whole detail area (the explorer stays visible). */
    protected readonly codeMaximized = signal<boolean>(false);

    protected toggleCodeMaximized(): void {
        this.codeMaximized.update((maximized) => !maximized);
    }
    protected readonly entrypoint = computed(() => this.selectedTool()?.python_code?.entrypoint || 'main');

    /** The autosave's state and triggers; the header shows its status. */
    protected readonly autosave = new ToolAutosave(
        {
            readOnly: () => this.isReadOnly(),
            snapshot: () => this.computeSnapshot(),
            savedSnapshot: () => this.initialSnapshot(),
            name: () => this.form.controls.name,
            nameChanged: () => this.form.controls.name.value.trim() !== (this.selectedTool()?.name ?? '').trim(),
            start: () => this.startAutosave(),
        },
        this.destroyRef
    );
    protected readonly saveError = computed(() => this.errorMessage());
    protected readonly tourAnchors = CREATE_TOOL_TOUR_ANCHORS;
    protected override readonly quietSaves = true;

    /** Opened on a new tool: it is created by the first autosave that can be sent. */
    protected readonly isCreating = this.selectedTool() === null;

    private readonly tools = inject(ExplorerToolsStore);
    private readonly tourActions = inject(CreateCustomToolTourActions);
    /** The labels a new tool gets once created (the label filters ticked when it was started). */
    protected readonly draftLabelIds = untracked(() => this.tools.draftTool()?.labelIds ?? []);
    /** The Labels field: the tool's labels in the tool label tree (`null` key while the tool is a draft). */
    protected readonly labelScope = this.tools.labels;
    protected readonly labelKey = computed<string | null>(() => {
        const tool = this.tools.selectedTool()?.tool.pythonTool;
        return tool ? toolKey('custom', tool.id) : null;
    });
    /** Labels go on any tool, built-in ones too, for whoever may edit that tool: they are part of it. */
    protected readonly canEditLabels = computed(() =>
        canOnEntity(
            this.tools.selectedTool()?.tool.pythonTool ?? {},
            ActionCode.Update,
            this.permissionsService,
            ResourceCode.Tools
        )
    );
    /** What the save under way sends; stored as the saved state once it succeeds. */
    private sentSnapshot = '';
    /** The name was left while its uniqueness check was still running: save it once the check ends. */
    private nameAwaitsCheck = false;

    private readonly nameInput = viewChild<ElementRef<HTMLInputElement>>('nameInput');

    constructor() {
        super();
        // A new tool starts at its name.
        if (this.isCreating) afterNextRender(() => this.nameInput()?.nativeElement.focus());
        // The pane has no side editor: code and JSON are always shown inline.
        this.activeEditor.set(ActiveEditor.None);
        const controls = this.form.controls;
        // The timeout field arrives after the limits load, so follow whichever control is current.
        effect((onCleanup) => {
            const subscription = this.executionTimeout()?.control.valueChanges.subscribe(() =>
                this.autosave.schedule(CHANGE_DEBOUNCE_MS)
            );
            onCleanup(() => subscription?.unsubscribe());
        });
        controls.name.statusChanges
            .pipe(
                filter((status) => status !== 'PENDING' && this.nameAwaitsCheck),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => {
                this.nameAwaitsCheck = false;
                this.autosave.saveNow();
            });
        // The Create Tool tour gates its name step on a valid name (the async uniqueness check passed) and skips its
        // add-row step once an Agent value exists.
        const nameValue = toSignal(controls.name.valueChanges, { initialValue: controls.name.value });
        const nameStatus = toSignal(controls.name.statusChanges, { initialValue: controls.name.status });
        this.destroyRef.onDestroy(
            this.tourActions.register({
                validName: computed(() => (nameStatus() === 'VALID' ? nameValue() : null)),
                agentValueCount: computed(
                    () => this.tableVariables().filter((variable) => variable.input_type === 'agent_input').length
                ),
            })
        );
        const unregister = this.tools.registerEditor({
            flush: () => this.autosave.flush(),
            hold: (held) => this.autosave.hold(held),
            hasUnsavedEdits: () => this.autosave.hasUnsavedEdits(),
        });
        this.destroyRef.onDestroy(unregister);
    }

    protected onNameBlur(): void {
        this.nameAwaitsCheck = this.form.controls.name.pending;
        this.autosave.saveNow();
    }

    /** Ctrl+S / Cmd+S saves at once. */
    protected onKeydown(event: KeyboardEvent): void {
        if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
            event.preventDefault();
            this.autosave.saveNow();
        }
    }

    public override onSecretsChange(values: number[]): void {
        super.onSecretsChange(values);
        this.autosave.schedule(CHANGE_DEBOUNCE_MS);
    }

    public override onVariablesChange(variables: ToolVariable[]): void {
        super.onVariablesChange(variables);
        this.autosave.schedule(CHANGE_DEBOUNCE_MS);
    }

    public override onJsonChange(json: string): void {
        super.onJsonChange(json);
        this.autosave.schedule(CHANGE_DEBOUNCE_MS);
    }

    public override revertToLastValidJson(): void {
        super.revertToLastValidJson();
        this.autosave.schedule(CHANGE_DEBOUNCE_MS);
    }

    public override onPythonCodeChange(code: string): void {
        super.onPythonCodeChange(code);
        this.autosave.schedule(CODE_DEBOUNCE_MS);
    }

    protected initialTool(): GetPythonCodeToolRequest | null {
        return untracked(() => inject(ExplorerToolsStore).selectedTool()?.tool.pythonTool ?? null);
    }

    /** A new tool needs Create on tools, an open one Edit on it. */
    protected override canSave(): boolean {
        return this.canSaveTool();
    }

    /** A name that is empty, invalid, taken or still being checked is not sent: the stored one is, like agents do. */
    protected override computeSnapshot(): string {
        const snapshot = JSON.parse(super.computeSnapshot()) as { name: string };
        return JSON.stringify({ ...snapshot, name: this.nameToSave() });
    }

    protected override afterVenvAccepted(): void {
        this.autosave.schedule(CHANGE_DEBOUNCE_MS);
    }

    protected afterSaved(result: GetPythonCodeToolRequest): void {
        const created = this.selectedTool() === null;
        this.selectedTool.set(result);
        this.initialSnapshot.set(this.sentSnapshot);
        if (created) this.tools.draftCreated('custom', result, this.draftLabelIds);
        else this.tools.toolSaved('custom', result);
    }

    protected override onSaveSettled(outcome: ToolSaveOutcome): void {
        this.autosave.settle(outcome);
    }

    private startAutosave(): boolean {
        this.sentSnapshot = this.computeSnapshot();
        const started = this.saveQuietly(this.nameToSave());
        if (!started) this.form.markAllAsTouched();
        return started;
    }

    private nameToSave(): string {
        const name = this.form.controls.name;
        const savedName = this.selectedTool()?.name ?? '';
        return name.valid ? name.value.trim() || savedName : savedName;
    }
}
