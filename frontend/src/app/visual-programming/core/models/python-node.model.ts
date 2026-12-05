import type { MachineFileAccessRow } from '@shared/components';
import { AuthorshipFields, GetPythonCodeRequest } from '@shared/models';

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
    /** Absent in a version snapshot older than file access lists. */
    storage_access_list?: MachineFileAccessRow[];
}
