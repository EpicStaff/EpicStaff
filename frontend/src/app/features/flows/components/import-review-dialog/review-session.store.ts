import { computed, Injectable, signal } from '@angular/core';
import { NodeType } from '@shared/models';

import {
    FlowNodeReviewItem,
    FlowNodesByFile,
    mapBackendNodeType,
    McpToolReviewItem,
    ModelConfigReviewItem,
    OpenAIRealtimeConfigReviewItem,
    PythonCodeToolReviewItem,
    ReviewExpression,
    ReviewItem,
    ReviewPythonCode,
    SecretOutcomes,
    toFileNodeId,
} from '../../../../core/models/review-item.model';
import {
    CodeTab,
    ConfigField,
    ConfigReviewableEntry,
    FlowReviewNode,
    McpReviewableEntry,
    ReviewableEntry,
} from './model/review-entry.model';

interface CodeField {
    label: string | null;
    code: ReviewPythonCode;
    /** The org secrets this field's code reads, by name. */
    secretNames: string[];
}

interface ToolEntry {
    item: PythonCodeToolReviewItem | McpToolReviewItem;
    fieldKey: string;
}

const TOOL_KIND_BY_ENTITY_TYPE: Partial<Record<string, ToolEntry['item']['kind']>> = {
    PythonCodeTool: 'python_code_tool',
    MCPTool: 'mcp_tool',
};

interface ConfigEntry {
    item: ModelConfigReviewItem | OpenAIRealtimeConfigReviewItem;
    fieldKey: string;
}

const CONFIG_KIND_BY_ENTITY_TYPE: Partial<Record<string, ConfigEntry['item']['kind']>> = {
    LLMConfig: 'llm_config',
    EmbeddingConfig: 'embedding_config',
    OpenAIRealtimeConfig: 'openai_realtime_config',
};

/** What a config row shows: where the config sends requests, and the org secrets it sends there. */
interface ConfigRowSummary {
    endpoint: string | null;
    secretNames: string[];
}

interface ReviewedFileNode {
    item: FlowNodeReviewItem;
    fields: CodeField[];
    rowKey: string;
}

/**
 * Identifies a node of an import file. Names may repeat within a flow, so a node is told apart by its
 * id in the file, which is unique per node type (each type is its own table). A file without ids
 * falls back to the name.
 */
function flowNodeKey(flowName: string, nodeType: string, nodeId: number | null, nodeName: string | null): string {
    const identity = nodeId === null ? `name:${nodeName ?? ''}` : `id:${nodeId}`;
    return `${flowName}::${nodeType}::${identity}`;
}

/** One label per comment line: whitespace is collapsed so a label from the file cannot spill onto a code line. */
function expressionsCode(expressions: ReviewExpression[]): ReviewPythonCode {
    const code = expressions
        .map((expression) => `# ${expression.label.replace(/\s+/g, ' ')}\n${expression.code}`)
        .join('\n\n');
    return { code, entrypoint: '', libraries: '', global_kwargs: {} };
}

const ADDRESS_WITH_SECRETS_WARNING =
    'After import, this config sends requests, and the secrets listed, to the address above. ' +
    'Import it only if you trust that host.';
const ADDRESS_WARNING =
    'After import, this config sends requests, and any API key added to it, to the address above. ' +
    'Import it only if you trust that host.';
const SECRETS_WARNING =
    "After import, this config sends the secrets listed to its model provider's own service. " +
    'Import it only if you trust this file.';

function configModelField(model: string | null): ConfigField {
    return { label: 'Model', value: model ?? 'Not in this file', copyable: false };
}

function configWarning(hasAddress: boolean, hasSecrets: boolean): string | null {
    if (hasAddress) return hasSecrets ? ADDRESS_WITH_SECRETS_WARNING : ADDRESS_WARNING;
    return hasSecrets ? SECRETS_WARNING : null;
}

function toConfigEntry({ item, fieldKey }: ConfigEntry): ConfigReviewableEntry {
    const title = item.name || 'Untitled config';
    if (item.kind === 'openai_realtime_config') {
        return {
            kind: 'config',
            title,
            fieldKey,
            fields: [configModelField(item.model_name), { label: 'Base URL', value: item.base_url, copyable: true }],
            warning: ADDRESS_WARNING,
        };
    }
    const model =
        item.model_name === null
            ? null
            : [item.provider_name, item.model_name].filter((part) => part !== null).join('/');
    const fields: ConfigField[] = [configModelField(model)];
    if (item.model_is_url && item.model_name !== null) {
        fields.push({ label: 'Model URL', value: item.model_name, copyable: true });
    }
    for (const [key, value] of Object.entries(item.connection)) {
        fields.push({ label: key === 'base_url' ? 'Base URL' : key, value, copyable: true });
    }
    const hasSecrets = item.secret_names.length > 0;
    if (hasSecrets) {
        fields.push({ label: 'Uses secrets', value: item.secret_names.join(', '), copyable: false });
    }
    // Other endpoint fields (regions, projects) stay within the provider; only these name a free host.
    const hasAddress = item.model_is_url || item.connection['base_url'] !== undefined;
    return { kind: 'config', title, fieldKey, fields, warning: configWarning(hasAddress, hasSecrets) };
}

function toFlowReviewNode(key: string, name: string, backendNodeType: string, fields: CodeField[]): FlowReviewNode {
    return {
        key,
        name,
        nodeType: mapBackendNodeType(backendNodeType) ?? NodeType.PYTHON,
        codeFieldCount: fields.length,
        fieldKeys: fields.map((_, index) => `${key}::${index}`),
        codes: fields.map((field) => field.code),
        fieldLabels: fields.map((field) => field.label),
        fieldSecretNames: fields.map((field) => field.secretNames),
    };
}

@Injectable()
export class ReviewSessionStore {
    private tools: ToolEntry[] = [];
    private configs: ConfigEntry[] = [];
    private flowNodesByFlow = new Map<string, FlowReviewNode[]>();

    public readonly reviewedNodeKeys = signal<Set<string>>(new Set());
    private readonly viewedKeys = signal<Set<string>>(new Set());
    public reviewableEntries: ReviewableEntry[] = [];
    /** What the import would do with each secret name the file's code declares; null when the caller may not know. */
    private readonly secretOutcomesState = signal<SecretOutcomes | null>(null);
    public readonly secretOutcomes = this.secretOutcomesState.asReadonly();
    public readonly currentReviewIndex = signal(0);
    /** An MCP tool or a config the user opened: shown for information, never counted as reviewed. */
    private readonly activeDetailsEntry = signal<McpReviewableEntry | ConfigReviewableEntry | null>(null);
    public readonly currentReviewEntry = computed<ReviewableEntry | null>(
        () => this.activeDetailsEntry() ?? this.reviewableEntries[this.currentReviewIndex()] ?? null
    );

    public readonly isReviewComplete = computed(() => {
        const reviewed = this.reviewedNodeKeys();
        return this.reviewableEntries.every((entry) => reviewed.has(entry.fieldKey));
    });

    public readonly unreviewedEntriesCount = computed(() => {
        const reviewed = this.reviewedNodeKeys();
        return this.reviewableEntries.filter((entry) => !reviewed.has(entry.fieldKey)).length;
    });

    public init(reviewItems: ReviewItem[], allFlowNodes: FlowNodesByFile, secretOutcomes: SecretOutcomes | null): void {
        this.secretOutcomesState.set(secretOutcomes);
        this.flowNodesByFlow = this.buildFlowNodesByKey(reviewItems, allFlowNodes);
        this.tools = reviewItems.flatMap((item, index) =>
            item.kind === 'python_code_tool' || item.kind === 'mcp_tool' ? [{ item, fieldKey: `tool::${index}` }] : []
        );
        this.configs = reviewItems.flatMap((item, index) =>
            item.kind === 'llm_config' || item.kind === 'embedding_config' || item.kind === 'openai_realtime_config'
                ? [{ item, fieldKey: `config::${index}` }]
                : []
        );
        this.reviewableEntries = this.buildReviewableEntries();
        this.markCurrentViewed();

        if (this.reviewableEntries.length > 0) {
            this.markReviewedKey(this.reviewableEntries[0].fieldKey);
        } else {
            const firstMcpTool = this.tools.find((tool) => tool.item.kind === 'mcp_tool');
            if (firstMcpTool) {
                this.openTool(firstMcpTool);
            } else if (this.configs.length > 0) {
                this.openConfig(this.configs[0]);
            }
        }
    }

    private buildReviewableEntries(): ReviewableEntry[] {
        const entries: ReviewableEntry[] = [];
        for (const { item, fieldKey } of this.tools) {
            if (item.kind !== 'python_code_tool') continue;
            entries.push({
                kind: 'code',
                title: item.name,
                fieldKey,
                code: item.python_code,
                codeTabs: [],
                secretNames: item.secret_names ?? [],
            });
        }
        for (const nodes of this.flowNodesByFlow.values()) {
            for (const node of nodes) {
                const codeTabs: CodeTab[] = node.fieldLabels
                    .map((label, i) => (label ? { label, fieldKey: node.fieldKeys[i] } : null))
                    .filter((tab): tab is CodeTab => tab !== null);

                node.fieldKeys.forEach((fieldKey, i) => {
                    entries.push({
                        kind: 'code',
                        title: node.name,
                        fieldKey,
                        code: node.codes[i],
                        codeTabs,
                        secretNames: node.fieldSecretNames[i],
                    });
                });
            }
        }
        return entries;
    }

    private buildFlowNodesByKey(
        reviewItems: ReviewItem[],
        allFlowNodes: FlowNodesByFile
    ): Map<string, FlowReviewNode[]> {
        // A file can hold several nodes that read as one (no id, same name): each keeps its own row and review key.
        const reviewedNodesByKey = new Map<string, ReviewedFileNode[]>();
        reviewItems.forEach((item, index) => {
            if (item.kind !== 'flow_node') return;
            const namesByField = item.secret_names ?? {};
            const fields: CodeField[] = [];
            if (item.python_code) {
                fields.push({ label: null, code: item.python_code, secretNames: namesByField.python_code ?? [] });
            }
            if (item.pre_python_code) {
                fields.push({
                    label: 'Pre-computation',
                    code: item.pre_python_code,
                    secretNames: namesByField.pre_python_code ?? [],
                });
            }
            if (item.post_python_code) {
                fields.push({
                    label: 'Post-computation',
                    code: item.post_python_code,
                    secretNames: namesByField.post_python_code ?? [],
                });
            }
            // Expressions are no code field that declares secrets.
            if (item.expressions?.length) {
                fields.push({ label: 'Expressions', code: expressionsCode(item.expressions), secretNames: [] });
            }
            const key = flowNodeKey(item.flow_name, item.node_type, toFileNodeId(item.node_id), item.node_name);
            const reviewed: ReviewedFileNode = { item, fields, rowKey: `review-item::${index}` };
            reviewedNodesByKey.set(key, [...(reviewedNodesByKey.get(key) ?? []), reviewed]);
        });

        const map = new Map<string, FlowReviewNode[]>();
        for (const [flowName, nodes] of Object.entries(allFlowNodes)) {
            const list = nodes.map((node, position): FlowReviewNode => {
                const key = flowNodeKey(flowName, node.node_type, toFileNodeId(node.id), node.name);
                const reviewed = reviewedNodesByKey.get(key)?.shift();
                const rowKey = reviewed?.rowKey ?? `file-node::${flowName}::${position}`;
                return toFlowReviewNode(rowKey, node.name, node.node_type, reviewed?.fields ?? []);
            });
            map.set(flowName, list);
        }

        // Code the backend will import must never be hidden: a reviewed node the file list did not
        // match (a name or id it reads differently) still gets its own row.
        for (const reviewedNodes of reviewedNodesByKey.values()) {
            for (const { item, fields, rowKey } of reviewedNodes) {
                const row = toFlowReviewNode(rowKey, item.node_name ?? 'Untitled node', item.node_type, fields);
                map.set(item.flow_name, [...(map.get(item.flow_name) ?? []), row]);
            }
        }
        return map;
    }

    public goToCodeTab(fieldKey: string): void {
        this.activeDetailsEntry.set(null);
        const index = this.reviewableEntries.findIndex((entry) => entry.fieldKey === fieldKey);
        if (index !== -1) {
            this.currentReviewIndex.set(index);
            this.markCurrentViewed();
        }
    }

    public onFlowNodeRowClick(node: FlowReviewNode): void {
        if (node.codeFieldCount === 0) return;
        this.goToCodeTab(node.fieldKeys[0]);
    }

    public goToPreviousReviewEntry(): void {
        const total = this.reviewableEntries.length;
        if (total === 0) return;
        this.activeDetailsEntry.set(null);
        this.currentReviewIndex.update((i) => (i - 1 + total) % total);
        this.markCurrentViewed();
    }

    public goToNextReviewEntry(): void {
        const total = this.reviewableEntries.length;
        if (total === 0) return;
        const entry = this.currentReviewEntry();
        if (entry) this.markReviewedKey(entry.fieldKey);
        this.activeDetailsEntry.set(null);
        this.currentReviewIndex.update((i) => (i + 1) % total);
        this.markCurrentViewed();
    }

    private markCurrentViewed(): void {
        const entry = this.currentReviewEntry();
        if (entry) this.markViewedKey(entry.fieldKey);
    }

    public isViewed(fieldKey: string): boolean {
        return this.viewedKeys().has(fieldKey);
    }

    private markViewedKey(fieldKey: string): void {
        if (this.viewedKeys().has(fieldKey)) return;
        this.viewedKeys.update((current) => new Set(current).add(fieldKey));
    }

    public flowNodes(flowName: string): FlowReviewNode[] {
        return this.flowNodesByFlow.get(flowName) ?? [];
    }

    public hasReviewNodes(flowName: string): boolean {
        return this.flowNodes(flowName).length > 0;
    }

    public isNodeReviewed(node: FlowReviewNode): boolean {
        return this.nodeReviewedFieldCount(node) === node.codeFieldCount;
    }

    public nodeReviewedFieldCount(node: FlowReviewNode): number {
        const reviewed = this.reviewedNodeKeys();
        return node.fieldKeys.filter((key) => reviewed.has(key)).length;
    }

    public nodeRemainingFieldCount(node: FlowReviewNode): number {
        return node.codeFieldCount - this.nodeReviewedFieldCount(node);
    }

    public isNodeBadgeClickable(node: FlowReviewNode): boolean {
        const reviewed = this.reviewedNodeKeys();
        const nextUnreviewed = node.fieldKeys.find((key) => !reviewed.has(key));
        if (!nextUnreviewed) return true;
        return this.isViewed(nextUnreviewed);
    }

    public toggleNodeReviewed(node: FlowReviewNode): void {
        const reviewed = this.reviewedNodeKeys();
        const nextUnreviewed = node.fieldKeys.find((key) => !reviewed.has(key));

        const next = new Set(reviewed);
        if (nextUnreviewed) {
            next.add(nextUnreviewed);
        } else {
            node.fieldKeys.forEach((key) => next.delete(key));
        }
        this.reviewedNodeKeys.set(next);
    }

    private toggleReviewedKey(key: string): void {
        const next = new Set(this.reviewedNodeKeys());
        if (next.has(key)) {
            next.delete(key);
        } else {
            next.add(key);
        }
        this.reviewedNodeKeys.set(next);
    }

    private markReviewedKey(key: string): void {
        if (this.reviewedNodeKeys().has(key)) return;
        this.reviewedNodeKeys.update((current) => new Set(current).add(key));
    }

    public hasPythonCode(entityType: string, position: number): boolean {
        return this.findTool(entityType, position)?.item.kind === 'python_code_tool';
    }

    public isMcpTool(entityType: string, position: number): boolean {
        return this.findTool(entityType, position)?.item.kind === 'mcp_tool';
    }

    public isToolViewed(entityType: string, position: number): boolean {
        const tool = this.findTool(entityType, position);
        return tool !== undefined && this.isViewed(tool.fieldKey);
    }

    public isToolReviewed(entityType: string, position: number): boolean {
        const tool = this.findTool(entityType, position);
        return tool !== undefined && this.reviewedNodeKeys().has(tool.fieldKey);
    }

    public toggleToolReviewed(entityType: string, position: number): void {
        const tool = this.findTool(entityType, position);
        if (tool) this.toggleReviewedKey(tool.fieldKey);
    }

    public hasConfigDetails(entityType: string, position: number): boolean {
        return this.findConfig(entityType, position) !== undefined;
    }

    public configSummary(entityType: string, position: number): ConfigRowSummary | null {
        const config = this.findConfig(entityType, position);
        if (!config) return null;
        const { item } = config;
        if (item.kind === 'openai_realtime_config') return { endpoint: item.base_url, secretNames: [] };
        // LiteLLM sends the request to a model name that is a URL, whatever the connection's base_url says.
        const modelUrl = item.model_is_url ? item.model_name : null;
        const baseUrl: string | undefined = item.connection['base_url'];
        return { endpoint: modelUrl ?? baseUrl ?? null, secretNames: item.secret_names };
    }

    /** Opens what a row of an entity list carries: a tool's code or details, or a config's destination. */
    public openEntityDetails(entityType: string, position: number): void {
        const tool = this.findTool(entityType, position);
        if (tool) {
            this.openTool(tool);
            return;
        }
        const config = this.findConfig(entityType, position);
        if (config) this.openConfig(config);
    }

    /**
     * A row's position in its entity list finds its tool: the list and the backend's tools of that kind both
     * follow the file's order. Ids and names in the file may repeat or be missing, so neither can.
     */
    private findTool(entityType: string, position: number): ToolEntry | undefined {
        const kind = TOOL_KIND_BY_ENTITY_TYPE[entityType];
        return this.tools.filter(({ item }) => item.kind === kind)[position];
    }

    /** The backend lists only some configs, each with its position in the file, so a row is matched by that. */
    private findConfig(entityType: string, position: number): ConfigEntry | undefined {
        const kind = CONFIG_KIND_BY_ENTITY_TYPE[entityType];
        return this.configs.find(({ item }) => item.kind === kind && item.file_index === position);
    }

    private openConfig(config: ConfigEntry): void {
        this.activeDetailsEntry.set(toConfigEntry(config));
        this.markCurrentViewed();
    }

    private openTool({ item, fieldKey }: ToolEntry): void {
        if (item.kind === 'python_code_tool') {
            this.goToCodeTab(fieldKey);
            return;
        }
        this.activeDetailsEntry.set({
            kind: 'mcp',
            title: item.name,
            fieldKey,
            name: item.name,
            transport: item.transport,
        });
        this.markCurrentViewed();
    }

    public flowReviewTotal(flowName: string): number {
        return this.flowNodes(flowName).reduce((sum, node) => sum + node.codeFieldCount, 0);
    }

    public flowReviewRemaining(flowName: string): number {
        return this.flowNodes(flowName).reduce((sum, node) => sum + this.nodeRemainingFieldCount(node), 0);
    }

    public isFlowFullyReviewed(flowName: string): boolean {
        return this.flowReviewRemaining(flowName) === 0;
    }
}
