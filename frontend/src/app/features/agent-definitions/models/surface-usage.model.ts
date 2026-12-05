import { AgentSurfacePlace } from './agent-definition.model';
import { placeToCategory, SURFACE_CATEGORIES } from './surface-category.model';

/** An agent the user cannot view comes by name only: `id` and `place` are null, and it is listed once. */
export interface SurfaceUsageAgentDto {
    id: number | null;
    name: string;
    place: AgentSurfacePlace | null;
}

export interface SurfaceUsageNodeDto {
    id: number;
    node_name: string;
    node_type: 'task' | 'agent';
    agent_id: number | null;
    agent_name: string | null;
}

/** A flow the user cannot view comes by name only: `id` is null and `nodes` empty. */
export interface SurfaceUsageFlowDto {
    id: number | null;
    name: string;
    nodes: SurfaceUsageNodeDto[];
}

export interface SurfaceUsageDto {
    agents: SurfaceUsageAgentDto[];
    flows: SurfaceUsageFlowDto[];
    /** Always 0 now: agents the caller cannot view are listed by name. Kept for older servers. */
    hidden_agent_count: number;
    /** Always 0 now: flows the caller cannot view are listed by name. Kept for older servers. */
    hidden_flow_count: number;
}

/** `agentId` and `placeLabel` are null for an agent the user cannot view. */
export interface SurfaceAgentUsage {
    agentId: number | null;
    agentName: string;
    placeLabel: string | null;
}

export interface SurfaceFlowNodeUsage {
    nodeId: number;
    nodeName: string;
    agentName: string | null;
}

/** `flowId` is null, and `nodes` empty, for a flow the user cannot view. */
export interface SurfaceFlowUsage {
    flowId: number | null;
    flowName: string;
    nodes: SurfaceFlowNodeUsage[];
}

export interface SurfaceUsage {
    agents: SurfaceAgentUsage[];
    flows: SurfaceFlowUsage[];
    hiddenAgentCount: number;
    hiddenFlowCount: number;
}

export function toSurfaceUsage(dto: SurfaceUsageDto): SurfaceUsage {
    return {
        agents: dto.agents.map((agent) => ({
            agentId: agent.id,
            agentName: agent.name,
            placeLabel: agent.place === null ? null : placeLabelOf(agent.place),
        })),
        flows: dto.flows.map((flow) => ({
            flowId: flow.id,
            flowName: flow.name,
            nodes: flow.nodes.map((node) => ({
                nodeId: node.id,
                nodeName: node.node_name,
                agentName: node.agent_name,
            })),
        })),
        hiddenAgentCount: dto.hidden_agent_count,
        hiddenFlowCount: dto.hidden_flow_count,
    };
}

/**
 * Agents using the surface: a visible agent has a row per place, so those are counted by distinct id; an agent
 * the user cannot view has one row and no id, so each of those rows is one agent.
 */
export function surfaceUsageAgentCount(usage: SurfaceUsage): number {
    const visibleAgentIds = new Set(usage.agents.flatMap((agent) => (agent.agentId === null ? [] : [agent.agentId])));
    const hiddenAgentCount = usage.agents.filter((agent) => agent.agentId === null).length;
    return visibleAgentIds.size + hiddenAgentCount + usage.hiddenAgentCount;
}

export function surfaceUsageFlowCount(usage: SurfaceUsage): number {
    return usage.flows.length + usage.hiddenFlowCount;
}

/** Everything that uses the surface, hidden rows included, so the number never under-reports. */
export function surfaceUsageTotal(usage: SurfaceUsage): number {
    return surfaceUsageAgentCount(usage) + surfaceUsageFlowCount(usage);
}

function placeLabelOf(place: AgentSurfacePlace): string {
    const category = placeToCategory(place);
    return SURFACE_CATEGORIES.find((candidate) => candidate.id === category)?.label ?? category;
}
