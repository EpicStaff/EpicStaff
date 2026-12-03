"""Removes known secret values from text on its way out of a service.

A service that holds a secret's plaintext scrubs those exact values from what it hands
on: the sandbox from a run's output (the user secrets and storage credentials it injected),
the agent from its live tool events (the LLM and MCP credentials it opened for the run).
Matching the known values catches what masking by key or header name cannot: a value
echoed back bare, with nothing around it naming it a secret.

Scope: accidental disclosure. Whoever controls the text can still exfiltrate a value by
encoding or chunking it, or by sending it out over the network. This is a safety net, not
a boundary.

scrub() always masks whatever values it is given. Deciding which values to mask -- the
sandbox's SANDBOX_MASK_SECRET switch, for one -- belongs to the caller.
"""

import json
import re
from collections.abc import Callable, Collection

# One fixed marker rather than one naming each secret: the name would then travel
# into the scrubbed text and on to everyone who reads it, and none of them need it
# to understand that something was withheld.
MASK = "[REDACTED]"


def _pattern(*, values: Collection[str]) -> re.Pattern | None:
    """One compiled pattern matching every form every secret value can appear in.

    Only an EMPTY value is skipped here -- there is no minimum length. A
    one-character secret masks every occurrence of that character in the
    text, including incidental, unrelated matches. This is intentional:
    garbling output is a loud, self-correcting symptom, while leaking a value
    is silent and permanent, so the trade is accepted rather than bounded. The
    fix for a short-value collision is not to store something like "1" as a
    credential, not to add a length threshold here.
    """
    literals: set[str] = set()
    for value in values:
        if not value:
            continue
        literals.add(value)
        literals.add(json.dumps(value)[1:-1])

    if not literals:
        return None

    ordered = sorted(literals, key=len, reverse=True)
    return re.compile("|".join(re.escape(literal) for literal in ordered))


def compile_scrubber(*, values: Collection[str]) -> Callable[[str | None], str | None]:
    """Return a function that does what scrub() does for `values`, compiled once.

    For a caller that scrubs many texts against the same values; it compiles a new
    one when its values change.
    """
    pattern = _pattern(values=values)

    def scrub_text(text: str | None) -> str | None:
        if not text or pattern is None:
            return text
        return pattern.sub(MASK, text)

    return scrub_text


def scrub(*, text: str | None, values: Collection[str]) -> str | None:
    """`text` with every given secret value replaced by MASK, in one pass.

    Takes values, not a name -> value mapping: the names play no part in masking,
    and merging two mappings by name drops whichever value loses the key collision.
    """
    return compile_scrubber(values=values)(text)
