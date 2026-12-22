import { Component, input } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { renderMarketMarkdown } from './market-markdown.util';

/** Binds the rendered Markdown the way the Store does, so Angular's sanitizer runs over it as well. */
@Component({ template: '<div class="market-text" [innerHTML]="html()"></div>' })
class MarketTextHostComponent {
    readonly html = input.required<string>();
}

/** The Markdown as a DOM, to ask what elements and attributes came out. */
function rendered(markdown: string): HTMLElement {
    const container = document.createElement('div');
    container.innerHTML = renderMarketMarkdown(markdown);
    return container;
}

describe('renderMarketMarkdown', () => {
    it('renders Markdown: emphasis, lists, code and tables', () => {
        const html = rendered('**Bold** and `code`\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |');

        expect(html.querySelector('strong')!.textContent).toBe('Bold');
        expect(html.querySelector('code')!.textContent).toBe('code');
        expect(Array.from(html.querySelectorAll('li')).map((item) => item.textContent)).toEqual(['one', 'two']);
        expect(html.querySelector('table td')!.textContent).toBe('1');
    });

    it.each([
        ['an inline script', 'Hello <script>alert(1)</script>', '<script>alert(1)</script>'],
        ['a block of raw HTML', '<script>alert(1)</script>', '<script>alert(1)</script>'],
        ['an image with an error handler', '<img src=x onerror=alert(1)>', '<img src=x onerror=alert(1)>'],
        ['a styled span', 'a <span style="color:red">red</span> word', '<span style="color:red">'],
    ])('shows %s as text, rendering none of it', (_case, markdown, shownText) => {
        const html = rendered(markdown);

        expect(html.textContent).toContain(shownText);
        expect(html.querySelector('script, img, span, [style], [onerror]')).toBeNull();
    });

    it('shows an image as its alt text only: no image, no link', () => {
        const html = rendered('![Tracking pixel](https://tracker.example/p.png)');

        expect(html.textContent!.trim()).toBe('Tracking pixel');
        expect(html.querySelector('img, a')).toBeNull();
        expect(html.innerHTML).not.toContain('tracker.example');
    });

    it('escapes markup in an image alt text', () => {
        const html = rendered('![<b>x</b>](https://t.example/p.png)');

        expect(html.textContent!.trim()).toBe('<b>x</b>');
        expect(html.querySelector('b')).toBeNull();
    });

    it.each([
        ['https://example.com/docs', 'https://example.com/docs'],
        ['mailto:support@example.com', 'mailto:support@example.com'],
    ])('keeps a link to %s, opening in a new tab without opener, referrer or endorsement', (address, href) => {
        const link = rendered(`[Docs](${address})`).querySelector('a')!;

        expect(link.getAttribute('href')).toBe(href);
        expect(link.getAttribute('target')).toBe('_blank');
        expect(link.getAttribute('rel')).toBe('noopener noreferrer nofollow ugc');
    });

    it.each([
        ['javascript:', 'javascript:alert(1)'],
        ['data:', 'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg=='],
        ['vbscript:', 'vbscript:msgbox(1)'],
        ['http:', 'http://example.com/'],
        ['a relative path into the admin API', '/api/admin/plugins/'],
        ['a protocol-relative address', '//evil.example/'],
        ['an upper-case HTTPS', 'HTTPS://example.com/'],
    ])('drops the address of a %s link and keeps its text', (_case, address) => {
        const html = rendered(`[click here](${address})`);
        const link = html.querySelector('a');

        expect(html.textContent!.trim()).toBe('click here');
        expect(link?.hasAttribute('href') ?? false).toBe(false);
        expect(link?.hasAttribute('target') ?? false).toBe(false);
    });

    it('keeps an autolinked e-mail address and drops an autolinked http address', () => {
        const html = rendered('Write to help@example.com or see http://example.com');
        const links = Array.from(html.querySelectorAll('a'));

        expect(links.map((link) => link.getAttribute('href'))).toEqual(['mailto:help@example.com', null]);
    });

    it.each([
        ['# Title', 'H3'],
        ['## Section', 'H3'],
        ['### Part', 'H3'],
        ['#### Detail', 'H4'],
    ])('renders %s at heading level 3 or below, so market text cannot pose as page chrome', (markdown, tag) => {
        const html = rendered(markdown);

        expect(html.firstElementChild!.tagName).toBe(tag);
        expect(html.querySelector('h1, h2')).toBeNull();
    });

    it('drops a task list checkbox and keeps its text', () => {
        const html = rendered('- [x] Done');

        expect(html.querySelector('input')).toBeNull();
        expect(html.textContent!.trim()).toBe('Done');
    });

    it('keeps the link target and rel once Angular has sanitized the bound HTML', () => {
        TestBed.configureTestingModule({ imports: [MarketTextHostComponent] });
        const fixture = TestBed.createComponent(MarketTextHostComponent);
        fixture.componentRef.setInput(
            'html',
            renderMarketMarkdown('See [the docs](https://example.com/docs) or [this](javascript:alert(1)).')
        );
        fixture.detectChanges();

        const links = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.market-text a'));
        expect(
            links.map((link) => [link.getAttribute('href'), link.getAttribute('target'), link.getAttribute('rel')])
        ).toEqual([
            ['https://example.com/docs', '_blank', 'noopener noreferrer nofollow ugc'],
            [null, null, null],
        ]);
    });
});
