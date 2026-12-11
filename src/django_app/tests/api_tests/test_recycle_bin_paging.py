"""GET /api/<resource>/recycle-bin/: limit/offset pages, search, ordering and the contents filter.

Filtering, sorting and counting happen before the page is cut, and only the active
org's rows are ever counted or listed.
"""

from datetime import timedelta

import pytest
from django.db.models import Model
from django.utils import timezone

from agents.models import AgentDefinition, Surface
from rbac.models import Organization
from tables.models import Graph, KeyValueTable, KeyValueTableEntry, TaskNode
from tables.services.recycle_bin.presentation import bin_presentations
from tests.api_tests.recycle_bin_cases import AGENTS_URL, CASES, FLOWS_URL, KEY_VALUE_TABLES_URL, BinCase
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("retention_seven_days")]

# Search and contents differ per bin (name field, content sources); ordering is shared code.
FLOW_CASE = next(case for case in CASES if case.key == "flow")


def _page(client, url: str, **params) -> dict:
    response = client.get(f"{url}recycle-bin/", params)
    assert response.status_code == 200, response.content
    return response.json()


def _ids(page: dict) -> list[int]:
    return [entry["id"] for entry in page["results"]]


def _binned(case: BinCase, org: Organization, names: list[str]) -> list[Model]:
    """Bin one row per name, an hour apart: the first name was deleted first."""
    rows = []
    for name in names:
        row = case.make(org, name)
        row.delete()
        rows.append(row)
    now = timezone.now()
    for hours_ago, row in enumerate(reversed(rows)):
        case.model.all_objects.filter(pk=row.pk).update(soft_deleted_at=now - timedelta(hours=hours_ago))
    return rows


@pytest.mark.parametrize("case", CASES, ids=[case.key for case in CASES])
class TestEveryBinPages:
    def test_search_is_a_trimmed_case_insensitive_part_of_the_name(self, case, acme_admin_client, acme):
        report, upper_report, _other = _binned(
            case, acme, [f"alpha-report-{case.key}", f"beta-REPORT-{case.key}", f"gamma-{case.key}"]
        )

        page = _page(acme_admin_client, case.url, search="  Report ")

        assert page["count"] == 2
        assert _ids(page) == [upper_report.pk, report.pk]


def test_paging_never_counts_or_lists_another_orgs_rows(acme_admin_client, acme, beta):
    ours = _binned(FLOW_CASE, acme, [f"Shared word ours {index}" for index in range(2)])
    theirs = _binned(FLOW_CASE, beta, [f"Shared word theirs {index}" for index in range(3)])
    their_ids = {row.pk for row in theirs}

    pages = [
        _page(acme_admin_client, FLOW_CASE.url, limit=1, offset=offset, search="shared word") for offset in range(5)
    ]

    assert {page["count"] for page in pages} == {2}
    listed = [pk for page in pages for pk in _ids(page)]
    assert listed == [row.pk for row in reversed(ours)]
    assert not their_ids & set(listed)
    assert _page(acme_admin_client, FLOW_CASE.url, contents="none", search="theirs")["count"] == 0


@pytest.mark.parametrize(
    "ordering, oldest_first",
    [
        ("deleted_at", True),
        # Days left: the oldest deletion has the fewest left.
        ("days_left", True),
        ("not-an-ordering", False),
    ],
)
def test_ordering(acme_admin_client, acme, ordering, oldest_first):
    rows = _binned(FLOW_CASE, acme, [f"Sorted {index}" for index in range(3)])
    oldest_to_newest = [row.pk for row in rows]

    page = _page(acme_admin_client, FLOW_CASE.url, ordering=ordering)

    assert _ids(page) == (oldest_to_newest if oldest_first else oldest_to_newest[::-1])


def test_rows_deleted_at_the_same_time_page_in_id_order(acme_admin_client, acme):
    rows = _binned(FLOW_CASE, acme, [f"Tied {index}" for index in range(3)])
    FLOW_CASE.model.all_objects.filter(pk__in=[row.pk for row in rows]).update(soft_deleted_at=timezone.now())
    ids = sorted(row.pk for row in rows)

    pages = [
        _ids(_page(acme_admin_client, FLOW_CASE.url, ordering="days_left", limit=1, offset=offset))
        for offset in range(3)
    ]

    assert pages == [[pk] for pk in ids]


def _flow_with_tasks(org: Organization, name: str, tasks: int) -> Graph:
    graph = Graph.objects.create(org=org, name=name)
    TaskNode.objects.bulk_create([TaskNode(graph=graph, node_name=f"{name} task {index}") for index in range(tasks)])
    graph.delete()
    return graph


@pytest.mark.parametrize("case", CASES, ids=[case.key for case in CASES])
def test_the_contents_filter_matches_contents_total(case, acme_admin_client, acme):
    if not bin_presentations()[case.key].content_sources:
        pytest.skip(f"A {case.key} has nothing inside: its restore brings back only itself")
    assert case.add_contents is not None, f"{case.key} has contents: give its BinCase add_contents"
    full = case.make(acme, f"Full {case.key}")
    case.add_contents(full)
    empty = case.make(acme, f"Empty {case.key}")
    for row in (full, empty):
        response = acme_admin_client.delete(f"{case.url}{row.pk}/")
        assert response.status_code == case.delete_status, response.content

    listed = _page(acme_admin_client, case.url)["results"]
    some = _ids(_page(acme_admin_client, case.url, contents="some"))
    none = _ids(_page(acme_admin_client, case.url, contents="none"))

    assert some == [entry["id"] for entry in listed if entry["contents_total"] > 0]
    assert none == [entry["id"] for entry in listed if entry["contents_total"] == 0]
    # Each side holds a row, so the parity above can't pass on two empty lists.
    assert (some, none) == ([full.pk], [empty.pk])


class TestContentsFilter:
    def test_counts_only_what_the_restore_brings_back(self, acme_admin_client, acme):
        agent = AgentDefinition.objects.create(org=acme, name="Owner", instruction_list=[])
        Surface.objects.create(org=acme, name="Deleted before", owner_agent=agent).delete()
        acme_admin_client.delete(f"{AGENTS_URL}{agent.pk}/")
        with_surface = AgentDefinition.objects.create(org=acme, name="With surface", instruction_list=[])
        Surface.objects.create(org=acme, name="Comes back", owner_agent=with_surface)
        acme_admin_client.delete(f"{AGENTS_URL}{with_surface.pk}/")

        assert _ids(_page(acme_admin_client, AGENTS_URL, contents="some")) == [with_surface.pk]
        assert _ids(_page(acme_admin_client, AGENTS_URL, contents="none")) == [agent.pk]

    def test_a_table_counts_its_keys_without_naming_them(self, acme_admin_client, acme):
        table = KeyValueTable.objects.create(org=acme, name="Keys")
        KeyValueTableEntry.objects.create(table=table, key="private", value="x")
        acme_admin_client.delete(f"{KEY_VALUE_TABLES_URL}{table.pk}/")

        entry = _page(acme_admin_client, KEY_VALUE_TABLES_URL, contents="some")["results"][0]

        assert (entry["id"], entry["contents"], entry["contents_total"]) == (table.pk, [], 1)

    def test_pages_the_filtered_rows(self, acme_admin_client, acme):
        flows = [_flow_with_tasks(acme, f"Full {index}", tasks=1) for index in range(3)]
        _flow_with_tasks(acme, "Empty", tasks=0)

        first = _page(acme_admin_client, FLOWS_URL, contents="some", limit=2)
        second = acme_admin_client.get(first["next"]).json()

        assert (first["count"], len(first["results"]), len(second["results"])) == (3, 2, 1)
        assert set(_ids(first) + _ids(second)) == {flow.pk for flow in flows}

