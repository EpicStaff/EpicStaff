import { LabelColor, USE_DEFAULT_CONFIG } from '@shared/models';

import { GraphVersionSnapshot } from './graph-version-preview.model';

export interface ExampleFlowListItem {
    slug: string;
    name: string;
    description: string;
    label_ids: number[];
    order: number;
    has_trigger_nodes: boolean;
}

export interface ExampleFlowLabel {
    id: number;
    name: string;
    color: LabelColor;
    order: number;
}

export type ExampleLlmSlotKind = 'agent' | 'cdt';

export interface ExampleLlmSlot {
    key: string;
    kind: ExampleLlmSlotKind;
    label: string;
}

export type ExampleRagType = 'naive' | 'graph';

export interface ExampleKnowledgeSlot {
    key: string;
    label: string;
    rag_type: ExampleRagType;
}

export interface ExampleFlowRequirements {
    llm_slots: ExampleLlmSlot[];
    knowledge_slots: ExampleKnowledgeSlot[];
    has_trigger_nodes: boolean;
}

export interface ExampleAgentInstruction {
    name: string;
    content: string;
}

export interface ExampleAgentSummary {
    key: string;
    name: string;
    description: string;
    instructions: ExampleAgentInstruction[];
    tool_names: string[];
    /** The uuids of the agent and task nodes that run this agent. */
    node_uuids: string[];
}

export interface ExampleFlowDetail extends ExampleFlowListItem {
    flow: GraphVersionSnapshot;
    agents: ExampleAgentSummary[];
    requirements: ExampleFlowRequirements;
}

export interface ExampleKnowledgeCandidate {
    collection_id: number;
    collection_name: string;
    rag_id: number;
    embedder_name: string;
}

export interface ExampleFlowSaveOptions {
    llm_config_ids: number[];
    default_llm_config_ids: Record<ExampleLlmSlotKind, number | null>;
    knowledge: Record<string, ExampleKnowledgeCandidate[]>;
}

export type ExampleModelChoice = number | typeof USE_DEFAULT_CONFIG;

export interface ExampleKnowledgeChoice {
    collection_id: number;
    rag_id: number;
}

export interface SaveExampleAsFlowRequest {
    name: string;
    label_ids: number[];
    llm_config?: ExampleModelChoice;
    llm_overrides: Record<string, ExampleModelChoice>;
    knowledge: Record<string, ExampleKnowledgeChoice>;
}

export interface SaveExampleAsFlowResponse {
    flow_id: number;
    name: string;
    needs_environment_build: boolean;
}
