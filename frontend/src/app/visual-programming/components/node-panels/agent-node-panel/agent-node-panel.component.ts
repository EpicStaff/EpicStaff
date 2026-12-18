import { Dialog } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    effect,
    inject,
    Injector,
    input,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormArray, FormGroup, ReactiveFormsModule, ValidationErrors, ValidatorFn, Validators } from '@angular/forms';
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
    ValidationErrorsComponent,
} from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, effectiveLlmConfigId, NodeType, ResourceCode, toLlmConfigSelection } from '@shared/models';
import { DefaultModelsStorageService } from '@shared/services';
import { generateUuid, hiddenReferenceReason } from '@shared/utils';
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
import { OUTPUT_SCHEMA_EXAMPLE_HINT } from '../../../core/constants/output-schema-example-hint';
import { IfFlowEditableDirective } from '../../../core/directives/if-flow-editable.directive';
import { withSavedReference } from '../../../core/helpers/hidden-reference.util';
import { AgentNodeTaskUi } from '../../../core/models/agent-node.model';
import { AgentNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { InlineSurface } from '../../../core/models/task-node.model';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { NodeSurfaceCombineApiService } from '../../../services/node-surface-combine-api.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { keyedItemJsonChangeFor, linkedEntityFormat, mapFieldRowChanges } from '../../../utils/diff';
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
import { PanelSurfaceFileRequestsNoteComponent } from '../shared/panel-surface-file-requests-note/panel-surface-file-requests-note.component';
import { VariableHighlightTextareaComponent } from '../shared/variable-highlight-textarea/variable-highlight-textarea.component';
import { agentTaskRowChanges } from './agent-tasks-table/agent-task-row-changes';
import { AgentTasksTableComponent } from './agent-tasks-table/agent-tasks-table.component';

type RightPaneSelection = { taskIndex: number; field: 'instructions' | 'schema' };

const LOCAL_SURFACE_VALUE = '__local_surface__';

@Component({
    selector: 'app-agent-node-panel',
    imports: [
        ReactiveFormsModule,
        HiddenItemLockComponent,
        CustomInputComponent,
        InputMapComponent,
        SelectDropdownComponent,
        SelectDropdownTriggerDirective,
        MultiSelectComponent,
        HelpTooltipComponent,
        AppSvgIconComponent,
        JsonEditorComponent,
        AgentTasksTableComponent,
        ValidationErrorsComponent,
        VariableHighlightTextareaComponent,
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
        HasPermissionDirective,
    ],
    templateUrl: './agent-node-panel.component.html',
    styleUrls: ['./agent-node-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AgentNodePanelComponent extends BaseSidePanel<AgentNodeModel> {
    public readonly graphId = input<number | null>(null);

    public readonly agentDefinitions = signal<AgentDefinition[]>([]);
    private readonly agentDefinitionsLoaded = signal(false);
    public readonly surfaces = signal<Surface[]>([]);
    private readonly surfacesById = computed(() => new Map(this.surfaces().map((s) => [s.id, s])));
    public readonly agentDefinitionId = signal<number | null>(null);
    public readonly selectedSurfaceIds = signal<number[]>([]);
    public readonly inlineSurface = signal<InlineSurface | null>(null);
    public readonly tasks = signal<AgentNodeTaskUi[]>([]);
    private readonly pendingAutoSelectAgentId = signal<number | null>(null);

    public readonly isFormCollapsed = signal<boolean>(false);
    protected readonly leftColumnWidth = createColumnWidthState('agent-node', 480);

    /** Both `<app-multi-select>` instances (compact + expanded views) for the surfaces
     *  dropdown — used to force-close whichever is open after the local-surface dialog
     *  resolves, so reopening re-seeds `tempSelected` from the up-to-date `selectedValues`. */
    private readonly surfaceMultiSelects = viewChildren(MultiSelectComponent);

    private readonly tasksTable = viewChild(AgentTasksTableComponent);

    private readonly rightInstructionsTextarea =
        viewChild<VariableHighlightTextareaComponent>('rightInstructionsTextarea');

    public readonly rightPane = signal<RightPaneSelection | null>(null);

    private readonly instructionsViewByTask = signal<Record<string, InstructionsView>>({});

    private readonly rightSchemaDrafts = signal<Record<string, string>>({});
    private readonly rightSchemaErrors = signal<Record<string, string>>({});
    public readonly outputSchemaExampleHint = OUTPUT_SCHEMA_EXAMPLE_HINT;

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

    public readonly tasksTouched = computed<boolean>(() => {
        this.dirtyCheckTick();
        return this.form?.get('tasksValidity')?.touched ?? false;
    });

    public readonly inputMapKeys = computed<string[]>(() => {
        this.dirtyCheckTick();
        if (!this.form) return [];
        return getValidInputPairs(this.inputMapPairs)
            .map((control) => ((control.value as { key?: string }).key ?? '').trim())
            .filter((key): key is string => key.length > 0);
    });

    /** Whether the node currently has a task-local (`inline_surface`) surface. There is at
     *  most one — its presence in the multi-select is represented by `LOCAL_SURFACE_VALUE`. */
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
    /** Changes tab of a version preview: what a restore does to each task row; `null` anywhere else. */
    protected readonly taskRowChanges = computed(() => agentTaskRowChanges(this.panelDiff(), this.tasks().length));

    public readonly surfaceGroupIcons: Record<string, string> = {
        'Local surface': 'local-surface',
        'Agent Surfaces': 'ti ti-robot',
        'Shared Surfaces': 'surfaces-tab',
    };

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    public readonly effectiveRightPane = computed<RightPaneSelection | null>(() => {
        const taskList = this.tasks();
        if (taskList.length === 0) return null;
        const pane = this.rightPane();
        if (!pane || pane.taskIndex < 0 || pane.taskIndex >= taskList.length) {
            return { taskIndex: 0, field: 'instructions' };
        }
        return pane;
    });

    public readonly selectedTask = computed<AgentNodeTaskUi | null>(() => {
        const pane = this.effectiveRightPane();
        if (!pane) return null;
        return this.tasks()[pane.taskIndex] ?? null;
    });

    /**
     * Changes tab of a version preview: the change of the selected task's Output Schema when the right pane shows it and
     * a restore keeps the task but changes its schema, for the inline JSON diff; `null` anywhere else (the JSON editor
     * shows).
     */
    protected readonly selectedTaskSchemaDiff = computed(() => {
        const pane = this.effectiveRightPane();
        if (pane?.field !== 'schema') return null;
        // Tasks are diffed by position, the same as the rows of the table.
        return keyedItemJsonChangeFor(this.panelDiff(), 'tasks', String(pane.taskIndex + 1), 'output_schema');
    });

    public readonly selectedTaskNumber = computed<number>(() => (this.effectiveRightPane()?.taskIndex ?? 0) + 1);

    public readonly rightInstructionsValue = computed<string>(() => this.selectedTask()?.instructions ?? '');

    public readonly instructionsView = computed<InstructionsView>(
        () => this.instructionsViewByTask()[this.selectedTask()?.tempId ?? ''] ?? 'preview'
    );

    /** The loaded agents name a changed agent in the mark's tooltip; one not loaded (or gone): `agent #id`. */
    protected readonly agentNameFormat = linkedEntityFormat(
        'agent',
        (id) => this.agentDefinitions().find((agent) => agent.id === id)?.name,
        () => {
            const canvasNode = this.panelDiff()?.currentNode;
            return canvasNode?.type === NodeType.AGENT && this.agentDefinitionsLoaded()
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

        this.sidePanelService.graphSaved$
            .pipe(takeUntilDestroyed())
            .subscribe(() => this.mergeReconciledTaskIdsAfterSave());

        effect(() => {
            const task = this.selectedTask();
            if (task) this.seedInstructionsView(task);
        });
    }

    private seedInstructionsView(task: AgentNodeTaskUi): void {
        if (untracked(this.instructionsViewByTask)[task.tempId]) return;
        const view: InstructionsView = (task.instructions ?? '').trim() ? 'preview' : 'edit';
        this.instructionsViewByTask.update((views) => ({ ...views, [task.tempId]: view }));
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

        // Unchecking the local item removes it. Creation only happens via the "+" dialog.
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

    onTasksChange(tasks: AgentNodeTaskUi[]): void {
        this.tasks.set(tasks);
        this.pruneInstructionsViews(tasks);
        this.clampRightPane(tasks);
        this.form.get('tasksValidity')?.updateValueAndValidity();
        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    onViewSummary(): void {
        const id = this.node().backendId;
        if (id == null) return;

        this.nodeSurfaceCombineApi
            .combineAgentNode(id)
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

    onCellSelect(selection: RightPaneSelection): void {
        if (!this.isExpanded()) {
            this.sidePanelService.requestExpand();
        }
        this.selectRightPane(selection);
    }

    onInstructionsFocus(taskIndex: number): void {
        this.selectRightPane({ taskIndex, field: 'instructions' });
    }

    setInstructionsView(view: InstructionsView): void {
        const task = this.selectedTask();
        if (!task) return;
        this.instructionsViewByTask.update((views) => ({ ...views, [task.tempId]: view }));
    }

    private pruneInstructionsViews(tasks: AgentNodeTaskUi[]): void {
        this.instructionsViewByTask.update((views) => {
            const liveIds = new Set(tasks.map((task) => task.tempId));
            const entries = Object.entries(views).filter(([tempId]) => liveIds.has(tempId));
            return entries.length === Object.keys(views).length ? views : Object.fromEntries(entries);
        });
    }

    toggleRightPaneField(): void {
        const pane = this.effectiveRightPane();
        if (!pane) return;
        const next: RightPaneSelection = {
            taskIndex: pane.taskIndex,
            field: pane.field === 'instructions' ? 'schema' : 'instructions',
        };
        this.resyncRightSchemaDraft(next);
        this.rightPane.set(next);
    }

    onRightInstructionsInput(value: string): void {
        const task = this.selectedTask();
        if (!task) return;
        this.updateSelectedTaskField(task.tempId, { instructions: value });
    }

    insertInputToInstructions(name: string): void {
        if (!this.isExpanded()) {
            // No instructions editor exists in the collapsed layout — insert at the caret of the
            // selected task's instructions cell in the table instead of expanding the panel.
            const pane = this.effectiveRightPane();
            if (!pane) return;
            this.tasksTable()?.insertIntoInstructionsAtCursor(pane.taskIndex, name);
            return;
        }

        if (this.effectiveRightPane()?.field === 'schema') {
            this.toggleRightPaneField();
        }
        if (this.instructionsView() === 'preview') {
            this.setInstructionsView('edit');
        }
        setTimeout(() => this.rightInstructionsTextarea()?.insertAtCursor(name));
    }

    copyRightInstructions(): void {
        this.copyToClipboard(this.selectedTask()?.instructions ?? '');
    }

    rightSchemaText(): string {
        const task = this.selectedTask();
        if (!task) return '{}';
        const draft = this.rightSchemaDrafts()[task.tempId];
        return draft !== undefined ? draft : this.stringifySchema(task.output_schema);
    }

    rightSchemaError(): string {
        const task = this.selectedTask();
        if (!task) return '';
        return this.rightSchemaErrors()[task.tempId] ?? '';
    }

    onRightSchemaChange(json: string): void {
        const task = this.selectedTask();
        if (!task) return;

        this.rightSchemaDrafts.update((drafts) => ({ ...drafts, [task.tempId]: json }));

        const trimmed = json.trim();
        try {
            const parsed = trimmed === '' ? {} : JSON.parse(trimmed);
            this.updateSelectedTaskField(task.tempId, { output_schema: parsed, output_schema_invalid: false });
            this.setRightSchemaError(task.tempId, isValidOutputSchema(parsed) ? '' : OUTPUT_SCHEMA_RULE_ERROR);
        } catch {
            this.updateSelectedTaskField(task.tempId, { output_schema_invalid: true });
            this.setRightSchemaError(task.tempId, OUTPUT_SCHEMA_JSON_ERROR);
        }
    }

    private selectRightPane(selection: RightPaneSelection): void {
        const current = this.rightPane();
        if (current && current.taskIndex === selection.taskIndex && current.field === selection.field) return;
        this.resyncRightSchemaDraft(selection);
        this.rightPane.set(selection);
    }

    private resyncRightSchemaDraft(selection: RightPaneSelection): void {
        const current = this.rightPane();
        if (current && current.taskIndex === selection.taskIndex && current.field === selection.field) {
            return;
        }
        const task = this.tasks()[selection.taskIndex];
        if (!task || task.output_schema_invalid) return;
        this.rightSchemaDrafts.update((drafts) => {
            if (!(task.tempId in drafts)) return drafts;
            return Object.fromEntries(Object.entries(drafts).filter(([key]) => key !== task.tempId));
        });
    }

    private setRightSchemaError(tempId: string, message: string): void {
        this.rightSchemaErrors.update((errors) => {
            if (!message) {
                if (!(tempId in errors)) return errors;
                return Object.fromEntries(Object.entries(errors).filter(([key]) => key !== tempId));
            }
            return { ...errors, [tempId]: message };
        });
    }

    addTask(): void {
        const newTask: AgentNodeTaskUi = {
            tempId: generateUuid(),
            name: '',
            instructions: '',
            output_schema: {},
            output_schema_invalid: false,
            contextRefs: [],
        };
        this.onTasksChange([...this.tasks(), newTask]);
    }

    initializeForm(): FormGroup {
        const data = this.node().data;

        this.agentDefinitionId.set(data.agent_definition ?? null);
        this.selectedSurfaceIds.set(data.surface_list ?? []);
        this.inlineSurface.set(data.inline_surface ?? null);
        this.tasks.set(this.cloneTasks(data.tasks ?? []));
        this.rightPane.set(null);
        this.rightSchemaDrafts.set({});
        this.rightSchemaErrors.set({});
        this.instructionsViewByTask.set({});

        const form = this.fb.group({
            node_name: [this.node().node_name, this.createNodeNameValidators()],
            input_map: this.fb.array([]),
            output_variable_path: [this.node().output_variable_path || ''],
            agent_definition: [data.agent_definition ?? null, Validators.required],
            tasksValidity: [true, this.tasksValidator()],
        });

        this.initializeInputMap(form);

        return form;
    }

    createUpdatedNode(): AgentNodeModel {
        const inputMapValue = inputMapFromRows(this.inputMapPairs.getRawValue());

        return {
            ...this.node(),
            node_name: this.form.value.node_name,
            input_map: inputMapValue,
            output_variable_path: this.form.value.output_variable_path || null,
            data: {
                ...this.node().data,
                name: this.form.value.node_name || 'Agent Node',
                agent_definition: this.agentDefinitionId(),
                surface_list: this.selectedSurfaceIds(),
                inline_surface: this.inlineSurface(),
                tasks: this.tasks(),
            },
        };
    }

    private tasksValidator(): ValidatorFn {
        return (): ValidationErrors | null => {
            const tasks = this.tasks();
            if (!tasks || tasks.length === 0) {
                return { tasksRequired: true };
            }
            const trimmedNames = tasks.map((t) => (t.name ?? '').trim());
            if (trimmedNames.some((n) => n === '')) {
                return { taskNameRequired: true };
            }
            const seen = new Set<string>();
            for (const n of trimmedNames) {
                if (seen.has(n)) return { taskNameDuplicate: true };
                seen.add(n);
            }
            if (tasks.some((t) => !(t.instructions ?? '').trim())) {
                return { taskInstructionsRequired: true };
            }
            return null;
        };
    }

    private updateSelectedTaskField(tempId: string, patch: Partial<AgentNodeTaskUi>): void {
        this.tasks.update((tasks) => tasks.map((t) => (t.tempId === tempId ? { ...t, ...patch } : t)));
        this.form.get('tasksValidity')?.updateValueAndValidity();
        this.sidePanelService.triggerAutosave();
        this.notifyExternalChange();
    }

    private stringifySchema(schema: Record<string, unknown> | null | undefined): string {
        if (!schema || Object.keys(schema).length === 0) return '{}';
        try {
            return JSON.stringify(schema, null, 2);
        } catch {
            return '{}';
        }
    }

    private copyToClipboard(text: string): void {
        navigator.clipboard
            .writeText(text)
            .then(() => this.toastService.success('Copied to clipboard!', 3000, 'bottom-right'))
            .catch(() => this.toastService.error('Failed to copy', 3000, 'top-right'));
    }

    private clampRightPane(tasks: AgentNodeTaskUi[]): void {
        const pane = this.rightPane();
        if (!pane) return;
        if (tasks.length === 0) {
            this.rightPane.set(null);
        } else if (pane.taskIndex >= tasks.length) {
            const next: RightPaneSelection = { taskIndex: 0, field: 'instructions' };
            this.resyncRightSchemaDraft(next);
            this.rightPane.set(next);
        }
    }

    /**
     * After a full graph save, `patchFlowStateWithBackendIds` reconciles freshly created
     * tasks' backend `id`s (and any sibling `contextRefs` that referenced them by `tempId`)
     * into the flow-state node model. That patched node reaches this panel via the SAME
     * `node()` input signal (new object reference, same node id) — but `shouldReinitializeForm`
     * only re-runs `initializeForm()` on a node-ID change, so the panel's own `tasks` signal
     * would otherwise keep holding the id-less copies forever. On the NEXT save those rows
     * would be sent as `temp_id`-only again, causing the backend to delete + recreate the
     * same tasks.
     *
     * IMPORTANT (timing): `graphSaved$` is a plain RxJS Subject fired synchronously right
     * after `flowService.setFlow(patchedFlow)` (see flow-visual-programming.component.ts's
     * `saveFlowState`/`saveNodeToBackend`). This handler therefore runs in the SAME
     * synchronous call stack. `this.node()` is a component INPUT bound through
     * `NgComponentOutlet`'s `ngComponentOutletInputs` (node-panel-shell.component.ts) — inputs
     * only receive their new value on Angular's NEXT change-detection pass, so reading
     * `this.node()` here would still yield the PRE-patch node. `SidePanelService.selectedNode`
     * is a `computed()` over `flowService.nodes()`, which recomputes the instant it's read —
     * it reflects the patched state synchronously. Read the patched node from there instead.
     *
     * Matches local rows to the incoming (patched) node's rows by `tempId` and adopts only
     * the reconciled `id` (and any resolved sibling `contextRefs`) — never overwrites
     * name/instructions/schema or any other in-progress user edit. Re-baselines the dirty
     * snapshot afterwards so this silent reconciliation never flashes the Save button.
     */
    private mergeReconciledTaskIdsAfterSave(): void {
        const currentNode = this.sidePanelService.selectedNode();
        if (!currentNode || currentNode.id !== this.node().id || currentNode.type !== NodeType.AGENT) return;

        const incomingTasks = currentNode.data.tasks ?? [];
        if (incomingTasks.length === 0) return;

        const incomingByTempId = new Map<string, AgentNodeTaskUi>();
        const resolvedIdByTempId = new Map<string, number>();
        for (const t of incomingTasks) {
            if (!t.tempId) continue;
            incomingByTempId.set(t.tempId, t);
            if (t.id != null) resolvedIdByTempId.set(t.tempId, t.id);
        }
        if (incomingByTempId.size === 0) return;

        let changed = false;
        const merged = this.tasks().map((task) => {
            const incoming = incomingByTempId.get(task.tempId);
            if (!incoming) return task;

            let next = task;

            if (next.id == null && incoming.id != null) {
                next = { ...next, id: incoming.id };
                changed = true;
            }

            if (next.contextRefs?.length && resolvedIdByTempId.size > 0) {
                let refsChanged = false;
                const nextRefs = next.contextRefs.map((ref) => {
                    if (ref.id == null && ref.tempId != null) {
                        const resolvedId = resolvedIdByTempId.get(ref.tempId);
                        if (resolvedId != null) {
                            refsChanged = true;
                            return { id: resolvedId };
                        }
                    }
                    return ref;
                });
                if (refsChanged) {
                    next = { ...next, contextRefs: nextRefs };
                    changed = true;
                }
            }

            return next;
        });

        if (!changed) return;

        this.tasks.set(merged);
        this.onSaveSilently();
    }

    private cloneTasks(tasks: AgentNodeTaskUi[]): AgentNodeTaskUi[] {
        return tasks.map((t) => ({
            ...t,
            output_schema: t.output_schema ? { ...t.output_schema } : {},
            contextRefs: t.contextRefs ? t.contextRefs.map((r) => ({ ...r })) : [],
        }));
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
