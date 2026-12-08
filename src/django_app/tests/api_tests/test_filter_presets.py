"""Tool and flow filter presets: stored per author, private to the author and the org,
unique name per author, and a validated filter_body shape.

Both endpoints share one shape, so every test runs against each.
"""

import pytest
from django.urls import reverse

from rbac.models import OrganizationUser
from tables.models.flow_filter_preset_models import FlowFilterPreset
from tables.models.tool_filter_preset_models import ToolFilterPreset
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr, error_codes, error_text


PRESET_CONFIGS = {
    "tool": {
        "model": ToolFilterPreset,
        "list_url": "toolfilterpreset-list",
        "detail_url": "toolfilterpreset-detail",
        "valid_body": {"showFavoriteOnly": True, "sortOrder": "name"},
        "valid_body_alt": {"unusedOnly": True},
    },
    "flow": {
        "model": FlowFilterPreset,
        "list_url": "flowfilterpreset-list",
        "detail_url": "flowfilterpreset-detail",
        "valid_body": {"sortOrder": "name", "includedLabelIds": [1, 2]},
        "valid_body_alt": {"includedFlowIds": [10]},
    },
}


def _client_in_org(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _items(response):
    body = response.json()
    return body["results"] if isinstance(body, dict) and "results" in body else body


@pytest.fixture
def colleague_acme(db, django_user_model, acme, role_org_admin):
    """A second user in Acme - same org, different person."""
    user = django_user_model.objects.create_user(
        email="colleague-filter-preset@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_org_admin)
    return user


@pytest.fixture
def admin_beta(db, django_user_model, beta, role_org_admin):
    """An admin in Beta org."""
    user = django_user_model.objects.create_user(
        email="admin-beta-filter-preset@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    return user


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    return _client_in_org(client_as, admin_acme, acme)


@pytest.fixture
def colleague_client(client_as, colleague_acme, acme):
    return _client_in_org(client_as, colleague_acme, acme)


@pytest.fixture
def beta_client(client_as, admin_beta, beta):
    return _client_in_org(client_as, admin_beta, beta)


def _create(client, cfg, name, body_key="valid_body"):
    response = client.post(
        reverse(cfg["list_url"]), {"name": name, "filter_body": cfg[body_key]}, format="json"
    )
    assert response.status_code == 201, response.json()
    return response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("preset_type", ["tool", "flow"])
def test_preset_is_stored_for_its_author_and_org_then_patched_and_deleted(
    acme_client, admin_acme, acme, preset_type
):
    cfg = PRESET_CONFIGS[preset_type]
    created = _create(acme_client, cfg, "My preset")

    row = cfg["model"].objects.get(pk=created["id"])
    assert (row.org_id, row.created_by_id, row.name, row.filter_body) == (
        acme.id,
        admin_acme.id,
        "My preset",
        cfg["valid_body"],
    )

    detail_url = reverse(cfg["detail_url"], kwargs={"pk": created["id"]})
    patched = acme_client.patch(detail_url, {"name": "Patched"}, format="json")
    assert patched.status_code == 200
    assert patched.json()["name"] == "Patched"
    assert patched.json()["filter_body"] == cfg["valid_body"]

    assert acme_client.delete(detail_url).status_code == 204
    assert not cfg["model"].objects.filter(pk=created["id"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("preset_type", ["tool", "flow"])
@pytest.mark.parametrize("other_client", ["colleague_client", "beta_client"])
def test_list_shows_no_presets_of_another_author_or_org(
    request, acme_client, preset_type, other_client
):
    cfg = PRESET_CONFIGS[preset_type]
    _create(acme_client, cfg, "Private")

    response = request.getfixturevalue(other_client).get(reverse(cfg["list_url"]))

    assert response.status_code == 200
    assert _items(response) == []


@pytest.mark.django_db
@pytest.mark.parametrize("preset_type", ["tool", "flow"])
@pytest.mark.parametrize("other_client", ["colleague_client", "beta_client"])
@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_detail_of_another_authors_or_orgs_preset_is_404_and_untouched(
    request, acme_client, preset_type, other_client, method
):
    cfg = PRESET_CONFIGS[preset_type]
    created = _create(acme_client, cfg, "Mine")
    url = reverse(cfg["detail_url"], kwargs={"pk": created["id"]})

    response = getattr(request.getfixturevalue(other_client), method)(
        url, {"name": "Hijacked"}, format="json"
    )

    assert response.status_code == 404
    assert cfg["model"].objects.get(pk=created["id"]).name == "Mine"


@pytest.mark.django_db
@pytest.mark.parametrize("preset_type", ["tool", "flow"])
def test_author_cannot_reuse_own_preset_name(acme_client, preset_type):
    cfg = PRESET_CONFIGS[preset_type]
    alpha = _create(acme_client, cfg, "Alpha")
    _create(acme_client, cfg, "Beta", body_key="valid_body_alt")

    duplicate = acme_client.post(
        reverse(cfg["list_url"]),
        {"name": "Alpha", "filter_body": cfg["valid_body_alt"]},
        format="json",
    )
    assert duplicate.status_code == 400
    assert list(details_by_attr(duplicate.json())) == ["name"]

    alpha_url = reverse(cfg["detail_url"], kwargs={"pk": alpha["id"]})
    assert acme_client.patch(alpha_url, {"name": "Beta"}, format="json").status_code == 400
    # Saving a preset under its own current name is not a clash with itself.
    assert acme_client.patch(alpha_url, {"name": "Alpha"}, format="json").status_code == 200
    assert cfg["model"].objects.filter(name="Alpha").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("preset_type", ["tool", "flow"])
@pytest.mark.parametrize("other_client", ["colleague_client", "beta_client"])
def test_same_name_is_allowed_for_another_author_or_org(
    request, acme_client, preset_type, other_client
):
    cfg = PRESET_CONFIGS[preset_type]
    _create(acme_client, cfg, "Shared name")

    response = request.getfixturevalue(other_client).post(
        reverse(cfg["list_url"]),
        {"name": "Shared name", "filter_body": cfg["valid_body"]},
        format="json",
    )

    assert response.status_code == 201
    assert cfg["model"].objects.filter(name="Shared name").count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("preset_type", "filter_body", "offending_key"),
    [
        ("tool", {"bogusKey": True}, "bogusKey"),
        ("tool", {"showFavoriteOnly": "yes"}, "showFavoriteOnly"),
        ("tool", [1, 2, 3], None),
        ("flow", {"sortOrder": 123}, "sortOrder"),
        ("flow", {"showFavoriteOnly": True}, "showFavoriteOnly"),
        ("flow", "not a dict", None),
    ],
)
def test_malformed_filter_body_is_refused(acme_client, preset_type, filter_body, offending_key):
    cfg = PRESET_CONFIGS[preset_type]

    response = acme_client.post(
        reverse(cfg["list_url"]), {"name": "Bad", "filter_body": filter_body}, format="json"
    )

    assert response.status_code == 400
    if offending_key:
        assert offending_key in error_text(response.json())
    assert not cfg["model"].objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("preset_type", "filter_body"),
    [
        (
            "tool",
            {
                "showFavoriteOnly": True,
                "showNotFavoriteOnly": False,
                "sourceBuiltIn": True,
                "sourceCustom": False,
                "usageBuckets": [1, 2],
                "unusedOnly": False,
                "sortOrder": "name",
                "includedToolIds": None,
                "includedLabelIds": [1],
                "customConditions": None,
            },
        ),
        (
            "flow",
            {
                "sortOrder": "updated_at",
                "includedFlowIds": None,
                "includedLabelIds": [3],
                "customConditions": [{"field": "name", "op": "eq", "value": "test"}],
            },
        ),
    ],
)
def test_every_known_filter_key_is_stored(acme_client, preset_type, filter_body):
    cfg = PRESET_CONFIGS[preset_type]

    created = acme_client.post(
        reverse(cfg["list_url"]), {"name": "Full", "filter_body": filter_body}, format="json"
    )

    assert created.status_code == 201
    assert cfg["model"].objects.get(pk=created.json()["id"]).filter_body == filter_body


@pytest.mark.parametrize(
    "url", ["/api/tool-filter-presets/", "/api/flow-filter-presets/", "/api/audit-filter-presets/"]
)
@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.django_db
def test_the_system_api_key_is_refused_on_every_filter_preset_endpoint(
    api_client, env_api_key, acme, url, method
):
    raw_key, _key = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = getattr(api_client, method)(url, {"name": "Mine", "filter_body": {}}, format="json")

    assert response.status_code == 403, response.content
    assert error_codes(response.json()) == ["permission_denied"]
