import { marked } from 'marked';

import { safeMarkdownOptionsFactory } from './safe-markdown-options.factory';

function renderMarkdown(input: string): string {
    const { renderer } = safeMarkdownOptionsFactory();
    marked.use({ renderer });
    return marked.parse(input) as string;
}

describe('safeMarkdownOptionsFactory', () => {
    it.each([
        ['inline image', '![alt](https://evil.com/?d=SECRET)'],
        ['reference-style image', '![alt][ref]\n\n[ref]: https://evil.com/?d=SECRET'],
        ['image nested inside a link', '[![alt](https://evil.com/?d=SECRET)](https://ok.com)'],
    ])('renders an %s as a link labelled with its alt text, never an <img>', (_case, input) => {
        const result = renderMarkdown(input);

        expect(result).not.toContain('<img');
        expect(result).toContain('[image: alt]');
        expect(result).toContain('href="https://evil.com/?d=SECRET"');
    });

    it('renders an image with an unsafe scheme as plain label text without a link', () => {
        const result = renderMarkdown('![alt](javascript:alert(1))');

        expect(result).toContain('[image: alt]');
        expect(result).not.toContain('href=');
    });

    it.each([
        ['<img>', 'hi <img src="https://evil.com/?d=SECRET">', '<img'],
        ['<video poster>', '<video poster="https://evil.com/p"></video>', '<video'],
        ['<picture>/<source>', '<picture><source srcset="https://evil.com/x"></picture>', '<source'],
        ['<br> with attributes', '<br onclick="alert(1)">', '<br onclick'],
    ])('escapes raw %s HTML', (_case, input, forbiddenTag) => {
        const result = renderMarkdown(input);

        expect(result).not.toContain(forbiddenTag);
        expect(result).toContain('&lt;');
    });

    it.each([
        ['javascript:', '[click](javascript:alert(1))'],
        ['data:', '[click](data:text/html,<script>alert(1)</script>)'],
    ])('drops the href of a %s link and keeps its text', (_scheme, input) => {
        const result = renderMarkdown(input);

        expect(result).not.toContain('href=');
        expect(result).toContain('click');
    });

    it.each([
        ['https', '[safe](https://example.com)', 'href="https://example.com"'],
        ['mailto', '[email](mailto:a@b.com)', 'href="mailto:a@b.com"'],
    ])('keeps a %s link and opens it in a new tab without an opener', (_scheme, input, expectedHref) => {
        const result = renderMarkdown(input);

        expect(result).toContain(expectedHref);
        expect(result).toContain('rel="noopener noreferrer"');
        expect(result).toContain('target="_blank"');
    });

    it.each([
        ['<br> in a table cell', '| a<br>b |\n|---|\n| c |', '<br>'],
        ['self-closing <br/>', 'hello<br/>world', '<br>'],
        ['<hr>', 'above\n\n<hr>\n\nbelow', '<hr>'],
    ])('passes %s through unescaped', (_case, input, expectedTag) => {
        const result = renderMarkdown(input);

        expect(result).toContain(expectedTag);
        expect(result).not.toContain('&lt;');
    });

    it('strips HTML comments with their content', () => {
        const result = renderMarkdown('visible <!-- hidden --> text');

        expect(result).not.toContain('<!--');
        expect(result).not.toContain('hidden');
        expect(result).toContain('visible');
    });
});
