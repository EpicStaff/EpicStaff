import {
    buildTelegramSamplePayload,
    TelegramFieldCatalog,
    TelegramPickedField,
    validateTelegramTestPayload,
} from './telegram-test-payload.validator';
import { TriggerTestPayload } from './validate-test-payload';

const picked: TelegramPickedField[] = [
    { parent: 'message', field_name: 'text' },
    { parent: 'message', field_name: 'chat' },
    { parent: 'callback_query', field_name: 'data' },
];

describe('validateTelegramTestPayload', () => {
    it.each<TriggerTestPayload>([{ anything: 1, other: [] }, {}, { update_id: 1 }])(
        'reports only a hint to select fields for a node with none picked, given %j',
        (payload) => {
            expect(validateTelegramTestPayload(payload, [])).toEqual({
                errors: [],
                hints: ['This Telegram trigger has no fields selected; select fields before running a test.'],
            });
        }
    );

    it.each<TriggerTestPayload>([
        {},
        { message: {} },
        { message: { text: null, chat: [1, 'two'] } },
        { update_id: 1, message: { text: 'hi' } },
        { update_id: 1 },
        { update_id: 'not-a-number' },
        { update_id: { nested: true } },
    ])('accepts %j', (payload) => {
        expect(validateTelegramTestPayload(payload, picked)).toEqual({ errors: [], hints: [] });
    });

    it.each<{ payload: TriggerTestPayload; errors: string[] }>([
        {
            payload: { edited_message: {} },
            errors: ["'edited_message': not a field parent selected on this node"],
        },
        {
            payload: { update_id: 1, edited_message: {} },
            errors: ["'edited_message': not a field parent selected on this node"],
        },
        {
            payload: { message: 'hello', callback_query: [] },
            errors: ["'message' must be an object", "'callback_query' must be an object"],
        },
        {
            payload: { message: { text: 'hi', data: 'x' } },
            errors: ["'message.data': field not selected on this node"],
        },
        {
            payload: { unknown: 1, message: { from: {} }, callback_query: 5 },
            errors: [
                "'unknown': not a field parent selected on this node",
                "'message.from': field not selected on this node",
                "'callback_query' must be an object",
            ],
        },
    ])('rejects $payload with every problem it has', ({ payload, errors }) => {
        expect(validateTelegramTestPayload(payload, picked)).toEqual({ errors, hints: [] });
    });
});

describe('buildTelegramSamplePayload', () => {
    const catalog: TelegramFieldCatalog = {
        message: [
            { field_name: 'text', field_type: 'string', description: '', model: 'Hello' },
            { field_name: 'chat', field_type: 'object', description: '', model: { id: 7 } },
        ],
        callback_query: [{ field_name: 'data', field_type: 'string', description: '', model: 'button-1' }],
    };

    it('nests the catalog example of every picked field under its parent, null for a field the catalog lacks', () => {
        const withUnknown = [...picked, { parent: 'message', field_name: 'unknown' }];

        expect(buildTelegramSamplePayload(withUnknown, catalog)).toEqual({
            message: { text: 'Hello', chat: { id: 7 }, unknown: null },
            callback_query: { data: 'button-1' },
        });
    });

    it('builds, from the real field catalog, a sample the validator accepts', () => {
        expect(validateTelegramTestPayload(buildTelegramSamplePayload(picked), picked)).toEqual({
            errors: [],
            hints: [],
        });
    });
});
