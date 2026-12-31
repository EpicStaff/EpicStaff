import { computed, inject, Injectable, signal } from '@angular/core';
import { Issue } from '@shared/components';
import { executionTimeoutMinimumRule } from '@shared/form-validators';
import { NodeType } from '@shared/models';
import {
    BinnedModelConfigsService,
    DecisionConfigStorageService,
    DefaultModelsStorageService,
    ExecutionTimeoutLimitsStorageService,
    LlmConfigStorageService,
} from '@shared/services';
import { formatNodeLabel } from '@shared/utils';

import { AgentDefinitionsApiService } from '../../features/agent-definitions/services/agent-definitions-api.service';
import { MISSING_END_OUTPUT_MAP } from '../core/constants/default-node-data';
import { cdtLlmConfigIds, hasMissingCdtLlmConfig } from '../core/helpers/cdt-default-llm.util';
import { hasValidKeyValueEntries } from '../core/helpers/key-value-node.helpers';
import { NodeWarningBadge } from '../core/helpers/node-warning-badge.util';
import { loadedOrgDefaultConfigId } from '../core/helpers/org-default-models.util';
import { isTriggerNodeType } from '../core/helpers/trigger-node-type.util';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../core/models/node.model';
import { describeSaveError } from '../utils/save/bulk-save-errors';
import { invalidExecutionTimeoutMessages } from '../utils/validation/execution-timeout.validator';
import { missingNodeFields, presentMessages } from '../utils/validation/missing-node-fields';
import { FlowService } from './flow.service';
import { FlowReadOnlyService } from './flow-readonly.service';
import { NodeSaveErrorsStore } from './node-save-errors.store';

const NO_AGENT_BADGE: NodeWarningBadge = {
    kind: 'warning',
    label: 'No agent',
    tooltip: 'This node has no agent assigned (the agent may have been deleted). Assign an agent to this node.',
};

const NO_APPROVERS_BADGE: NodeWarningBadge = {
    kind: 'warning',
    label: 'No approvers',
    tooltip: 'Add at least one active approver in the node panel.',
};

/** Badges the Issues panel lists as errors: the run is refused. */
const RUN_BLOCKING_BADGES = new Set<NodeWarningBadge>([NO_AGENT_BADGE, NO_APPROVERS_BADGE]);

const RUN_CHECKED_NODE_TYPES = new Set<NodeType>([
    NodeType.FILE_EXTRACTOR,
    NodeType.AUDIO_TO_TEXT,
    NodeType.KNOWLEDGE_RETRIEVER,
]);

const RUN_CHECKED_REFUSALS = [
    'No node connected to start node',
    "The End node's Output Map is broken",
    "of the End node isn't a flow variable",
];

const NO_ACTIVE_APPROVERS_REFUSAL = '" has no active approvers';

@Injectable({ providedIn: 'root' })
export class FlowIssuesService {
    private readonly flowService = inject(FlowService);
    private readonly isReadOnly = inject(FlowReadOnlyService).isReadOnly;
    private readonly agentDefinitionsApi = inject(AgentDefinitionsApiService);
    private readonly llmConfigStorage = inject(LlmConfigStorageService);
    private readonly decisionConfigStorage = inject(DecisionConfigStorageService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private readonly executionTimeoutLimits = inject(ExecutionTimeoutLimitsStorageService);
    private readonly nodeSaveErrors = inject(NodeSaveErrorsStore);

    public readonly runRefusal = signal<string | null>(null);
    public readonly isPanelOpen = signal(false);

    public readonly issues = computed<Issue[]>(() => {
        const runRefusal = this.runRefusal();
        const nodes = this.flowService.nodes();
        const refusedNodes = nodes.filter((node) => runRefusal?.includes(`"${formatNodeLabel(node)}"`));
        const isSubflowRefusal = !!runRefusal?.includes(' in flow "');
        const isApproversRefusal = !!runRefusal?.includes(NO_ACTIVE_APPROVERS_REFUSAL);
        // Loaded with active approvers, so they left since and the node shows no "No approvers" of its own.
        const nodeWhoseApproversLeft = isApproversRefusal
            ? refusedNodes.find((node) => node.type === NodeType.HUMAN_APPROVAL && node.data.has_active_approvers)
            : undefined;
        const refusedNode = nodeWhoseApproversLeft ?? refusedNodes.at(0);
        const refusedNodeCheckedLive =
            !!refusedNode &&
            (RUN_CHECKED_NODE_TYPES.has(refusedNode.type) ||
                (isApproversRefusal && refusedNode.type === NodeType.HUMAN_APPROVAL && !nodeWhoseApproversLeft));
        const checkedLive =
            !isSubflowRefusal &&
            (refusedNodeCheckedLive || RUN_CHECKED_REFUSALS.some((text) => runRefusal?.includes(text)));
        return [
            ...nodes.flatMap((node) => this.nodeIssues(node)),
            ...(runRefusal && !checkedLive
                ? [
                      {
                          id: 'run-refusal',
                          type: 'error' as const,
                          title: "The flow can't run",
                          message: runRefusal,
                          path:
                              refusedNodeCheckedLive || (isSubflowRefusal && isApproversRefusal)
                                  ? undefined
                                  : refusedNode?.id,
                      },
                  ]
                : []),
        ];
    });

    public hasMissingKeyValueTable(node: NodeModel): boolean {
        return node.type === NodeType.KEY_VALUE && node.data.key_value_table === null;
    }

    public hasMissingAgent(node: NodeModel): boolean {
        return (
            (node.type === NodeType.AGENT || node.type === NodeType.TASK) &&
            node.backendId != null &&
            node.data.agent_definition == null
        );
    }

    /** The server refuses to run a flow with such a node; it can still be saved. */
    private hasNoApprovers(node: NodeModel): boolean {
        if (node.type !== NodeType.HUMAN_APPROVAL) return false;
        const { approver_user_ids: ids, approvers, has_active_approvers: hasActiveApprovers } = node.data;
        return hasActiveApprovers === false || (!ids?.length && !approvers?.length);
    }

    /**
     * Why the assigned agent has no model to run with; null when it has one, or while what is needed to tell has not
     * loaded. An agent that follows the organization's default agent model lacks one only while there is no default
     * (the server clears a default whose config is permanently deleted) or while it is in the recycle bin.
     */
    public agentLlmProblem(node: NodeModel): string | null {
        const agentId = node.type === NodeType.AGENT || node.type === NodeType.TASK ? node.data.agent_definition : null;
        if (agentId == null) return null;
        const agent = this.agentDefinitionsApi.definitions().find((a) => a.id === agentId);
        if (!agent) return null;
        if (agent.use_default_llm_config) {
            const defaultConfigId = loadedOrgDefaultConfigId(this.defaultModelsStorage, 'agent_llm_config');
            const binnedDefaultName = this.binnedModelConfigs.nameOf('llm', defaultConfigId);
            if (binnedDefaultName !== null) {
                return `The assigned agent uses the default Agent LLM "${binnedDefaultName}", which is in the recycle bin. Restore it, or set another one in Settings > AI Models.`;
            }
            return defaultConfigId === null
                ? 'The assigned agent uses the default Agent LLM, but the organization has none. Set one in Settings > AI Models.'
                : null;
        }
        if (agent.llm_config == null) return 'The assigned agent has no AI model configured.';
        const binnedName = this.binnedModelConfigs.nameOf('llm', agent.llm_config);
        if (binnedName !== null) {
            return `The assigned agent's AI model "${binnedName}" is in the recycle bin. Restore it, or assign another model to the agent.`;
        }
        if (!this.llmConfigStorage.isConfigsLoaded()) return null;
        if (!this.llmConfigStorage.configs().some((c) => c.id === agent.llm_config)) {
            return "The assigned agent's AI model was deleted. Reassign a model to the agent.";
        }
        return null;
    }

    public nodeWarnings(node: NodeModel): NodeWarningBadge[] {
        const llmProblem = this.agentLlmProblem(node);
        const badges: (NodeWarningBadge | false)[] = [
            node.type === NodeType.SUBGRAPH &&
                !!node.isBlocked && {
                    kind: 'blocked',
                    label: 'Missing flow',
                    tooltip: 'Referenced subgraph was deleted',
                },
            this.hasMissingAgent(node) && NO_AGENT_BADGE,
            !!llmProblem && { kind: 'warning', label: 'No LLM', tooltip: llmProblem },
            this.hasMissingKeyValueTable(node) && {
                kind: 'warning',
                label: 'No table',
                tooltip: this.isReadOnly() ? 'No table selected' : 'Select a table in the node panel',
            },
            this.hasNoApprovers(node) && NO_APPROVERS_BADGE,
            node.type === NodeType.HUMAN_APPROVAL &&
                !node.data.message?.trim() && {
                    kind: 'warning',
                    label: 'No message',
                    tooltip: 'Write the message approvers read in the node panel.',
                },
        ];
        return badges.filter((badge): badge is NodeWarningBadge => !!badge);
    }

    /**
     * An LLM prompt would run without a model (none of its own and no Default LLM, also when the table follows an
     * organization without a default), or the table names a deleted LLM config; a decision model entry has no config or
     * names a deleted one; a config the table names or follows is in the recycle bin; a condition group has no name.
     */
    public cdtErrors(node: ClassificationDecisionTableNodeModel): string[] {
        const table = node.data.table;
        const decisionConfigIds = Object.values(table?.prompts ?? {})
            .filter((prompt) => prompt.kind === 'decision')
            .map((prompt) => prompt.decision_config);
        const availableDecisionIds = new Set(this.decisionConfigStorage.configs().map((config) => config.id));
        const orgDefaultConfigId = loadedOrgDefaultConfigId(this.defaultModelsStorage, 'cdt_llm_config');
        const binnedNames = new Set([
            ...(table ? cdtLlmConfigIds(table, orgDefaultConfigId) : []).map((id) =>
                this.binnedModelConfigs.nameOf('llm', id)
            ),
            ...decisionConfigIds.map((id) => this.binnedModelConfigs.nameOf('decision', id)),
        ]);
        return presentMessages([
            !!table &&
                hasMissingCdtLlmConfig(table, {
                    configIds: this.llmConfigStorage.isConfigsLoaded()
                        ? new Set(this.llmConfigStorage.configs().map((config) => config.id))
                        : null,
                    orgDefaultConfigId,
                    isBinned: (id) => this.binnedModelConfigs.nameOf('llm', id) !== null,
                }) &&
                'Model configuration is missing or was deleted',
            (decisionConfigIds.some((id) => id == null) ||
                (this.decisionConfigStorage.isConfigsLoaded() &&
                    decisionConfigIds.some(
                        (id) =>
                            !availableDecisionIds.has(id!) && this.binnedModelConfigs.nameOf('decision', id) === null
                    ))) &&
                'A decision model entry needs a config',
            ...[...binnedNames].map((name) => name !== null && `Model configuration "${name}" is in the recycle bin`),
            (table?.condition_groups ?? []).some((group) => !group.group_name?.trim()) &&
                'One or more condition groups have an empty Condition Name',
        ]);
    }

    /** What the server's run check refuses a node for that a flow save still lets through. */
    private runMissingFields(node: NodeModel): string[] {
        switch (node.type) {
            case NodeType.FILE_EXTRACTOR:
            case NodeType.AUDIO_TO_TEXT:
                return presentMessages([Object.keys(node.input_map ?? {}).length === 0 && 'input file']);
            case NodeType.KNOWLEDGE_RETRIEVER:
                return presentMessages([
                    node.data?.source_collection == null && 'collection',
                    (node.data?.rag_type == null || node.data?.rag_id == null) && 'RAG',
                    !node.data?.query?.trim() && 'query',
                ]);
            default:
                return [];
        }
    }

    /** The server's run check on the flow's Start and End nodes. */
    private runErrors(node: NodeModel): string[] {
        switch (node.type) {
            case NodeType.START:
                return presentMessages([
                    !this.flowService.nodes().some((flowNode) => isTriggerNodeType(flowNode.type)) &&
                        !this.flowService.connections().some((connection) => connection.sourceNodeId === node.id) &&
                        'Connect a node to Start',
                ]);
            case NodeType.END: {
                const keys = Object.entries(node.data?.output_map ?? MISSING_END_OUTPUT_MAP)
                    .filter(([, value]) => typeof value !== 'string' || !value.startsWith('variables'))
                    .map(([key]) => key);
                return presentMessages([keys.length > 0 && `Outputs that aren't flow variables: ${keys.join(', ')}`]);
            }
            default:
                return [];
        }
    }

    private nodeIssues(node: NodeModel): Issue[] {
        const missingFields = [
            ...missingNodeFields(node).filter((field) => field !== 'agent' || !this.hasMissingAgent(node)),
            ...this.runMissingFields(node),
        ];
        const minTimeoutSeconds = this.executionTimeoutLimits.limits().minSeconds;
        const issues: (Pick<Issue, 'type' | 'title' | 'message'> | false)[] = [
            ...this.nodeWarnings(node).map((badge) => ({
                type:
                    badge.kind === 'blocked' || RUN_BLOCKING_BADGES.has(badge)
                        ? ('error' as const)
                        : ('warning' as const),
                title: badge.label,
                message: badge.tooltip,
            })),
            ...(node.type === NodeType.CLASSIFICATION_TABLE ? this.cdtErrors(node) : []).map((title) => ({
                type: 'error' as const,
                title,
            })),
            missingFields.length > 0 && { type: 'error', title: `Missing ${missingFields.join(', ')}` },
            ...this.runErrors(node).map((title) => ({ type: 'error' as const, title })),
            node.type === NodeType.KEY_VALUE &&
                !hasValidKeyValueEntries(node.data) && { type: 'error', title: 'Invalid keys or variable paths' },
            invalidExecutionTimeoutMessages([node], minTimeoutSeconds).length > 0 && {
                type: 'error',
                title: `Code timeout must be ${executionTimeoutMinimumRule(minTimeoutSeconds)}`,
            },
            ...(this.nodeSaveErrors.errors().get(node.id) ?? [])
                .flatMap(describeSaveError)
                .map((title) => ({ type: 'error' as const, title })),
        ];
        return issues
            .filter((issue) => !!issue)
            .map((issue, index) => ({
                ...issue,
                id: `${node.id}:${index}`,
                label: formatNodeLabel(node),
                path: node.id,
            }));
    }
}
