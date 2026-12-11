import pytest
from django.urls import reverse

from tables.import_export.enums import EntityType
from tables.models.audit_filter_preset_models import AuditFilterPreset
from tables.models import TransferJob
from tests.helpers import data_to_json_file
from tests.transfer_job_helpers import export_via_job


@pytest.fixture
def preset(regular_user, default_org):
    return AuditFilterPreset.objects.create(
        org=default_org,
        created_by=regular_user,
        name="my preset",
        filter_body={"query": "status = failed"},
    )


def _envelope(presets: list[dict]) -> dict:
    """Matches the shape ExportService actually produces (the `export.json` of a
    real export archive): {main_entity,
    version, <EntityType>: [...]}, not the bare/`{"presets": [...]}` shape
    - see AUDIT_FILTER_PRESET_IMPORT / AuditFilterPresetViewSet.import_presets."""
    return {
        "main_entity": EntityType.AUDIT_FILTER_PRESET,
        "version": 3,
        EntityType.AUDIT_FILTER_PRESET: presets,
    }


EXPORT_JOBS_URL = "/api/audit-filter-presets/export-jobs/"


@pytest.mark.django_db
class TestAuditFilterPresetExport:
    def test_export_job_archive_holds_the_envelope_with_every_preset(self, auth_client, preset):
        exported = export_via_job(auth_client, EXPORT_JOBS_URL, {"ids": [preset.id]})

        assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
        assert exported.job.main_entity == TransferJob.MainEntity.AUDIT_FILTER_PRESET
        assert exported.job.display_name == "my preset"
        assert exported.envelope["main_entity"] == EntityType.AUDIT_FILTER_PRESET
        assert exported.envelope[EntityType.AUDIT_FILTER_PRESET] == [
            {
                "id": preset.id,
                "name": preset.name,
                "filter_body": preset.filter_body,
                "domain": "sessions",
            }
        ]

    def test_export_of_an_unknown_id_is_refused(self, auth_client, preset):
        response = auth_client.post(EXPORT_JOBS_URL, {"ids": [preset.id, 999999]}, format="json")

        assert response.status_code == 404
        assert response.json()["errors"][0]["code"] == "export_entities_not_found"
        assert not TransferJob.objects.exists()

    def test_a_repeated_id_is_exported_once(self, auth_client, preset):
        exported = export_via_job(auth_client, EXPORT_JOBS_URL, {"ids": [preset.id, preset.id]})

        assert [item["id"] for item in exported.envelope[EntityType.AUDIT_FILTER_PRESET]] == [
            preset.id
        ]


@pytest.mark.django_db
class TestAuditFilterPresetCreateFilterBody:
    def _create(self, auth_client, filter_body):
        url = reverse("auditfilterpreset-list")
        return auth_client.post(
            url, {"name": "preset", "filter_body": filter_body}, format="json"
        )

    def test_ui_state_object_is_accepted(self, auth_client):
        filter_body = {
            "filters": {"op": "and", "children": []},
            "ui_state": {"version": 1, "state": {"mode": "builder", "kinds": ["event"]}},
        }

        response = self._create(auth_client, filter_body)

        assert response.status_code == 201
        assert AuditFilterPreset.objects.get(name="preset").filter_body == filter_body

    @pytest.mark.parametrize(
        "filter_body",
        [{"query": "", "not_a_key": {}}, {"query": "", "ui_state": "open"}],
        ids=["unknown-key", "non-object-ui-state"],
    )
    def test_invalid_body_is_rejected(self, auth_client, filter_body):
        response = self._create(auth_client, filter_body)

        assert response.status_code == 400
        assert not AuditFilterPreset.objects.exists()


@pytest.mark.django_db
class TestAuditFilterPresetImport:
    def _import(self, auth_client, payload, filename="import.json"):
        file = data_to_json_file(payload, filename)
        url = reverse("auditfilterpreset-import-presets")
        return auth_client.post(url, {"file": file}, format="multipart")

    def _entity_summary(self, data: dict) -> dict:
        """The response is the raw `IDMapper.get_detailed_summary()` dict,
        keyed by entity type - same shape as the `summary` GraphViewSet.partial_import
        returns."""
        return data[EntityType.AUDIT_FILTER_PRESET]

    def test_import_single_creates_preset(self, auth_client, regular_user):
        payload = _envelope(
            [{"id": 1, "name": "single preset", "filter_body": {"query": ""}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["total"] == 1
        assert entity_summary["reused"]["count"] == 0
        assert entity_summary["created"]["count"] == 1
        assert entity_summary["created"]["items"][0]["name"] == "single preset"

        created = AuditFilterPreset.objects.get(name="single preset")
        assert created.created_by_id == regular_user.id

    def test_import_ignores_org_and_created_by_from_file(
        self, auth_client, regular_user, default_org
    ):
        payload = _envelope(
            [
                {
                    "id": 1,
                    "name": "spoofed owner",
                    "filter_body": {"query": ""},
                    "org": 999999,
                    "created_by": 999999,
                }
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        created = AuditFilterPreset.objects.get(name="spoofed owner")
        assert created.created_by_id == regular_user.id
        assert created.org_id == default_org.id

    @pytest.fixture
    def colleague(self, django_user_model):
        return django_user_model.objects.create_user(
            email="preset-colleague@example.com", password="StrongPass123!"
        )

    def test_import_same_search_as_own_private_preset_is_reused(
        self, auth_client, preset
    ):
        payload = _envelope(
            [{"id": 1, "name": "other name", "filter_body": {"query": " status = failed "}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 0
        assert entity_summary["reused"]["count"] == 1
        assert entity_summary["reused"]["items"][0]["id"] == preset.id
        assert AuditFilterPreset.objects.count() == 1
        preset.refresh_from_db()
        assert preset.name == "my preset"
        assert preset.filter_body == {"query": "status = failed"}

    def test_import_blank_query_matches_preset_without_query(
        self, auth_client, regular_user, default_org
    ):
        scope = {"children": True}
        existing = AuditFilterPreset.objects.create(
            org=default_org,
            created_by=regular_user,
            name="scope only",
            filter_body={"match_scope": scope},
        )
        payload = _envelope(
            [
                {
                    "id": 1,
                    "name": "scope only",
                    "filter_body": {"query": "  ", "match_scope": scope},
                }
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 0
        assert entity_summary["reused"]["items"][0]["id"] == existing.id

    def test_import_prefers_own_preset_over_older_colleagues_shared_one(
        self, auth_client, regular_user, default_org, colleague
    ):
        AuditFilterPreset.objects.create(
            org=default_org,
            created_by=colleague,
            name="team",
            filter_body={"query": "status = failed"},
            is_shared=True,
        )
        own = AuditFilterPreset.objects.create(
            org=default_org,
            created_by=regular_user,
            name="mine",
            filter_body={"query": "status = failed"},
        )
        payload = _envelope(
            [{"id": 1, "name": "x", "filter_body": {"query": "status = failed"}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["reused"]["items"][0]["id"] == own.id

    def test_import_same_search_as_colleagues_shared_preset_is_reused(
        self, auth_client, default_org, colleague
    ):
        shared = AuditFilterPreset.objects.create(
            org=default_org,
            created_by=colleague,
            name="team preset",
            filter_body={"query": "status = failed"},
            is_shared=True,
        )
        payload = _envelope(
            [{"id": 1, "name": "team preset", "filter_body": {"query": "status = failed"}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 0
        assert entity_summary["reused"]["items"][0]["id"] == shared.id
        assert AuditFilterPreset.objects.count() == 1

    def test_import_same_search_as_colleagues_private_preset_is_created(
        self, auth_client, default_org, colleague, regular_user
    ):
        AuditFilterPreset.objects.create(
            org=default_org,
            created_by=colleague,
            name="secret preset",
            filter_body={"query": "status = failed"},
        )
        payload = _envelope(
            [{"id": 1, "name": "secret preset", "filter_body": {"query": "status = failed"}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 1
        assert entity_summary["reused"]["count"] == 0
        assert AuditFilterPreset.objects.filter(created_by=regular_user).count() == 1

    def test_import_same_search_from_another_org_is_created(
        self, auth_client, django_user_model
    ):
        from rbac.models import Organization

        other_org = Organization.objects.create(name="Other org for preset reuse")
        AuditFilterPreset.objects.create(
            org=other_org,
            created_by=django_user_model.objects.create_user(
                email="preset-other-org@example.com", password="StrongPass123!"
            ),
            name="foreign",
            filter_body={"query": "status = failed"},
            is_shared=True,
        )
        payload = _envelope(
            [{"id": 1, "name": "foreign", "filter_body": {"query": "status = failed"}}]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        assert self._entity_summary(response.json())["created"]["count"] == 1
        assert AuditFilterPreset.objects.count() == 2

    def test_import_same_filters_with_other_ui_state_and_name_is_reused(
        self, auth_client, regular_user, default_org
    ):
        filters = {"op": "and", "children": []}
        existing = AuditFilterPreset.objects.create(
            org=default_org,
            created_by=regular_user,
            name="builder preset",
            filter_body={
                "filters": filters,
                "ui_state": {"version": 1, "state": {"mode": "builder"}},
            },
        )
        payload = _envelope(
            [
                {
                    "id": 1,
                    "name": "renamed",
                    "filter_body": {
                        "filters": filters,
                        "size": 50,
                        "ui_state": {"version": 1, "state": {"mode": "other"}},
                    },
                }
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 0
        assert entity_summary["reused"]["items"][0]["id"] == existing.id

    def test_import_different_match_scope_is_created(
        self, auth_client, regular_user, default_org
    ):
        AuditFilterPreset.objects.create(
            org=default_org,
            created_by=regular_user,
            name="scoped",
            filter_body={"query": "x", "match_scope": {"children": True}},
        )
        payload = _envelope(
            [
                {
                    "id": 1,
                    "name": "scoped",
                    "filter_body": {"query": "x", "match_scope": {"children": False}},
                }
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 1
        assert entity_summary["reused"]["count"] == 0
        assert entity_summary["created"]["items"][0]["name"] == "scoped (2)"

    def test_import_two_identical_presets_in_one_file_creates_one(self, auth_client):
        payload = _envelope(
            [
                {"id": 1, "name": "twin", "filter_body": {"query": "a"}},
                {"id": 2, "name": "twin copy", "filter_body": {"query": "a"}},
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 200
        entity_summary = self._entity_summary(response.json())
        assert entity_summary["created"]["count"] == 1
        assert entity_summary["reused"]["count"] == 1
        assert AuditFilterPreset.objects.count() == 1

    def test_import_malformed_entry_matching_existing_search_400s(
        self, auth_client, preset
    ):
        payload = _envelope(
            [
                {
                    "id": 1,
                    "name": "bad",
                    "filter_body": {"query": "status = failed", "not_a_key": 1},
                }
            ]
        )
        response = self._import(auth_client, payload)

        assert response.status_code == 400

    def test_import_wrong_main_entity_400s(self, auth_client):
        payload = {
            "main_entity": EntityType.LABEL,
            EntityType.LABEL: [],
        }
        response = self._import(auth_client, payload)
        assert response.status_code == 400

    def test_deleting_the_owner_deletes_their_presets(self, preset, regular_user):
        regular_user.delete()

        assert not AuditFilterPreset.objects.filter(pk=preset.pk).exists()
