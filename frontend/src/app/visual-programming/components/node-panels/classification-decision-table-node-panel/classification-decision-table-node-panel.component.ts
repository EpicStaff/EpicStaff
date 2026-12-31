import { _IdGenerator } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { NgTemplateOutlet } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    signal,
    TemplateRef,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormArray, FormGroup, FormsModule, ReactiveFormsModule } from '@angular/forms';
import { readonly } from '@angular/forms/signals';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';
import {
    ActionDropdownButtonComponent,
    ActionDropdownItem,
    AppSvgIconComponent,
    ButtonComponent,
    ColumnResizeDividerComponent,
    ConfirmationDialogService,
    createColumnWidthState,
    CustomInputComponent,
    ExecutionTimeoutFieldComponent,
    ExecutionTimeoutFormField,
    HelpTooltipComponent,
    HintMessageComponent,
    JsonEditorComponent,
    largeDialogShellConfig,
    LlmModelSelectorComponent,
    SelectComponent,
    SelectItem,
    StatusBadgeComponent,
    TooltipComponent,
} from '@shared/components';
import { HasPermissionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import {
    ActionCode,
    DefaultConfigOption,
    effectiveLlmConfigId,
    LlmConfigSelection,
    noDefaultConfigHint,
    NodeType,
    ResourceCode,
    USE_DEFAULT_CONFIG,
    useDefaultConfigLabel,
} from '@shared/models';
import {
    BinnedModelConfigsService,
    DecisionConfigStorageService,
    DefaultModelsStorageService,
    ExecutionTimeoutLimitsStorageService,
    FullLLMConfigService,
    SecretsStorageService,
} from '@shared/services';
import {
    codeSuggestionKeyLabel,
    escapeHtml,
    formatNodeLabel,
    getProviderIconPath,
    SECRET_CODE_NEEDS_USE_MESSAGE,
} from '@shared/utils';
import { catchError, EMPTY, Subject } from 'rxjs';
import { debounceTime } from 'rxjs/operators';

import { ExportFormat } from '../../../../core/models/transfer-job.model';
import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { TransferExportService } from '../../../../core/services/transfer-export.service';
import { TransferJobsService } from '../../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { CODE_DIFF_HINT_EXPAND_EDITOR, CODE_DIFF_HINT_EXPAND_PANEL } from '../../../core/constants/code-diff-hints';
import { OUTPUT_SCHEMA_EXAMPLE_HINT } from '../../../core/constants/output-schema-example-hint';
import { IfFlowEditableDirective } from '../../../core/directives/if-flow-editable.directive';
import {
    cdtDefaultLlmFields,
    cdtDefaultLlmSelection,
    clearBinnedCdtConfigs,
} from '../../../core/helpers/cdt-default-llm.util';
import { generatePortsForClassificationDecisionTableNode } from '../../../core/helpers/helpers';
import { getClassificationTableVisualHeight, TABLE_NODE_WIDTH } from '../../../core/helpers/node-size.util';
import { loadedOrgDefaultConfigId } from '../../../core/helpers/org-default-models.util';
import { getNodeStorageGrants, storageGrantLockOf } from '../../../core/helpers/storage-grants.util';
import { CdtSection, reconcileCdtSections } from '../../../core/models/cdt-section.model';
import {
    ClassificationDecisionTableData,
    PromptConfig,
} from '../../../core/models/classification-decision-table.model';
import { ConditionGroup } from '../../../core/models/decision-table.model';
import { ClassificationDecisionTableNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { CdtExplanationStoreService } from '../../../services/cdt-explanation-store.service';
import { FlowService } from '../../../services/flow.service';
import { FlowDiffStateService } from '../../../services/flow-diff-state.service';
import { NodeSaveErrorsStore } from '../../../services/node-save-errors.store';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { UndoRedoService } from '../../../services/undo-redo.service';
import {
    changesAnyFieldIn,
    codeChangeFor,
    FieldName,
    keyedItemJsonChangeFor,
    linkedEntityFormat,
    mapFieldRowChanges,
} from '../../../utils/diff';
import {
    isValidOutputSchema,
    OUTPUT_SCHEMA_JSON_ERROR,
    OUTPUT_SCHEMA_RULE_ERROR,
} from '../../../utils/validation/output-schema.validator';
import { CodeDiffViewComponent } from '../../code-diff-view/code-diff-view.component';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { InputMapComponent } from '../../input-map/input-map.component';
import { inputMapFromRows } from '../../input-map/input-map-rows';
import {
    MissingReferenceNoteComponent,
    ROUTE_DIFF_FIELDS,
} from '../../missing-reference-note/missing-reference-note.component';
import { NodeSecretsFieldComponent } from '../../node-secrets-field/node-secrets-field.component';
import { routeTargetFormat } from '../shared/diff/route-target-format';
import { NodeSaveErrorsComponent } from '../shared/node-save-errors/node-save-errors.component';
import { StorageGrantsFieldComponent } from '../shared/storage-grants-field/storage-grants-field.component';
import {
    CDT_HEADER_COLLAPSE_AT,
    CDT_HEADER_COLLAPSE_MIN_SCROLLABLE,
    CDT_HEADER_EXPAND_AT,
    CDT_ROUTE_CONTINUE_COPY,
} from './cdt.constants';
import { CdtDecisionModelEntryComponent } from './cdt-decision-model-entry/cdt-decision-model-entry.component';
import { routePortIdsWithTarget } from './cdt-decision-tree-dialog/cdt-decision-tree.builder';
import { CdtDecisionTreeInput, CdtTreeLlmOption } from './cdt-decision-tree-dialog/cdt-decision-tree.model';
import { CdtDecisionTreeDialogComponent } from './cdt-decision-tree-dialog/cdt-decision-tree-dialog.component';
import { explainKeyMovesForRuleEdit } from './cdt-decision-tree-dialog/cdt-explain.identity';
import { cdtPromptCardChanges, CdtPromptCardMark, KEPT_PROMPT_CARD } from './cdt-prompt-card-changes';
import { cdtRowChanges } from './classification-decision-table-grid/cdt-row-changes';
import {
    CdtEnableContinueRequest,
    CdtRuleIdentityEdit,
    ClassificationDecisionTableGridComponent,
} from './classification-decision-table-grid/classification-decision-table-grid.component';

type TabType = 'table' | 'precomputation' | 'postcomputation' | 'prompts';

@Component({
    selector: 'app-classification-decision-table-node-panel',
    imports: [
        TooltipOnOverflowDirective,
        ReactiveFormsModule,
        FormsModule,
        NgTemplateOutlet,
        CustomInputComponent,
        ClassificationDecisionTableGridComponent,
        CdtDecisionModelEntryComponent,
        LlmModelSelectorComponent,
        InputMapComponent,
        CodeEditorComponent,
        HelpTooltipComponent,
        AppSvgIconComponent,
        ButtonComponent,
        ActionDropdownButtonComponent,
        SelectComponent,
        NodeSecretsFieldComponent,
        ColumnResizeDividerComponent,
        JsonEditorComponent,
        HasPermissionDirective,
        IfFlowEditableDirective,
        ExecutionTimeoutFieldComponent,
        HintMessageComponent,
        MatTooltipModule,
        MissingReferenceNoteComponent,
        DiffFieldMarkComponent,
        CodeDiffViewComponent,
        HintMessageComponent,
        StorageGrantsFieldComponent,
        NodeSaveErrorsComponent,
        StatusBadgeComponent,
        TooltipComponent,
    ],
    templateUrl: './classification-decision-table-node-panel.component.html',
    styleUrls: [
        './classification-decision-table-node-panel.component.scss',
        './classification-decision-table-node-panel.diff-marks.scss',
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ClassificationDecisionTableNodePanelComponent extends BaseSidePanel<ClassificationDecisionTableNodeModel> {
    public override readonly isExpanded = input<boolean>(true);
    public readonly graphId = input<number | null>(null);
    public readonly headerActionsTemplate = viewChild<TemplateRef<unknown>>('headerActionsTpl');
    private readonly addPromptButton = viewChild<ButtonComponent>('addPromptButton');
    private readonly nodeHeader = viewChild<ElementRef<HTMLElement>>('nodeHeader');

    protected readonly routeDiffFields = ROUTE_DIFF_FIELDS;
    /**
     * Changes tab of a version preview, widened panel: a changed pre / post-computation code, shown as a diff in the
     * code column of its tab. The narrow panel's editor gets the field mark instead.
     */
    protected readonly preCodeDiff = computed(() =>
        this.isExpanded() ? codeChangeFor(this.panelDiff(), 'pre_computation.code') : null
    );
    protected readonly postCodeDiff = computed(() =>
        this.isExpanded() ? codeChangeFor(this.panelDiff(), 'post_computation.code') : null
    );
    /** The field the mark around a code column looks up; none while the column shows the diff instead. */
    protected readonly preCodeMarkField = computed<FieldName | null>(() =>
        this.preCodeDiff() ? null : 'pre_computation.code'
    );
    protected readonly postCodeMarkField = computed<FieldName | null>(() =>
        this.postCodeDiff() ? null : 'post_computation.code'
    );
    /** Changes tab of a version preview: a restore changes something shown on the tab, which flags its link. */
    protected readonly preComputationChanged = computed(() => changesAnyFieldIn(this.panelDiff(), ['pre_computation']));
    protected readonly postComputationChanged = computed(() =>
        changesAnyFieldIn(this.panelDiff(), ['post_computation'])
    );
    /** Any change of a prompt: the diff names a prompt and its fields by its item (`prompts[]`, `prompts[].prompt_text`). */
    protected readonly promptsChanged = computed(() => changesAnyFieldIn(this.panelDiff(), ['prompts[]']));
    /**
     * Changes tab of a version preview: what a restore does to each Input List row of the pre / post-computation. The
     * input map is diffed as one value, so its keys are compared here. `null` anywhere else.
     */
    protected readonly preInputMapRowChanges = computed(() =>
        mapFieldRowChanges(this.panelDiff(), 'pre_computation.input_map')
    );
    protected readonly postInputMapRowChanges = computed(() =>
        mapFieldRowChanges(this.panelDiff(), 'post_computation.input_map')
    );
    /** Changes tab of a version preview: what a restore does to the prompt cards; `null` anywhere else. */
    private readonly promptCardChanges = computed(() => cdtPromptCardChanges(this.panelDiff()));
    protected readonly removedPrompts = computed(() => this.promptCardChanges()?.removed ?? []);
    /** How a diff tooltip names an LLM config: by its name, also in the recycle bin, else as "LLM #id" (gone). */
    protected readonly llmFormat = linkedEntityFormat(
        'LLM',
        (id) =>
            this.llmConfigOptions().find((option) => option.id === id)?.label ??
            this.binnedModelConfigs.labelOf('llm', Number(id))
    );
    /**
     * The organization's default Classification Decision Table config: its id, null when it has none, undefined while
     * the defaults are loading or failed to load.
     */
    private readonly orgDefaultLlmId = computed(() =>
        loadedOrgDefaultConfigId(this.defaultModelsStorage, 'cdt_llm_config')
    );
    /**
     * "Use Default" in the Default LLM select, disabled with where to set a default only while the organization
     * is known to have none.
     */
    protected readonly defaultLlmOption = computed<DefaultConfigOption>(() => ({
        configId: this.orgDefaultLlmId(),
        unavailableHint: noDefaultConfigHint('Classification Decision Table'),
    }));
    /** The Default LLM chosen in the form; follows its control, which `initializeForm` builds anew for each node. */
    private readonly defaultLlmSelection = signal<LlmConfigSelection>(null);
    /**
     * The config a prompt without its own LLM runs with: the chosen Default LLM, or the organization's default while
     * "Use Default" is chosen; null when there is none or that default is not known yet.
     */
    protected readonly effectiveDefaultLlmId = computed<number | null>(() =>
        effectiveLlmConfigId(this.defaultLlmSelection(), this.orgDefaultLlmId() ?? null)
    );
    /** Id of the Default LLM label, which names its model select for screen readers. */
    protected readonly defaultLlmLabelId = inject(_IdGenerator).getId('cdt-default-llm-label-');
    /** How a diff tooltip names the Default LLM: a config as `llmFormat` does, or "Use Default · model · config". */
    protected readonly defaultLlmFormat = (value: unknown): string => {
        if (value !== USE_DEFAULT_CONFIG) return this.llmFormat(value);
        const defaultId = this.orgDefaultLlmId();
        const defaultConfig = this.llmConfigs().find((config) => config.id === defaultId);
        return useDefaultConfigLabel({
            modelName: defaultConfig?.modelDetails?.name,
            configName: defaultConfig?.custom_name ?? this.binnedModelConfigs.labelOf('llm', defaultId),
        });
    };
    /** Changes tab of a version preview: the changed output schema of the prompt in the side editor, as a JSON diff. */
    protected readonly sideSchemaDiff = computed(() => {
        const prompt = this.sideEditorPrompt();
        if (!prompt || this.sideEditorView() !== 'schema') return null;
        return keyedItemJsonChangeFor(this.panelDiff(), 'prompts', prompt.id, 'output_schema');
    });
    protected readonly schemaDiffHint = CODE_DIFF_HINT_EXPAND_EDITOR;

    private readonly panelDiff = inject(NODE_PANEL_DIFF);
    private readonly diffState = inject(FlowDiffStateService);
    private readonly nodeSaveErrors = inject(NodeSaveErrorsStore);
    private readonly isMac = inject(PLATFORM_IS_MAC);
    private flowService = inject(FlowService);
    private undoRedoService = inject(UndoRedoService);

    // Extract graph ID once at construction — URL is /flows/:id and doesn't change while panel is open
    private readonly graphIdFromUrl = (() => {
        const match = window.location.pathname.match(/\/flows\/(\d+)/);
        return match?.[1] ?? '0';
    })();

    // Storage key: graphId + the number the server gave the node (its node_number). A save that gives a
    // new table another number than it showed carries the stored layout to the new key.
    readonly gridStorageId = computed(() => {
        const nodeNum = this.node().nodeNumber ?? this.node().backendId ?? 0;
        return `${this.graphIdFromUrl}_${nodeNum}`;
    });
    private cdr = inject(ChangeDetectorRef);
    private fullLlmConfigService = inject(FullLLMConfigService);
    private readonly decisionConfigStorage = inject(DecisionConfigStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private sanitizer = inject(DomSanitizer);

    public activeTab = signal<TabType>('table');
    public headerCollapsed = signal<boolean>(false);

    protected readonly sidebarWidth = createColumnWidthState('cdt-computation', 350);
    protected readonly isSidebarCollapsed = signal<boolean>(false);
    protected readonly promptsListWidth = createColumnWidthState('cdt-prompts-list', 420);

    public conditionGroups = signal<ConditionGroup[]>([]);
    public sections = signal<CdtSection[]>([]);
    /** Changes tab of a version preview: what a restore does to the grid's rows; `null` anywhere else. */
    protected readonly rowChanges = computed(() =>
        cdtRowChanges(this.panelDiff(), this.conditionGroups(), this.sections(), (key) =>
            this.diffState.nodeIdOfKey(key)
        )
    );
    /** A route's tooltip names the node it leads to on the canvas. */
    protected readonly routeTargetFormat = routeTargetFormat(
        (key) => this.diffState.nodeIdOfKey(key),
        () => this.flowService.nodes()
    );
    public prompts = signal<Record<string, PromptConfig>>({});
    /**
     * Route-code output ports wired to a canvas node, resolved like the decision
     * tree does: unsaved grid rows plus the canvas node's `next_node` and
     * connections. Equal sets compare equal so the grid refreshes only when the
     * answer changes.
     */
    protected readonly routePortIdsWithTarget = computed<ReadonlySet<string>>(
        () =>
            routePortIdsWithTarget(this.conditionGroups(), {
                nodeId: this.node().id,
                canvasRows: this.node().data.table?.condition_groups ?? [],
                connections: this.flowService.connections(),
            }),
        { equal: (previous, next) => previous.size === next.size && [...next].every((portId) => previous.has(portId)) }
    );
    /**
     * This node as the canvas holds it right now. `node()` is the same node, but it
     * reaches the panel through the shell's bindings one change detection after the
     * canvas changes — and the shell runs its autosave earlier in that same pass. So
     * what another writer has just put on the canvas node is read here, not off
     * `node()`; see `createUpdatedNode`.
     */
    private readonly canvasNode = computed(() => {
        const nodeId = this.node().id;
        const node = this.flowService.nodes().find((candidate) => candidate.id === nodeId);
        return node?.type === NodeType.CLASSIFICATION_TABLE ? node : null;
    });
    public readonly llmConfigs = this.fullLlmConfigService.fullLLMConfigs;
    public editingPromptId = signal<string | null>(null);
    public sideEditorPromptId = signal<string | null>(null);
    public sideEditorView = signal<'schema' | 'prompt'>('schema');
    public pendingPromptName = signal<string>('');
    public newPromptId = '';
    public readonly outputSchemaExampleHint = OUTPUT_SCHEMA_EXAMPLE_HINT;
    protected readonly codeDiffHint = CODE_DIFF_HINT_EXPAND_PANEL;
    protected readonly secretCodeLockedMessage = SECRET_CODE_NEEDS_USE_MESSAGE;
    private readonly schemaDrafts = signal<Record<string, string>>({});
    private readonly schemaErrors = signal<Record<string, string>>({});

    public preCode: string = '';
    public postCode: string = '';
    protected preExecutionTimeout!: ExecutionTimeoutFormField;
    protected postExecutionTimeout!: ExecutionTimeoutFormField;
    /** Changing the selection needs Secrets:Use and an editable flow (not a Viewer, not a version preview). */
    public readonly canEditSecrets = computed(
        () => !this.isReadOnly() && this.permissionsService.canEditSecrets(ResourceCode.Flows)
    );
    /** Why the pre-computation code and what steers it may not be edited (see `storageGrantLock`), else `null`. */
    protected readonly preStorageGrantLock = computed(() => this.slotLock('pre'));
    /** Why the post-computation code and what steers it may not be edited (see `storageGrantLock`), else `null`. */
    protected readonly postStorageGrantLock = computed(() => this.slotLock('post'));
    protected readonly isPreReadOnly = computed(() => this.isReadOnly() || this.preStorageGrantLock() !== null);
    protected readonly isPostReadOnly = computed(() => this.isReadOnly() || this.postStorageGrantLock() !== null);
    public readonly preSecretsTooltip = computed(() =>
        this.canEditSecrets()
            ? `Secrets this pre-computation code can access at runtime — create and manage secrets under Settings → Secrets. Press ${codeSuggestionKeyLabel(this.isMac)} in the code editor to insert get_secret('name').`
            : this.isReadOnly()
              ? 'Secrets assigned to this pre-computation code.'
              : "Secrets already assigned to this pre-computation code. You don't have permission to change which secrets are selected."
    );
    public readonly postSecretsTooltip = computed(() =>
        this.canEditSecrets()
            ? `Secrets this post-computation code can access at runtime — create and manage secrets under Settings → Secrets. Press ${codeSuggestionKeyLabel(this.isMac)} in the code editor to insert get_secret('name').`
            : this.isReadOnly()
              ? 'Secrets assigned to this post-computation code.'
              : "Secrets already assigned to this post-computation code. You don't have permission to change which secrets are selected."
    );
    /**
     * A block's code reads secrets and the user lacks Secrets:Use: that code is locked, the rest is not.
     */
    protected readonly isPreCodeLocked = computed(
        () =>
            !this.isReadOnly() &&
            this.flowReadOnly.isSecretCodeLocked(this.node().data.table?.pre_computation?.secret_ids ?? [])
    );
    protected readonly isPostCodeLocked = computed(
        () =>
            !this.isReadOnly() &&
            this.flowReadOnly.isSecretCodeLocked(this.node().data.table?.post_computation?.secret_ids ?? [])
    );
    public readonly preSelectedSecretIds = signal<number[]>([]);
    public readonly postSelectedSecretIds = signal<number[]>([]);
    public readonly preSecretNames = computed(() =>
        this.canEditSecrets()
            ? this.secretsStorageService.namesForIds(this.preSelectedSecretIds())
            : ((this.node().data as { table?: ClassificationDecisionTableData })?.table?.pre_computation
                  ?.secret_names ?? [])
    );
    public readonly postSecretNames = computed(() =>
        this.canEditSecrets()
            ? this.secretsStorageService.namesForIds(this.postSelectedSecretIds())
            : ((this.node().data as { table?: ClassificationDecisionTableData })?.table?.post_computation
                  ?.secret_names ?? [])
    );
    private readonly codeChange$ = new Subject<void>();
    private sidePanelService = inject(SidePanelService);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);
    private readonly toastService = inject(ToastService);
    private readonly dialog = inject(Dialog);
    private readonly injector = inject(Injector);
    private readonly secretsStorageService = inject(SecretsStorageService);
    private readonly executionTimeoutLimits = inject(ExecutionTimeoutLimitsStorageService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly explanationStore = inject(CdtExplanationStoreService);
    private readonly savedFlowStateService = inject(SavedFlowStateService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);

    // Sub-FormGroups for InputMapComponent in pre/post tabs.
    public preInputForm!: FormGroup;
    public postInputForm!: FormGroup;

    public promptEntries = computed(() => {
        const p = this.prompts();
        return Object.entries(p).map(([id, config]) => ({ id, ...config }));
    });

    /** Per prompt key, why the last save refused its text, until it is edited. */
    protected readonly promptTextSaveErrors = computed<ReadonlyMap<string, readonly string[]>>(() => {
        const nodeId = this.node().id;
        return new Map(
            Object.entries(this.prompts()).map(([key, prompt]) => [
                key,
                this.nodeSaveErrors.fieldMessages(nodeId, 'prompt_text', prompt.prompt_text ?? '', {
                    list: 'prompt_configs',
                    key,
                }),
            ])
        );
    });

    public sideEditorPrompt = computed(() => {
        const id = this.sideEditorPromptId();
        if (!id) return null;
        const config = this.prompts()[id];
        return config ? { id, ...config } : null;
    });

    private preInputMapVersion = signal(0);
    private postInputMapVersion = signal(0);

    public preInputMapKeys = computed(() => {
        this.preInputMapVersion();
        if (!this.form) return [];
        const arr = this.form.get('pre_input_map') as FormArray;
        if (!arr) return [];
        return arr.controls.map((ctrl) => ctrl.value?.key?.trim()).filter((k: string) => !!k);
    });

    public postInputMapKeys = computed(() => {
        this.postInputMapVersion();
        if (!this.form) return [];
        const arr = this.form.get('post_input_map') as FormArray;
        if (!arr) return [];
        return arr.controls.map((ctrl) => ctrl.value?.key?.trim()).filter((k: string) => !!k);
    });

    public inputMapVariableNames = computed(() => {
        this.preInputMapVersion();
        if (!this.form) return [];
        const arr = this.form.get('pre_input_map') as FormArray;
        if (!arr) return [];
        return arr.controls
            .map((ctrl) => {
                const val = (ctrl.value?.value || '').trim();
                if (val.startsWith('variables.')) {
                    return val.substring('variables.'.length);
                }
                return null;
            })
            .filter((k: string | null): k is string => !!k);
    });

    public domainKeys = computed(() => {
        const state = this.flowService.startNodeInitialState();
        if (!state || typeof state !== 'object') return [];
        const obj = state as Record<string, unknown>;
        const vars = obj['variables'];
        if (vars && typeof vars === 'object') {
            return Object.keys(vars as Record<string, unknown>);
        }
        return [];
    });

    public readonly llmConfigOptions = computed<CdtTreeLlmOption[]>(() =>
        this.llmConfigs().map((c) => ({
            id: c.id,
            label: c.custom_name || `LLM #${c.id}`,
            modelName: c.modelDetails?.name ?? null,
            providerIcon: getProviderIconPath(c.providerDetails?.name),
            // Read straight off the list endpoint, so the decision-tree picker can
            // grey out a config that has no credential instead of failing on it.
            hasApiKey: c.api_key_secret_id != null,
        }))
    );
    /** Names the fallback LLM selector: the id of its label's text. */
    protected readonly fallbackLlmLabelId = inject(_IdGenerator).getId('cdt-fallback-llm-label-');

    constructor() {
        super();
        effect(() => {
            const node = this.node();
            const nodePrompts = ((node?.data as { table?: ClassificationDecisionTableData })?.table?.prompts ??
                {}) as Record<string, PromptConfig>;
            const current = untracked(() => this.prompts());
            const updated = { ...current };
            let changed = false;
            for (const [key, cfg] of Object.entries(nodePrompts)) {
                const typedCfg = cfg as PromptConfig;
                if (typedCfg.backendId != null && (updated[key] as PromptConfig | undefined)?.backendId == null) {
                    updated[key] = { ...(updated[key] as PromptConfig), backendId: typedCfg.backendId };
                    changed = true;
                }
            }
            if (changed) this.prompts.set(updated);
        });
        effect(() => {
            const node = this.node();
            untracked(() => this.dropBinnedLinksClearedOnCanvas(node));
        });
        this.codeChange$
            .pipe(debounceTime(300), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.sidePanelService.triggerAutosave());
        this.fullLlmConfigService.getFullLLMConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.decisionConfigStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        // A failed load leaves the defaults unknown: "Use Default" stays usable and shows no hint.
        this.defaultModelsStorage
            .loadDefaultModels()
            .pipe(
                catchError(() => EMPTY),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    public availableNodeItems = computed<SelectItem[]>(() => {
        const nodes = this.flowService.nodes();
        const currentNodeId = this.node().id;

        const nodeItems = nodes
            .filter(
                (node) =>
                    node.type !== NodeType.NOTE &&
                    node.type !== NodeType.START &&
                    node.type !== NodeType.WEBHOOK_TRIGGER &&
                    node.type !== NodeType.TELEGRAM_TRIGGER &&
                    node.id !== currentNodeId
            )
            .map((node) => ({
                value: node.id,
                name: node.node_name ? formatNodeLabel(node) : node.id,
            }));

        return [{ name: 'Unselected', value: '' }, ...nodeItems];
    });

    /** What a restore does to the card of a version prompt (Changes tab of a version preview). */
    protected promptCardMark(promptId: string): CdtPromptCardMark {
        return this.promptCardChanges()?.cards.get(promptId) ?? KEPT_PROMPT_CARD;
    }

    /** The diff path of one field of a prompt, as its field mark looks it up. */
    protected promptFieldPath(promptId: string, field: string): string {
        return `prompts[key=${promptId}].${field}`;
    }

    /**
     * Id of the "LLM Override" label of the prompt at `promptIndex`, which names its model select for screen readers.
     * Built from the position, never the prompt's name: a name may hold spaces, which split an `aria-labelledby` list.
     */
    protected promptLlmLabelId(promptIndex: number): string {
        return `${this.defaultLlmLabelId}-prompt-${promptIndex}`;
    }

    get activeColor(): string {
        return 'var(--accent-color)';
    }

    protected initializeForm(): FormGroup {
        const node = this.node();
        const tableData: ClassificationDecisionTableData =
            (node.data as { table?: ClassificationDecisionTableData }).table ?? this.getDefaultTableData();
        const nodes = this.flowService.nodes();
        const connections = this.flowService.connections();

        const findNodeId = (value: string | null, role: 'default' | 'error'): string => {
            if (value) {
                const foundNode = nodes.find((n) => n.id === value || n.node_name === value);
                if (foundNode) {
                    return foundNode.id;
                }
            }

            const portSuffix = role === 'default' ? 'decision-default' : 'decision-error';
            const portId = `${node.id}_${portSuffix}`;

            const connection = connections.find((c) => c.sourceNodeId === node.id && c.sourcePortId === portId);

            if (connection) {
                return connection.targetNodeId;
            }

            return value || '';
        };

        const defaultNext = findNodeId(tableData.default_next_node, 'default');
        const errorNext = findNodeId(tableData.next_error_node, 'error');

        const preComp = tableData.pre_computation || {
            code: tableData.pre_computation_code || '',
            input_map: tableData.pre_input_map || {},
            output_variable_path: tableData.pre_output_variable_path,
        };
        const postComp = tableData.post_computation || {
            code: tableData.post_computation_code || '',
            input_map: tableData.post_input_map || {},
            output_variable_path: tableData.post_output_variable_path,
        };

        this.preCode = preComp.code || '';
        this.postCode = postComp.code || '';
        this.preSelectedSecretIds.set(preComp.secret_ids ?? []);
        this.postSelectedSecretIds.set(postComp.secret_ids ?? []);

        const executionTimeoutLimits = this.executionTimeoutLimits.limits();
        this.preExecutionTimeout = new ExecutionTimeoutFormField(preComp.execution_timeout, executionTimeoutLimits);
        this.postExecutionTimeout = new ExecutionTimeoutFormField(postComp.execution_timeout, executionTimeoutLimits);
        const form = this.fb.group({
            node_name: [node.node_name, this.createNodeNameValidators()],
            pre_computation_code: [this.preCode],
            pre_input_map: this.fb.array([] as FormGroup[]),
            pre_output_variable_path: [preComp.output_variable_path || ''],
            post_computation_code: [this.postCode],
            post_input_map: this.fb.array([] as FormGroup[]),
            post_output_variable_path: [postComp.output_variable_path || ''],
            default_next_node: [defaultNext],
            next_error_node: [errorNext],
            default_llm_config: [cdtDefaultLlmSelection(tableData) as LlmConfigSelection],
            fallback_llm_config: [tableData.fallback_llm_config ?? null],
            pre_execution_timeout: this.preExecutionTimeout.control,
            post_execution_timeout: this.postExecutionTimeout.control,
            pre_storage_grants: [node.preStorageGrants],
            post_storage_grants: [node.postStorageGrants],
        });

        this.initializeInputMapArray(form, 'pre_input_map', preComp.input_map || {});
        this.initializeInputMapArray(form, 'post_input_map', postComp.input_map || {});

        // Build sub-forms for InputMapComponent.
        // InputMapComponent uses ControlContainer to find its parent FormGroup and then
        // looks up 'input_map' and 'test_input' arrays by name. By providing these sub-forms
        // via [formGroup] in the template, InputMapComponent finds the correct arrays.
        // 'test_input' is never persisted — it only exists to satisfy InputMapComponent.
        this.preInputForm = this.fb.group({
            input_map: this.fb.array([] as FormGroup[]),
            test_input: this.fb.array([] as FormGroup[]),
        });
        this.postInputForm = this.fb.group({
            input_map: this.fb.array([] as FormGroup[]),
            test_input: this.fb.array([] as FormGroup[]),
        });

        // Seed sub-form input_map arrays from the canonical arrays on the main form.
        this.seedSubFormInputMap(this.preInputForm, form.get('pre_input_map') as FormArray);
        this.seedSubFormInputMap(this.postInputForm, form.get('post_input_map') as FormArray);

        // Sync sub-form input_map → canonical array on main form whenever user edits.
        (this.preInputForm.get('input_map') as FormArray).valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((pairs: { key: string; value: string }[]) => {
                this.syncSubFormToMainArray(form, 'pre_input_map', pairs);
                this.preInputMapVersion.update((v) => v + 1);
                this.codeChange$.next();
            });

        (this.postInputForm.get('input_map') as FormArray).valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((pairs: { key: string; value: string }[]) => {
                this.syncSubFormToMainArray(form, 'post_input_map', pairs);
                this.postInputMapVersion.update((v) => v + 1);
                this.codeChange$.next();
            });

        this.defaultLlmSelection.set(form.get('default_llm_config')!.value);
        form.get('default_llm_config')!
            .valueChanges.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((selection: LlmConfigSelection) => this.defaultLlmSelection.set(selection));

        ['pre_output_variable_path', 'post_output_variable_path'].forEach((controlName) => {
            form.get(controlName)!
                .valueChanges.pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.codeChange$.next());
        });

        const groupsCopy = this.cloneConditionGroups(tableData.condition_groups || []);
        this.conditionGroups.set(groupsCopy);
        const sectionsCopy = this.cloneSections(tableData.sections ?? []);
        const referencedSectionIds = groupsCopy.map((group) => group.section ?? null);
        this.sections.set(reconcileCdtSections(sectionsCopy, referencedSectionIds));
        this.prompts.set({ ...(tableData.prompts || {}) });
        this.schemaDrafts.set({});
        this.schemaErrors.set({});

        this.activeTab.set('table');
        this.headerCollapsed.set(false);

        return form;
    }

    createUpdatedNode(): ClassificationDecisionTableNodeModel {
        const currentNode = this.node();
        const conditionGroups = this.cloneConditionGroups(this.conditionGroups() || []);

        const preInputMap = this.serializeInputMap('pre_input_map');
        const postInputMap = this.serializeInputMap('post_input_map');

        const tableData: ClassificationDecisionTableData = {
            pre_computation_code: this.preCode,
            post_computation_code: this.postCode,
            pre_computation: {
                // Keeps the stored fields the panel does not edit (entrypoint, global_kwargs).
                ...currentNode.data.table?.pre_computation,
                code: this.preCode,
                input_map: preInputMap,
                output_variable_path: this.form.value.pre_output_variable_path || undefined,
                secret_ids: this.preSelectedSecretIds(),
                secret_names: this.preSecretNames(),
                execution_timeout: this.preExecutionTimeout.value,
            },
            post_computation: {
                ...currentNode.data.table?.post_computation,
                code: this.postCode,
                input_map: postInputMap,
                output_variable_path: this.form.value.post_output_variable_path || undefined,
                secret_ids: this.postSelectedSecretIds(),
                secret_names: this.postSecretNames(),
                execution_timeout: this.postExecutionTimeout.value,
            },
            condition_groups: conditionGroups,
            sections: this.cloneSections(this.sections() || []),
            route_variable_name: 'route_code',
            default_next_node: this.form.value.default_next_node,
            next_error_node: this.form.value.next_error_node,
            ...cdtDefaultLlmFields(this.form.value.default_llm_config ?? null),
            fallback_llm_config: this.form.value.fallback_llm_config ?? null,
            prompts: { ...this.prompts() },
        };

        // Node height must match the rows actually rendered on the canvas (route rows —
        // or the "No condition groups" placeholder — plus Default and Error), so ports
        // line up horizontally with their connected target nodes. See node-size.util.ts.
        const updatedSize = {
            width: TABLE_NODE_WIDTH,
            height: getClassificationTableVisualHeight(conditionGroups),
        };

        const updatedPorts = generatePortsForClassificationDecisionTableNode(currentNode.id, conditionGroups);

        return {
            ...currentNode,
            // The canvas node's, never a copy off `node()`: this panel does not edit
            // explanations — the decision tree writes them, and a route code or name edit
            // moves them (`onRuleIdentityEdit`) — and the autosave carrying that edit runs
            // before `node()` has caught up with the move, so its copy would put the
            // explanations back under the keys they were just moved from.
            explanations: this.canvasNode()?.explanations ?? currentNode.explanations,
            preStorageGrants: this.form.get('pre_storage_grants')?.value ?? undefined,
            postStorageGrants: this.form.get('post_storage_grants')?.value ?? undefined,
            node_name: this.form.value.node_name,
            size: updatedSize,
            ports: updatedPorts,
            data: {
                name: this.form.value.node_name || 'Classification Decision Table',
                table: tableData,
            },
        };
    }

    /**
     * A save clears the binned links of a table that undo brought back. The form is not built again for the same node,
     * so it drops them here, or its next commit would put them back and the server would refuse the save.
     */
    private dropBinnedLinksClearedOnCanvas(node: ClassificationDecisionTableNodeModel): void {
        const clearLinks = (data: ClassificationDecisionTableNodeModel['data']): boolean =>
            clearBinnedCdtConfigs(node.type, data, this.binnedModelConfigs, this.orgDefaultLlmId());
        if (!this.form || clearLinks(structuredClone(node.data))) return;

        const held = structuredClone(this.createUpdatedNode().data);
        if (!clearLinks(held)) return;
        this.form.patchValue({
            default_llm_config: cdtDefaultLlmSelection(held.table),
            fallback_llm_config: held.table.fallback_llm_config,
        });
        this.prompts.set(held.table.prompts ?? {});
        this.updateBaseline((baseline) => {
            clearLinks(baseline.data);
            return baseline;
        });
    }

    private slotLock(slot: 'pre' | 'post'): string | null {
        const savedNode = this.savedFlowStateService.savedNode(this.node().id);
        return storageGrantLockOf(
            savedNode ? getNodeStorageGrants(savedNode, slot) : undefined,
            (resource, action) => this.permissionsService.can(resource, action),
            () => this.permissionsService.isActivePermissionsLoaded(),
            getNodeStorageGrants(this.node(), slot)
        );
    }

    public setActiveTab(tab: TabType): void {
        this.activeTab.set(tab);
    }

    public onOpenPromptLibrary(event: { action: 'create' } | { action: 'edit'; promptId: string }): void {
        this.setActiveTab('prompts');
        if (event.action === 'create') {
            this.addPrompt();
        } else {
            this.editingPromptId.set(event.promptId);
            this.pendingPromptName.set(event.promptId);
        }
    }

    public onGridSectionScroll(event: Event): void {
        const el = event.target as HTMLElement;
        this.applyHeaderCollapse(el.scrollTop, el.scrollHeight - el.clientHeight);
    }

    public onGridVerticalScroll(metrics: { scrollTop: number; scrollable: number }): void {
        this.applyHeaderCollapse(metrics.scrollTop, metrics.scrollable);
    }

    private applyHeaderCollapse(scrollTop: number, scrollable: number): void {
        const collapsed = this.headerCollapsed();
        // A note under a model select makes the header taller than the constant allows for.
        const headerHeight = this.nodeHeader()?.nativeElement.offsetHeight ?? 0;
        const minScrollable = Math.max(CDT_HEADER_COLLAPSE_MIN_SCROLLABLE, headerHeight + CDT_HEADER_EXPAND_AT);
        if (!collapsed && scrollable < minScrollable) return;

        const next = collapsed ? scrollTop > CDT_HEADER_EXPAND_AT : scrollTop > CDT_HEADER_COLLAPSE_AT;
        if (next === collapsed) return;
        this.headerCollapsed.set(next);
        this.cdr.markForCheck();
    }

    public onConditionGroupsChange(groups: ConditionGroup[]): void {
        this.conditionGroups.set(this.cloneConditionGroups(groups));
        this.cdr.markForCheck();
        this.sidePanelService.triggerAutosave();
    }

    /**
     * A rule's route code or name was edited, which can change the key its
     * explanations are filed under. Moves them to the new key on the canvas node
     * now, so the decision tree shows them — outdated — rather than nothing. The
     * edited rows follow in the grid's next `conditionGroupsChange`, and the autosave
     * that pushes them carries the moved explanations along (`createUpdatedNode`).
     *
     * An accepted trade-off: the move lands before the rows do. While the form is
     * invalid the autosave pushes nothing, and fixing the form — the common path —
     * pushes the edit to match. Leaving the panel instead discards the edit but not
     * the move — closing it says the changes were not saved, selecting another node
     * discards them silently. The text then sits under the new key while the row keeps
     * its old code, and the next explanation written drops it. The cache softens that only for
     * text generated in this browser — it holds what `set` and `move` wrote here, and
     * a move writes only the new key — and not at all for text loaded from the server.
     */
    public onRuleIdentityEdit(edit: CdtRuleIdentityEdit): void {
        if (this.isReadOnly()) return;

        const node = this.node();
        this.explanationStore.move(
            { nodeId: node.id, backendId: node.backendId },
            explainKeyMovesForRuleEdit(edit.rowsBefore, edit.rowsAfter, edit.rowIndex)
        );
    }

    /**
     * The user confirmed Continue on a wired route code. Removes the connection on
     * its port and adopts the grid's rows only once the port is free, so Continue
     * is never ticked while a connection that would override it survives.
     */
    public onEnableContinueRequest(request: CdtEnableContinueRequest): void {
        // Viewers cannot edit the flow, so they must not remove its connections either.
        if (this.isReadOnly()) return;
        if (!this.removeRouteConnections(request.portId)) {
            this.toastService.error(CDT_ROUTE_CONTINUE_COPY.enableContinueFailed, undefined, 'bottom-right');
            return;
        }
        this.onConditionGroupsChange(request.rows);
    }

    /**
     * Removes every connection on `portId` the way deleting it on the canvas does:
     * an undo snapshot, then `deleteSelections`, which also clears the canvas rows'
     * `next_node`. True when the port has no connection afterwards, including when
     * it had none to begin with.
     */
    private removeRouteConnections(portId: string): boolean {
        const nodeId = this.node().id;
        const connectionsOnPort = (): string[] =>
            this.flowService
                .connections()
                .filter((connection) => connection.sourceNodeId === nodeId && connection.sourcePortId === portId)
                .map((connection) => connection.id);

        const connectionIds = connectionsOnPort();
        if (connectionIds.length === 0) return true;

        this.undoRedoService.stateChanged();
        this.flowService.deleteSelections({ fNodeIds: [], fConnectionIds: connectionIds });
        return connectionsOnPort().length === 0;
    }

    public onSectionsChange(sections: CdtSection[]): void {
        this.sections.set(this.cloneSections(sections));
        this.cdr.markForCheck();
        this.sidePanelService.triggerAutosave();
    }

    // ── Prompt Library ──

    public addPrompt(): void {
        const existing = this.prompts();
        let n = 1;
        while (existing[`prompt_${n}`]) n++;
        const newId = `prompt_${n}`;
        const newConfig: PromptConfig = {
            prompt_text: '',
            llm_config: null,
            output_schema: null,
            result_variable: '',
            variable_mappings: {},
        };
        this.prompts.update((p) => ({ ...p, [newId]: newConfig }));
        this.editingPromptId.set(newId);
        this.pendingPromptName.set(newId);
        this.followSideEditorTo(newId);
        this.sidePanelService.triggerAutosave();
    }

    public addDecisionModelPrompt(): void {
        const existing = this.prompts();
        let newId = 'Decision model';
        for (let nameNumber = 2; newId in existing; nameNumber++) newId = `Decision model ${nameNumber}`;

        // Conditions read `<result_variable>.answers…`, so this stays an identifier, unlike the name.
        const takenVariables = new Set([
            ...Object.keys(existing),
            ...Object.values(existing).map((prompt) => prompt.result_variable),
        ]);
        let variableNumber = 1;
        while (takenVariables.has(`decision_${variableNumber}`)) variableNumber++;

        const newConfig: PromptConfig = {
            kind: 'decision',
            decision_config: null,
            questions: {},
            input_map: {},
            prompt_text: '',
            llm_config: null,
            output_schema: null,
            result_variable: `decision_${variableNumber}`,
            variable_mappings: {},
        };
        this.prompts.update((p) => ({ ...p, [newId]: newConfig }));
        this.editingPromptId.set(newId);
        this.pendingPromptName.set(newId);
        this.followSideEditorTo(newId);
        this.sidePanelService.triggerAutosave();
    }

    public renamePrompt(oldId: string, newId: string): void {
        if (!newId.trim() || newId === oldId) return;
        const trimmed = newId.trim();
        const current = this.prompts();
        if (current[trimmed]) return; // already exists, don't overwrite
        const config = current[oldId];
        if (!config) return;
        const updated: Record<string, PromptConfig> = {};
        Object.entries(current).forEach(([k, v]) => {
            updated[k === oldId ? trimmed : k] = v;
        });
        this.prompts.set(updated);
        this.rekeySchemaState(oldId, trimmed);
        this.editingPromptId.set(trimmed);
        if (this.sideEditorPromptId() === oldId) {
            this.sideEditorPromptId.set(trimmed);
        }
        this.sidePanelService.triggerAutosave();
    }

    private rekeySchemaState(oldId: string, newId: string): void {
        const rekey = (map: Record<string, string>): Record<string, string> => {
            if (!(oldId in map)) return map;
            const { [oldId]: value, ...rest } = map;
            return { ...rest, [newId]: value };
        };
        this.schemaDrafts.update(rekey);
        this.schemaErrors.update(rekey);
    }

    public onPromptAdd(id: string, config: PromptConfig): void {
        const current = this.prompts();
        if (current[id]) return; // duplicate
        this.prompts.set({ ...current, [id]: config });
    }

    public updatePrompt(id: string, field: keyof PromptConfig, value: PromptConfig[keyof PromptConfig]): void {
        this.updatePromptFields(id, { [field]: value } as Partial<PromptConfig>);
    }

    public updatePromptFields(id: string, fields: Partial<PromptConfig>): void {
        const current = { ...this.prompts() };
        if (!current[id]) return;
        current[id] = { ...current[id], ...fields };
        this.prompts.set(current);
        this.sidePanelService.triggerAutosave();
    }

    public deletePrompt(id: string): void {
        this.confirmationDialogService
            .confirm({
                title: 'Delete Prompt',
                message: `Are you sure you want to delete <strong>${escapeHtml(id)}</strong> prompt?`,
                confirmText: 'Delete',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .subscribe((result) => {
                if (result === true) {
                    this.performDeletePrompt(id);
                    // The dialog gave the focus back to the prompt's Delete button, which is gone now.
                    afterNextRender(() => this.addPromptButton()?.focus(), { injector: this.injector });
                }
            });
    }

    private performDeletePrompt(id: string): void {
        const current = { ...this.prompts() };
        delete current[id];
        this.prompts.set(current);
        this.schemaDrafts.update((drafts) => {
            const next = { ...drafts };
            delete next[id];
            return next;
        });
        this.schemaErrors.update((errors) => {
            const next = { ...errors };
            delete next[id];
            return next;
        });
        if (this.editingPromptId() === id) {
            this.editingPromptId.set(null);
        }
        if (this.sideEditorPromptId() === id) {
            this.sideEditorPromptId.set(null);
        }
        this.flowService.updateNode(this.createUpdatedNode());
    }

    public toggleEditPrompt(id: string): void {
        const newId = this.editingPromptId() === id ? null : id;
        this.editingPromptId.set(newId);
        if (newId) {
            this.pendingPromptName.set(newId);
            this.followSideEditorTo(newId);
        } else {
            this.sideEditorPromptId.set(null);
        }
    }

    /**
     * Enter or Space on a marked prompt card header (Changes tab), which is focusable, opens or closes the card. A
     * key on the prompt-id button inside the header is left alone: the button's own click already toggles the card.
     */
    protected onPromptCardHeaderKey(event: Event, promptId: string): void {
        if (event.target !== event.currentTarget) return;
        // Space would also scroll the panel.
        if (event instanceof KeyboardEvent && event.key === ' ') event.preventDefault();
        this.toggleEditPrompt(promptId);
    }

    /** An open side editor follows the expanded entry; a decision model entry has no prompt text or schema to show, so it closes. */
    private followSideEditorTo(promptId: string): void {
        if (this.sideEditorPromptId() === null) return;
        this.sideEditorPromptId.set(this.prompts()[promptId]?.kind === 'decision' ? null : promptId);
    }

    public openSideEditor(promptId: string, view: 'schema' | 'prompt'): void {
        this.sideEditorPromptId.set(promptId);
        this.sideEditorView.set(view);
    }

    public closeSideEditor(): void {
        this.sideEditorPromptId.set(null);
    }

    public copySideEditorContent(): void {
        const prompt = this.sideEditorPrompt();
        if (!prompt) return;
        const text =
            this.sideEditorView() === 'schema'
                ? this.getPromptSchemaText(prompt.id, prompt.output_schema)
                : prompt.prompt_text;
        navigator.clipboard.writeText(text).then(() => {
            this.toastService.success('Copied to clipboard!');
        });
    }

    public commitPromptRename(oldId: string): void {
        const newName = this.pendingPromptName().trim();
        if (newName && newName !== oldId) {
            this.renamePrompt(oldId, newName);
        }
    }

    public onPromptLlmChange(promptId: string, llmId: number | string | null): void {
        const parsed = llmId === '' || llmId == null ? null : Number(llmId);
        const finalValue = Number.isFinite(parsed) ? parsed : null;
        this.updatePrompt(promptId, 'llm_config', finalValue);
    }

    public getLlmIdAsNumber(llmConfig: number | null): number | null {
        return llmConfig ?? null;
    }

    /**
     * The selector shows its placeholder for an id it does not list (a deleted config): name it by `llmFormat`, so
     * the picker never claims there is no fallback when there is one.
     */
    protected fallbackLlmPlaceholder(): string {
        const id: number | null = this.form.get('fallback_llm_config')?.value ?? null;
        return id == null ? 'None' : this.llmFormat(id);
    }

    public getPromptSchemaText(promptId: string, schema: PromptConfig['output_schema']): string {
        const draft = this.schemaDrafts()[promptId];
        if (draft !== undefined) return draft;
        if (!schema || (typeof schema === 'object' && Object.keys(schema).length === 0)) {
            return '{}';
        }
        if (typeof schema === 'string') {
            return schema;
        }
        return JSON.stringify(schema, null, 2);
    }

    public getPromptSchemaError(promptId: string): string {
        return this.schemaErrors()[promptId] ?? '';
    }

    public onSchemaChange(promptId: string, json: string): void {
        this.schemaDrafts.update((drafts) => ({ ...drafts, [promptId]: json }));

        const trimmed = json.trim();
        try {
            const parsed = trimmed === '' ? {} : JSON.parse(trimmed);
            this.updatePromptFields(promptId, { output_schema: parsed, output_schema_invalid: false });
            this.setSchemaError(promptId, isValidOutputSchema(parsed) ? '' : OUTPUT_SCHEMA_RULE_ERROR);
        } catch {
            this.updatePromptFields(promptId, { output_schema_invalid: true });
            this.setSchemaError(promptId, OUTPUT_SCHEMA_JSON_ERROR);
        }
    }

    private setSchemaError(promptId: string, message: string): void {
        this.schemaErrors.update((errors) => {
            if (!message) {
                if (!(promptId in errors)) return errors;
                return Object.fromEntries(Object.entries(errors).filter(([key]) => key !== promptId));
            }
            return { ...errors, [promptId]: message };
        });
    }

    public onPromptTextChange(promptId: string, value: string): void {
        this.updatePrompt(promptId, 'prompt_text', value);
    }

    public getHighlightedPromptText(text: string): SafeHtml {
        if (!text) {
            return this.sanitizer.bypassSecurityTrustHtml('');
        }
        const escaped = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const highlighted = escaped.replace(/\{[^}]+\}/g, (match) => `<span class="var-token">${match}</span>`);
        return this.sanitizer.bypassSecurityTrustHtml(highlighted);
    }

    // ── Export ──

    /** A version preview has no saved state of its own, and exporting would serve the live node, not the version. */
    protected readonly showsExport = !this.flowReadOnly.isPreview;

    readonly exportFormatItems: ActionDropdownItem[] = [
        { label: 'JSON', value: 'json' },
        { label: 'CSV', value: 'csv' },
    ];

    public onExportItemSelected(item: ActionDropdownItem): void {
        if (item.value === 'csv') {
            this.exportAsCsv();
        } else {
            this.exportAsJson();
        }
    }

    public exportAsJson(): void {
        this.exportAs('json');
    }

    public exportAsCsv(): void {
        this.exportAs('csv');
    }

    // ── Decision tree ──

    /**
     * Opens the read-only flowchart of this table.
     *
     * Opening it touches no node state: no `createUpdatedNode`, no
     * `notifyExternalChange`, no `triggerAutosave` — the dialog is handed a snapshot
     * and nothing else, so looking at the diagram never marks the canvas dirty.
     *
     * Generating an explanation inside it does, by design: the dialog writes to the
     * node's metadata through `CdtExplanationStoreService`, bypassing this panel's
     * form, and the next save carries it. A read-only editor gets the tree and its
     * stored explanations, but no way to generate one.
     */
    public openDecisionTree(): void {
        this.dialog.open(
            CdtDecisionTreeDialogComponent,
            largeDialogShellConfig({
                data: this.buildDecisionTreeInput(),
                // The panel's injector, not the root one: inside a version preview the
                // dialog has to reach that editor's FlowService and explanation store.
                injector: this.injector,
                // The one dialog that handles Esc and the backdrop itself: an Esc closes the innermost layer first.
                disableClose: true,
            })
        );
    }

    private buildDecisionTreeInput(): CdtDecisionTreeInput {
        const canvasTable = (this.node().data as { table?: ClassificationDecisionTableData }).table;

        return {
            nodeId: this.node().id,
            backendId: this.node().backendId,
            nodeName: this.form.value.node_name ?? this.node().node_name ?? '',
            nodeNumber: this.node().nodeNumber,
            preCode: this.preCode,
            postCode: this.postCode,
            preInputMap: this.serializeInputMap('pre_input_map'),
            postInputMap: this.serializeInputMap('post_input_map'),
            preOutputVariablePath: this.form.value.pre_output_variable_path || null,
            postOutputVariablePath: this.form.value.post_output_variable_path || null,
            prompts: { ...this.prompts() },
            // The clone carries unsaved grid edits; the canvas node carries the
            // `next_node` values FlowService writes. The builder needs both.
            rows: this.conditionGroups(),
            canvasRows: canvasTable?.condition_groups ?? [],
            defaultNextNode: this.form.value.default_next_node || null,
            errorNextNode: this.form.value.next_error_node || null,
            connections: [...this.flowService.connections()],
            nodes: [...this.flowService.nodes()],
            // Resolved here: the explanation runs on this config, and the server does not resolve a table's default.
            defaultLlmConfig: this.effectiveDefaultLlmId(),
            llmConfigOptions: this.llmConfigOptions(),
            decisionConfigs: this.decisionConfigStorage.configs(),
            // The plain name, as before the delete, so binning a config marks no explanation outdated.
            nameBinned: (kind, id) => this.binnedModelConfigs.nameOf(kind, id),
            readOnly: this.isReadOnly(),
        };
    }

    /** Exports the saved table as a background job; the panel's unsaved edits would not be in it. */
    private exportAs(exportFormat: ExportFormat): void {
        const backendId = this.node().backendId;
        if (this.savedFlowStateService.hasUnsavedChanges() || backendId == null) {
            this.toastService.warning('Save the flow before exporting', 3000, 'bottom-right');
            return;
        }
        // Not tied to the panel: an export the user started still downloads after they close it.
        this.transferExport
            .export(
                this.transferJobs.startExport('classificationDecisionTables', {
                    ids: [backendId],
                    export_format: exportFormat,
                })
            )
            .subscribe();
    }

    // ── Code editor handlers ──

    public onPreCodeChange(code: string): void {
        this.preCode = code;
        this.notifyExternalChange();
        this.codeChange$.next();
    }

    public onPostCodeChange(code: string): void {
        this.postCode = code;
        this.notifyExternalChange();
        this.codeChange$.next();
    }

    public onPreSecretsChange(values: number[]): void {
        this.preSelectedSecretIds.set(values);
        this.notifyExternalChange();
        this.codeChange$.next();
    }

    public onPostSecretsChange(values: number[]): void {
        this.postSelectedSecretIds.set(values);
        this.notifyExternalChange();
        this.codeChange$.next();
    }

    // ── Input map helpers ──

    private initializeInputMapArray(form: FormGroup, arrayName: string, map: Record<string, string>): void {
        const arr = form.get(arrayName) as FormArray;
        const entries = Object.entries(map);
        if (entries.length > 0) {
            entries.forEach(([key, value]) => {
                arr.push(
                    this.fb.group({
                        key: [key],
                        value: [value],
                    }),
                    { emitEvent: false }
                );
            });
        } else {
            arr.push(
                this.fb.group({
                    key: [''],
                    value: ['variables.'],
                }),
                { emitEvent: false }
            );
        }
    }

    /**
     * Copies entries from a canonical main-form FormArray into a sub-form's input_map array.
     * Called once during initializeForm to seed the sub-forms.
     */
    private seedSubFormInputMap(subForm: FormGroup, sourceArray: FormArray): void {
        const dest = subForm.get('input_map') as FormArray;
        dest.clear({ emitEvent: false });
        sourceArray.controls.forEach((ctrl) => {
            dest.push(
                this.fb.group({
                    key: [ctrl.value.key ?? ''],
                    value: [ctrl.value.value ?? ''],
                }),
                { emitEvent: false }
            );
        });
    }

    /**
     * Mirrors the sub-form's input_map value back into the canonical FormArray on the main form.
     * Called inside sub-form valueChanges subscriptions so serialization always reads up-to-date data.
     */
    private syncSubFormToMainArray(form: FormGroup, arrayName: string, pairs: { key: string; value: string }[]): void {
        const canonical = form.get(arrayName) as FormArray;
        canonical.clear({ emitEvent: false });
        pairs.forEach((pair) => {
            canonical.push(
                this.fb.group({
                    key: [pair.key ?? ''],
                    value: [pair.value ?? ''],
                }),
                { emitEvent: false }
            );
        });
        canonical.markAsDirty();
    }

    private serializeInputMap(arrayName: string): Record<string, string> {
        return inputMapFromRows((this.form.get(arrayName) as FormArray).getRawValue());
    }

    private cloneConditionGroups(groups: ConditionGroup[]): ConditionGroup[] {
        return groups.map((group) => ({
            ...group,
            conditions: (group.conditions || []).map((condition) => ({
                ...condition,
            })),
        }));
    }

    private cloneSections(sections: CdtSection[]): CdtSection[] {
        return sections.map((section) => ({
            ...section,
            metadata: { ...section.metadata },
        }));
    }

    private getDefaultTableData(): ClassificationDecisionTableData {
        return {
            pre_computation_code: '',
            condition_groups: [],
            sections: [],
            prompts: {},
            output_variables: [],
            route_variable_name: 'route_code',
            default_next_node: null,
            next_error_node: null,
        };
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly readonly = readonly;
}
