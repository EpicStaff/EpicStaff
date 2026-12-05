import { fileAccessRefusalMessage, formatDeniedEntitiesMessage } from './denied-entities-message.util';

describe('formatDeniedEntitiesMessage', () => {
    it.each([
        {
            case: 'a message that names nothing gets the items and the hidden count',
            body: {
                message: 'You cannot grant permissions you do not have in this organization.',
                denied_entities: [
                    { entity_type: 'python_tool', id: 3, name: 'Parser', action: 'update' },
                    { entity_type: 'python_tool', id: 3, name: 'Parser', action: 'delete' },
                    { entity_type: 'knowledge_source', id: null, name: 'Docs', action: 'read' },
                ],
                hidden_denied_count: 2,
            },
            expected:
                'You cannot grant permissions you do not have in this organization. Not allowed: Python tool "Parser", Knowledge source "Docs" … and 2 you can\'t see.',
        },
        {
            case: 'a message that already names the items and the hidden ones is kept as is',
            body: {
                message:
                    'You can\'t edit the flow "Billing": your role does not have Edit on it. It also affects 1 item you can\'t see.',
                denied_entities: [{ entity_type: 'flow', id: 4, name: 'Billing', action: 'update' }],
                hidden_denied_count: 1,
            },
            expected:
                'You can\'t edit the flow "Billing": your role does not have Edit on it. It also affects 1 item you can\'t see.',
        },
        {
            case: 'visible items past the list limit are counted, before the hidden ones',
            body: {
                message: 'Refused.',
                denied_entities: Array.from({ length: 20 }, (_, index) => ({
                    entity_type: 'flow',
                    id: index + 1,
                    name: `Flow ${index + 1}`,
                    action: 'update',
                })),
                hidden_denied_count: 2,
                more_denied_count: 5,
            },
            expected: `Refused. Not allowed: ${Array.from({ length: 20 }, (_, index) => `Flow "Flow ${index + 1}"`).join(', ')} … and 5 more, and 2 you can't see.`,
        },
        {
            case: 'visible items past the list limit are counted without hidden ones',
            body: {
                message: 'Refused.',
                denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: 'update' }],
                hidden_denied_count: 0,
                more_denied_count: 5,
            },
            expected: 'Refused. Not allowed: Flow "Billing" … and 5 more.',
        },
        {
            case: 'a message that already says and N more is not told it twice',
            body: {
                message: 'Refused. Not allowed: Flow "Billing" … and 5 more.',
                denied_entities: [
                    { entity_type: 'flow', id: 1, name: 'Billing', action: 'update' },
                    { entity_type: 'flow', id: 2, name: 'Sales', action: 'update' },
                ],
                hidden_denied_count: 0,
                more_denied_count: 5,
            },
            expected: 'Refused. Not allowed: Flow "Billing" … and 5 more. Not allowed: Flow "Sales".',
        },
        {
            case: 'a zero more count leaves the text unchanged',
            body: {
                message: 'Refused.',
                denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: 'update' }],
                hidden_denied_count: 0,
                more_denied_count: 0,
            },
            expected: 'Refused. Not allowed: Flow "Billing".',
        },
        {
            case: 'only hidden items',
            body: { message: 'Refused.', denied_entities: [], hidden_denied_count: 1 },
            expected: "Refused. Not allowed: 1 item you can't see.",
        },
        {
            case: 'a plain refusal',
            body: { message: 'Refused.', denied_entities: [], hidden_denied_count: 0 },
            expected: 'Refused.',
        },
        { case: 'a body without a message', body: { code: 'entity_permission_denied' }, expected: 'Forbidden' },
        { case: 'no body', body: null, expected: 'Forbidden' },
    ])('$case', ({ body, expected }) => {
        expect(formatDeniedEntitiesMessage(body)).toBe(expected);
    });
});

describe('fileAccessRefusalMessage', () => {
    it.each([
        {
            case: 'a file action the saver lacks is told with the folder named',
            body: {
                code: 'entity_permission_denied',
                message: `You can't give a machine view on the folder "hr": your role lacks View on something inside it.`,
                denied_entities: [{ entity_type: 'file', id: 31, name: 'hr', action: 'read' }],
                hidden_denied_count: 2,
            },
            expected: `You can't give a machine view on the folder "hr": your role lacks View on something inside it. Not allowed: 2 items you can't see.`,
        },
        {
            case: 'too many single files is told as the backend says it',
            body: {
                status_code: 400,
                code: 'temporary_policy_too_large',
                message: 'Too many single files — grant their folder instead',
            },
            expected: 'Too many single files — grant their folder instead',
        },
        {
            case: 'any other refusal is not',
            body: { code: 'validation_error', message: 'name: required' },
            expected: null,
        },
        { case: 'no body', body: null, expected: null },
    ])('$case', ({ body, expected }) => {
        expect(fileAccessRefusalMessage(body)).toBe(expected);
    });
});
