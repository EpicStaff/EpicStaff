"""The outbound secret scrubber shared by sandbox_new and the agent service.

Lives in the agent suite because the shared package has no test target of its own. It is
a safety net against accidental disclosure, not a boundary. The table covers the shapes a
value can take on the way out -- raw and JSON-escaped -- and the deliberate decision to
mask even a one-character value.
"""

import pytest
from shared.secret_scrubber import scrub


@pytest.mark.parametrize(
    ("text", "values", "expected"),
    [
        pytest.param("token is s3cret", ["s3cret"], "token is [REDACTED]", id="masked"),
        pytest.param("s3cret s3cret", ["s3cret"], "[REDACTED] [REDACTED]", id="every-occurrence"),
        pytest.param(
            "user=alice pass=hunter2",
            ["alice", "hunter2"],
            "user=[REDACTED] pass=[REDACTED]",
            id="several-values-in-one-pass",
        ),
        pytest.param(
            'dumped: line1\\nline2 \\"quoted\\"',
            ['line1\nline2 "quoted"'],
            "dumped: [REDACTED]",
            id="json-escaped-form",
        ),
        pytest.param(
            "value is s3cret-extended",
            ["s3cret", "s3cret-extended"],
            "value is [REDACTED]",
            id="longer-overlapping-value-wins",
        ),
        # Deliberate: garbled output is a loud symptom, a leaked value is silent.
        pytest.param("a b a", ["a"], "[REDACTED] b [REDACTED]", id="one-character-value"),
        pytest.param("key is a.c", ["a.c"], "key is [REDACTED]", id="metacharacter-literal"),
        pytest.param("key is abc", ["a.c"], "key is abc", id="metacharacter-not-a-pattern"),
        pytest.param("nothing to hide", [""], "nothing to hide", id="empty-value-ignored"),
        pytest.param("token is s3cret", ["", ""], "token is s3cret", id="only-empty-values"),
        pytest.param("token is s3cret", [], "token is s3cret", id="no-values"),
        pytest.param("", ["s3cret"], "", id="empty-text"),
        pytest.param(None, ["s3cret"], None, id="no-text"),
    ],
)
def test_scrub(text, values, expected):
    assert scrub(text=text, values=values) == expected
