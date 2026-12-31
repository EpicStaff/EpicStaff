import { HttpErrorResponse } from '@angular/common/http';

import { entityRefusalEnvelope, errorEnvelope } from '../testing/error-envelope.testing';
import { fileAccessRefusalMessage, formatDeniedEntitiesMessage } from './denied-entities-message.util';

function failed(status: number, body: unknown): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body });
}

describe('formatDeniedEntitiesMessage', () => {
    it.each([
        {
            case: 'a message that names nothing gets the items and says some hidden ones, without a number',
            body: entityRefusalEnvelope('You cannot grant permissions you do not have in this organization.', {
                denied_entities: [
                    { entity_type: 'python_tool', id: 3, name: 'Parser', action: 'update' },
                    { entity_type: 'python_tool', id: 3, name: 'Parser', action: 'delete' },
                    { entity_type: 'knowledge_source', id: null, name: 'Docs', action: 'read' },
                ],
                has_hidden_denied_entities: true,
            }),
            expected:
                'You cannot grant permissions you do not have in this organization. Not allowed: Python tool "Parser", Knowledge source "Docs" … and some you don\'t have access to.',
        },
        {
            case: 'a message that already names the items and the hidden ones is kept as is',
            body: entityRefusalEnvelope(
                'You can\'t edit the flow "Billing": your role does not have Edit on it. It also affects some items you don\'t have access to.',
                {
                    denied_entities: [{ entity_type: 'flow', id: 4, name: 'Billing', action: 'update' }],
                    has_hidden_denied_entities: true,
                }
            ),
            expected:
                'You can\'t edit the flow "Billing": your role does not have Edit on it. It also affects some items you don\'t have access to.',
        },
        {
            case: 'visible items past the list limit are counted, before the hidden ones',
            body: entityRefusalEnvelope('Refused.', {
                denied_entities: Array.from({ length: 20 }, (_, index) => ({
                    entity_type: 'flow',
                    id: index + 1,
                    name: `Flow ${index + 1}`,
                    action: 'update',
                })),
                has_hidden_denied_entities: true,
                more_denied_count: 5,
            }),
            expected: `Refused. Not allowed: ${Array.from({ length: 20 }, (_, index) => `Flow "Flow ${index + 1}"`).join(', ')} … and 5 more, and some you don't have access to.`,
        },
        {
            case: 'visible items past the list limit are counted without hidden ones',
            body: entityRefusalEnvelope('Refused.', {
                denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: 'update' }],
                more_denied_count: 5,
            }),
            expected: 'Refused. Not allowed: Flow "Billing" … and 5 more.',
        },
        {
            case: 'a message that already says and N more is not told it twice',
            body: entityRefusalEnvelope('Refused. Not allowed: Flow "Billing" … and 5 more.', {
                denied_entities: [
                    { entity_type: 'flow', id: 1, name: 'Billing', action: 'update' },
                    { entity_type: 'flow', id: 2, name: 'Sales', action: 'update' },
                ],
                more_denied_count: 5,
            }),
            expected: 'Refused. Not allowed: Flow "Billing" … and 5 more. Not allowed: Flow "Sales".',
        },
        {
            case: 'a zero more count leaves the text unchanged',
            body: entityRefusalEnvelope('Refused.', {
                denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: 'update' }],
            }),
            expected: 'Refused. Not allowed: Flow "Billing".',
        },
        {
            case: 'only hidden items',
            body: entityRefusalEnvelope('Refused.', { has_hidden_denied_entities: true }),
            expected: "Refused. Not allowed: some items you don't have access to.",
        },
        { case: 'a plain refusal', body: entityRefusalEnvelope('Refused.'), expected: 'Refused.' },
        {
            case: 'an error without a sentence',
            body: errorEnvelope('entity_permission_denied', ''),
            expected: 'Forbidden',
        },
        { case: 'no body', body: null, expected: 'Forbidden' },
    ])('$case', ({ body, expected }) => {
        expect(formatDeniedEntitiesMessage(failed(403, body))).toBe(expected);
    });

    it.each([
        ['missing', {}],
        ['0', { has_hidden_denied_entities: 0 }],
        ['the string "true"', { has_hidden_denied_entities: 'true' }],
        ['null', { has_hidden_denied_entities: null }],
    ])('reads hidden items as none when the flag is %s', (_label, flag) => {
        const body = errorEnvelope('entity_permission_denied', 'Refused.', { denied_entities: [], ...flag });

        expect(formatDeniedEntitiesMessage(failed(403, body))).toBe('Refused.');
    });
});

describe('fileAccessRefusalMessage', () => {
    it.each([
        {
            case: 'a file action the saver lacks is told with the folder named',
            status: 403,
            body: entityRefusalEnvelope(
                `You can't give a machine view on the folder "hr": your role lacks View on something inside it.`,
                {
                    denied_entities: [{ entity_type: 'file', id: 31, name: 'hr', action: 'read' }],
                    has_hidden_denied_entities: true,
                }
            ),
            expected: `You can't give a machine view on the folder "hr": your role lacks View on something inside it. Not allowed: some items you don't have access to.`,
        },
        {
            case: 'too many single files is told as the backend says it',
            status: 400,
            body: errorEnvelope('temporary_policy_too_large', 'Too many single files — grant their folder instead'),
            expected: 'Too many single files — grant their folder instead',
        },
        {
            case: 'any other refusal is not',
            status: 400,
            body: errorEnvelope('invalid', 'This field is required.', null, 'name'),
            expected: null,
        },
        { case: 'no body', status: 403, body: null, expected: null },
    ])('$case', ({ status, body, expected }) => {
        expect(fileAccessRefusalMessage(failed(status, body))).toBe(expected);
    });
});
