import { MachineFileAccessRow } from '@shared/components';

import { GetAudioToTextNodeRequest } from '../../core/models/audio-to-text.model';
import { GetClassificationDecisionTableNodeRequest } from '../../core/models/classification-decision-table-node.model';
import { GetFileExtractorNodeRequest } from '../../core/models/file-extractor.model';
import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { PythonNode } from '../../core/models/python-node.model';
import { GetWebhookTriggerNodeRequest } from '../../core/models/webhook-trigger';
import { mapAudioToTextNodeToModel } from '../load/nodes/audio-to-text-node.mapper';
import { mapClassificationDecisionTableNodeToModel } from '../load/nodes/classification-decision-table-node.mapper';
import { mapFileExtractorNodeToModel } from '../load/nodes/file-extractor-node.mapper';
import { mapPythonNodeToModel } from '../load/nodes/python-node.mapper';
import { mapWebhookTriggerNodeToModel } from '../load/nodes/webhook-trigger-node.mapper';
import { getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const AUTHORSHIP = {
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const PYTHON_CODE = { id: 3, code: 'def main():\n    return 1', entrypoint: 'main', venv_id: null };

const PYTHON_DTO: PythonNode = {
    ...AUTHORSHIP,
    id: 7,
    graph: 1,
    uuid: null,
    node_name: 'Python #1',
    node_number: 1,
    python_code: PYTHON_CODE,
    input_map: {},
    test_input: {},
    output_variable_path: null,
    metadata: {},
};

const WEBHOOK_DTO: GetWebhookTriggerNodeRequest = {
    ...AUTHORSHIP,
    id: 8,
    graph: 1,
    uuid: null,
    node_name: 'Webhook #1',
    node_number: 2,
    python_code: PYTHON_CODE,
    input_map: {},
    output_variable_path: null,
    webhook_trigger_path: '',
    webhook_trigger: null,
    test_payload: {},
    metadata: {},
};

const FILE_EXTRACTOR_DTO: GetFileExtractorNodeRequest = {
    ...AUTHORSHIP,
    id: 9,
    graph: 1,
    uuid: null,
    node_name: 'Extractor #1',
    node_number: 3,
    input_map: {},
    output_variable_path: null,
    metadata: {},
};

const AUDIO_DTO: GetAudioToTextNodeRequest = { ...FILE_EXTRACTOR_DTO, id: 10, node_name: 'Audio #1' };

const CDT_DTO: GetClassificationDecisionTableNodeRequest = {
    ...AUTHORSHIP,
    id: 21,
    graph: 1,
    uuid: null,
    node_number: 4,
    node_name: 'Triage',
    pre_python_code: null,
    pre_input_map: {},
    pre_output_variable_path: null,
    post_python_code: null,
    post_input_map: {},
    post_output_variable_path: null,
    prompt_configs: [],
    default_llm_config: null,
    default_next_node_id: null,
    next_error_node_id: null,
    condition_groups: [],
    metadata: {},
};

function row(storageFile: number | null, overrides: Partial<MachineFileAccessRow> = {}): MachineFileAccessRow {
    return {
        storage_file: storageFile,
        can_list: 'allow',
        can_view: 'allow',
        can_edit: 'unset',
        can_delete: 'deny',
        ...overrides,
    };
}

/** A row of a file the reader can't see: only its name is known. */
const HIDDEN_ROW: MachineFileAccessRow = row(null, { reference_names: { storage_file: 'payroll.xlsx' } });

function flow(nodes: NodeModel[]): FlowModel {
    return { nodes, connections: [] };
}

/** What a save sends for `list` when `previous` is edited into `current`; nothing when no node changed. */
function savedItems(list: string, previous: NodeModel, current: NodeModel): Record<string, unknown>[] {
    const payload = buildBulkSavePayload(
        1,
        getNodeDiff(flow([previous]), flow([current])),
        { toCreate: [], toDelete: [], toUpdate: [] },
        flow([current]),
        new Map(),
        1
    );
    return payload[list] as Record<string, unknown>[];
}

function renamed<T extends NodeModel>(node: T): T {
    return { ...node, node_name: 'Renamed' };
}

describe('saving file access lists of flow nodes', () => {
    it.each([
        {
            list: 'python_node_list',
            load: () => mapPythonNodeToModel({ ...PYTHON_DTO, storage_access_list: [row(5), HIDDEN_ROW] }),
        },
        {
            list: 'webhook_trigger_node_list',
            load: () => mapWebhookTriggerNodeToModel({ ...WEBHOOK_DTO, storage_access_list: [row(5), HIDDEN_ROW] }),
        },
        {
            list: 'file_extractor_node_list',
            load: () =>
                mapFileExtractorNodeToModel({ ...FILE_EXTRACTOR_DTO, storage_access_list: [row(5), HIDDEN_ROW] }),
        },
        {
            list: 'audio_transcription_node_list',
            load: () => mapAudioToTextNodeToModel({ ...AUDIO_DTO, storage_access_list: [row(5), HIDDEN_ROW] }),
        },
    ])('$list: sends the loaded rows back unchanged, the hidden one included', ({ list, load }) => {
        const loaded = load();

        const [item] = savedItems(list, loaded, renamed(loaded));

        expect(item['storage_access_list']).toEqual([row(5), HIDDEN_ROW]);
    });

    it('saves a node whose only change is a row added to its list', () => {
        const loaded = mapPythonNodeToModel({ ...PYTHON_DTO, storage_access_list: [HIDDEN_ROW] });
        const added = { ...loaded, storageAccessList: [HIDDEN_ROW, row(6)] };

        expect(savedItems('python_node_list', loaded, { ...loaded })).toHaveLength(0);
        expect(savedItems('python_node_list', loaded, added)).toEqual([
            expect.objectContaining({ storage_access_list: [HIDDEN_ROW, row(6)] }),
        ]);
    });

    it('tells two hidden rows apart by their names', () => {
        const otherHidden = row(null, { reference_names: { storage_file: 'salaries.csv' } });
        const loaded = mapPythonNodeToModel({ ...PYTHON_DTO, storage_access_list: [HIDDEN_ROW] });

        expect(savedItems('python_node_list', loaded, { ...loaded, storageAccessList: [otherHidden] })).toHaveLength(1);
    });

    it('leaves the list out when the server sent none (a version older than file access lists)', () => {
        const loaded = mapPythonNodeToModel(PYTHON_DTO);

        const [item] = savedItems('python_node_list', loaded, renamed(loaded));

        expect(item).not.toHaveProperty('storage_access_list');
    });

    it('classification decision table: sends the pre and post lists apart', () => {
        const loaded = mapClassificationDecisionTableNodeToModel({
            ...CDT_DTO,
            pre_storage_access_list: [row(5)],
            post_storage_access_list: [HIDDEN_ROW],
        });

        const [item] = savedItems('classification_decision_table_node_list', loaded, renamed(loaded));

        expect(item).toMatchObject({
            pre_storage_access_list: [row(5)],
            post_storage_access_list: [HIDDEN_ROW],
        });
    });

    it('classification decision table: saves a node whose only change is its post list', () => {
        const loaded = mapClassificationDecisionTableNodeToModel({
            ...CDT_DTO,
            pre_storage_access_list: [],
            post_storage_access_list: [],
        });

        const [item] = savedItems('classification_decision_table_node_list', loaded, {
            ...loaded,
            postStorageAccessList: [row(6)],
        });

        expect(item).toMatchObject({ pre_storage_access_list: [], post_storage_access_list: [row(6)] });
    });
});
