import pytest

from tables.migrations._helpers import assign_default_org
from ai_models.models import LLMModel, Provider
from rbac.models import Organization


class _Apps:
    """Minimal historical-`apps` stand-in: the helper only calls get_model."""

    def get_model(self, app_label, model_name=None):
        label = app_label if model_name is None else f"{app_label}.{model_name}"
        return {"tables.LLMModel": LLMModel}[label]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("extra_filter", "builtin_stamped"),
    [({"is_custom": True}, False), (None, True)],
)
def test_backfill_stamps_the_default_org_on_the_rows_the_filter_selects(
    extra_filter, builtin_stamped
):
    org = Organization.objects.create(name="Default Organization")
    provider = Provider.objects.create(name="prov-x")
    custom = LLMModel.objects.create(name="custom-1", llm_provider=provider, is_custom=True)
    builtin = LLMModel.objects.create(name="builtin-1", llm_provider=provider, is_custom=False)

    kwargs = {} if extra_filter is None else {"extra_filter": extra_filter}
    assign_default_org(_Apps(), "tables.LLMModel", org, **kwargs)

    custom.refresh_from_db()
    builtin.refresh_from_db()
    assert custom.org_id == org.id
    assert builtin.org_id == (org.id if builtin_stamped else None)
