import { TestBed } from '@angular/core/testing';

import { GetAudioToTextNodeRequest } from '../../core/models/audio-to-text.model';
import { GetClassificationDecisionTableNodeRequest } from '../../core/models/classification-decision-table-node.model';
import { GetFileExtractorNodeRequest } from '../../core/models/file-extractor.model';
import { FlowModel } from '../../core/models/flow.model';
import { FlowFilePermission } from '../../core/models/flow-files.model';
import { NodeModel } from '../../core/models/node.model';
import { PythonNode } from '../../core/models/python-node.model';
import { GetWebhookTriggerNodeRequest } from '../../core/models/webhook-trigger';
import { FlowService } from '../../services/flow.service';
import { SavedFlowStateService } from '../../services/saved-flow-state.service';
import { UndoRedoService } from '../../services/undo-redo.service';
import { mapAudioToTextNodeToModel } from '../load/nodes/audio-to-text-node.mapper';
import { mapClassificationDecisionTableNodeToModel } from '../load/nodes/classification-decision-table-node.mapper';
import { mapFileExtractorNodeToModel } from '../load/nodes/file-extractor-node.mapper';
import { mapPythonNodeToModel } from '../load/nodes/python-node.mapper';
import { mapWebhookTriggerNodeToModel } from '../load/nodes/webhook-trigger-node.mapper';
import { getNodeDiff } from './diff';
import { toDirtyComparableFlowState } from './edge-waypoints.helpers';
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
    graph_storage_file_permissions: [],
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
    graph_storage_file_permissions: [],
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
    graph_storage_file_permissions: [],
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
    pre_graph_storage_file_permissions: [],
    post_graph_storage_file_permissions: [],
    metadata: {},
};

const REPORTS_ROW: FlowFilePermission = { storage_file: 5, actions: ['list', 'read'] };
/** A row of a file the reader can't view: only its name is known. */
const HIDDEN_ROW: FlowFilePermission = {
    storage_file: null,
    actions: ['read', 'update'],
    reference_names: { storage_file: 'payroll.xlsx' },
};

/** Rows of every visible file the nodes below pick: the server refuses a pick of a file that is not a row. */
const PICKED_FILE_ROWS: FlowFilePermission[] = [5, 6, 12, 15].map((storageFile) => ({
    storage_file: storageFile,
    actions: ['read'],
}));

function flow(nodes: NodeModel[], storageFilePermissions: FlowFilePermission[] = []): FlowModel {
    return { nodes, connections: [], storageFilePermissions };
}

/** What a save of `current` sends when the server holds `saved`. */
function savePayload(saved: FlowModel, current: FlowModel): Record<string, unknown> {
    return buildBulkSavePayload(
        1,
        getNodeDiff(saved, current),
        { toCreate: [], toDelete: [], toUpdate: [] },
        current,
        new Map(),
        1,
        saved
    );
}

/** The one item a save sends in `list` when `saved` is edited into `current`. */
function savedItem(list: string, saved: NodeModel, current: NodeModel): Record<string, unknown> {
    const items = savePayload(flow([saved], PICKED_FILE_ROWS), flow([current], PICKED_FILE_ROWS))[list] as Record<
        string,
        unknown
    >[];
    expect(items).toHaveLength(1);
    return items[0];
}

describe('saving flow files and node picks', () => {
    it('sends the flow files only when they changed, then the whole list', () => {
        const node = mapPythonNodeToModel(PYTHON_DTO);
        const saved = flow([node], [REPORTS_ROW, HIDDEN_ROW]);
        const renamed = { ...node, node_name: 'Renamed' };

        const unchanged = savePayload(saved, flow([renamed], [REPORTS_ROW, HIDDEN_ROW]));
        const widened = savePayload(
            saved,
            flow([node], [{ storage_file: 5, actions: ['list', 'read', 'update'] }, HIDDEN_ROW])
        );

        expect(unchanged).not.toHaveProperty('storage_file_permissions');
        expect(widened['storage_file_permissions']).toEqual([
            { storage_file: 5, actions: ['list', 'read', 'update'] },
            expect.objectContaining({ storage_file: null, actions: ['read', 'update'] }),
        ]);
    });

    it('a changed flow file makes the flow dirty, and undo restores it', () => {
        const flowService = TestBed.inject(FlowService);
        const undoRedo = TestBed.inject(UndoRedoService);
        const saved = flow([mapPythonNodeToModel(PYTHON_DTO)], [REPORTS_ROW]);
        flowService.setFlow(structuredClone(saved));

        flowService.setStorageFilePermissions([{ storage_file: 5, actions: ['list'] }]);

        expect(toDirtyComparableFlowState(flowService.getFlowState())).not.toEqual(toDirtyComparableFlowState(saved));

        undoRedo.onUndo();

        expect(flowService.getFlowState().storageFilePermissions).toEqual([REPORTS_ROW]);
        expect(toDirtyComparableFlowState(flowService.getFlowState())).toEqual(toDirtyComparableFlowState(saved));
    });

    it.each([
        {
            slot: 'Python node',
            list: 'python_node_list',
            load: () => mapPythonNodeToModel(PYTHON_DTO),
            field: 'graphStorageFilePermissions',
            wireKey: 'graph_storage_file_permissions',
        },
        {
            slot: 'Webhook Trigger node',
            list: 'webhook_trigger_node_list',
            load: () => mapWebhookTriggerNodeToModel(WEBHOOK_DTO),
            field: 'graphStorageFilePermissions',
            wireKey: 'graph_storage_file_permissions',
        },
        {
            slot: 'File Extractor node',
            list: 'file_extractor_node_list',
            load: () => mapFileExtractorNodeToModel(FILE_EXTRACTOR_DTO),
            field: 'graphStorageFilePermissions',
            wireKey: 'graph_storage_file_permissions',
        },
        {
            slot: 'Audio node',
            list: 'audio_transcription_node_list',
            load: () => mapAudioToTextNodeToModel(AUDIO_DTO),
            field: 'graphStorageFilePermissions',
            wireKey: 'graph_storage_file_permissions',
        },
        {
            slot: 'decision table pre code',
            list: 'classification_decision_table_node_list',
            load: () => mapClassificationDecisionTableNodeToModel(CDT_DTO),
            field: 'preGraphStorageFilePermissions',
            wireKey: 'pre_graph_storage_file_permissions',
        },
        {
            slot: 'decision table post code',
            list: 'classification_decision_table_node_list',
            load: () => mapClassificationDecisionTableNodeToModel(CDT_DTO),
            field: 'postGraphStorageFilePermissions',
            wireKey: 'post_graph_storage_file_permissions',
        },
    ])('$slot: a node whose only change is its picks sends them as $wireKey', ({ list, load, field, wireKey }) => {
        const loaded = load();
        const picked = { ...loaded, [field]: [5, 6] } as NodeModel;

        const item = savedItem(list, loaded, picked);

        expect(item[wireKey]).toEqual([5, 6]);
    });

    it('sends a pick of a file the reader cannot view back as read, null in its place', () => {
        const loaded = mapPythonNodeToModel({ ...PYTHON_DTO, graph_storage_file_permissions: [5, null, 6] });

        const item = savedItem('python_node_list', loaded, { ...loaded, node_name: 'Renamed' });

        expect(item['graph_storage_file_permissions']).toEqual([5, null, 6]);
    });

    // The server refuses a pick of a file that is not a row of the flow, so such a pick would fail the whole save.
    it('sends no pick of a file the flow no longer has a row of; a hidden pick goes back as read', () => {
        const python = mapPythonNodeToModel({ ...PYTHON_DTO, graph_storage_file_permissions: [5, 31, null] });
        const table = mapClassificationDecisionTableNodeToModel({
            ...CDT_DTO,
            pre_graph_storage_file_permissions: [31],
            post_graph_storage_file_permissions: [5, 31],
        });
        const saved = flow([python, table], [REPORTS_ROW, { storage_file: 31, actions: ['read'] }, HIDDEN_ROW]);
        const rowRemovedAndNodesRenamed = flow(
            [
                { ...python, node_name: 'Renamed' },
                { ...table, node_name: 'Renamed table' },
            ],
            [REPORTS_ROW, HIDDEN_ROW]
        );

        const payload = savePayload(saved, rowRemovedAndNodesRenamed);

        expect(payload['python_node_list']).toEqual([
            expect.objectContaining({ graph_storage_file_permissions: [5, null] }),
        ]);
        expect(payload['classification_decision_table_node_list']).toEqual([
            expect.objectContaining({
                pre_graph_storage_file_permissions: [],
                post_graph_storage_file_permissions: [5],
            }),
        ]);
    });

    it('the same flow files in another order are no unsaved change', () => {
        const savedFlowState = TestBed.inject(SavedFlowStateService);
        const node = mapPythonNodeToModel(PYTHON_DTO);
        savedFlowState.setSavedFlow(flow([node], [REPORTS_ROW, HIDDEN_ROW]));

        TestBed.inject(FlowService).setFlow(flow([node], [HIDDEN_ROW, REPORTS_ROW]));

        expect(savedFlowState.hasUnsavedChanges()).toBe(false);
    });

    it('the same picks in another order are not a change; one more hidden pick is', () => {
        // The server keeps picks as a link set and returns them in no kept order.
        const loaded = mapPythonNodeToModel({ ...PYTHON_DTO, graph_storage_file_permissions: [12, 15, null] });
        const saved = flow([loaded], PICKED_FILE_ROWS);
        const reordered = flow([{ ...loaded, graphStorageFilePermissions: [15, null, 12] }], PICKED_FILE_ROWS);

        expect(savePayload(saved, reordered)['python_node_list']).toEqual([]);
        expect(toDirtyComparableFlowState(reordered)).toEqual(toDirtyComparableFlowState(saved));

        const twoHidden = mapPythonNodeToModel({ ...PYTHON_DTO, graph_storage_file_permissions: [12, null] });
        const threeHidden = flow([{ ...twoHidden, graphStorageFilePermissions: [12, null, null] }], PICKED_FILE_ROWS);

        expect(savePayload(flow([twoHidden], PICKED_FILE_ROWS), threeHidden)['python_node_list']).toEqual([
            expect.objectContaining({ graph_storage_file_permissions: [12, null, null] }),
        ]);
        expect(toDirtyComparableFlowState(threeHidden)).not.toEqual(
            toDirtyComparableFlowState(flow([twoHidden], PICKED_FILE_ROWS))
        );
    });
});
