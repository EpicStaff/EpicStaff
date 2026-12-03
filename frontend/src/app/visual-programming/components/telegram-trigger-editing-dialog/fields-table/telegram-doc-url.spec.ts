import { telegramDocUrl } from './telegram-doc-url';

describe('telegramDocUrl', () => {
    it('maps a plain object type to its lowercase anchor', () => {
        expect(telegramDocUrl('User')).toBe('https://core.telegram.org/bots/api#user');
    });

    it('lower-cases a camel-case object type', () => {
        expect(telegramDocUrl('MessageOrigin')).toBe('https://core.telegram.org/bots/api#messageorigin');
    });

    it('unwraps a single Array[...] wrapper', () => {
        expect(telegramDocUrl('Array[MessageEntity]')).toBe('https://core.telegram.org/bots/api#messageentity');
    });

    it('unwraps nested Array[Array[...]] wrappers', () => {
        expect(telegramDocUrl('Array[Array[PhotoSize]]')).toBe('https://core.telegram.org/bots/api#photosize');
    });

    it('routes every scalar type to the shared #available-types anchor', () => {
        const scalars = ['Integer', 'String', 'Boolean', 'TRUE', 'Float'];
        for (const scalar of scalars) {
            expect(telegramDocUrl(scalar)).toBe('https://core.telegram.org/bots/api#available-types');
        }
    });

    it('treats scalar names case-insensitively', () => {
        expect(telegramDocUrl('integer')).toBe('https://core.telegram.org/bots/api#available-types');
    });

    it('trims surrounding whitespace', () => {
        expect(telegramDocUrl('  User  ')).toBe('https://core.telegram.org/bots/api#user');
    });
});
