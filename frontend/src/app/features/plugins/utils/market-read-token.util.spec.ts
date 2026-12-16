import { READ_TOKEN_PROBLEMS, readTokenProblem } from './market-read-token.util';

describe('readTokenProblem', () => {
    it.each<[string, string, string | null]>([
        ['nothing typed', '', null],
        ['only whitespace', '   ', null],
        ['16 characters, the shortest accepted', 'abcdefghijklmnop', null],
        ['15 characters', 'abcdefghijklmno', READ_TOKEN_PROBLEMS.tooShort],
        ['1024 characters, the longest accepted', 'a'.repeat(1024), null],
        ['1025 characters', 'a'.repeat(1025), READ_TOKEN_PROBLEMS.tooLong],
        ['every character of the alphabet', 'AZaz09-._~+/AZaz', null],
        ['padding at the end', 'abcdefghijklmnop==', null],
        ['padding in the middle', 'abcdefgh=ijklmnop', READ_TOKEN_PROBLEMS.characters],
        ['only padding', '================', READ_TOKEN_PROBLEMS.characters],
        ['a space inside', 'abcdefgh ijklmnop', READ_TOKEN_PROBLEMS.characters],
        ['a newline inside', 'abcdefgh\nijklmnop', READ_TOKEN_PROBLEMS.characters],
        ['a character outside the alphabet', 'abcdefgh!ijklmnop', READ_TOKEN_PROBLEMS.characters],
        ['a non-ASCII letter', 'abcdefghéijklmnop', READ_TOKEN_PROBLEMS.characters],
        // The server trims surrounding whitespace before it checks, so a pasted newline is no problem.
        ['surrounding whitespace on a valid token', '  abcdefghijklmnop\n', null],
        ['surrounding whitespace that pads a short token to 16', '  abcdefghijklm ', READ_TOKEN_PROBLEMS.tooShort],
    ])('checks %s', (_case, value, expected) => {
        expect(readTokenProblem(value)).toBe(expected);
    });
});
