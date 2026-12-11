"""`open` and `cli_only` are pinned through the endpoint (test_first_setup_mode_gate);
here the mode fails closed on a value it does not know."""

import pytest
from django.core.exceptions import ImproperlyConfigured

from rbac.identity.first_setup_mode import FirstSetupMode


def test_unknown_mode_blocks_http():
    assert FirstSetupMode.is_http_allowed("sometimes") is False


def test_validate_refuses_an_unknown_mode():
    with pytest.raises(ImproperlyConfigured):
        FirstSetupMode.validate("sometimes")
