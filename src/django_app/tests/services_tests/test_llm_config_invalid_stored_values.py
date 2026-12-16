"""A config row saved before the API validated its JSON fields must fail as a domain error.

The rows are written through the ORM, bypassing the serializer, as older rows were. A
value litellm would read as an environment reference (`os.environ/`, `oidc/`) fails the
same way; it is refused when the client is built, whenever the row was saved.
"""

import pytest

from rbac.models import Organization
from tables.exceptions import CdtExplainLLMConfigInvalidError
from tables.models import Graph
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.cdt_explain.service import CdtExplainService
from tables.services.llm_clients import InvalidLLMConfigError, get_llm_client


@pytest.fixture
def org(db):
    yield Organization.objects.create(name="Invalid stored values org")


@pytest.fixture
def model(db):
    provider, _ = Provider.objects.get_or_create(name="openai")
    yield LLMModel.objects.create(name="epicstaff-stored-shape-model", llm_provider=provider)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field_name", "stored_value"),
    [("extra_headers", {"X-Retry": 3}), ("connection", {"base_url": 3})],
)
def test_get_llm_client_raises_invalid_config_naming_the_field(org, model, field_name, stored_value):
    config = LLMConfig.objects.create(
        custom_name="malformed", model=model, org=org, **{field_name: stored_value}
    )

    with pytest.raises(InvalidLLMConfigError) as excinfo:
        get_llm_client(config, principal=None)

    assert excinfo.value.field_names == [field_name]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_value", "prefix"),
    [("os.environ/DATABASE_PASSWORD", "os.environ/"), ("oidc/env/DATABASE_PASSWORD", "oidc/")],
    ids=["environ", "oidc"],
)
def test_get_llm_client_refuses_an_environment_reference_naming_the_setting_not_the_value(
    org, model, stored_value, prefix
):
    # litellm would send the server's environment variable to the endpoint in its place.
    config = LLMConfig.objects.create(
        custom_name="environment-reference", model=model, org=org, connection={"base_url": stored_value}
    )

    with pytest.raises(InvalidLLMConfigError) as excinfo:
        get_llm_client(config, principal=None)

    # Named as the argument the call sends: the stored `base_url` is sent as `api_base`.
    assert excinfo.value.field_names == ["api_base"]
    assert prefix in str(excinfo.value)
    assert "DATABASE_PASSWORD" not in str(excinfo.value)


@pytest.mark.django_db
def test_cdt_explain_returns_invalid_config_error(org, model):
    graph = Graph.objects.create(name="cdt", org=org)
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_node")
    config = LLMConfig.objects.create(
        custom_name="malformed", model=model, org=org, extra_headers={"X-Retry": 3}
    )

    with pytest.raises(CdtExplainLLMConfigInvalidError) as excinfo:
        CdtExplainService().explain(
            pk=node.pk,
            org_id=org.id,
            llm_config_id=config.id,
            table={},
            blocks=[{"id": "block-1"}],
            user=None,
        )

    assert excinfo.value.status_code == 400
    assert "extra_headers" in str(excinfo.value.detail)


@pytest.mark.django_db
def test_cdt_explain_refuses_a_config_needing_review_as_an_invalid_config(org, model):
    graph = Graph.objects.create(name="cdt", org=org)
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_node")
    # A setting no catalog model takes, as one a catalog update dropped would be.
    config = LLMConfig.objects.create(
        custom_name="stale", model=model, org=org, parameters={"epicstaff_dropped_setting": 1}
    )

    with pytest.raises(CdtExplainLLMConfigInvalidError) as excinfo:
        CdtExplainService().explain(
            pk=node.pk,
            org_id=org.id,
            llm_config_id=config.id,
            table={},
            blocks=[{"id": "block-1"}],
            user=None,
        )

    assert excinfo.value.status_code == 400
    assert "epicstaff_dropped_setting" in str(excinfo.value.detail)
