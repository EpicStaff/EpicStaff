"""The reserved-hyphen rule of PLUGINS_HOST_TEMPLATE."""

import pytest
from plugins.configuration.host_template import InvalidHostTemplateError, PluginHostTemplate


def _accepted(template):
    try:
        PluginHostTemplate.parse(template)
    except InvalidHostTemplateError:
        return False
    return True


@pytest.mark.parametrize(
    ("template", "accepted"),
    [
        ("x{id}.example.com", False),
        ("xy{id}.example.com", True),
        ("ab--{id}.example.com", False),
        ("abc--{id}.example.com", True),
        ("{id}--x.example.com", False),
        ("{id}-a--b.example.com", True),
    ],
)
def test_a_template_is_refused_when_its_affixes_put_reserved_hyphens_in_a_label(template, accepted):
    assert _accepted(template) is accepted
