"""The Markdown that the Word and Writer write tools accept, without anything about a format.

markdown-it-py is imported inside the function that needs it: only the built-in tools'
environment has it.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import takewhile

# Other addresses can start programs or open files on the reader's computer.
_LINK_ADDRESS = re.compile(r"(?:https?|mailto|tel):", re.IGNORECASE)


@dataclass(frozen=True)
class InlineText:
    """A piece of a paragraph with one format."""

    text: str
    # Any of strong, em, s and code.
    formats: frozenset[str]
    # Where a link goes; None outside links.
    address: str | None


def parse_markdown(content: str) -> list:
    from markdown_it import MarkdownIt

    # lheading is off, so "---" under a line of text is a page break, not a heading. Above
    # maxNesting the parser drops content without a word; its own limit is 20.
    parser = MarkdownIt("commonmark", {"html": False, "maxNesting": 200})
    return parser.enable(["table", "strikethrough"]).disable("lheading").parse(content)


def inline_texts(tokens: list) -> Iterator[InlineText]:
    """Yield the text of an `inline` token's children.

    A link to an address that isn't safe to open becomes text with the address behind it.
    """
    depths = Counter()
    address = None
    unlinked_address = ""

    def piece(text: str, *more_formats: str) -> InlineText:
        formats = {name for name, depth in depths.items() if depth}
        return InlineText(text, frozenset(formats.union(more_formats)), address)

    for token in tokens:
        match token.type:
            case "text":
                yield piece(token.content)
            case "code_inline":
                yield piece(token.content, "code")
            case "softbreak":
                yield piece(" ")
            case "hardbreak":
                yield piece("\n")
            case "image":
                yield piece(f"![{token.content}]({token.attrGet('src')})")
            case "link_open":
                if _LINK_ADDRESS.match(token.attrGet("href")):
                    address = token.attrGet("href")
                else:
                    unlinked_address = token.attrGet("href")
            case "link_close":
                if unlinked_address:
                    yield piece(f" ({unlinked_address})")
                address = None
                unlinked_address = ""
            case "strong_open" | "em_open" | "s_open":
                depths[token.type.removesuffix("_open")] += 1
            case "strong_close" | "em_close" | "s_close":
                depths[token.type.removesuffix("_close")] -= 1


def table_rows(tokens: Iterator) -> list[list[tuple[list, str | None]]]:
    """Take the tokens up to the end of the table and return its rows, the header first.

    Returns:
        For each cell its inline tokens and its alignment: left, center, right or None.
    """
    rows: list[list] = []
    alignment = None
    for token in takewhile(lambda token: token.type != "table_close", tokens):
        if token.type == "tr_open":
            rows.append([])
        elif token.type in ("th_open", "td_open"):
            alignment = (token.attrGet("style") or "").removeprefix("text-align:") or None
        elif token.type == "inline":
            rows[-1].append((token.children, alignment))
    return rows
