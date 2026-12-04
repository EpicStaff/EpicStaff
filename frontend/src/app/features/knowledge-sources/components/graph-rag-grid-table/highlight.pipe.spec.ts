// Pins the HTML the highlight pipe produces: escaped text (no markup from the data reaches the DOM) with matches
// wrapped in the grid's highlight mark. Unit layer.
import { HighlightPipe } from './highlight.pipe';

const MARK_OPEN = '<mark class="grid-table-highlight">';

describe('HighlightPipe', () => {
    const pipe = new HighlightPipe();

    it.each<[string, unknown, string, string]>([
        ['escapes the text when there is no search term', 'Hello <World>', '', 'Hello &lt;World&gt;'],
        [
            'marks every case-insensitive match and keeps its casing',
            'World and WORLD',
            'world',
            `${MARK_OPEN}World</mark> and ${MARK_OPEN}WORLD</mark>`,
        ],
        ['matches inside a non-string value', 1234, '23', `1${MARK_OPEN}23</mark>4`],
        [
            'treats regular expression characters in the term literally',
            'price is $10.00 or 10500',
            '$10.00',
            `price is ${MARK_OPEN}$10.00</mark> or 10500`,
        ],
        [
            'escapes markup around and inside a match',
            '<script>alert("x")</script>',
            'script',
            `&lt;${MARK_OPEN}script</mark>&gt;alert(&quot;x&quot;)&lt;/${MARK_OPEN}script</mark>&gt;`,
        ],
        ['matches angle brackets against the visible text', 'a <b> c', '<b>', `a ${MARK_OPEN}&lt;b&gt;</mark> c`],
        ['matches an ampersand as typed', 'Tom & Jerry', '&', `Tom ${MARK_OPEN}&amp;</mark> Jerry`],
        ['does not match text of the escaped entity', 'Tom & Jerry', 'amp', 'Tom &amp; Jerry'],
    ])('%s', (_case, value, searchTerm, expected) => {
        expect(pipe.transform(value, searchTerm)).toBe(expected);
    });
});
