import { renderChatMarkdown } from './chat-markdown.util';

describe('renderChatMarkdown', () => {
    it('shows raw HTML and image alt text escaped, and drops script links', () => {
        const inline = renderChatMarkdown('<img src=x onerror=alert(1)> and <b>bold</b>');
        expect(inline).not.toContain('<img');
        expect(inline).not.toContain('<b>');
        expect(inline).toContain('&lt;img');
        expect(renderChatMarkdown('<script>alert(1)</script>')).toContain('&lt;script&gt;');
        expect(renderChatMarkdown('<script>alert(1)</script>')).not.toContain('<script');

        const image = renderChatMarkdown('![<b>x</b>](https://x/y.png)');
        expect(image).not.toContain('<img');
        expect(image).toContain('&lt;b&gt;x&lt;/b&gt;');

        expect(renderChatMarkdown('[x](javascript:alert(1))')).not.toContain('javascript:');
        expect(renderChatMarkdown('[site](https://example.com)')).toContain('rel="noopener noreferrer"');
    });
});
