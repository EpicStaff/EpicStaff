import { AgentSearchConfigs, AuthorshipFields, GraphSearchMethod } from '@shared/models';

import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface GetKnowledgeRetrieverNodeRequest extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    graph: number | null;
    source_collection: number | null;
    search_configs: AgentSearchConfigs | null;
    created_at: string;
    updated_at: string;
    metadata: Record<string, unknown>;
    node_name: string;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    query: string;
    search_method: GraphSearchMethod | null;
    rag_type: 'naive' | 'graph' | null;
    rag_id: number | null;
    continue_on_search_error: boolean;
    content_hash: string | null;
    reference_names?: { source_collection: string | null };
}
