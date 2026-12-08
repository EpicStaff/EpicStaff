import { perMillionToPerToken, perTokenToPerMillion } from './token-price.util';

describe('perMillionToPerToken', () => {
    it.each([
        { perMillion: 2.5, expected: 2.5e-6 },
        { perMillion: 10, expected: 1e-5 },
        { perMillion: 0.15, expected: 1.5e-7 },
        // plain division gives 3.2999999999999997e-6
        { perMillion: 3.3, expected: 3.3e-6 },
        { perMillion: 0, expected: 0 },
        { perMillion: null, expected: null },
        { perMillion: undefined, expected: null },
    ])('converts $perMillion per 1M to $expected per token', ({ perMillion, expected }) => {
        expect(perMillionToPerToken(perMillion)).toBe(expected);
    });
});

describe('perTokenToPerMillion', () => {
    it.each([
        { perToken: 2.5e-6, expected: 2.5 },
        // plain multiplication gives 3.3000000000000003
        { perToken: 3.3e-6, expected: 3.3 },
        { perToken: 1.234567891e-7, expected: 0.1234567891 },
        { perToken: 4e-13, expected: 4e-7 },
        { perToken: 0, expected: 0 },
        { perToken: null, expected: null },
        { perToken: undefined, expected: null },
    ])('shows $perToken per token as $expected per 1M', ({ perToken, expected }) => {
        expect(perTokenToPerMillion(perToken)).toBe(expected);
    });
});

describe('token price round trips', () => {
    it.each([0, 0.15, 0.3, 1.1, 2.5, 3, 3.3, 15, 75, 0.000001, 1234.5])(
        'round-trips %s per 1M through per-token unchanged',
        (perMillion) => {
            expect(perTokenToPerMillion(perMillionToPerToken(perMillion))).toBe(perMillion);
        }
    );

    it.each([0, 3.3e-6, 1.234567891e-7, 4e-13, 2.5e-6, 1.5e-7, 6e-5])(
        'round-trips %s per token through per-1M unchanged',
        (perToken) => {
            expect(perMillionToPerToken(perTokenToPerMillion(perToken))).toBe(perToken);
        }
    );
});
