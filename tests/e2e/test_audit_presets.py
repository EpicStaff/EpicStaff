"""Audit filter presets: private by default, shareable, gated on the audit read right; export and import.

Contract (src/django_app/tables/views/model_view_sets.py `AuditFilterPresetViewSet`,
models/audit_filter_preset_models.py, views/audit_token_views.py, import_export/strategies/audit_filter_preset.py):
- `/api/audit-filter-presets/` is gated on `audit:read` (`?domain=sessions`, the default) or
  `user_audit:read` (`?domain=user_actions`); every action, create, edit, delete, copy, export and
  import included, needs that read right and nothing else. Without it: 403. Another domain value: 400;
- a preset is private to its author until the author shares it (`is_shared: true`). A colleague's
  private preset is a 404 on detail and absent from the list; a shared one is listed with
  `is_owner: false` and can be read and copied, but only its author may edit or delete it (404
  for anyone else). Sharing is one way: un-sharing is a 400. A name is unique per author and domain
  (400), two authors may use the same name;
- `POST /api/audit/token/` mints the token the auditor takes: it carries the actions the caller
  holds per audit domain (`AUDIT` / `USER_AUDIT`: `read`, `export`) and is refused (403) when the
  caller holds none. The auditor then needs `read` to search and `export` to export (403 otherwise);
- a preset exports through the common export job (needs only the read right) and imports back: a
  preset with the same search among the importer's own or any shared one is reused, otherwise a
  private preset of the importer is created.
The tests that call the auditor carry the `audit` marker and are skipped unless the stack runs it
(`run_e2e.py --with-audit`); the rest need only Django.
"""

import base64
import json

import pytest

from helpers.api import BASE_URL, ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.redaction import register_secret
from helpers.transfer_flows import counts, import_file, run_export

PRESETS = "/api/audit-filter-presets/"
PRESET_TYPE = "AuditFilterPreset"
SEARCH_BODY = {"filters": {"field": "session_id", "op": "equals", "value": 1}}
SEARCH_PATH = "/auditor/api/audit/sessions/search"
EXPORT_PATH = "/auditor/api/audit/sessions/export"
SEARCH_REQUEST = {"filters": SEARCH_BODY["filters"], "size": 1}


def new_preset_body(**overrides: object) -> dict:
    return {"name": f"e2e-preset-{unique_suffix()}", "filter_body": SEARCH_BODY, **overrides}


def create_preset(client: ApiClient, **overrides: object) -> dict:
    return client.post(PRESETS, json=new_preset_body(**overrides), expect=201).json()


def listed_ids(client: ApiClient, **params: object) -> set[int]:
    return {preset["id"] for preset in page_results(client.get(PRESETS, params=params).json())}


def token_claims(token: str) -> dict:
    """The payload of the audit token (a JWT), read without verifying it: the auditor verifies."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def audit_token_client(client: ApiClient) -> ApiClient:
    token = register_secret(client.post("/api/audit/token/", expect=200).json()["token"])
    return ApiClient(BASE_URL, {"Authorization": f"Bearer {token}"}, "audit-token")


# Own and shared presets


def test_a_new_preset_is_private_and_invisible_to_a_colleague(
    audit_reader_client: ApiClient, audit_peer_client: ApiClient
) -> None:
    preset = create_preset(audit_reader_client)

    assert preset["is_shared"] is False
    assert preset["is_owner"] is True
    assert preset["filter_body"] == SEARCH_BODY
    assert preset["id"] in listed_ids(audit_reader_client)
    assert preset["id"] not in listed_ids(audit_peer_client)
    audit_peer_client.get(f"{PRESETS}{preset['id']}/", expect=404)


def test_a_shared_preset_is_visible_to_colleagues_but_only_its_author_changes_it(
    audit_reader_client: ApiClient, audit_peer_client: ApiClient
) -> None:
    preset = create_preset(audit_reader_client)
    audit_reader_client.patch(f"{PRESETS}{preset['id']}/", json={"is_shared": True})

    seen = audit_peer_client.get(f"{PRESETS}{preset['id']}/").json()
    assert seen["is_shared"] is True
    assert seen["is_owner"] is False
    assert seen["name"] == preset["name"]
    assert seen["created_by_name"] == preset["created_by_name"]
    assert preset["id"] in listed_ids(audit_peer_client)
    audit_peer_client.patch(f"{PRESETS}{preset['id']}/", json={"name": "taken over"}, expect=404)
    audit_peer_client.delete(f"{PRESETS}{preset['id']}/", expect=404)
    assert audit_reader_client.get(f"{PRESETS}{preset['id']}/").json()["name"] == preset["name"]
    # Sharing is one way.
    audit_reader_client.patch(f"{PRESETS}{preset['id']}/", json={"is_shared": False}, expect=400)
    # A colleague copies it into a preset of their own, which stays private.
    copied = audit_peer_client.post(f"{PRESETS}{preset['id']}/copy/", json={}, expect=201).json()
    assert copied["is_owner"] is True and copied["is_shared"] is False
    assert copied["id"] not in listed_ids(audit_reader_client)


def test_a_name_is_unique_per_author_but_two_authors_may_share_it(
    audit_reader_client: ApiClient, audit_peer_client: ApiClient
) -> None:
    name = f"e2e-preset-twin-{unique_suffix()}"
    create_preset(audit_reader_client, name=name)

    audit_reader_client.post(PRESETS, json=new_preset_body(name=name), expect=400)
    create_preset(audit_peer_client, name=name)


def test_the_author_deletes_their_own_preset(audit_reader_client: ApiClient) -> None:
    preset = create_preset(audit_reader_client)

    audit_reader_client.delete(f"{PRESETS}{preset['id']}/", expect=204)

    audit_reader_client.get(f"{PRESETS}{preset['id']}/", expect=404)
    assert preset["id"] not in listed_ids(audit_reader_client)


def test_presets_need_the_audit_read_right_of_their_domain(
    audit_reader_client: ApiClient, no_audit_client: ApiClient
) -> None:
    no_audit_client.get(PRESETS, expect=403)
    no_audit_client.post(PRESETS, json=new_preset_body(), expect=403)
    # The reader holds audit (sessions) but not user_audit: the other domain is its own gate.
    audit_reader_client.get(PRESETS, params={"domain": "user_actions"}, expect=403)
    audit_reader_client.get(PRESETS, params={"domain": "unknown"}, expect=400)


# Export and import


def test_a_preset_exports_with_the_read_right_and_imports_back(
    audit_reader_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    preset = create_preset(audit_reader_client)

    run = run_export(audit_reader_client, f"{PRESETS}export-jobs/?domain=sessions", {"ids": [preset["id"]]})

    assert run.envelope["main_entity"] == PRESET_TYPE
    assert [entry["name"] for entry in run.envelope[PRESET_TYPE]] == [preset["name"]]
    # The same search among the importer's own presets is reused.
    same_org = import_file(audit_reader_client, f"{PRESETS}import/", run.archive).json()
    assert counts(same_org, PRESET_TYPE) == (0, 1)
    # Another organization has no such preset: the importer gets a private one.
    other_org = import_file(other_org_superadmin_client, f"{PRESETS}import/", run.archive).json()
    assert counts(other_org, PRESET_TYPE) == (1, 0)
    [created] = other_org[PRESET_TYPE]["created"]["items"]
    imported = other_org_superadmin_client.get(f"{PRESETS}{created['id']}/").json()
    assert imported["is_shared"] is False
    assert imported["is_owner"] is True
    assert imported["filter_body"] == SEARCH_BODY


# The audit token and the auditor


@pytest.mark.audit
def test_the_audit_token_carries_the_actions_the_caller_holds(
    audit_enabled: None,
    audit_reader_client: ApiClient,
    audit_exporter_client: ApiClient,
    no_audit_client: ApiClient,
) -> None:
    reader = token_claims(audit_reader_client.post("/api/audit/token/", expect=200).json()["token"])
    exporter = token_claims(audit_exporter_client.post("/api/audit/token/", expect=200).json()["token"])

    assert reader["AUDIT"] == ["read"]
    assert reader["USER_AUDIT"] == []
    assert exporter["AUDIT"] == ["read", "export"]
    no_audit_client.post("/api/audit/token/", expect=403)


@pytest.mark.audit
def test_searching_needs_read_and_exporting_needs_export(
    audit_enabled: None, audit_reader_client: ApiClient, audit_exporter_client: ApiClient
) -> None:
    reader = audit_token_client(audit_reader_client)
    exporter = audit_token_client(audit_exporter_client)
    try:
        reader.post(SEARCH_PATH, json=SEARCH_REQUEST, expect=200)
        reader.post(EXPORT_PATH, json={"format": "json", "filters": SEARCH_BODY["filters"]}, expect=403)

        exporter.post(SEARCH_PATH, json=SEARCH_REQUEST, expect=200)
        exporter.post(
            EXPORT_PATH, json={"format": "json", "filters": SEARCH_BODY["filters"]}, expect=(200, 201, 202)
        )
    finally:
        reader.close()
        exporter.close()
