import { isSamePublicName, normalizePublicName, publicNameError } from './public-name.util';

const character = (codePoint: number): string => String.fromCodePoint(codePoint);

describe('public name rules', () => {
    it.each([
        ['composes a decomposed accent', `  Jose${character(0x301)} `, 'José'],
        [
            'strips information separators, NEL and ideographic space',
            `${character(0x1c)}${character(0x85)} Mike${character(0x3000)}`,
            'Mike',
        ],
        ['keeps a leading byte order mark', `${character(0xfeff)}Mike`, `${character(0xfeff)}Mike`],
        ['reduces whitespace only to blank', ' \t\n ', ''],
    ])('normalizePublicName %s', (_case, input, expected) => {
        expect(normalizePublicName(input)).toBe(expected);
    });

    it('limits a name to 64 characters, counting code points rather than UTF-16 units', () => {
        expect(publicNameError('x'.repeat(64))).toBeNull();
        expect(publicNameError('x'.repeat(65))).not.toBeNull();
        expect(publicNameError(character(0x1f600).repeat(64))).toBeNull();
    });

    it.each([
        // Controls, format characters, separators, private use and surrogates.
        [0x07, '0007'],
        [0x7f, '007F'],
        [0x200b, '200B'],
        [0x202e, '202E'],
        [0x2066, '2066'],
        [0xfeff, 'FEFF'],
        [0x2028, '2028'],
        [0x2029, '2029'],
        [0xe000, 'E000'],
        [0xd800, 'D800'],
        // Fillers of allowed kinds, at both ends of each range.
        [0x034f, '034F'],
        [0x115f, '115F'],
        [0x1160, '1160'],
        [0x17b4, '17B4'],
        [0x17b5, '17B5'],
        [0x180b, '180B'],
        [0x180f, '180F'],
        [0x2800, '2800'],
        [0x3164, '3164'],
        [0xffa0, 'FFA0'],
        [0xfe00, 'FE00'],
        [0xfe0d, 'FE0D'],
        [0x1bca0, '1BCA0'],
        [0x1bca3, '1BCA3'],
        [0x1d173, '1D173'],
        [0x1d17a, '1D17A'],
        [0xe0000, 'E0000'],
        [0xe0fff, 'E0FFF'],
    ])('refuses code point %i (U+%s) in a name', (codePoint, hex) => {
        expect(publicNameError(`Ava${character(codePoint)}`)).toContain(`U+${hex}`);
    });

    it('names the first refused character when there are several', () => {
        const error = publicNameError(`Ava${character(0x1d173)}${character(0x200b)}`);
        expect(error).toContain('U+1D173');
        expect(error).not.toContain('U+200B');
    });

    it.each([0x200d, 0xfe0e, 0xfe0f, 0x41, 0x20, 0xe9, 0x1f469, 0x3042])(
        'accepts code point %i (emoji joiners, letters, spaces, emoji)',
        (codePoint) => {
            expect(publicNameError(`Ava${character(codePoint)}`)).toBeNull();
        }
    );

    it.each([
        ['an emoji joiner added', `Ava${character(0x200d)}`, 'Ava', true],
        ['variation selectors and case', `A${character(0xfe0f)}va${character(0xfe0e)}`, 'ava', true],
        ['ß folded to ss', 'Straße', 'STRASSE', true],
        ['capital ẞ folded to ss', 'STRAẞE', 'strasse', true],
        ['decomposed and composed accents', `Jose${character(0x301)}`, 'JOSÉ', true],
        ['an extra word', 'Ava', 'Ava B', false],
        ['a different letter', 'Ava', 'Eva', false],
    ])('isSamePublicName: %s', (_case, first, second, expected) => {
        expect(isSamePublicName(first, second)).toBe(expected);
    });
});
