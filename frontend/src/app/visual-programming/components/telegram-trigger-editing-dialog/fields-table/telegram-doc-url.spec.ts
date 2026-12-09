import { telegramDocUrl } from './telegram-doc-url';

describe('telegramDocUrl', () => {
    it.each([
        { type: '  User  ', url: 'https://core.telegram.org/bots/api#user' },
        { type: 'Array[Array[PhotoSize]]', url: 'https://core.telegram.org/bots/api#photosize' },
        { type: 'integer', url: 'https://core.telegram.org/bots/api#available-types' },
        { type: 'Array[Integer]', url: 'https://core.telegram.org/bots/api#available-types' },
    ])('links field type "$type" to $url', ({ type, url }) => {
        expect(telegramDocUrl(type)).toBe(url);
    });
});
