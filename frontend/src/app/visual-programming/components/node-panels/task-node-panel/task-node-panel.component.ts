import { Dialog } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    inject,
    Injector,
    input,
    linkedSignal,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormArray, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ColumnResizeDividerComponent,
    createColumnWidthState,
    CustomInputComponent,
    HelpTooltipComponent,
    HiddenItemLockComponent,
    JsonEditorComponent,
    MultiSelectComponent,
    SelectDropdownComponent,
    SelectDropdownListItem,
    SelectDropdownTriggerDirective,
    SelectItem,
    ToggleSwitchComponent,
    TooltipComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, effectiveLlmConfigId, NodeType, ResourceCode, toLlmConfigSelection } from '@shared/models';
import { DefaultModelsStorageService } from '@shared/services';
import { hiddenReferenceReason } from '@shared/utils';
import { MarkdownComponent } from 'ngx-markdown';
import { catchError, of } from 'rxjs';

import {
    AgentDefinition,
    FLOW_CONTEXT_PLACES,
} from '../../../../features/agent-definitions/models/agent-definition.model';
import { Surface } from '../../../../features/agent-definitions/models/surface.model';
import {
    SurfaceSummaryDialogComponent,
    SurfaceSummaryDialogData,
} from '../../../../features/agent-definitions/pages/agent-definitions-page/components/surface-summary-dialog/surface-summary-dialog.component';
import { AgentDefinitionsApiService } from '../../../../features/agent-definitions/services/agent-definitions-api.service';
import { SurfacesApiService } from '../../../../features/agent-definitions/services/surfaces-api.service';
import { ToastService } from '../../../../services/notifications';
import { CODE_DIFF_HINT_EXPAND_EDITOR } from '../../../core/constants/code-diff-hints';
import { OUTPUT_SCHEMA_EXAMPLE_HINT } from '../../../core/constants/output-schema-example-hint';
import { IfFlowEditableDirective } from '../../../core/directives/if-flow-editable.directive';
import { withSavedReference } from '../../../core/helpers/hidden-reference.util';
import { TaskNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { InlineSurface } from '../../../core/models/task-node.model';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { NodeSaveErrorsStore } from '../../../services/node-save-errors.store';
import { NodeSurfaceCombineApiService } from '../../../services/node-surface-combine-api.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { jsonChangeFor, linkedEntityFormat, mapFieldRowChanges } from '../../../utils/diff';
import {
    computeApplyLocalSurfaceResult,
    computeAutoSelectResult,
    computeSurfacesChangeResult,
    surfaceReplacedMessage,
} from '../../../utils/surface/surface-collection-conflict.util';
import {
    isValidOutputSchema,
    OUTPUT_SCHEMA_JSON_ERROR,
    OUTPUT_SCHEMA_RULE_ERROR,
} from '../../../utils/validation/output-schema.validator';
import { CodeDiffViewComponent } from '../../code-diff-view/code-diff-view.component';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { InputMapComponent } from '../../input-map/input-map.component';
import { inputMapFromRows } from '../../input-map/input-map-rows';
import { MissingReferenceNoteComponent } from '../../missing-reference-note/missing-reference-note.component';
import { getValidInputPairs, initializeInputMap } from '../node-panel-form.utils';
import { surfaceFieldChange } from '../shared/diff/surface-field-change';
import { InputsYouCanUseComponent } from '../shared/inputs-you-can-use/inputs-you-can-use.component';
import {
    InstructionsView,
    InstructionsViewToggleComponent,
} from '../shared/instructions-view-toggle/instructions-view-toggle.component';
import { LocalSurfaceDialogService } from '../shared/local-surface-dialog/local-surface-dialog.service';
import { NodeSaveErrorsComponent } from '../shared/node-save-errors/node-save-errors.component';
import { PanelSurfaceFileRequestsNoteComponent } from '../shared/panel-surface-file-requests-note/panel-surface-file-requests-note.component';
import { VariableHighlightTextareaComponent } from '../shared/variable-highlight-textarea/variable-highlight-textarea.component';

const LOCAL_SURFACE_VALUE = '__local_surface__';

@Component({
    selector: 'app-task-node-panel',
    imports: [
        ReactiveFormsModule,
        HiddenItemLockComponent,
        CustomInputComponent,
        VariableHighlightTextareaComponent,
        InputMapComponent,
        JsonEditorComponent,
        SelectDropdownComponent,
        SelectDropdownTriggerDirective,
        MultiSelectComponent,
        HelpTooltipComponent,
        AppSvgIconComponent,
        TooltipComponent,
        ValidationErrorsComponent,
        ToggleSwitchComponent,
        InstructionsViewToggleComponent,
        MarkdownComponent,
        ColumnResizeDividerComponent,
        InputsYouCanUseComponent,
        IfFlowEditableDirective,
        MissingReferenceNoteComponent,
        PanelSurfaceFileRequestsNoteComponent,
        DiffFieldMarkComponent,
        CodeDiffViewComponent,
        MatTooltipModule,
        NodeSaveErrorsComponent,
        HasPermissionDirective,
    ],
    templateUrl: './task-node-panel.component.html',
    styleUrls: ['./task-node-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TaskNodePanelComponent extends BaseSidePanel<TaskNodeModel> {
    public readonly graphId = input<number | null>(null);

    public readonly agentDefinitions = signal<AgentDefinition[]>([]);
    private readonly agentDefinitionsLoaded = signal(false);
    public readonly surfaces = signal<Surface[]>([]);
    private readonly surfacesById = computed(() => new Map(this.surfaces().map((s) => [s.id, s])));
    public readonly agentDefinitionId = signal<number | null>(null);
    public readonly selectedSurfaceIds = signal<number[]>([]);
    public readonly inlineSurface = signal<InlineSurface | null>(null);
    /**
     * Changes tab of a version preview: the changed output schema, as a diff of its JSON, which only the big editor of
     * the widened panel shows; the small editor gets the field mark, with a hint where to see the changes.
     */
    protected readonly outputSchemaDiff = computed(() => jsonChangeFor(this.panelDiff(), 'output_schema'));
    private readonly outputSchemaChanged = computed(() => this.outputSchemaDiff() !== null);
    /**
     * Open when a restore changes the schema (Changes tab), so the mark on its editor shows without a click. Linked to
     * a boolean, so a new diff object with the same answer does not re-open a section the user collapsed.
     */
    public readonly outputSchemaExpanded = linkedSignal<boolean>(() => this.outputSchemaChanged());
    private readonly pendingAutoSelectAgentId = signal<number | null>(null);

    public readonly isFormCollapsed = signal<boolean>(false);
    protected readonly leftColumnWidth = createColumnWidthState('task-node', 406);

    public readonly mainView = signal<'instructions' | 'schema'>('instructions');
    public readonly instructionsView = signal<InstructionsView>('preview');
    public readonly outputSchemaExampleHint = OUTPUT_SCHEMA_EXAMPLE_HINT;
    // Both small schema editors have an expand button that shows the big one.
    protected readonly outputSchemaDiffHint = CODE_DIFF_HINT_EXPAND_EDITOR;
    private readonly surfaceMultiSelects = viewChildren(MultiSelectComponent);

    private readonly instructionsTextareaSchemaView = viewChild<VariableHighlightTextareaComponent>(
        'instructionsTextareaSchemaView'
    );
    private readonly instructionsTextareaMainPane =
        viewChild<VariableHighlightTextareaComponent>('instructionsTextareaMainPane');
    private readonly instructionsTextareaCollapsed = viewChild<VariableHighlightTextareaComponent>(
        'instructionsTextareaCollapsed'
    );

    outputSchemaText = '{}';
    outputSchemaError = '';
    private outputSchemaDraftInvalid = false;

    /** The agents the user can see, plus the node's saved agent when it is not one of them (locked, kept on save). */
    public readonly agentItems = computed<SelectDropdownListItem<number>[]>(() =>
        withSavedReference(
            this.agentDefinitions().map((agent) => ({
                name: agent.name,
                value: agent.id,
                trailingActionIcon: 'arrow-up-right',
                trailingActionLabel: 'Open agent in new tab',
            })),
            {
                value: this.node().data.agent_definition,
                name: this.node().referenceNames?.['agent_definition'],
                reason: hiddenReferenceReason('agent'),
            },
            this.agentDefinitionsLoaded()
        )
    );

    public readonly selectedAgentValue = computed<number[]>(() => {
        const id = this.agentDefinitionId();
        return id != null ? [id] : [];
    });

    public readonly selectedAgentName = computed<string | null>(() => {
        const id = this.agentDefinitionId();
        if (id == null) return null;
        return this.agentItems().find((agent) => agent.value === id)?.name ?? null;
    });

    /** The node's saved agent is one the user can't see (the locked item `withSavedReference` adds). */
    protected readonly isSelectedAgentHidden = computed<boolean>(
        () => !!this.agentItems().find((agent) => agent.value === this.agentDefinitionId())?.disabled
    );

    /** The model the selected agent runs with: its own, or the organization's default agent model while it follows it. */
    public readonly selectedAgentLlmConfigId = computed<number | null>(() => {
        const id = this.agentDefinitionId();
        if (id == null) return null;
        const agent = this.agentDefinitions().find((definition) => definition.id === id);
        if (!agent) return null;
        return effectiveLlmConfigId(
            toLlmConfigSelection(agent),
            this.defaultModelsStorage.defaultModels()?.agent_llm_config ?? null
        );
    });

    public readonly agentInvalid = computed<boolean>(() => {
        this.dirtyCheckTick();
        const control = this.form?.get('agent_definition');
        return !!control && control.invalid && control.touched;
    });

    public readonly instructionsInvalid = computed<boolean>(() => {
        this.dirtyCheckTick();
        const control = this.form?.get('instructions');
        return !!control && control.invalid && control.touched;
    });

    public readonly instructionsValue = computed<string>(() => {
        this.dirtyCheckTick();
        return (this.form?.get('instructions')?.value as string) ?? '';
    });

    /** Why the last save refused the instructions, until they are edited. */
    protected readonly instructionsSaveErrors = computed(() =>
        this.nodeSaveErrors.fieldMessages(this.node().id, 'instructions', this.instructionsValue())
    );

    public readonly inputMapKeys = computed<string[]>(() => {
        this.dirtyCheckTick();
        if (!this.form) return [];
        return getValidInputPairs(this.inputMapPairs)
            .map((control) => ((control.value as { key?: string }).key ?? '').trim())
            .filter((key): key is string => key.length > 0);
    });

    public readonly hasLocalSurface = computed<boolean>(() => this.inlineSurface() !== null);

    public readonly surfaceMultiSelectItems = computed<SelectItem<unknown>[]>(() => {
        const agentId = this.agentDefinitionId();
        const items: SelectItem<unknown>[] = [];

        if (this.hasLocalSurface()) {
            items.push({
                name: 'Local surface',
                value: LOCAL_SURFACE_VALUE,
                group: 'Local surface',
                trailingActionIcon: 'edit-label',
                trailingActionLabel: 'Edit local surface',
            });
        }

        for (const surface of this.surfaces()) {
            if (surface.owner_agent === null) {
                items.push({ name: surface.name, value: surface.id, group: 'Shared Surfaces' });
            } else if (agentId != null && surface.owner_agent === agentId) {
                items.push({ name: surface.name, value: surface.id, group: 'Agent Surfaces' });
            }
        }
        return items;
    });

    public readonly surfaceGroupActionIcon = computed<Record<string, string>>(() => {
        const icons: Record<string, string> = {};
        if (!this.hasLocalSurface()) {
            icons['Local surface'] = 'plus';
        }
        return icons;
    });

    public readonly surfaceSelectedValues = computed<unknown[]>(() =>
        this.hasLocalSurface() ? [...this.selectedSurfaceIds(), LOCAL_SURFACE_VALUE] : this.selectedSurfaceIds()
    );

    public readonly surfaceSummaryLabel = computed<string>(() => {
        const assigned = this.selectedSurfaceIds().length;
        const local = this.hasLocalSurface() ? 1 : 0;
        if (assigned === 0 && local === 0) return 'Assign surface';

        const parts: string[] = [];
        if (assigned > 0) parts.push(`${assigned} assigned`);
        if (local > 0) parts.push(`${local} local`);
        return parts.join(' + ');
    });

    /** Changes tab of a version preview: what a restore does to each Input List row; `null` anywhere else. */
    protected readonly inputMapRowChanges = computed(() => mapFieldRowChanges(this.panelDiff(), 'input_map'));
    /**
     * Changes tab of a version preview: the surface field shows the surfaces picked and the local surface as one
     * value, so one mark covers both; `null` anywhere else or when a restore changes neither.
     */
    protected readonly surfaceChange = computed(() =>
        surfaceFieldChange(
            this.panelDiff(),
            { surfaceList: this.selectedSurfaceIds(), inlineSurface: this.inlineSurface() },
            this.surfaceNameFormat
        )
    );

    public readonly surfaceGroupIcons: Record<string, string> = {
        'Local surface': 'local-surface',
        'Agent Surfaces': 'ti ti-robot',
        'Shared Surfaces': 'surfaces-tab',
    };

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    /** The loaded agents name a changed agent in the mark's tooltip; one not loaded (or gone): `agent #id`. */
    protected readonly agentNameFormat = linkedEntityFormat(
        'agent',
        (id) => this.agentDefinitions().find((agent) => agent.id === id)?.name,
        () => {
            const canvasNode = this.panelDiff()?.currentNode;
            return canvasNode?.type === NodeType.TASK && this.agentDefinitionsLoaded()
                ? { id: canvasNode.data.agent_definition, name: canvasNode.referenceNames?.['agent_definition'] }
                : null;
        }
    );

    private readonly surfaceNameFormat = linkedEntityFormat(
        'surface',
        (id) => this.surfacesById().get(id as number)?.name
    );
    private readonly panelDiff = inject(NODE_PANEL_DIFF);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private readonly nodeSaveErrors = inject(NodeSaveErrorsStore);
    private readonly dialog: Dialog = inject(Dialog);
    private readonly injector: Injector = inject(Injector);
    private readonly nodeSurfaceCombineApi: NodeSurfaceCombineApiService = inject(NodeSurfaceCombineApiService);

    constructor(
        private readonly sidePanelService: SidePanelService,
        private readonly agentDefinitionsApi: AgentDefinitionsApiService,
        private readonly surfacesApi: SurfacesApiService,
        private readonly toastService: ToastService,
        private readonly localSurfaceDialog: LocalSurfaceDialogService
    ) {
        super();
        this.agentDefinitionsApi
            .getAgentDefinitions()
            .pipe(
                // A failed load leaves the list unloaded: the saved agent is kept but not judged hidden.
                catchError(() => of(null)),
                takeUntilDestroyed()
            )
            .subscribe((defs) => {
                if (!defs) return;
                this.agentDefinitions.set(defs);
                this.agentDefinitionsLoaded.set(true);
            });

        this.surfacesApi
            .getSurfaces()
            .pipe(
                catchError(() => of([])),
                takeUntilDestroyed()
            )
            .subscribe((surfaces) => {
                this.surfaces.set(surfaces);
                this.applyPendingAgentSurfaceAutoSelect();
            });
    }

    get activeColor(): string {
        return '#685fff';
    }

    get inputMapPairs(): FormArray {
        return this.form.get('input_map') as FormArray;
    }

    onAgentSelectionChange(values: unknown[]): void {
        const id = (values[0] as number | undefined) ?? null;
        this.agentDefinitionId.set(id);

        const agentControl = this.form.get('agent_definition');
        agentControl?.setValue(id);
        agentControl?.markAsTouched();
        agentControl?.markAsDirty();
        this.pruneInvalidSurfaceSelection();

        // Picking an agent, on a new or a saved node, adds the surfaces it uses in flows: without them
        // the node would run the agent with none of its tools. Surfaces already picked stay.
        this.pendingAutoSelectAgentId.set(id);
        if (id != null) {
            this.autoSelectAgentSurfaces(id);
        }

        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    onOpenAgent(item: SelectDropdownListItem): void {
        window.open(`/agents?agentId=${encodeURIComponent(String(item.value))}`, '_blank', 'noopener');
    }

    onSurfacesChange(values: unknown[]): void {
        const result = computeSurfacesChangeResult(
            values,
            LOCAL_SURFACE_VALUE,
            this.selectedSurfaceIds(),
            this.surfacesById(),
            this.inlineSurface(),
            this.hasLocalSurface()
        );

        result.conflictMessages.forEach((m) => this.toastService.error(m));
        this.selectedSurfaceIds.set(result.selectedSurfaceIds);
        if (result.clearInline) {
            this.inlineSurface.set(null);
        }

        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    private applyLocalSurface(inline: InlineSurface): void {
        const result = computeApplyLocalSurfaceResult(inline, this.selectedSurfaceIds(), this.surfacesById());

        if (result.removedNames.length > 0) {
            this.selectedSurfaceIds.set(result.selectedSurfaceIds);
            this.toastService.error(surfaceReplacedMessage(result.removedNames));
        }

        this.inlineSurface.set(inline);
        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    onCreateLocalSurface(): void {
        this.localSurfaceDialog
            .open({ mode: 'create', inlineSurface: null, llmConfigId: this.selectedAgentLlmConfigId() })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result) {
                    this.applyLocalSurface(result);
                }

                this.surfaceMultiSelects().forEach((ms) => ms.close());
            });
    }

    onEditLocalSurface(): void {
        this.localSurfaceDialog
            .open({ mode: 'edit', inlineSurface: this.inlineSurface(), llmConfigId: this.selectedAgentLlmConfigId() })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result) {
                    this.applyLocalSurface(result);
                }

                this.surfaceMultiSelects().forEach((ms) => ms.close());
            });
    }

    onViewSummary(): void {
        const id = this.node().backendId;
        if (id == null) return;

        this.nodeSurfaceCombineApi
            .combineTaskNode(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (combined) => {
                    this.dialog.open<void, SurfaceSummaryDialogData>(SurfaceSummaryDialogComponent, {
                        width: 'calc(100vw - 2rem)',
                        height: 'calc(100vh - 2rem)',
                        maxWidth: '100vw',
                        panelClass: 'surface-summary-dialog-panel',
                        injector: this.injector,
                        data: {
                            combined,
                            placeLabel: this.node().data.name || 'Surface Summary',
                            hideInstructions: true,
                            hideDescriptions: true,
                        },
                    });
                },
                error: () => {
                    // Backend endpoint may not exist yet — fail quietly.
                },
            });
    }

    toggleOutputSchema(): void {
        this.outputSchemaExpanded.update((value) => !value);
    }

    toggleMainView(): void {
        this.mainView.update((value) => (value === 'instructions' ? 'schema' : 'instructions'));
    }

    setInstructionsView(view: InstructionsView): void {
        this.instructionsView.set(view);
    }

    expandPanel(): void {
        this.mainView.set('schema');
        this.sidePanelService.requestExpand();
    }

    copyInstructions(): void {
        this.copyToClipboard(this.form.get('instructions')?.value || '');
    }

    insertInputToInstructions(name: string): void {
        if (this.mainView() === 'instructions' && this.instructionsView() === 'preview') {
            this.setInstructionsView('edit');
        }
        setTimeout(() => {
            const target =
                this.instructionsTextareaSchemaView() ??
                this.instructionsTextareaMainPane() ??
                this.instructionsTextareaCollapsed();
            target?.insertAtCursor(name);
        });
    }

    copySchema(): void {
        this.copyToClipboard(this.outputSchemaText);
    }

    private copyToClipboard(text: string): void {
        navigator.clipboard
            .writeText(text)
            .then(() => this.toastService.success('Copied to clipboard!', 3000, 'bottom-right'))
            .catch(() => this.toastService.error('Failed to copy', 3000, 'top-right'));
    }

    onSchemaEditorChange(json: string): void {
        this.outputSchemaText = json;
        this.recomputeOutputSchemaValidity(json);
        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    onSchemaValidChange(isValid: boolean): void {
        if (isValid) return;
        this.outputSchemaDraftInvalid = true;
        this.outputSchemaError = OUTPUT_SCHEMA_JSON_ERROR;
    }

    /** Combined JSON-syntax + Output Schema rule (1–3) check on the current draft text. */
    private recomputeOutputSchemaValidity(json: string): void {
        const trimmed = json.trim();
        if (!trimmed) {
            this.outputSchemaDraftInvalid = false;
            this.outputSchemaError = '';
            return;
        }
        try {
            const parsed = JSON.parse(trimmed);
            this.outputSchemaDraftInvalid = false;
            this.outputSchemaError = isValidOutputSchema(parsed) ? '' : OUTPUT_SCHEMA_RULE_ERROR;
        } catch {
            this.outputSchemaDraftInvalid = true;
            this.outputSchemaError = OUTPUT_SCHEMA_JSON_ERROR;
        }
    }

    initializeForm(): FormGroup {
        const data = this.node().data;

        this.agentDefinitionId.set(data.agent_definition ?? null);
        this.selectedSurfaceIds.set(data.surface_list ?? []);
        this.inlineSurface.set(data.inline_surface ?? null);
        this.outputSchemaExpanded.set(untracked(() => this.outputSchemaChanged()));
        this.mainView.set('instructions');
        this.instructionsView.set((data.instructions || '').trim() ? 'preview' : 'edit');

        const form = this.fb.group({
            node_name: [this.node().node_name, this.createNodeNameValidators()],
            input_map: this.fb.array([]),
            output_variable_path: [this.node().output_variable_path || ''],
            remember_output: [data.remember_output ?? false],
            instructions: [data.instructions || '', Validators.required],
            agent_definition: [data.agent_definition ?? null, Validators.required],
        });

        this.initializeInputMap(form);

        const schema = data.output_schema;
        this.outputSchemaText = schema && Object.keys(schema).length > 0 ? JSON.stringify(schema, null, 2) : '{}';
        this.outputSchemaDraftInvalid = false;
        this.outputSchemaError = '';

        return form;
    }

    createUpdatedNode(): TaskNodeModel {
        const inputMapValue = inputMapFromRows(this.inputMapPairs.getRawValue());

        return {
            ...this.node(),
            node_name: this.form.value.node_name,
            input_map: inputMapValue,
            output_variable_path: this.form.value.output_variable_path || null,
            data: {
                ...this.node().data,
                name: this.form.value.node_name || 'Task Node',
                instructions: this.form.value.instructions || '',
                output_schema: this.parsedOutputSchema(),
                output_schema_invalid: this.outputSchemaDraftInvalid,
                remember_output: this.form.value.remember_output ?? false,
                agent_definition: this.agentDefinitionId(),
                surface_list: this.selectedSurfaceIds(),
                inline_surface: this.inlineSurface(),
            },
        };
    }

    /**
     * `output_schema` is a non-nullable JSONField on the backend — always resolve to a JSON
     * object, never `null`/a string. Empty/blank editor text resolves to `{}` ("no schema").
     */
    private parsedOutputSchema(): Record<string, unknown> {
        const trimmed = this.outputSchemaText.trim();
        if (!trimmed) return {};
        try {
            return JSON.parse(trimmed);
        } catch {
            return this.node().data.output_schema ?? {};
        }
    }

    private pruneInvalidSurfaceSelection(): void {
        const validIds = new Set(this.surfaceMultiSelectItems().map((item) => item.value));
        const next = this.selectedSurfaceIds().filter((id) => validIds.has(id));
        if (next.length !== this.selectedSurfaceIds().length) {
            this.selectedSurfaceIds.set(next);
        }
    }

    private autoSelectAgentSurfaces(agentId: number): void {
        const flowContextSurfaceIds = (
            this.agentDefinitions().find((agent) => agent.id === agentId)?.default_surfaces ?? []
        )
            .filter((defaultSurface) => FLOW_CONTEXT_PLACES.includes(defaultSurface.place))
            .map((defaultSurface) => defaultSurface.surface)
            .filter((surfaceId) => this.surfacesById().has(surfaceId));

        if (flowContextSurfaceIds.length === 0) return;

        const result = computeAutoSelectResult(
            flowContextSurfaceIds,
            this.selectedSurfaceIds(),
            this.surfacesById(),
            this.inlineSurface()
        );

        if (result.accepted.length === 0) return;
        this.selectedSurfaceIds.update((curr) => Array.from(new Set([...curr, ...result.accepted])));
    }

    private applyPendingAgentSurfaceAutoSelect(): void {
        const pendingAgentId = this.pendingAutoSelectAgentId();
        if (pendingAgentId == null) return;
        this.pendingAutoSelectAgentId.set(null);
        if (this.agentDefinitionId() !== pendingAgentId) return;
        this.autoSelectAgentSurfaces(pendingAgentId);
    }

    private initializeInputMap(form: FormGroup): void {
        initializeInputMap(form, this.node().input_map as Record<string, unknown> | null | undefined, this.fb);
    }
}
