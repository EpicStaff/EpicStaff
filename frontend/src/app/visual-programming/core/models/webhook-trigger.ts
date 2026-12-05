import type { MachineFileAccessRow } from '@shared/components';
import { AuthorshipFields, CreatePythonCodeRequest, GetPythonCodeRequest } from '@shared/models';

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
    /** Absent in a version snapshot older than file access lists. */
    storage_access_list?: MachineFileAccessRow[];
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
    storage_access_list?: MachineFileAccessRow[];
}
