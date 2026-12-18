import { AuthorshipFields, GetPythonCodeRequest } from '@shared/models';

import { FlowFilePickNames } from './flow-files.model';
import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface PythonNode extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    node_name: string;
    graph: number;
    python_code: GetPythonCodeRequest;
    input_map: Record<string, unknown>;
    test_input: Record<string, string | number | boolean>;
    output_variable_path: string | null;
    metadata: Record<string, unknown>;
    created_at: string;
    /** Ids of the picked Flow files; `null` for a file the reader can't see. Absent in an older version snapshot. */
    graph_storage_file_permissions?: (number | null)[];
    /** The names of the picked files by id, a file the reader can't see included. Absent in a version snapshot. */
    reference_names?: FlowFilePickNames;
}
