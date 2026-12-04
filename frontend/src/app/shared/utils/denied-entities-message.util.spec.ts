import { formatDeniedEntitiesMessage } from './denied-entities-message.util';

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
