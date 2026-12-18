import { NodeType, SystemOneQuestion, toSecretNames } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { toCodeSecretIds } from '../../../core/helpers/code-secret-ids.util';
import { normalizeCdtSectionColor, reconcileCdtSections } from '../../../core/models/cdt-section.model';
import { PromptConfig } from '../../../core/models/classification-decision-table.model';
import { GetClassificationDecisionTableNodeRequest } from '../../../core/models/classification-decision-table-node.model';
import { ConditionGroup } from '../../../core/models/decision-table.model';
import { ClassificationDecisionTableNodeModel } from '../../../core/models/node.model';
import { readCdtExplanations } from '../../cdt-explanations';
import { mapNodeDtoMetadataToFlowNodeMetadata } from '../node-dto-metadata-to-flow-metadata.mapper';

/** The server stores questions as jsonb, which loses key order. Sorting by name keeps the editor stable. */
function sortQuestions(questions: Record<string, SystemOneQuestion>): Record<string, SystemOneQuestion> {
    return Object.fromEntries(
        Object.entries(questions)
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([name, question]): [string, SystemOneQuestion] => [
                name,
                question.type === 'choice'
                    ? {
                          ...question,
                          criteria: Object.fromEntries(
                              Object.entries(question.criteria ?? {}).sort(([a], [b]) => a.localeCompare(b))
                          ),
                      }
                    : question,
            ])
    );
}

export function mapClassificationDecisionTableNodeToModel(
    n: GetClassificationDecisionTableNodeRequest
): ClassificationDecisionTableNodeModel {
    const ui = mapNodeDtoMetadataToFlowNodeMetadata(
        n.metadata as Record<string, unknown> | undefined,
        NodeType.CLASSIFICATION_TABLE
    );

    const prompts: Record<string, PromptConfig> = {};
    for (const p of n.prompt_configs ?? []) {
        prompts[p.prompt_key] = {
            backendId: p.id,
            prompt_text: p.prompt_text ?? '',
            llm_config: p.llm_config ?? null,
            output_schema: p.output_schema ?? null,
            result_variable: p.result_variable ?? '',
            variable_mappings: p.variable_mappings ?? {},
            output_schema_invalid: false,
            kind: p.kind ?? 'llm',
            system_one_config: p.system_one_config ?? null,
            questions: sortQuestions(p.questions ?? {}),
            input_map: p.input_map ?? {},
        };
    }

    const conditionGroups: ConditionGroup[] = n.condition_groups.map((g) => ({
        group_name: g.group_name,
        // CDT groups don't semantically use group_type/conditions, but the shared
        // ConditionGroup shape requires them. Provide safe defaults.
        group_type: 'simple',
        conditions: [],
        order: g.order,
        expression: g.expression,
        prompt_id: n.prompt_configs.find((p) => p.id === g.prompt)?.prompt_key ?? null,
        manipulation: g.manipulation,
        continue_flag: g.continue_flag,
        route_code: g.route_code ?? null,
        dock_visible: g.dock_visible,
        field_expressions: g.field_expressions ?? {},
        field_manipulations: g.field_manipulations ?? {},
        section: g.section ?? null,
        next_node: null, // resolved in ref-resolvers/classification-decision-table-refs.ts
    }));

    return {
        id: generateUuid(),
        backendId: n.id,
        nodeUuid: n.uuid,
        type: NodeType.CLASSIFICATION_TABLE,
        node_name: n.node_name,
        nodeNumber: n.node_number ?? undefined,
        data: {
            name: n.node_name,
            table: {
                pre_computation_code: n.pre_python_code?.code ?? null,
                pre_input_map: n.pre_input_map ?? {},
                pre_output_variable_path: n.pre_output_variable_path,
                post_computation_code: n.post_python_code?.code ?? null,
                post_input_map: n.post_input_map ?? {},
                post_output_variable_path: n.post_output_variable_path,
                prompts,
                default_llm_config: n.default_llm_config ?? null,
                use_default_llm_config: n.use_default_llm_config ?? false,
                fallback_llm_config: n.fallback_llm_config ?? null,
                default_next_node: null, // resolved in ref-resolvers/classification-decision-table-refs.ts
                next_error_node: null, // resolved in ref-resolvers/classification-decision-table-refs.ts
                pre_computation: {
                    code: n.pre_python_code?.code ?? '',
                    entrypoint: n.pre_python_code?.entrypoint,
                    global_kwargs: n.pre_python_code?.global_kwargs,
                    input_map: n.pre_input_map ?? {},
                    output_variable_path: n.pre_output_variable_path ?? null,
                    secret_ids: toCodeSecretIds(n.pre_python_code?.secrets),
                    secret_names: toSecretNames(n.pre_python_code?.secrets),
                    execution_timeout: n.pre_python_code?.execution_timeout,
                },
                post_computation: {
                    code: n.post_python_code?.code ?? '',
                    entrypoint: n.post_python_code?.entrypoint,
                    global_kwargs: n.post_python_code?.global_kwargs,
                    input_map: n.post_input_map ?? {},
                    output_variable_path: n.post_output_variable_path ?? null,
                    secret_ids: toCodeSecretIds(n.post_python_code?.secrets),
                    secret_names: toSecretNames(n.post_python_code?.secrets),
                    execution_timeout: n.post_python_code?.execution_timeout,
                },
                condition_groups: conditionGroups,
                sections: reconcileCdtSections(
                    (n.sections ?? []).map((s) => ({
                        id: s.id,
                        name: s.name,
                        metadata: { color: normalizeCdtSectionColor(s.metadata?.color) },
                    })),
                    conditionGroups.map((g) => g.section ?? null)
                ),
            },
        },
        position: ui.position,
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: ui.size,
        explanations: readCdtExplanations(n.metadata as Record<string, unknown> | undefined),
        preGraphStorageFilePermissions: n.pre_graph_storage_file_permissions,
        postGraphStorageFilePermissions: n.post_graph_storage_file_permissions,
        storageFilePickNames: n.reference_names,
    };
}
