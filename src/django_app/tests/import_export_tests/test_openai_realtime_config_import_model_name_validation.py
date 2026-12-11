"""`OpenAIRealtimeConfig` model_name validation on the import path (the
request-less `context["org_id"]` branch of
`OpenAIRealtimeModelNameValidationMixin`).
"""

import pytest
from rest_framework.exceptions import ValidationError

from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.configs import OpenAIRealtimeConfigStrategy
from tables.models import RealtimeModel
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

DEAD_MODEL_NAME = "gpt-4o-realtime-preview-2024-12-17"
VALID_MODEL_NAME = "gpt-realtime-1.5"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model_name", "custom_model_owner", "accepted"),
    [
        (VALID_MODEL_NAME, None, True),
        (DEAD_MODEL_NAME, None, False),
        ("org-custom-model", "importing-org", True),
        ("org-custom-model", "other-org", False),
    ],
    ids=["registered-builtin", "unregistered", "own-org-custom", "other-org-custom"],
)
def test_import_accepts_only_model_names_visible_to_the_importing_org(
    default_org, beta, openai_realtime_builtin_model, model_name, custom_model_owner, accepted
):
    if custom_model_owner:
        RealtimeModel.objects.create(
            name="org-custom-model",
            provider=openai_realtime_builtin_model.provider,
            is_custom=True,
            org=default_org if custom_model_owner == "importing-org" else beta,
        )
    strategy = OpenAIRealtimeConfigStrategy()
    entry = {"custom_name": "cfg", "model_name": model_name}

    if not accepted:
        with pytest.raises(ValidationError) as exc_info:
            strategy.create_entity(entry, IDMapper(), org_id=default_org.id)
        assert "model_name" in exc_info.value.detail
        return

    instance = strategy.create_entity(entry, IDMapper(), org_id=default_org.id)
    assert instance.model_name == model_name
    assert instance.org_id == default_org.id
