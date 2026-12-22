"""A copy of a flow keeps of its Flow files only what the copier holds.

Each row keeps the actions the copier holds on its file, or on the folder and everything
inside it. Every row is kept, also one left with no action: a row that ticks nothing closes
its file to the folder row above it, so dropping it would open the file. The nodes' picks
follow the rows. The copy's response warns about what was lowered: it names the files and
folders the copier can view, and never names or counts the ones they cannot.

The source flow: `reports/` with View + Edit, `reports/draft.csv` with nothing ticked,
`inbox/` with Edit, and `salaries.csv`, which the copier's own rule hides, with View. The
copier may view every other file and edit none.
"""

import json

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission
from tables.models import StorageFile
from tables.models.graph_models import PythonNode
from tests.api_tests.test_flow_file_picks import _python_node
from tests.api_tests.test_flow_files_save import (  # noqa: F401  -- fixtures
    _row,
    _saver_client,
    _stored,
    flow,
    reports,
)
from tests.entity_permission_fixtures import give_rule, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, UPDATE = Permission.READ, Permission.UPDATE


@pytest.fixture
def copier(django_user_model, acme):
    """A client of a member who may view every file but edit none, and their role."""
    return _saver_client(django_user_model, acme, READ)


@pytest.fixture
def inbox(acme):
    return store(acme, "inbox/")[0]


@pytest.fixture
def source_flow(acme, flow, reports, inbox, copier):
    """The flow's rows, and a Python node that picked `reports/` and `inbox/`."""
    _, role = copier
    salaries, draft = store(acme, "salaries.csv", "reports/draft.csv")
    give_rule(role, salaries, 0)
    _row(flow, salaries, READ)
    _row(flow, draft, 0)
    node = _python_node(flow)
    node.graph_storage_file_permissions.add(
        _row(flow, reports, READ | UPDATE), _row(flow, inbox, UPDATE)
    )
    return flow


def _copy(client, flow):
    response = client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")
    assert response.status_code == status.HTTP_201_CREATED, response.content
    return response


def _warnings_without_the_copys_name(response):
    body = response.json()
    return json.dumps(body["warnings"]).replace(body["name"], "<the copy>")


@pytest.mark.django_db
def test_a_copy_keeps_every_row_with_the_actions_the_copier_holds_and_warns_only_about_what_they_can_view(
    acme, copier, source_flow, reports, inbox
):
    client, role = copier
    draft, salaries = (
        StorageFile.objects.get(org=acme, path=path) for path in ("reports/draft.csv", "salaries.csv")
    )

    response = _copy(client, source_flow)

    # "draft.csv" stays closed in the copy; "inbox/" and "salaries.csv" close too.
    assert _stored(response.data["id"]) == {
        reports.pk: int(READ),
        draft.pk: 0,
        inbox.pk: 0,
        salaries.pk: 0,
    }
    assert "inbox" in json.dumps(response.json()["warnings"])
    assert "salaries" not in response.content.decode()

    # A second file the copier cannot view changes nothing the copy's response says: it
    # never tells how many such files were dropped.
    (payroll,) = store(acme, "payroll.csv")
    give_rule(role, payroll, 0)
    _row(source_flow, payroll, READ)

    second = _copy(client, source_flow)

    assert "payroll" not in second.content.decode()
    assert _warnings_without_the_copys_name(second) == _warnings_without_the_copys_name(
        response
    )


@pytest.mark.django_db
def test_picks_in_a_copy_follow_the_rows(copier, source_flow, reports, inbox):
    client, _ = copier

    response = _copy(client, source_flow)

    copied_node = PythonNode.objects.get(graph_id=response.data["id"])
    assert set(
        copied_node.graph_storage_file_permissions.values_list("graph_id", "storage_file_id")
    ) == {(response.data["id"], reports.pk), (response.data["id"], inbox.pk)}
