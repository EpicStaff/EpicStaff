import { AuthorshipFields } from '@shared/models';

import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface SubGraphNode extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    created_at: string;
    node_name: string;
    graph: number;
    /** Null when the referenced flow was deleted (`on_delete=SET_NULL`). */
    subgraph: number | null;
    /**
     * Nested light graph object (populated by backend serializer). For a flow the user can't see, only its name, with
     * a null id: `subgraph` keeps the id.
     */
    subgraph_detail?: GetGraphLightRequest | null;
    reference_names?: { subgraph: string | null };
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    /** Absent in versions and exports saved before the option existed; those run inside the parent session. */
    separate_session?: boolean;
    metadata: Record<string, unknown>;
}
