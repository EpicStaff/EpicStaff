import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { GetTelegramTriggerNodeRequest } from '../../core/models/telegram-trigger.model';
import { GetWebhookTriggerNodeRequest } from '../../core/models/webhook-trigger';
import { mapTelegramTriggerNodeToModel } from '../load/nodes/telegram-trigger-node.mapper';
import { mapWebhookTriggerNodeToModel } from '../load/nodes/webhook-trigger-node.mapper';
import { getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const webhookDto: GetWebhookTriggerNodeRequest = {
    id: 21,
    uuid: '00000000-0000-4000-8000-000000000021',
    graph: 1,
    node_number: 1,
    node_name: 'Webhook Trigger #1',
    python_code: { id: 5, code: 'def main(trigger_payload): pass', entrypoint: 'main' },
    input_map: {},
    output_variable_path: null,
    webhook_trigger_path: '',
    metadata: {},
    webhook_trigger: 3,
    test_payload: { id: '104', text: 'hello' },
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const telegramDto: GetTelegramTriggerNodeRequest = {
    id: 22,
    uuid: '00000000-0000-4000-8000-000000000022',
    graph: 1,
    node_number: 1,
    node_name: 'Telegram Trigger #1',
    telegram_bot_api_key_secret_id: 9,
    fields: [{ id: 1, parent: 'message', field_name: 'text', variable_path: 'variables.text' }],
    metadata: {},
    webhook_trigger: 4,
    test_payload: { message: { text: 'hello' } },
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

function flowOf(...nodes: unknown[]): FlowModel {
    return { nodes, connections: [], storageFilePermissions: [] } as unknown as FlowModel;
}

function buildPayload(previous: FlowModel, current: FlowModel): Record<string, unknown> {
    return buildBulkSavePayload(
        1,
        getNodeDiff(previous, current),
        { toCreate: [], toDelete: [], toUpdate: [] },
        current,
        new Map(),
        1,
        previous
    );
}

describe('trigger node test payload on save', () => {
    it.each([
        {
            node: 'webhook',
            loaded: (): NodeModel => mapWebhookTriggerNodeToModel(webhookDto),
            list: 'webhook_trigger_node_list',
            backendId: 21,
            edited: { id: '105' },
        },
        {
            node: 'telegram',
            loaded: (): NodeModel => mapTelegramTriggerNodeToModel(telegramDto),
            list: 'telegram_trigger_node_list',
            backendId: 22,
            edited: { message: { text: 'bye' } },
        },
    ])('sends the edited test payload of a loaded $node trigger node', ({ loaded, list, backendId, edited }) => {
        const before = loaded();
        const after = { ...before, data: { ...(before.data as object), test_payload: edited } } as unknown as NodeModel;

        const payload = buildPayload(flowOf(before), flowOf(after));

        expect(payload[list]).toEqual([expect.objectContaining({ id: backendId, test_payload: edited })]);
    });

    it('sends no trigger node whose test payload did not change', () => {
        const webhook = mapWebhookTriggerNodeToModel(webhookDto);
        const telegram = mapTelegramTriggerNodeToModel(telegramDto);

        const payload = buildPayload(flowOf(webhook, telegram), flowOf({ ...webhook }, { ...telegram }));

        expect(payload['webhook_trigger_node_list']).toEqual([]);
        expect(payload['telegram_trigger_node_list']).toEqual([]);
    });
});
