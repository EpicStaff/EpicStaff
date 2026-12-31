"""Importing a file whose configs or surfaces hold an `epicstaff_secret(<name>)` marker needs
secrets:USE, on every way in: the synchronous import, a paste and an import job's upload.

The file is refused before anything is written, whether or not the secret exists and
whether the import would create the entity holding the marker or reuse it. An importer
who holds Use on other secrets passes that check; a config the import creates is then
refused for each secret its markers name that this importer may not use.

What an allowed import does with the names is tested in `test_secret_marker_import.py`.
"""

import json
import zipfile

import pytest

from import_export.archive import ENVELOPE_MEMBER
from import_export.enums import EntityType
from import_export.services.import_export_service import check_job_archive
from tables.exceptions import CodeWithSecretsRequiresSecretsUsePermissionError
from ai_models.models import LLMConfig
from rbac.models import OrganizationUser
from rbac.models.enums import Permission
from tables.models import Graph, Secret
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import assert_use_denied, give_rule
from tests.import_export_tests.secret_marker_sites import (  # noqa: F401  -- fixtures
    HEADERS,
    LLM_CONNECTION_SITE,
    LLM_HEADERS_SITE,
    SECRETS_READ_CREATE,
    SECRETS_USE,
    TOOL_SETTINGS,
    agent_node,
    copied_nodes_file,
    create_secret,
    import_flow,
    marker_importer,
    paste_nodes,
    row_counts,
    site,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

REFUSAL_CODE = "code_with_secrets_requires_secrets_use_permission"
REFUSAL_DETAIL = (
    "This file uses secrets. Importing it requires the Use permission on secrets."
)


def _assert_refused(response) -> None:
    assert response.status_code == 403, response.content
    [error] = response.data["errors"]
    assert (error["code"], error["detail"]) == (REFUSAL_CODE, REFUSAL_DETAIL)


def test_importing_a_marker_without_use_is_refused_and_writes_nothing(
    site, marker_importer, beta
):
    export_data = site.file(beta)
    client = marker_importer(SECRETS_READ_CREATE)
    before = row_counts()

    response = import_flow(client, export_data)

    _assert_refused(response)
    assert row_counts() == before


def test_importing_a_marker_of_a_reused_config_without_use_is_refused_and_writes_nothing(
    marker_importer, acme
):
    """The organization already has the config and the secret: naming it still needs USE."""
    create_secret(acme)
    export_data = LLM_HEADERS_SITE.file(acme)
    client = marker_importer(SECRETS_READ_CREATE)
    before = row_counts()

    response = import_flow(client, export_data)

    _assert_refused(response)
    assert row_counts() == before


@pytest.mark.parametrize(
    "marked",
    [
        pytest.param({"inline_settings": TOOL_SETTINGS}, id="in-the-pasted-node"),
        pytest.param({"llm_headers": HEADERS}, id="in-a-dependency"),
    ],
)
def test_pasting_a_marker_without_use_is_refused_and_writes_nothing(
    marker_importer, acme, beta, marked
):
    export_data = copied_nodes_file(agent_node(beta, **marked))
    target = Graph.objects.create(name="Paste target", org=acme)
    client = marker_importer(SECRETS_READ_CREATE)
    before = row_counts()

    response = paste_nodes(client, target, export_data)

    _assert_refused(response)
    assert row_counts() == before


def test_an_import_job_with_a_marker_is_refused_at_upload_without_use(
    site, marker_importer, acme, beta, tmp_path
):
    archive_path = tmp_path / "import.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(ENVELOPE_MEMBER, json.dumps(site.file(beta)))

    with pytest.raises(CodeWithSecretsRequiresSecretsUsePermissionError) as refusal:
        check_job_archive(
            str(archive_path),
            main_entity=EntityType.GRAPH,
            user=marker_importer(SECRETS_READ_CREATE).user,
            org_id=acme.id,
        )

    assert str(refusal.value.detail) == REFUSAL_DETAIL


def test_a_config_marker_naming_a_hidden_secret_is_refused_like_an_absent_one(
    marker_importer, acme, beta
):
    secret = create_secret(acme)
    client = marker_importer(SECRETS_USE)
    give_rule(OrganizationUser.objects.get(user=client.user).role, secret, 0)
    export_data = LLM_CONNECTION_SITE.file(beta)

    hidden = import_flow(client, export_data)
    Secret.objects.filter(pk=secret.pk).update(name="ANOTHER_NAME")
    absent = import_flow(client, export_data)

    assert hidden.status_code == 400, hidden.content
    assert hidden.content == absent.content
    assert not LLMConfig.objects.filter(org=acme).exists()


def test_a_config_marker_naming_a_secret_in_view_without_use_is_refused_naming_it(
    marker_importer, acme, beta
):
    secret = create_secret(acme)
    client = marker_importer(SECRETS_USE)
    give_rule(OrganizationUser.objects.get(user=client.user).role, secret, Permission.READ)

    response = import_flow(client, LLM_CONNECTION_SITE.file(beta))

    assert_use_denied(response, secret)
    assert not LLMConfig.objects.filter(org=acme).exists()
