import {
    checkTestPayloadText,
    describeTestRunBlocker,
    resolveSavedTestPayload,
    TestPayloadValidator,
} from './check-test-payload-text';

const breaksRules: TestPayloadValidator = () => ({ errors: ['first', 'second'], hints: ['do this first'] });
const needsSetup: TestPayloadValidator = () => ({ errors: [], hints: ['select fields first'] });

describe('checkTestPayloadText', () => {
    it('parses a payload and keeps the validator errors and hints apart', () => {
        expect(checkTestPayloadText('{"a": 1}', breaksRules)).toEqual({
            payload: { a: 1 },
            parseError: null,
            ruleErrors: ['first', 'second'],
            hints: ['do this first'],
        });
    });

    it('reports a parse error without node rule messages', () => {
        expect(checkTestPayloadText('[]', breaksRules)).toEqual({
            payload: null,
            parseError: 'Test payload must be a JSON object.',
            ruleErrors: [],
            hints: [],
        });
    });
});

describe('resolveSavedTestPayload', () => {
    const saved = { saved: true };

    it('stores an edited payload that parses, even when it breaks node rules', () => {
        expect(resolveSavedTestPayload(checkTestPayloadText('{"edited": 1}', breaksRules), true, saved)).toEqual({
            edited: 1,
        });
    });

    it('keeps the saved payload while the text does not parse', () => {
        expect(resolveSavedTestPayload(checkTestPayloadText('{"edited": '), true, saved)).toBe(saved);
    });

    it('keeps the saved payload until the user edits (a seeded sample is not stored)', () => {
        expect(resolveSavedTestPayload(checkTestPayloadText('{"seed": 1}'), false, saved)).toBe(saved);
        expect(resolveSavedTestPayload(checkTestPayloadText('{"seed": 1}'), false, undefined)).toEqual({});
    });
});

interface BlockerCase {
    case: string;
    text: string;
    validator: TestPayloadValidator | null;
    starting: boolean;
    blocker: string | null;
}

describe('describeTestRunBlocker', () => {
    it.each<BlockerCase>([
        {
            case: 'a run is starting, whatever the text',
            text: 'nope',
            validator: null,
            starting: true,
            blocker: 'A run is starting...',
        },
        {
            case: 'the text does not parse',
            text: 'nope',
            validator: null,
            starting: false,
            blocker: 'Fix the test payload JSON to run',
        },
        {
            case: 'a node rule is broken',
            text: '{}',
            validator: breaksRules,
            starting: false,
            blocker: 'first',
        },
        {
            case: 'a node rule hint is pending',
            text: '{}',
            validator: needsSetup,
            starting: false,
            blocker: 'select fields first',
        },
        {
            case: 'the payload is valid',
            text: '{}',
            validator: null,
            starting: false,
            blocker: null,
        },
    ])('blocks with $blocker when $case', ({ text, validator, starting, blocker }) => {
        expect(describeTestRunBlocker(checkTestPayloadText(text, validator), starting)).toBe(blocker);
    });
});
