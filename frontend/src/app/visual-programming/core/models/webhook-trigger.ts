import { AuthorshipFields, CreatePythonCodeRequest, GetPythonCodeRequest } from '@shared/models';

import { FlowFilePickNames } from './flow-files.model';
import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface GetWebhookTriggerNodeRequest extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    created_at: string;
    node_name: string;
    graph: number;
    python_code: GetPythonCodeRequest;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    webhook_trigger_path: string;
    metadata: Record<string, unknown>;
    /** Id of the referenced webhook trigger — the graph API and the version snapshot both send a bare id. */
    webhook_trigger: number | null;
    /** Payload used by "Run with test payload"; a JSON object, `{}` when unset. */
    test_payload: Record<string, unknown>;
    /** Ids of the picked Flow files; `null` for a file the reader can't see. Absent in an older version snapshot. */
    graph_storage_file_permissions?: (number | null)[];
    /** The names of the picked files by id, a file the reader can't see included. Absent in a version snapshot. */
    reference_names?: FlowFilePickNames;
}

export interface CreateWebhookTriggerNodeRequest {
    node_name: string;
    graph: number;
    python_code: CreatePythonCodeRequest;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    webhook_trigger_path: string;
    metadata?: Record<string, unknown>;
    /** Bulk save accepts only the id of an existing trigger; triggers are created through `/webhook-triggers/`. */
    webhook_trigger: number | null;
    test_payload: Record<string, unknown>;
    graph_storage_file_permissions?: (number | null)[];
}
