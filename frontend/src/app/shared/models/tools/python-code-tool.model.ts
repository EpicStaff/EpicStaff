import { AuthorshipFields } from '../authorship.model';
import { ActionCode } from '../role-based-access/permissions.model';
import { CreatePythonCodeRequest, GetPythonCodeRequest, UpdatePythonCodeRequest } from './python-code.model';

export interface ArgsSchema {
    $schema?: string;
    title: string;
    type: string;
    properties: {
        [key: string]: {
            type: string;
            description?: string;
            required?: boolean;
        };
    };
    required?: string[];
}

export interface GetPythonCodeToolRequest extends AuthorshipFields {
    id: number;
    /** The caller's actions on this item; absent on an item built or created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    python_code: GetPythonCodeRequest;
    name: string;
    description: string;
    //TODO check is args_schema needed
    args_schema: ArgsSchema;
    built_in: boolean;
    variables?: unknown[];
    use_storage?: boolean;
    /**
     * Why the caller may not change what the tool runs (its code, entrypoint, venv and global kwargs), or null when
     * they may. Sent only by the tool's detail and update responses, never in a list.
     */
    code_edit_locked_reason?: string | null;
    /**
     * Why the caller may not change what the model is told about the tool (its name, description and variables), or
     * null when they may. Sent only by the tool's detail and update responses, never in a list.
     */
    model_facing_fields_locked_reason?: string | null;
    is_favorite: boolean;
    labels: number[];
    created_at: string;
    updated_at: string;
}

export interface CreatePythonCodeToolRequest {
    python_code: CreatePythonCodeRequest;
    name: string;
    description: string;
    labels?: number[];
    args_schema: ArgsSchema;
    use_storage?: boolean;
}

export interface UpdatePythonCodeToolRequest {
    id: number;
    python_code: UpdatePythonCodeRequest;
    name: string; // Required, minLength: 1
    description: string;
    labels?: number[];
    args_schema: ArgsSchema; // Now an object rather than a JSON string
    use_storage?: boolean;
}

export interface PatchPythonCodeToolRequest {
    name?: string;
    description?: string;
    labels?: number[];
    use_storage?: boolean;
}

/**
 * Nested `python_code` body accepted by the V2 Python Code Tool create
 * endpoint. Mirrors the Django `PythonCodeSerializer` (entrypoint defaulting to
 * "main", and free-form `global_kwargs`).
 */
export interface CreatePythonCodeBody {
    code: string;
    entrypoint: string;
    /** The venv the tool runs in; `null` means the sandbox's default one. */
    venv_id: number | null;
    global_kwargs: Record<string, unknown>;
    secret_ids?: number[];
    /**
     * Seconds one run of the code may take. Omitted, a new tool gets the backend default and an existing one keeps
     * its own; below the minimum is refused, above the maximum is saved as the maximum.
     */
    execution_timeout?: number;
}

/**
 * V2 payload for `POST /api/python-code-tool/`.
 *
 * The backend dropped `args_schema` in favor of a free-form `variables` JSON
 * list; see migration `0170_pythoncodetool_variables_drop_args_schema.py`.
 */
export interface CreatePythonCodeToolPayload {
    name: string;
    description: string;
    variables: unknown[];
    use_storage?: boolean;
    python_code: CreatePythonCodeBody;
}
