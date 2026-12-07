import pytest

from rbac.models import Organization
from ai_models.serializers.model_serializers.llm_serializers import LLMConfigSerializer


# `org` is server-managed: a client-supplied `org: null` once nulled the NOT NULL column (500),
# and a client-supplied other org id must not move the row out of its org.
@pytest.mark.django_db
@pytest.mark.parametrize("move_to_other_org", [False, True], ids=["org-null", "org-move"])
def test_update_ignores_client_supplied_org(llm_config, default_org, move_to_other_org):
    client_org = Organization.objects.create(name="Other Org").id if move_to_other_org else None

    serializer = LLMConfigSerializer(instance=llm_config, data={"org": client_org}, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()

    llm_config.refresh_from_db()
    assert llm_config.org_id == default_org.id
