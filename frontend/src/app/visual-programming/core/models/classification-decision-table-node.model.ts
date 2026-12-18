import { AuthorshipFields, DeclaredSecretRef, SystemOnePromptKind, SystemOneQuestion } from '@shared/models';

import { FlowFilePickNames } from './flow-files.model';
import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

export interface PromptConfigBackend {
    id: number;
    prompt_key: string;
    prompt_text: string;
    llm_config: number | null;
    output_schema: Record<string, unknown> | string | null;
    result_variable: string;
    variable_mappings: Record<string, string>;
    kind: SystemOnePromptKind;
    system_one_config: number | null;
    questions: Record<string, SystemOneQuestion>;
    input_map: Record<string, string>;
}

export interface CreatePromptConfigRequest {
    prompt_key: string;
    prompt_text: string;
    llm_config: number | null;
    output_schema: Record<string, unknown> | string | null;
    result_variable: string;
    variable_mappings: Record<string, string>;
    kind: SystemOnePromptKind;
    system_one_config: number | null;
    questions: Record<string, SystemOneQuestion>;
    input_map: Record<string, string>;
}

export interface ClassificationDecisionTableSectionBackend {
    id: string;
    name: string;
    metadata: { color?: string };
}

export interface ClassificationConditionGroupBackend {
    id: number;
    classification_decision_table_node: number;
    group_name: string;
    order: number;
    expression: string | null;
    prompt: number | null;
    manipulation: string | null;
    continue_flag: boolean;
    route_code: string | null;
    dock_visible: boolean;
    field_expressions: Record<string, string>;
    field_manipulations: Record<string, string>;
    next_node_id?: number | null;
    section?: string | null;
}

export interface CreateClassificationConditionGroupRequest {
    group_name: string;
    order: number;
    expression: string | null;
    // Preferred link: the prompt's per-node key (works for a prompt created in the
    // same save). `prompt` (numeric id) is kept for back-compat; backend prefers key.
    prompt_key?: string | null;
    prompt: number | null;
    manipulation: string | null;
    continue_flag: boolean;
    route_code: string | null;
    next_node_id?: number | null;
    dock_visible: boolean;
    field_expressions: Record<string, string>;
    field_manipulations: Record<string, string>;
    section?: string | null;
}

export interface CDTPythonCodeBlock {
    code: string;
    entrypoint: string;
    global_kwargs: Record<string, unknown>;
    content_hash?: string;
    secret_ids?: number[];
    secrets?: DeclaredSecretRef[];
    /** Seconds one run of the code may take; the backend applies its default when it is left out. */
    execution_timeout?: number;
}

export interface GetClassificationDecisionTableNodeRequest extends AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
    id: number;
    created_at: string;
    graph: number;
    node_name: string;
    pre_python_code: CDTPythonCodeBlock | null;
    pre_input_map: Record<string, string>;
    pre_output_variable_path: string | null;
    post_python_code: CDTPythonCodeBlock | null;
    post_input_map: Record<string, string>;
    post_output_variable_path: string | null;
    prompt_configs: PromptConfigBackend[];
    /** Null while `use_default_llm_config` is set. */
    default_llm_config: number | null;
    /**
     * The Default LLM follows the organization's current default Classification Decision Table config, resolved when
     * a session starts. Absent from a server that predates it.
     */
    use_default_llm_config?: boolean;
    /** Absent from a server that predates the fallback LLM. */
    fallback_llm_config?: number | null;
    default_next_node_id: number | null;
    next_error_node_id: number | null;
    condition_groups: ClassificationConditionGroupBackend[];
    sections?: ClassificationDecisionTableSectionBackend[];
    metadata?: unknown;
    /** Ids of the Flow files the pre code and the post code picked; `null` for a file the reader can't see. Absent in an older version snapshot. */
    pre_graph_storage_file_permissions?: (number | null)[];
    post_graph_storage_file_permissions?: (number | null)[];
    /** The names of the picked files by id, a file the reader can't see included. Absent in a version snapshot. */
    reference_names?: FlowFilePickNames;
}

export interface CreateClassificationDecisionTableNodeRequest {
    graph: number;
    node_name: string;
    pre_python_code: CDTPythonCodeBlock | null;
    pre_input_map: Record<string, string> | null;
    pre_output_variable_path: string | null;
    post_python_code: CDTPythonCodeBlock | null;
    post_input_map: Record<string, string> | null;
    post_output_variable_path: string | null;
    prompt_configs: CreatePromptConfigRequest[];
    /** Must be null while `use_default_llm_config` is set. */
    default_llm_config: number | null;
    /** Sent on every save: a new node without it gets the flag from the server, turned on when a default exists. */
    use_default_llm_config: boolean;
    fallback_llm_config: number | null;
    default_next_node_id?: number | null;
    default_next_node_temp_id?: string | null;
    next_error_node_id?: number | null;
    next_error_node_temp_id?: string | null;
    condition_groups: CreateClassificationConditionGroupRequest[];
    sections?: ClassificationDecisionTableSectionBackend[];
    metadata?: unknown;
    /** Ids of the Flow files the pre code and the post code picked; `null` for a file the reader can't see. Absent in an older version snapshot. */
    pre_graph_storage_file_permissions?: (number | null)[];
    post_graph_storage_file_permissions?: (number | null)[];
}
