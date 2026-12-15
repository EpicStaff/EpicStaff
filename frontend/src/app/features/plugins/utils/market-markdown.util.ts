import { escapeHtml } from '@shared/utils';
import DOMPurify from 'dompurify';
import { Marked, Token } from 'marked';

/** What a link in market text gets: a new tab, no opener, no referrer, and no endorsement of where it leads. */
export const MARKET_LINK_TARGET = '_blank';
export const MARKET_LINK_REL = 'noopener noreferrer nofollow ugc';

/** The only links market text keeps: anything else (`http:`, relative, `//host`, `javascript:`, `data:`) loses its href. */
const ALLOWED_LINK_PREFIXES = ['https://', 'mailto:'];

/** Headings above this level would pose as the page's own; market text starts at it. */
const TOP_HEADING_DEPTH = 3;

// Market text is written by whoever publishes to a market. Raw HTML is shown as text, never rendered.
const marketMarked = new Marked({
    gfm: true,
    async: false,
    // An image would load a URL of the market's choosing, so only its alt text is shown: no `<img>`, not even a link.
    renderer: { html: ({ text }) => escapeHtml(text), image: ({ text }) => escapeHtml(text) },
    walkTokens: (token: Token) => {
        if (token.type === 'heading' && token.depth < TOP_HEADING_DEPTH) token.depth = TOP_HEADING_DEPTH;
    },
});

// An instance of its own, so its link hook never reaches other DOMPurify users in the app.
const purifier = DOMPurify();
purifier.addHook('afterSanitizeAttributes', (node) => {
    if (node.tagName !== 'A') return;
    const href = node.getAttribute('href') ?? '';
    if (!ALLOWED_LINK_PREFIXES.some((prefix) => href.startsWith(prefix))) {
        node.removeAttribute('href');
        return;
    }
    node.setAttribute('target', MARKET_LINK_TARGET);
    node.setAttribute('rel', MARKET_LINK_REL);
});

/**
 * Sanitized HTML for a field a market writes in Markdown: a plugin's description, a changelog, a data disclosure.
 * Stricter than the app's other Markdown: raw HTML shows as text, an image as its alt text, a link keeps its address
 * only when it is `https://` or `mailto:` (and opens in a new tab), and `#`/`##` headings render as `###`. Bind the
 * result with `[innerHTML]`, so Angular's sanitizer runs over it too.
 */
export function renderMarketMarkdown(markdown: string): string {
    const html = marketMarked.parse(markdown) as string;
    return purifier.sanitize(html, {
        FORBID_TAGS: ['img', 'input', 'style', 'iframe', 'form', 'svg', 'math'],
        FORBID_ATTR: ['style'],
    });
}
