"""An agent's choice between its own LLM config and its organization's default agent model.

`use_default_llm_config` and `llm_config` are never both set. A create that chooses
neither uses the organization default when there is one; turning the default on needs
one, except when the agent already uses it.
"""

import pytest
from django.urls import reverse

from agents.models import AgentDefinition
from ai_models.models import DefaultModels, LLMConfig
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

NO_DEFAULT_CODE = "organization_default_model_missing"
BOTH_CODE = "default_and_own_llm_config_both_set"


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.fixture
def own_config(acme):
    return LLMConfig.objects.create(org=acme, custom_name="own")


@pytest.fixture
def default_config(acme):
    return LLMConfig.objects.create(org=acme, custom_name="org default")


@pytest.fixture
def acme_agent_default(acme, default_config):
    return DefaultModels.objects.create(org=acme, agent_llm_config=default_config)


def _list_url():
    return reverse("agentdefinition-list")


def _detail_url(agent):
    return reverse("agentdefinition-detail", args=[agent.id])


def _errors(response):
    """The 400's error items as `(attr, code)` pairs."""
    assert response.status_code == 400, response.json()
    return {(item["attr"], item["code"]) for item in response.json()["errors"]}


def _stored(agent_id):
    agent = AgentDefinition.objects.get(id=agent_id)
    return agent.use_default_llm_config, agent.llm_config_id


def _no_defaults(acme, beta, default_config):
    pass


def _acme_agent_default(acme, beta, default_config):
    DefaultModels.objects.create(org=acme, agent_llm_config=default_config)


def _acme_defaults_of_other_roles_only(acme, beta, default_config):
    DefaultModels.objects.create(
        org=acme, flow_assistant_llm_config=default_config, cdt_llm_config=default_config
    )


def _another_org_agent_default(acme, beta, default_config):
    DefaultModels.objects.create(org=acme)
    DefaultModels.objects.create(
        org=beta, agent_llm_config=LLMConfig.objects.create(org=beta, custom_name="beta default")
    )


def _acme_agent_default_in_the_recycle_bin(acme, beta, default_config):
    defaults = DefaultModels.objects.create(org=acme, agent_llm_config=default_config)
    config_id = default_config.pk
    default_config.delete()
    # The organization keeps the link; it just does not count as a default.
    defaults.refresh_from_db()
    assert defaults.agent_llm_config_id == config_id


@pytest.mark.django_db
class TestCreate:
    @pytest.mark.parametrize(
        "defaults, body, expected_use_default",
        [
            (_acme_agent_default, {}, True),
            (_no_defaults, {}, False),
            (_acme_defaults_of_other_roles_only, {}, False),
            (_another_org_agent_default, {}, False),
            (_acme_agent_default_in_the_recycle_bin, {}, False),
            # An explicit null is a choice: the agent has no model.
            (_acme_agent_default, {"llm_config": None}, False),
            (_acme_agent_default, {"use_default_llm_config": False}, False),
        ],
        ids=[
            "org-default-and-nothing-chosen",
            "no-default",
            "only-defaults-of-other-roles",
            "only-another-org-has-a-default",
            "default-in-the-recycle-bin",
            "explicit-null-config",
            "explicit-false",
        ],
    )
    def test_an_agent_that_chooses_nothing_uses_the_org_default_when_there_is_one(
        self, client, acme, beta, default_config, defaults, body, expected_use_default
    ):
        defaults(acme, beta, default_config)

        response = client.post(_list_url(), {"name": "writer", **body}, format="json")

        assert response.status_code == 201, response.json()
        assert response.json()["use_default_llm_config"] is expected_use_default
        assert response.json()["llm_config"] is None
        assert _stored(response.json()["id"]) == (expected_use_default, None)

    def test_an_agent_created_with_its_own_config_keeps_it(
        self, client, acme_agent_default, own_config
    ):
        response = client.post(
            _list_url(), {"name": "writer", "llm_config": own_config.id}, format="json"
        )

        assert response.status_code == 201, response.json()
        assert _stored(response.json()["id"]) == (False, own_config.id)

    @pytest.mark.parametrize(
        "defaults",
        [
            _no_defaults,
            _acme_defaults_of_other_roles_only,
            _another_org_agent_default,
            _acme_agent_default_in_the_recycle_bin,
        ],
        ids=[
            "no-default",
            "only-defaults-of-other-roles",
            "only-another-org-has-a-default",
            "default-in-the-recycle-bin",
        ],
    )
    def test_choosing_the_default_without_one_is_rejected(
        self, client, acme, beta, default_config, defaults
    ):
        defaults(acme, beta, default_config)

        response = client.post(
            _list_url(), {"name": "writer", "use_default_llm_config": True}, format="json"
        )

        assert _errors(response) == {("use_default_llm_config", NO_DEFAULT_CODE)}
        assert not AgentDefinition.objects.filter(name="writer").exists()

    def test_choosing_both_the_default_and_an_own_config_is_rejected(
        self, client, acme_agent_default, own_config
    ):
        response = client.post(
            _list_url(),
            {"name": "writer", "use_default_llm_config": True, "llm_config": own_config.id},
            format="json",
        )

        assert _errors(response) == {
            ("use_default_llm_config", BOTH_CODE),
            ("llm_config", BOTH_CODE),
        }
        assert not AgentDefinition.objects.filter(name="writer").exists()


@pytest.mark.django_db
class TestUpdate:
    def test_choosing_an_own_config_turns_the_default_off(
        self, client, acme, acme_agent_default, own_config
    ):
        agent = AgentDefinition.objects.create(org=acme, name="writer", use_default_llm_config=True)

        response = client.patch(_detail_url(agent), {"llm_config": own_config.id}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["use_default_llm_config"] is False
        assert _stored(agent.id) == (False, own_config.id)

    def test_choosing_the_default_clears_the_own_config(
        self, client, acme, acme_agent_default, own_config
    ):
        agent = AgentDefinition.objects.create(org=acme, name="writer", llm_config=own_config)

        response = client.patch(_detail_url(agent), {"use_default_llm_config": True}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["llm_config"] is None
        assert _stored(agent.id) == (True, None)

    @pytest.mark.parametrize(
        "defaults",
        [_no_defaults, _another_org_agent_default, _acme_agent_default_in_the_recycle_bin],
        ids=["no-default", "only-another-org-has-a-default", "default-in-the-recycle-bin"],
    )
    def test_turning_the_default_on_without_one_is_rejected(
        self, client, acme, beta, default_config, own_config, defaults
    ):
        defaults(acme, beta, default_config)
        agent = AgentDefinition.objects.create(org=acme, name="writer", llm_config=own_config)

        response = client.patch(_detail_url(agent), {"use_default_llm_config": True}, format="json")

        assert _errors(response) == {("use_default_llm_config", NO_DEFAULT_CODE)}
        assert _stored(agent.id) == (False, own_config.id)

    def test_an_agent_on_a_removed_default_still_saves_other_edits(
        self, client, acme, acme_agent_default
    ):
        agent = AgentDefinition.objects.create(org=acme, name="writer", use_default_llm_config=True)
        acme_agent_default.agent_llm_config = None
        acme_agent_default.save()

        # The editor resends the whole form, the unchanged flag included.
        response = client.patch(
            _detail_url(agent),
            {"name": "renamed", "use_default_llm_config": True},
            format="json",
        )

        assert response.status_code == 200, response.json()
        agent.refresh_from_db()
        assert (agent.name, agent.use_default_llm_config) == ("renamed", True)
