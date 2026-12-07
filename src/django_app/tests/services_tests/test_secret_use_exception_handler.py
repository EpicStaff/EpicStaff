"""Secret-use refusals render exactly as the DRF errors write points raised before, so clients see no change."""

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError
from tables.services.secrets import SecretUseDeniedError
from tables.services.secrets.exceptions import (
    IncompletePluginCredentialError,
    ModelEndpointNotSettableError,
)
from utils.exception_handler import custom_exception_handler

_MESSAGE = "Changing the secrets referenced here requires Use."


@pytest.mark.parametrize(
    ("refusal", "equivalent", "status_code"),
    [
        pytest.param(
            SecretUseDeniedError(field_path=("api_key_secret_id",), message=_MESSAGE),
            ValidationError({"api_key_secret_id": [_MESSAGE]}),
            400,
            id="fk_field",
        ),
        pytest.param(
            SecretUseDeniedError(field_path=("python_code", "secret_ids"), message=_MESSAGE),
            ValidationError({"python_code": {"secret_ids": [_MESSAGE]}}),
            400,
            id="nested_python_code",
        ),
        pytest.param(
            ModelEndpointNotSettableError(fields=("base_url", "deployment_id")),
            ValidationError(
                dict.fromkeys(("base_url", "deployment_id"), ModelEndpointNotSettableError.message)
            ),
            400,
            id="model_endpoint_not_settable",
        ),
        pytest.param(
            IncompletePluginCredentialError(),
            PermissionDenied(IncompletePluginCredentialError.message),
            403,
            id="incomplete_plugin_credential",
        ),
    ],
)
def test_refusal_renders_like_the_drf_error_raised_before(refusal, equivalent, status_code):
    refused = custom_exception_handler(refusal, {})
    translated = custom_exception_handler(equivalent, {})

    assert refused.status_code == translated.status_code == status_code
    assert refused.data == translated.data
