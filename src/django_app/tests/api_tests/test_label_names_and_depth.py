"""Label trees through the API: a name is unique among its siblings, nesting stops at 10 levels.

A conflict is a 400, whichever of name and parent the request sends; a tree stored deeper
than the limit still lists and can be renamed.
"""

import pytest
from django.db.models.signals import pre_save

from tables.models.label_models import Label
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

LABELS_URL = "/api/labels/"


@pytest.fixture
def client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _chain(org, length: int, prefix: str = "L") -> list[Label]:
    """Labels nested one under the other: L1 at the top, then L1/L2, L1/L2/L3 ..."""
    labels: list[Label] = []
    for level in range(1, length + 1):
        parent = labels[-1] if labels else None
        labels.append(Label.objects.create(name=f"{prefix}{level}", org=org, parent=parent))
    return labels


@pytest.fixture
def tree(acme):
    """Sales, Support and Team at the top; Team/Sales, Team/Leads and Team/Offers under Team."""
    team = Label.objects.create(name="Team", org=acme)
    labels = {"Team": team}
    for name in ("Sales", "Support"):
        labels[name] = Label.objects.create(name=name, org=acme)
    for name in ("Sales", "Leads", "Offers"):
        labels[f"Team/{name}"] = Label.objects.create(name=name, org=acme, parent=team)
    return labels


@pytest.mark.parametrize(
    ("method", "label", "name", "parent"),
    [
        ("patch", "Team/Leads", "Offers", "not sent"),
        ("patch", "Sales", "not sent", "Team"),
        ("patch", "Team/Sales", "not sent", None),
        ("put", "Team/Leads", "Offers", "not sent"),
    ],
    ids=["name-only", "parent-only", "to-top-level", "put-without-parent"],
)
def test_a_name_taken_where_the_label_ends_up_is_400(client, tree, method, label, name, parent):
    body = {}
    if name != "not sent":
        body["name"] = name
    if parent != "not sent":
        body["parent"] = tree[parent].id if parent else None
    before = (tree[label].name, tree[label].parent_id)

    response = getattr(client, method)(f"{LABELS_URL}{tree[label].id}/", body, format="json")

    assert response.status_code == 400
    assert list(details_by_attr(response.data)) == ["name"]
    tree[label].refresh_from_db()
    assert (tree[label].name, tree[label].parent_id) == before


@pytest.mark.parametrize("method", ["patch", "put"])
def test_a_nested_label_may_take_the_name_of_a_top_level_one(client, tree, method):
    leads = tree["Team/Leads"]

    response = getattr(client, method)(
        f"{LABELS_URL}{leads.id}/", {"name": "Support"}, format="json"
    )

    assert response.status_code == 200
    assert response.data["full_path"] == "Team/Support"


def test_a_name_taken_by_a_concurrent_request_is_400(client, acme):
    def take_the_name_first(instance, **kwargs):
        # After validation, right before the INSERT. bulk_create sends no pre_save.
        Label.objects.bulk_create([Label(name=instance.name, org=acme)])

    pre_save.connect(take_the_name_first, sender=Label)
    try:
        response = client.post(LABELS_URL, {"name": "Sales"}, format="json")
    finally:
        pre_save.disconnect(take_the_name_first, sender=Label)

    assert response.status_code == 400
    assert list(details_by_attr(response.data)) == ["name"]


@pytest.mark.parametrize(("levels_above", "status"), [(9, 201), (10, 400)])
def test_a_label_is_created_down_to_level_10(client, acme, levels_above, status):
    parent = _chain(acme, levels_above)[-1]

    response = client.post(LABELS_URL, {"name": "New", "parent": parent.id}, format="json")

    assert response.status_code == status
    assert Label.objects.filter(name="New").exists() is (status == 201)


@pytest.mark.parametrize(("levels_above", "status"), [(7, 200), (8, 400)])
def test_a_moved_label_takes_its_subtree_down_to_level_10(client, acme, levels_above, status):
    target = _chain(acme, levels_above)[-1]
    moved = _chain(acme, 3, prefix="Moved")[0]

    response = client.patch(f"{LABELS_URL}{moved.id}/", {"parent": target.id}, format="json")

    assert response.status_code == status
    moved.refresh_from_db()
    assert moved.parent_id == (target.id if status == 200 else None)


def test_a_tree_stored_deeper_than_the_limit_lists_and_can_be_renamed(client, acme):
    chain = _chain(acme, 12)
    deepest = chain[-1]
    url = f"{LABELS_URL}{deepest.id}/"

    listed = client.get(LABELS_URL)
    patched = client.patch(url, {"name": "Renamed"}, format="json")
    put = client.put(url, {"name": "Renamed again", "parent": chain[-2].id}, format="json")

    rows = listed.data["results"] if "results" in listed.data else listed.data
    paths = {row["id"]: row["full_path"] for row in rows}
    assert paths.keys() == {label.id for label in chain}
    # The last ten levels, after a mark that some are left out.
    assert paths[deepest.id] == "…/L3/L4/L5/L6/L7/L8/L9/L10/L11/L12"
    assert (patched.status_code, put.status_code) == (200, 200)
    assert put.data["full_path"] == "…/L3/L4/L5/L6/L7/L8/L9/L10/L11/Renamed again"
