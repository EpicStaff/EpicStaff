import { NgStyle, NgTemplateOutlet } from '@angular/common';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    DestroyRef,
    EventEmitter,
    inject,
    Input,
    input,
    OnInit,
    Output,
    output,
    signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip, MatTooltipModule } from '@angular/material/tooltip';
import { EFResizeHandleType, FFlowModule } from '@foblex/flow';
import { AppSvgIconComponent, GoToButtonComponent } from '@shared/components';
import { KEY_VALUE_MODE_COLORS, NODE_COLORS, NODE_ICONS, NodeType } from '@shared/models';
import { DefaultModelsStorageService, LlmConfigStorageService } from '@shared/services';
import { flowUrl } from '@shared/utils';

import { AgentDefinitionsApiService } from '../../../features/agent-definitions/services/agent-definitions-api.service';
import { CreateFlowTourActions } from '../../../features/create-flow-tour/create-flow-tour-actions.service';
import { KeyValueTablesStorageService } from '../../../features/key-value-tables/services/key-value-tables-storage.service';
import { CAPTION_TABLE_NAME_LIMIT, keyValueSummaryParts } from '../../core/constants/key-value-mode-visuals';
import { NODE_DIFF_BADGES } from '../../core/constants/node-diff-badges';
import { ClickOrDragDirective } from '../../core/directives/click-or-drag.directive';
import { getNodeTitle } from '../../core/enums/node-title.util';
import { showsNodeNumber } from '../../core/helpers/node-number.util';
import {
    buildNodeWarningChip,
    enableTooltipOnlyWhenTruncated,
    NodeWarningBadge,
} from '../../core/helpers/node-warning-badge.util';
import { loadedOrgDefaultConfigId } from '../../core/helpers/org-default-models.util';
import {
    AgentNodeModel,
    ClassificationDecisionTableNodeModel,
    DecisionTableNodeModel,
    EndNodeModel,
    GraphNoteModel,
    KeyValueNodeModel,
    NodeModel,
    PythonNodeModel,
    StartNodeModel,
    SubGraphNodeModel,
    TaskNodeModel,
    ToolNodeModel,
} from '../../core/models/node.model';
import { CustomPortId } from '../../core/models/port.model';
import { NOTE_COLORS } from '../../core/utils/note-colors.util';
import { FlowService } from '../../services/flow.service';
import { FlowDiffStateService } from '../../services/flow-diff-state.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { FlowSettingsService } from '../../services/flow-settings.service';
import { WebhookTriggerStatesStorageService } from '../../services/webhook-trigger-states-storage.service';
import { FieldChange, fieldChangeFor, FieldName, NodeDiffStatus, showsFieldMarks } from '../../utils/diff';
import { FontSizeSelectComponent } from '../font-size-select/font-size-select.component';
import { ClassificationDecisionTableNodeComponent } from '../nodes-components/classification-decision-table-node/classification-decision-table-node.component';
import { DecisionTableNodeComponent } from '../nodes-components/decision-table-node/decision-table-node.component';
import { GraphNoteComponent } from '../nodes-components/graph-note/graph-note.component';
import { NoteColorPickerComponent } from '../note-color-picker/note-color-picker.component';

@Component({
    selector: 'app-flow-base-node',
    templateUrl: './flow-base-node.component.html',
    styleUrls: ['./flow-base-node.component.scss'],
    imports: [
        FFlowModule,
        NgStyle,
        NgTemplateOutlet,
        ClickOrDragDirective,
        DecisionTableNodeComponent,
        ClassificationDecisionTableNodeComponent,
        GraphNoteComponent,
        GoToButtonComponent,
        AppSvgIconComponent,
        MatTooltipModule,
        FontSizeSelectComponent,
        NoteColorPickerComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '[class]': 'getNodeClass()',
    },
})
export class FlowBaseNodeComponent implements OnInit {
    private readonly agentDefinitionsApi = inject(AgentDefinitionsApiService);
    private readonly llmConfigStorage = inject(LlmConfigStorageService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private readonly keyValueTablesStorage = inject(KeyValueTablesStorageService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly flowSettings = inject(FlowSettingsService);
    public readonly isReadOnly = inject(FlowReadOnlyService).isReadOnly;
    private readonly flowDiffState = inject(FlowDiffStateService);
    private readonly flowFileAccess = inject(FlowFileAccessStore);
    private readonly webhookTriggerStates = inject(WebhookTriggerStatesStorageService);
    private readonly tourActions = inject(CreateFlowTourActions);

    @Input({ required: true }) node!: NodeModel;
    @Output() fNodeSizeChange = new EventEmitter<{
        width: number;
        height: number;
    }>();
    @Output() editClicked = new EventEmitter<NodeModel>();
    @Output() deleteClicked = new EventEmitter<NodeModel>();
    readonly unpackClicked = output<void>();
    readonly noteDoubleClicked = output<NodeModel>();
    readonly reselectAreaClicked = output<NodeModel>();
    public isExpanded = signal(false);
    public isToggleDisabled = signal(false);
    multiSelectActive = input<boolean>(false);

    @Output() portMouseenter = new EventEmitter<void>();
    @Output() portMouseleave = new EventEmitter<void>();

    public NodeType = NodeType;
    protected readonly nodeColors = NODE_COLORS;
    protected readonly nodeIcons = NODE_ICONS;
    public readonly eResizeHandleType = EFResizeHandleType;

    public portConnections = computed((): Record<string, CustomPortId[]> => {
        if (!this.node) {
            return {};
        }

        if (!this.node.ports) {
            return {};
        }

        const fullMap = this.flowService.portConnectionsMap();
        return this.node.ports.reduce(
            (acc, port) => {
                acc[port.id] = fullMap[port.id] || [];
                return acc;
            },
            {} as Record<string, CustomPortId[]>
        );
    });

    constructor(
        public flowService: FlowService,
        private cdr: ChangeDetectorRef
    ) {}

    public ngOnInit(): void {
        if (this.node.type === NodeType.KEY_VALUE && this.keyValueTablesStorage.tables().length === 0) {
            this.keyValueTablesStorage.loadTables().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        }
        if (this.node.type === NodeType.WEBHOOK_TRIGGER || this.node.type === NodeType.TELEGRAM_TRIGGER) {
            this.webhookTriggerStates.load();
        }
    }

    public onDeleteClick(event: MouseEvent): void {
        event.preventDefault();
        event.stopPropagation();
        this.deleteClicked.emit(this.node);
    }

    public onEditClick(event?: MouseEvent): void {
        if (event) {
            event.preventDefault();
            event.stopPropagation();
        }
        // A subflow node whose flow was deleted opens too: its panel is where another flow is chosen.
        this.editClicked.emit(this.node);
    }

    public onUnpackClick(event: MouseEvent): void {
        event.preventDefault();
        event.stopPropagation();
        if (this.isBlockedSubgraph) return;
        this.unpackClicked.emit();
    }

    public onNoteDoubleClick(event: MouseEvent): void {
        event.preventDefault();
        event.stopPropagation();
        this.noteDoubleClicked.emit(this.node);
    }

    public onReselectAreaClick(event: MouseEvent): void {
        event.preventDefault();
        event.stopPropagation();
        this.reselectAreaClicked.emit(this.node);
    }

    trackByPort(index: number, port: { id: string }): string {
        return port.id;
    }

    public getNodeClass(): string {
        const status = this.diffStatus;
        return status ? `${this.typeClass()} diff-${status}` : this.typeClass();
    }

    /** The node's status on a version diff canvas; `null` elsewhere. */
    protected get diffStatus(): NodeDiffStatus | null {
        return this.flowDiffState.nodeStatus(this.node.id);
    }

    /** The status badge: none for an unchanged node, or off a diff canvas. */
    protected get diffBadge(): { status: NodeDiffStatus; icon: string; label: string } | null {
        const status = this.diffStatus;
        return status && status !== 'unchanged' ? { status, ...NODE_DIFF_BADGES[status] } : null;
    }

    /**
     * What a restore does to a note's text, for its "Current canvas" tooltip: only on the Changes tab, on a note a
     * restore changes (an added or removed note is marked as a whole by the badge); `null` anywhere else.
     */
    protected get noteContentChange(): FieldChange | null {
        return this.noteFieldChange('content');
    }

    /** What a restore does to the canvas area a note is linked to, for the same tooltip; `null` as above. */
    protected get noteLinkedRegionChange(): FieldChange | null {
        return this.noteFieldChange('linked_region');
    }

    protected get hasMissingReferences(): boolean {
        return this.flowDiffState.hasMissingReferences(this.node.id);
    }

    /** The hover/selected-only summary tab above a Key-Value node is drawn, in the badge's top-left corner. */
    protected get showsSummaryTab(): boolean {
        return this.keyValueNode !== null;
    }

    private noteFieldChange(field: FieldName): FieldChange | null {
        const diff = this.flowDiffState.nodeDiff(this.node.id);
        return showsFieldMarks(diff) ? fieldChangeFor(diff, field) : null;
    }

    private typeClass(): string {
        const blockedClass = this.isBlockedSubgraph ? ' is-blocked' : '';
        switch (this.node.type) {
            case NodeType.AGENT:
                return 'type-agent';
            case NodeType.TASK:
                return 'type-task';
            case NodeType.TOOL:
                return 'type-tool';
            case NodeType.PYTHON:
                return 'type-python';
            case NodeType.START:
                return 'type-start';
            case NodeType.TABLE:
                return 'type-table';
            case NodeType.CLASSIFICATION_TABLE:
                return 'type-table';
            case NodeType.NOTE:
                return 'type-note';
            default:
                return `type-default${blockedClass}`;
        }
    }

    public get agentNode() {
        return this.node.type === NodeType.AGENT ? (this.node as AgentNodeModel) : null;
    }

    public get taskNode() {
        return this.node.type === NodeType.TASK ? (this.node as TaskNodeModel) : null;
    }

    public get toolNode() {
        return this.node.type === NodeType.TOOL ? (this.node as ToolNodeModel) : null;
    }

    public get pythonNode() {
        return this.node.type === NodeType.PYTHON ? (this.node as PythonNodeModel) : null;
    }

    public get decisionTableNode(): DecisionTableNodeModel | null {
        return this.node.type === NodeType.TABLE ? (this.node as DecisionTableNodeModel) : null;
    }

    public get classificationTableNode(): ClassificationDecisionTableNodeModel | null {
        return this.node.type === NodeType.CLASSIFICATION_TABLE
            ? (this.node as ClassificationDecisionTableNodeModel)
            : null;
    }

    public get startNode() {
        return this.node.type === NodeType.START ? (this.node as StartNodeModel) : null;
    }
    public get endNode() {
        return this.node.type === NodeType.END ? (this.node as EndNodeModel) : null;
    }
    public get noteNode() {
        return this.node.type === NodeType.NOTE ? (this.node as GraphNoteModel) : null;
    }
    public get isBlockedSubgraph(): boolean {
        return this.node?.type === NodeType.SUBGRAPH && !!this.node.isBlocked;
    }

    /** Whether the node shows its "#N" under the title. */
    protected get isNumberedNode(): boolean {
        return showsNodeNumber(this.node);
    }

    /** The "#N" stays shown under the title; otherwise it appears on hover. */
    protected get isNodeNumberPinned(): boolean {
        return this.isNumberedNode && this.flowSettings.alwaysShowNodeNumbers();
    }

    public readonly hasDeleteChip = computed(
        () => this.node.type !== NodeType.START && !this.isReadOnly() && !this.tourActions.nodeDeletionLocked()
    );

    public get keyValueNode(): KeyValueNodeModel | null {
        return this.node.type === NodeType.KEY_VALUE ? (this.node as KeyValueNodeModel) : null;
    }

    /** A Key-Value node's header icon and its colour: the type's own, whatever its mode or saved metadata. */
    public get keyValueHeader(): { icon: string; color: string } | null {
        if (!this.keyValueNode) return null;
        return { icon: NODE_ICONS[NodeType.KEY_VALUE], color: NODE_COLORS[NodeType.KEY_VALUE] };
    }

    /** The colour of a Key-Value node's mode stripe, as a ready-to-use `var(--...)` string. */
    public get keyValueModeStripeColor(): string | null {
        const node = this.keyValueNode;
        return node ? KEY_VALUE_MODE_COLORS[node.data.mode] : null;
    }

    /** "Mode / Table / N keys" in full, and as the parts the summary tab shows, its table name cut short. */
    public get keyValueSummary(): { full: string; captionParts: string[] } | null {
        const node = this.keyValueNode;
        if (!node) return null;
        const table = this.keyValueTablesStorage.tables().find((t) => t.id === node.data.key_value_table);
        const tableName = table?.name ?? null;
        const keyCount = node.data.entries.length;
        return {
            full: keyValueSummaryParts(node.data.mode, tableName, keyCount).join(' / '),
            captionParts: keyValueSummaryParts(node.data.mode, tableName, keyCount, CAPTION_TABLE_NAME_LIMIT),
        };
    }

    public get hasMissingKeyValueTable(): boolean {
        return !!this.keyValueNode && this.keyValueNode.data.key_value_table === null;
    }

    protected get isHeaderWarningDeferred(): boolean {
        return this.hasMissingKeyValueTable && this.node.backendId == null;
    }

    private get assignedAgentDefinitionId(): number | null {
        return this.agentNode?.data.agent_definition ?? this.taskNode?.data.agent_definition ?? null;
    }

    public get hasMissingAgentLlm(): boolean {
        return this.agentLlmProblem !== null;
    }

    public get agentLlmWarningTooltip(): string {
        return this.agentLlmProblem ?? '';
    }

    /**
     * Why the assigned agent has no model to run with; null when it has one, or while what is needed to tell has not
     * loaded. An agent that follows the organization's default agent model lacks one only while there is no default
     * (the server clears a default whose config is deleted).
     */
    private get agentLlmProblem(): string | null {
        const agentId = this.assignedAgentDefinitionId;
        if (agentId == null) return null;
        const agent = this.agentDefinitionsApi.definitions().find((a) => a.id === agentId);
        if (!agent) return null;
        if (agent.use_default_llm_config) {
            return loadedOrgDefaultConfigId(this.defaultModelsStorage, 'agent_llm_config') === null
                ? 'The assigned agent uses the default Agent LLM, but the organization has none. Set one in Settings > AI Models.'
                : null;
        }
        if (agent.llm_config == null) return 'The assigned agent has no AI model configured.';
        if (!this.llmConfigStorage.isConfigsLoaded()) return null;
        const availableIds = new Set(this.llmConfigStorage.configs().map((c) => c.id));
        if (!availableIds.has(agent.llm_config)) {
            return "The assigned agent's AI model was deleted. Reassign a model to the agent.";
        }
        return null;
    }

    public get hasMissingAgent(): boolean {
        // Only agent/task nodes carry an agent assignment.
        if (this.agentNode === null && this.taskNode === null) return false;
        if (this.node.backendId == null) return false;
        return this.assignedAgentDefinitionId == null;
    }

    public get missingAgentTooltip(): string {
        return this.hasMissingAgent
            ? 'This node has no agent assigned (the agent may have been deleted). Assign an agent to this node.'
            : '';
    }

    /** The one badge the header shows: the single warning as it is, or a chip when there are several. */
    protected get headerWarning(): (NodeWarningBadge & { tooltipClass: string }) | null {
        const badges = this.warningBadges;
        if (badges.length === 0) return null;
        if (badges.length === 1) return { ...badges[0], tooltipClass: '' };
        const chip = buildNodeWarningChip(badges.map((badge) => badge.tooltip || badge.label));
        return { kind: 'warning', ...chip };
    }

    private get warningBadges(): NodeWarningBadge[] {
        const badges: NodeWarningBadge[] = [];
        if (this.isBlockedSubgraph) {
            badges.push({ kind: 'blocked', label: 'Missing flow', tooltip: 'Referenced subgraph was deleted' });
        }
        if (this.hasMissingAgent) {
            badges.push({ kind: 'warning', label: 'No agent', tooltip: this.missingAgentTooltip });
        }
        if (this.hasMissingAgentLlm) {
            badges.push({ kind: 'warning', label: 'No LLM', tooltip: this.agentLlmWarningTooltip });
        }
        if (this.hasMissingKeyValueTable) {
            badges.push({
                kind: 'warning',
                label: 'No table',
                tooltip: this.isReadOnly() ? 'No table selected' : 'Select a table in the node panel',
            });
        }
        if (this.asksForFilesNotInFlow) {
            badges.push({
                kind: 'warning',
                label: 'Files not in flow',
                tooltip: 'Some files this agent asks for are not in the flow files.',
            });
        }
        return badges;
    }

    /**
     * The saved agent or task node's surfaces ask for a file the flow gives nothing of, as of the last save (the
     * summary of the flow). A node not saved yet, or a flow whose summary is not loaded, has none.
     */
    private get asksForFilesNotInFlow(): boolean {
        const backendId = this.node.backendId;
        if (backendId === null) return false;
        return this.flowFileAccess
            .surfaceFileRequests(this.node.type, backendId)
            .some((request) => request.given_actions.length === 0);
    }

    protected onTitleHover(tooltip: MatTooltip, nameElement: HTMLElement): void {
        enableTooltipOnlyWhenTruncated(tooltip, nameElement);
    }

    public getNodeTitle(): string {
        return getNodeTitle(this.node);
    }

    onNodeSizeChanged(size: { width: number; height: number }): void {
        this.fNodeSizeChange.emit(size);
    }

    public onNoteFontSizeChange(fontSize: number): void {
        const note = this.noteNode;
        if (!note) return;
        const updated: GraphNoteModel = { ...note, data: { ...note.data, fontSize } };
        this.flowService.updateNode(updated);
    }

    public onNoteColorChange(backgroundColor: string): void {
        const note = this.noteNode;
        if (!note) return;
        const updated: GraphNoteModel = { ...note, data: { ...note.data, backgroundColor } };
        this.flowService.updateNode(updated);
    }

    public get noteBackgroundColor(): string {
        return this.noteNode?.data.backgroundColor || NOTE_COLORS[0];
    }

    public get noteFontSize(): number {
        return this.noteNode?.data.fontSize || 14;
    }

    /**
     * A trigger node that is on, marked with a dot before its name: an active schedule, or a webhook or Telegram node
     * whose webhook trigger is online. Off, or with no trigger picked: no dot.
     */
    protected get isTriggerActive(): boolean {
        const node = this.node;
        switch (node.type) {
            case NodeType.SCHEDULE_TRIGGER:
                return node.data?.isActive === true;
            case NodeType.WEBHOOK_TRIGGER:
            case NodeType.TELEGRAM_TRIGGER:
                return this.webhookTriggerStates.isOnline(node.data.webhook_trigger);
            default:
                return false;
        }
    }

    public getSelectedFlowUrl(): string | null {
        if (this.node?.type !== NodeType.SUBGRAPH) return null;
        if (this.isBlockedSubgraph) return null;
        const flowId = Number((this.node as SubGraphNodeModel).data?.id);
        if (!Number.isFinite(flowId) || flowId <= 0) return null;
        return flowUrl(flowId);
    }
}
