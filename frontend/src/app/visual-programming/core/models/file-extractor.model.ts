import { AuthorshipFields } from '@shared/models';

import { FlowFilePickNames } from './flow-files.model';
import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface GetFileExtractorNodeRequest extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    created_at: string;
    node_name: string;
    graph: number;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    metadata: Record<string, unknown>;
    /** Ids of the picked Flow files (View only); `null` for a file the reader can't see. Absent in an older version snapshot. */
    graph_storage_file_permissions?: (number | null)[];
    /** The names of the picked files by id, a file the reader can't see included. Absent in a version snapshot. */
    reference_names?: FlowFilePickNames;
}
