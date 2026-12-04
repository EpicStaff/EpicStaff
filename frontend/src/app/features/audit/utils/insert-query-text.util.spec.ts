import { insertQueryText } from './insert-query-text.util';

describe('insertQueryText', () => {
    it.each<[string, string, number, number, string, number, { query: string; caret: number }]>([
        ['keeps both spaces between two characters', 'ab', 1, 1, ' and ', 0, { query: 'a and b', caret: 6 }],
        ['drops the leading space at the start of the query', '', 0, 0, ' not ', 0, { query: 'not ', caret: 4 }],
        ['drops the leading space after a space', 'a ', 2, 2, ' is ', 0, { query: 'a is ', caret: 5 }],
        ['drops the trailing space before a space', 'a b', 1, 1, ' == ', 0, { query: 'a == b', caret: 4 }],
        ['replaces the selection', 'a xyz b', 2, 5, ' or ', 0, { query: 'a or b', caret: 4 }],
        [
            'puts the caret inside the parentheses of in ()',
            'status',
            6,
            6,
            ' in ()',
            1,
            { query: 'status in ()', caret: 11 },
        ],
    ])('%s', (_case, value, start, end, text, caretFromEnd, expected) => {
        expect(insertQueryText(value, start, end, text, caretFromEnd)).toEqual(expected);
    });
});
