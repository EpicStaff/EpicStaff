import { RestoreWarning } from '../../../features/flows/models/graph.model';
import { buildVersionWarningReferences } from './version-side-inputs';

const snapshotIdToCanvasId = new Map([
    [5, 'node-a-canvas-id'],
    [6, 'node-b-canvas-id'],
    [13, 'node-c-canvas-id'],
]);

function warning(type: string, extra: Partial<RestoreWarning>): RestoreWarning {
    return { type, reason: 'Referenced entity no longer exists.', ...extra };
}

describe('buildVersionWarningReferences', () => {
    it('turns node-anchored warnings into missing references on their canvas node, and drops the rest', () => {
        const references = buildVersionWarningReferences(
            [
                warning('fk_nulled', { node_id: 5, field: 'agent_definition', missing_id: 41 }),
                warning('surface_dropped', { node_id: 5, missing_id: 51 }),
                warning('inline_tool_dropped', { node_id: 6, missing_id: 21 }),
                warning('decision_table_ref_cleared', {
                    node_id: 13,
                    field: 'default_next_node_id',
                    missing_node_id: 2,
                }),
                warning('decision_table_ref_cleared', { node_id: 13, field: 'next_error_node_id', missing_node_id: 3 }),
                warning('decision_table_ref_cleared', {
                    node_id: 13,
                    field: 'condition_groups[yes].next_node_id',
                    missing_node_id: 4,
                }),
                // Not anchored to a projected field of a canvas node: left to the warnings banner.
                warning('edge_dropped', {}),
                warning('fk_nulled', { node_id: 999, field: 'subgraph', missing_id: 3 }),
                warning('fk_nulled', { node_id: 5 }),
            ],
            snapshotIdToCanvasId
        );

        const reference = (path: string, field: string, missing: number) => ({
            path,
            field,
            missing,
            source: 'warning',
        });
        expect(references).toEqual(
            new Map([
                [
                    'node-a-canvas-id',
                    [
                        reference('agent_definition', 'agent_definition', 41),
                        reference('surface_list', 'surface_list', 51),
                    ],
                ],
                ['node-b-canvas-id', [reference('inline_surface', 'inline_surface', 21)]],
                [
                    'node-c-canvas-id',
                    [
                        reference('default_next_node', 'default_next_node', 2),
                        reference('next_error_node', 'next_error_node', 3),
                        reference('condition_groups[name=yes].next_node', 'condition_groups[].next_node', 4),
                    ],
                ],
            ])
        );
    });

    it.each<[string, string, Partial<RestoreWarning>, string, string | number]>([
        ['secret_declaration_dropped', 'python_code', { missing_name: 'GONE' }, 'python_code.secret_names', 'GONE'],
        [
            'secret_declaration_dropped',
            'pre_python_code',
            { missing_name: 'GONE' },
            'pre_computation.secret_names',
            'GONE',
        ],
        [
            'secret_declaration_dropped',
            'post_python_code',
            { missing_name: 'GONE' },
            'post_computation.secret_names',
            'GONE',
        ],
        [
            'secret_declaration_dropped',
            'telegram_bot_api_key_secret',
            { missing_name: 'GONE' },
            'telegram_bot_api_key_secret_id',
            'GONE',
        ],
        ['venv_ref_cleared', 'python_code', { missing_id: 31 }, 'python_code.venv_id', 31],
        ['venv_ref_cleared', 'pre_python_code', { missing_id: 31 }, 'pre_computation.venv_id', 31],
        ['venv_ref_cleared', 'post_python_code', { missing_id: 31 }, 'post_computation.venv_id', 31],
        // The backend nulls exactly these foreign keys today (its `NullFkHandler` subclasses).
        ['fk_nulled', 'subgraph', { missing_id: 7 }, 'subgraph', 7],
        ['fk_nulled', 'webhook_trigger', { missing_id: 7 }, 'webhook_trigger', 7],
        ['fk_nulled', 'agent_definition', { missing_id: 7 }, 'agent_definition', 7],
    ])('anchors a `%s` warning on `%s` to the projected path', (type, field, missing, path, missingValue) => {
        const references = buildVersionWarningReferences(
            [warning(type, { node_id: 5, field, ...missing })],
            snapshotIdToCanvasId
        );

        expect(references).toEqual(
            new Map([['node-a-canvas-id', [{ path, field: path, missing: missingValue, source: 'warning' }]]])
        );
    });

    it('does not mark a config in the recycle bin as missing: the version stays linked to it', () => {
        const references = buildVersionWarningReferences(
            [
                warning('config_in_recycle_bin', { node_id: 13, field: 'default_llm_config' }),
                warning('config_in_recycle_bin', { node_id: 13, field: 'fallback_llm_config' }),
                warning('config_in_recycle_bin', { node_id: 13, field: 'llm_config', prompt_key: 'Tone' }),
                warning('config_in_recycle_bin', {
                    node_id: 13,
                    field: 'decision_config',
                    prompt_key: 'Company check',
                }),
            ],
            snapshotIdToCanvasId
        );

        expect(references).toEqual(new Map());
    });

    it('turns a cleared decision model config into a missing reference on the config of the prompt it names, by id', () => {
        const references = buildVersionWarningReferences(
            [
                warning('decision_config_ref_cleared', { node_id: 13, prompt_key: 'Company check', missing_id: 9 }),
                warning('decision_config_ref_cleared', { node_id: 13, prompt_key: 'Tone', missing_id: 10 }),
            ],
            snapshotIdToCanvasId
        );

        expect(references).toEqual(
            new Map([
                [
                    'node-c-canvas-id',
                    [
                        {
                            path: 'prompts[key=Company check].decision_config',
                            field: 'prompts[].decision_config',
                            missing: 9,
                            source: 'warning',
                        },
                        {
                            path: 'prompts[key=Tone].decision_config',
                            field: 'prompts[].decision_config',
                            missing: 10,
                            source: 'warning',
                        },
                    ],
                ],
            ])
        );
    });
});
