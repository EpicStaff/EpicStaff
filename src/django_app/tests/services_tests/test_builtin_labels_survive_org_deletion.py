"""Deleting an organization removes its own Tool labels, never the built-in ones it sees."""

import pytest

from rbac.governance.organizations import OrganizationManagementService
from rbac.models import Organization
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tools.models import PythonCodeTool


@pytest.fixture(autouse=True)
def _no_storage_calls(mocker):
    # Object storage is an external boundary; the deletion lists and removes the org's prefix there.
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = []
    mocker.patch("tables.services.organization_deletion.get_storage_backend", return_value=backend)
    mocker.patch("rbac.governance.organizations.org_storage_provisioning_service.deprovision_for_organization")


@pytest.fixture
def actor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="builtin-labels-org-delete@example.com", password="StrongPass123!", is_superadmin=True
    )


@pytest.mark.django_db
def test_deleting_an_org_keeps_built_in_labels_and_their_links_to_built_in_tools(actor):
    doomed = Organization.objects.create(name="Doomed Labels Org")
    Organization.objects.create(name="Surviving Labels Org")
    storage = Label.objects.create(name="Storage", org=None, scope=Label.Scope.TOOL)
    write = Label.objects.create(name="Write", parent=storage, org=None, scope=Label.Scope.TOOL)
    doomed_label = Label.objects.create(name="Doomed", org=doomed, scope=Label.Scope.TOOL)
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    tool = PythonCodeTool.objects.create(
        name="File Create Tool", description="", python_code=code, org=None, built_in=True
    )
    tool.labels.set([write, doomed_label])

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=doomed.pk, verification_phrase=f"delete-{doomed.name}"
    )

    assert not Organization.objects.filter(pk=doomed.pk).exists()
    assert set(Label._base_manager.filter(org__isnull=True).values_list("id", flat=True)) == {storage.id, write.id}
    assert set(tool.labels.values_list("id", flat=True)) == {write.id}
