"""Approver candidates for the flow editor, the Approvals list and the in-app decision."""

import json
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from django.conf import settings as django_settings
from rest_framework import status
from rest_framework.test import APIClient
from src.shared.redis_keys.session_token_usage import session_token_usage_key
from src.shared.spend import TokenBudgetReached
from src.shared.spend import check as spend_check

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import ApprovalRecipient, ApprovalRequest, HumanApprovalNode, Session, SessionCallback
from tables.services.redis_service import RedisService
from tests.human_approval_helpers import (
    CHECKPOINT,
    CHECKPOINT_FORMAT,
    ENVELOPE,
    MESSAGE,
    TEXT_FORM,
    add_human_node,
    add_member,
    answer,
    error_items,
    api_key_client,
    approval_flow,
    choices_form,
    connect,
    decide,
    flow_with_start,
    list_requests,
    notice_of,
    org_client,
    pause,
    published_on,
    published_session_payloads,
    python_node,
    register_chat_callback,
    request_id_of,
    running_session,
    send_due_callbacks,
    waiting_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)


@pytest.fixture
def system_client(issue_api_key):
    raw_key, _ = issue_api_key(user=None, name="crew")
    return api_key_client(raw_key)


@pytest.fixture
def names(admin_acme, member_only):
    """Give the shared fixture users the names the tests read back."""
    for user, name in ((admin_acme, "Zoe Admin"), (member_only, "Mia Member")):
        user.display_name = name
        user.save(update_fields=["display_name"])


# --- Approver candidates ----------------------------------------------------------------


def _candidates(client, graph, search: str | None = None):
    query = "" if search is None else f"?search={search}"
    return client.get(f"/api/graphs/{graph.id}/approver-candidates/{query}")


@pytest.fixture
def candidate_org(acme, beta, admin_acme, member_only, role_member, django_user_model, names, superadmin):
    add_member(django_user_model, acme, role_member, "liam@example.com", "Liam Lee")
    gone = add_member(django_user_model, acme, role_member, "gone@example.com", "Gone User")
    gone.is_active = False
    gone.save(update_fields=["is_active"])
    add_member(django_user_model, beta, role_member, "beta@example.com", "Beta Person")
    graph, _ = flow_with_start(acme, "Refunds")
    return graph


@pytest.mark.django_db
def test_candidates_are_the_active_members_ordered_by_name(candidate_org, acme, admin_acme, member_only):
    response = _candidates(org_client(admin_acme, acme), candidate_org)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [(row["name"], row["email"]) for row in response.data] == [
        ("Liam Lee", "liam@example.com"),
        ("Mia Member", member_only.email),
        ("Zoe Admin", admin_acme.email),
    ]
    assert response.data[1]["id"] == member_only.id


@pytest.mark.django_db
@pytest.mark.parametrize("search", ["mia", "member-only-xorg"], ids=["by-name", "by-email"])
def test_candidates_are_filtered_by_name_or_email(candidate_org, acme, admin_acme, member_only, search):
    response = _candidates(org_client(admin_acme, acme), candidate_org, search=search)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [row["id"] for row in response.data] == [member_only.id]


FLOWS_UPDATE_AND_USE = Permission.READ | Permission.UPDATE | Permission.USE


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "expected_status"),
    [
        pytest.param(
            {
                ResourceType.FLOWS: Permission.READ | Permission.UPDATE,
                ResourceType.MEMBERSHIPS: Permission.READ,
            },
            status.HTTP_403_FORBIDDEN,
            id="update-without-use",
        ),
        pytest.param(
            {
                ResourceType.FLOWS: Permission.READ | Permission.USE,
                ResourceType.MEMBERSHIPS: Permission.READ,
            },
            status.HTTP_403_FORBIDDEN,
            id="use-without-update",
        ),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_UPDATE_AND_USE},
            status.HTTP_403_FORBIDDEN,
            id="update-and-use-without-member-view",
        ),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_UPDATE_AND_USE, ResourceType.MEMBERSHIPS: Permission.READ},
            status.HTTP_200_OK,
            id="update-use-and-member-view",
        ),
    ],
)
def test_candidates_need_flow_update_and_use_and_member_view(
    candidate_org, acme, custom_role_user, grants, expected_status
):
    caller = custom_role_user(acme, "candidates-caller@example.com", grants)

    response = _candidates(org_client(caller, acme), candidate_org)

    assert response.status_code == expected_status, response.content


@pytest.mark.django_db
def test_the_system_key_gets_no_candidates(candidate_org, acme, admin_acme, issue_api_key):
    # Candidates are a person's tool: the system key is no person, whatever it may read.
    raw_key, _ = issue_api_key(user=None, name="crew")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = _candidates(client, candidate_org)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert admin_acme.email not in response.content.decode()


@pytest.mark.django_db
def test_candidates_of_another_orgs_flow_are_not_found(candidate_org, acme, beta, admin_acme):
    beta_flow, _ = flow_with_start(beta, "Beta flow")

    response = _candidates(org_client(admin_acme, acme), beta_flow)

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content


# --- Approvals list ---------------------------------------------------------------------


@pytest.mark.django_db
def test_the_list_shows_only_my_requests_in_the_active_org(
    system_client,
    acme,
    beta,
    admin_acme,
    member_only,
    role_member,
    role_org_admin,
    custom_role_user,
    django_user_model,
    names,
):
    # I am a member of both orgs and listed in a request of each.
    OrganizationUser.objects.create(user=member_only, org=beta, role=role_member)
    # Setting approvers needs Members:Read, which the built-in Member role lacks.
    admin_beta = add_member(django_user_model, beta, role_org_admin, "admin-beta@example.com", "Beta Admin")
    approver_without_flows = custom_role_user(
        acme, "approver-only@example.com", {ResourceType.AGENTS: Permission.READ}
    )
    mine_graph, mine_node = approval_flow(
        acme, admin_acme, "Refunds", [member_only, admin_acme, approver_without_flows]
    )
    others_graph, others_node = approval_flow(acme, admin_acme, "Payroll", [admin_acme])
    beta_graph, beta_node = approval_flow(beta, admin_beta, "Beta refunds", [member_only])
    open_session = waiting_session(system_client, mine_graph, mine_node)
    decided_session = waiting_session(system_client, mine_graph, mine_node)
    waiting_session(system_client, others_graph, others_node)
    waiting_session(system_client, beta_graph, beta_node)
    admin = org_client(admin_acme, acme)
    assert decide(admin, request_id_of(admin, decided_session), "approved", "Fine").status_code == 200
    me = org_client(member_only, acme)

    pending = list_requests(me)
    decided = list_requests(me, "decided")
    bad = list_requests(me, "bad")
    without_flows_read = list_requests(org_client(approver_without_flows, acme))
    # The message is in every request, so the search matches the ones I may not list too.
    searched = list_requests(me, search="refund of 40")

    assert pending.status_code == status.HTTP_200_OK, pending.content
    assert pending.data["count"] == 1
    (open_row,) = pending.data["results"]
    assert open_row["session_id"] == open_session.id
    assert open_row["status"] == "pending"
    assert open_row["message"] == MESSAGE
    assert open_row["flow"] == {"id": mine_graph.id, "name": "Refunds"}
    assert open_row["can_open_session"] is True
    assert [(row["session_id"], row["status"], row["decided_by_display"]) for row in decided.data["results"]] == [
        (decided_session.id, "approved", "Zoe Admin")
    ]
    assert bad.status_code == status.HTTP_400_BAD_REQUEST, bad.content
    assert [row["can_open_session"] for row in without_flows_read.data["results"]] == [False]
    assert searched.status_code == status.HTTP_200_OK, searched.content
    assert [row["session_id"] for row in searched.data["results"]] == [open_session.id]
    assert searched.data["count"] == 1
    assert searched.data["tab_counts"] == {"pending": 1, "decided": 1}
    assert searched.data["flow_counts"] == {str(mine_graph.id): 1}


def _rename_node(node_id: int) -> None:
    HumanApprovalNode.objects.filter(pk=node_id).update(node_name="Manager check")


def _blank_node_name(node_id: int) -> None:
    HumanApprovalNode.objects.filter(pk=node_id).update(node_name="")


def _delete_node(node_id: int) -> None:
    HumanApprovalNode.all_objects.filter(pk=node_id).delete()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change_node", "shows_name_at_pause"),
    [
        pytest.param(_rename_node, False, id="renamed-after-pause"),
        pytest.param(_blank_node_name, True, id="name-blanked"),
        pytest.param(_delete_node, True, id="node-deleted"),
    ],
)
def test_a_list_row_names_its_node(
    system_client, acme, admin_acme, member_only, change_node, shows_name_at_pause
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    node_number = HumanApprovalNode.objects.get(pk=node["id"]).node_number

    change_node(node["id"])

    me = org_client(member_only, acme)
    (row,) = list_requests(me).data["results"]
    assert row["session_id"] == session.id
    expected = (
        f"Refund approval #{node_number}" if shows_name_at_pause else "Manager check"
    )
    assert row["node_name"] == expected
    # The search finds the row by the name it shows, not by the other one.
    not_shown = "Manager check" if shows_name_at_pause else "Refund approval"
    assert [row["id"] for row in list_requests(me, search=expected.lower()).data["results"]] == [
        row["id"]
    ]
    assert list_requests(me, search=not_shown).data["results"] == []


T0 = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)


def _at(hours: int) -> datetime:
    return T0 + timedelta(hours=hours)


# name: (flow, status, response_type, created hour, decided hour, message)
LIST_ROWS = {
    "p1": ("Refunds", "pending", "boolean", 1, None, MESSAGE),
    "p2": ("Payroll", "pending", "text", 2, None, "Ship the parcel?"),
    "p3": ("Refunds", "pending", "choices", 3, None, MESSAGE),
    # Decided in another order than created, so the two sorts differ.
    "d1": ("Refunds", "approved", "boolean", 1, 5, MESSAGE),
    "d2": ("Payroll", "rejected", "boolean", 2, 6, MESSAGE),
    "d3": ("Refunds", "timed_out", "text", 3, 4, MESSAGE),
}


@pytest.fixture
def list_rows(system_client, acme, admin_acme, member_only):
    """The LIST_ROWS requests, all listing `member_only`; returns their ids by name and the flows."""
    flows = {
        name: approval_flow(acme, admin_acme, name, [member_only]) for name in ("Refunds", "Payroll")
    }
    ids = {}
    for row_name, (flow, row_status, response_type, created, decided, message) in LIST_ROWS.items():
        session = waiting_session(system_client, *flows[flow])
        requests = ApprovalRequest.objects.filter(session=session)
        requests.update(
            status=row_status,
            response_type=response_type,
            message=message,
            created_at=_at(created),
            decided_at=None if decided is None else _at(decided),
        )
        ids[row_name] = requests.get().id
    return SimpleNamespace(ids=ids, refunds=flows["Refunds"][0], payroll=flows["Payroll"][0])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("params", "expected_rows", "expected_tab_counts"),
    [
        pytest.param({}, ["p1", "p2", "p3"], (3, 3), id="pending-oldest-created-first"),
        pytest.param({"order": "newest"}, ["p3", "p2", "p1"], (3, 3), id="pending-newest"),
        pytest.param(
            {"status": "decided"}, ["d2", "d1", "d3"], (3, 3), id="decided-newest-decided-first"
        ),
        pytest.param(
            {"status": "decided", "order": "oldest"}, ["d3", "d1", "d2"], (3, 3), id="decided-oldest"
        ),
        pytest.param({"search": "REFUNDS"}, ["p1", "p3"], (2, 2), id="search-flow-name-any-case"),
        pytest.param({"search": "the Parcel"}, ["p2"], (1, 0), id="search-message"),
        pytest.param({"search": "refund approval"}, ["p1", "p2", "p3"], (3, 3), id="search-node-name"),
        pytest.param({"search": "   "}, ["p1", "p2", "p3"], (3, 3), id="blank-search-filters-nothing"),
        pytest.param({"search": "nothing like it"}, [], (0, 0), id="search-matches-nothing"),
        pytest.param({"response_type": "text"}, ["p2"], (1, 1), id="response-type"),
        pytest.param(
            {"status": "decided", "response_type": "boolean"},
            ["d2", "d1"],
            (1, 2),
            id="decided-response-type",
        ),
        pytest.param(
            {"status": "decided", "decided_status": "approved"},
            ["d1"],
            (3, 3),
            id="decided-status-leaves-tab-counts",
        ),
        pytest.param(
            {"decided_status": "approved"}, ["p1", "p2", "p3"], (3, 3), id="decided-status-ignored-when-pending"
        ),
    ],
)
def test_the_list_filters_and_orders_the_rows_and_counts_both_tabs(
    list_rows, acme, member_only, params, expected_rows, expected_tab_counts
):
    response = list_requests(org_client(member_only, acme), **params)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [row["id"] for row in response.data["results"]] == [
        list_rows.ids[name] for name in expected_rows
    ]
    assert response.data["count"] == len(expected_rows)
    pending, decided = expected_tab_counts
    assert response.data["tab_counts"] == {"pending": pending, "decided": decided}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("params", "expected_flow_counts"),
    [
        pytest.param({"limit": 1}, {"refunds": 2}, id="only-flows-on-the-page-counted-on-all-pages"),
        pytest.param({"limit": 2}, {"refunds": 2, "payroll": 1}, id="every-flow-on-the-page"),
        pytest.param(
            {"status": "decided", "decided_status": "approved"},
            {"refunds": 1},
            id="under-every-filter",
        ),
        pytest.param({"offset": 10}, {}, id="empty-page"),
    ],
)
def test_flow_counts_total_the_flows_on_the_page(
    list_rows, acme, member_only, params, expected_flow_counts
):
    response = list_requests(org_client(member_only, acme), **params)

    assert response.status_code == status.HTTP_200_OK, response.content
    flows = {"refunds": list_rows.refunds.id, "payroll": list_rows.payroll.id}
    assert response.data["flow_counts"] == {
        str(flows[flow]): total for flow, total in expected_flow_counts.items()
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"search": "x" * 201}, id="search-over-200-chars"),
        pytest.param({"response_type": "yes-no"}, id="unknown-response-type"),
        pytest.param({"status": "decided", "decided_status": "pending"}, id="pending-is-no-decided-status"),
        pytest.param({"order": "random"}, id="unknown-order"),
    ],
)
def test_a_bad_list_filter_is_refused(acme, member_only, params):
    response = list_requests(org_client(member_only, acme), **params)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("params", "expected_rows"),
    [
        pytest.param({}, 20, id="default-20"),
        pytest.param({"limit": 500}, 200, id="capped-at-200"),
    ],
)
def test_a_list_page_holds_20_rows_by_default_and_200_at_most(
    system_client, acme, admin_acme, member_only, params, expected_rows
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    original = ApprovalRequest.objects.get(session=session)
    copies = ApprovalRequest.objects.bulk_create(
        ApprovalRequest(
            session=session,
            interrupt_id=f"interrupt-copy-{number}",
            node_id=original.node_id,
            runtime_node_name=original.runtime_node_name,
            message=original.message,
        )
        for number in range(200)
    )
    ApprovalRecipient.objects.bulk_create(
        ApprovalRecipient(session=session, request=copy, user=member_only) for copy in copies
    )

    response = list_requests(org_client(member_only, acme), **params)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["count"] == 201
    assert len(response.data["results"]) == expected_rows


# --- Deciding -----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("decision_made", "expected_answer"),
    [
        pytest.param("approved", True, id="approved-answers-true"),
        pytest.param("rejected", False, id="rejected-answers-false"),
    ],
)
def test_a_listed_members_decision_resumes_the_same_session(
    system_client,
    acme,
    admin_acme,
    member_only,
    names,
    redis_client_mock,
    org_storage,
    django_capture_on_commit_callbacks,
    decision_made,
    expected_answer,
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        approved_next_node_id=pay_out.id,
    )
    connect(graph, start.id, node["id"])
    started = org_client(admin_acme, acme).post(
        "/api/run-session/",
        {"graph_id": graph.id, "variables": {}, "token_budget": 5000},
        format="json",
    )
    assert started.status_code == status.HTTP_201_CREATED, started.content
    session_id = started.data["session_id"]
    # Crew picked the session up.
    Session.objects.filter(pk=session_id).update(status=Session.SessionStatus.RUN)
    assert pause(system_client, session_id, node["id"]).status_code == status.HTTP_201_CREATED
    redis_client_mock.publish.reset_mock()
    me = org_client(member_only, acme)
    request_id = request_id_of(me, Session.objects.get(pk=session_id))

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(me, request_id, decision_made, "Looks fine")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["id"] == request_id
    assert response.data["status"] == decision_made
    assert response.data["decided_by_display"] == "Mia Member"
    assert response.data["decision_comment"] == "Looks fine"
    assert response.data["decided_at"]
    assert Session.objects.get(pk=session_id).status == Session.SessionStatus.PENDING
    (payload,) = published_session_payloads(redis_client_mock)
    assert payload["id"] == session_id
    assert payload["token_budget"] == 5000
    resume = payload["resume"]
    assert resume["checkpoint"] == CHECKPOINT
    assert resume["checkpoint_format"] == CHECKPOINT_FORMAT
    assert resume["envelope"] == ENVELOPE
    decision = dict(resume["decision"])
    decided_at = decision.pop("decided_at")
    assert decision == {
        "decision": decision_made,
        "answer": expected_answer,
        # A Boolean request never offers "Other".
        "other_option_selected": None,
        "comment": "Looks fine",
        "decided_by": {"kind": "member", "user_id": member_only.id},
        "decided_by_display": "Mia Member",
    }
    assert datetime.fromisoformat(decided_at)


@pytest.fixture
def ledger_redis():
    """A fake Redis behind RedisService that keeps what is written; crew listens (publish = 2)."""
    fake = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    client = MagicMock(wraps=fake)
    client.publish.return_value = 2
    with patch.object(RedisService(), "_redis_client", client):
        yield client


USED_BEFORE_THE_PAUSE = {
    "total_tokens": 5000,
    "prompt_tokens": 4000,
    "completion_tokens": 1000,
    "successful_requests": 2,
    "total_cost_usd": 0.5,
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("live_total", "expected_total"),
    [
        # The wait outlasted the hash's TTL: the stored total is put back.
        pytest.param(None, 5000, id="expired-total-is-restored"),
        # Still there: it is the newer count and is not replaced.
        pytest.param(5200, 5200, id="live-total-is-kept"),
    ],
)
def test_a_resume_keeps_the_tokens_used_before_the_pause_against_the_budget(
    system_client,
    acme,
    admin_acme,
    member_only,
    ledger_redis,
    django_capture_on_commit_callbacks,
    live_total,
    expected_total,
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    Session.objects.filter(pk=session.pk).update(
        token_budget=5000, token_usage=USED_BEFORE_THE_PAUSE
    )
    usage_key = session_token_usage_key(session.pk)
    ledger_redis.delete(usage_key)
    if live_total is not None:
        ledger_redis.hset(usage_key, "total_tokens", live_total)
    ledger_redis.publish.reset_mock()
    me = org_client(member_only, acme)

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(me, request_id_of(me, session), "approved")

    assert response.status_code == status.HTTP_200_OK, response.content
    (payload,) = published_session_payloads(ledger_redis)
    assert payload["token_budget"] == 5000
    assert int(ledger_redis.hget(usage_key, "total_tokens")) == expected_total
    # The first LLM call of the resumed run is refused by the spend ledger.
    with pytest.raises(TokenBudgetReached):
        spend_check(ledger_redis, org_id=None, session_id=session.pk, token_budget=5000)


@pytest.mark.django_db
@pytest.mark.parametrize("decider", ["unlisted-member", "member-of-another-org"])
def test_only_a_listed_member_of_the_org_can_decide(
    system_client, acme, beta, admin_acme, member_only, role_org_admin, django_user_model, decider
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    listed = org_client(member_only, acme)
    request_id = request_id_of(listed, session)
    if decider == "unlisted-member":
        client = org_client(admin_acme, acme)
    else:
        outsider = add_member(django_user_model, beta, role_org_admin, "boss@beta.example", "Boss")
        client = org_client(outsider, beta)

    response = decide(client, request_id, "approved")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert [row["status"] for row in list_requests(listed).data["results"]] == ["pending"]
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.WAIT_FOR_USER


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("first_decider_name", "expected_display"),
    [
        pytest.param("Zoe Admin", "Zoe Admin", id="named-member"),
        # Approvers do not see each other's emails: the name is derived from
        # admin-acme-xorg@example.com, never the email itself.
        pytest.param("   ", "Admin Acme Xorg", id="member-with-an-empty-name-shows-a-derived-name"),
    ],
)
def test_the_first_decision_wins(
    system_client,
    acme,
    admin_acme,
    member_only,
    names,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    first_decider_name,
    expected_display,
):
    admin_acme.display_name = first_decider_name
    admin_acme.save(update_fields=["display_name"])
    graph, node = approval_flow(acme, admin_acme, "Refunds", [admin_acme, member_only])
    session = waiting_session(system_client, graph, node)
    first = org_client(admin_acme, acme)
    second = org_client(member_only, acme)
    request_id = request_id_of(first, session)
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        first_response = decide(first, request_id, "approved")
        response = decide(second, request_id, "rejected")

    assert first_response.status_code == status.HTTP_200_OK, first_response.content
    assert first_response.data["decided_by_display"] == expected_display
    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    (item,) = response.json()["errors"]
    assert item["code"] == "already_decided"
    assert item["context"]["status"] == "approved"
    assert item["context"]["decided_by_display"] == expected_display
    (listed,) = [
        row
        for row in list_requests(second, status="decided").data["results"]
        if row["id"] == request_id
    ]
    assert listed["decided_by_display"] == expected_display
    (payload,) = published_session_payloads(redis_client_mock)
    assert payload["resume"]["decision"]["decided_by_display"] == expected_display
    closed_events = [
        event
        for user in (admin_acme, member_only)
        for event in published_on(
            redis_client_mock, f"approval_requests:org:{acme.id}:user:{user.id}"
        )
    ]
    assert [event["decided_by_display"] for event in closed_events] == [expected_display] * 2
    # The email reaches no other approver: not the answers, not crew, not the live events.
    seen_by_others = json.dumps(
        [
            first_response.data,
            response.json(),
            listed,
            payload["resume"]["decision"],
            closed_events,
        ],
        default=str,
    )
    assert admin_acme.email not in seen_by_others


# --- Answering a Choices or Text form ------------------------------------------------------

ONE_ANSWER = choices_form()
SEVERAL_ANSWERS = choices_form(allow_multiple=True)
ONE_ANSWER_OR_OTHER = choices_form(allow_other=True)
SEVERAL_ANSWERS_OR_OTHER = choices_form(allow_multiple=True, allow_other=True)
BOOLEAN_FORM = {"response_type": "boolean"}
OTHER_TEXT = "Refund by bank transfer"
# The longest option an editor may write is also the longest "Other" answer.
OTHER_MAX_LENGTH = 200


def _waiting_request(system_client, acme, admin_acme, approver_user, form: dict):
    """A session paused at a node with `form`; returns it, the approver's client and the request id."""
    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme), graph, approver_user_ids=[approver_user.id], **form
    )
    connect(graph, start.id, node["id"])
    session = waiting_session(system_client, graph, node)
    approver = org_client(approver_user, acme)
    (row,) = list_requests(approver).data["results"]
    # The request asks with the form the node has.
    assert row.get("response_type") == form["response_type"], row
    return session, approver, row["id"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "body", "stored_answer", "other_option_selected"),
    [
        # One allowed option is sent as a string but stored as a list, like several options.
        pytest.param(
            ONE_ANSWER, {"answer": "Partial refund"}, ["Partial refund"], None, id="one-option"
        ),
        pytest.param(
            SEVERAL_ANSWERS,
            {"answer": ["Store credit", "Refund in full"]},
            ["Refund in full", "Store credit"],
            None,
            id="several-options-in-the-order-of-the-options",
        ),
        pytest.param(TEXT_FORM, {"answer": "ok"}, "ok", None, id="text"),
        # "Other" is stored as the only option picked, as the approver typed it.
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"other_answer": OTHER_TEXT},
            [OTHER_TEXT],
            True,
            id="other-where-one-answer-is-allowed",
        ),
        pytest.param(
            SEVERAL_ANSWERS_OR_OTHER,
            {"other_answer": OTHER_TEXT},
            [OTHER_TEXT],
            True,
            id="other-where-several-answers-are-allowed",
        ),
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"other_answer": "x" * OTHER_MAX_LENGTH},
            ["x" * OTHER_MAX_LENGTH],
            True,
            id="other-of-the-longest-option-length",
        ),
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"answer": "Partial refund"},
            ["Partial refund"],
            False,
            id="listed-option-where-other-is-offered",
        ),
        pytest.param(
            SEVERAL_ANSWERS_OR_OTHER,
            {"answer": ["Store credit"]},
            ["Store credit"],
            False,
            id="listed-options-where-other-is-offered",
        ),
    ],
)
def test_an_answer_that_fits_the_form_is_stored(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    form,
    body,
    stored_answer,
    other_option_selected,
):
    _session, approver, request_id = _waiting_request(
        system_client, acme, admin_acme, member_only, form
    )

    response = answer(approver, request_id, body)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert (
        response.data["status"],
        response.data["answer"],
        response.data["other_option_selected"],
    ) == ("answered", stored_answer, other_option_selected)
    (row,) = list_requests(approver, "decided").data["results"]
    assert (row["id"], row["status"], row["answer"], row["other_option_selected"]) == (
        request_id,
        "answered",
        stored_answer,
        other_option_selected,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "body", "code"),
    [
        pytest.param(
            ONE_ANSWER, {"answer": "Gift card"}, "invalid_choice", id="one-option-not-offered"
        ),
        pytest.param(
            ONE_ANSWER, {"answer": ["Partial refund"]}, "invalid", id="one-option-sent-as-a-list"
        ),
        pytest.param(
            SEVERAL_ANSWERS,
            {"answer": ["Refund in full", "Refund in full"]},
            "duplicate",
            id="several-options-with-a-duplicate",
        ),
        pytest.param(
            SEVERAL_ANSWERS,
            {"answer": ["Store credit", "Gift card"]},
            "invalid_choice",
            id="several-options-one-not-offered",
        ),
        pytest.param(SEVERAL_ANSWERS, {"answer": []}, "empty", id="several-options-none-picked"),
        pytest.param(TEXT_FORM, {"answer": ""}, "blank", id="empty-text"),
        pytest.param(TEXT_FORM, {"answer": "   "}, "blank", id="text-of-only-spaces"),
        pytest.param(TEXT_FORM, {"answer": "x" * 5001}, "max_length", id="text-of-5001-characters"),
        # Answers are JSON strings; a number is not turned into one.
        pytest.param(TEXT_FORM, {"answer": 5}, "invalid", id="text-sent-as-a-number"),
        # The server takes the form from the request, never from the body.
        pytest.param(
            ONE_ANSWER, {"decision": "approved"}, "required", id="boolean-body-on-a-choices-node"
        ),
        pytest.param(
            BOOLEAN_FORM,
            {"decision": "approved", "answer": "Refund in full"},
            "not_allowed",
            id="answer-on-a-boolean-node",
        ),
        # "Other" is never combined with listed options, also where several are allowed.
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"answer": "Partial refund", "other_answer": OTHER_TEXT},
            "not_allowed",
            id="other-and-a-listed-option",
        ),
        pytest.param(
            SEVERAL_ANSWERS_OR_OTHER,
            {"answer": ["Store credit"], "other_answer": OTHER_TEXT},
            "not_allowed",
            id="other-and-listed-options-where-several-are-allowed",
        ),
        pytest.param(ONE_ANSWER_OR_OTHER, {}, "required", id="neither-other-nor-a-listed-option"),
        pytest.param(
            ONE_ANSWER, {"other_answer": OTHER_TEXT}, "not_allowed", id="other-not-offered"
        ),
        pytest.param(
            SEVERAL_ANSWERS,
            {"other_answer": OTHER_TEXT},
            "not_allowed",
            id="other-not-offered-where-several-are-allowed",
        ),
        pytest.param(ONE_ANSWER_OR_OTHER, {"other_answer": ""}, "blank", id="empty-other"),
        pytest.param(
            ONE_ANSWER_OR_OTHER, {"other_answer": "   "}, "blank", id="other-of-only-spaces"
        ),
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"other_answer": "x" * (OTHER_MAX_LENGTH + 1)},
            "max_length",
            id="other-longer-than-the-longest-option",
        ),
        pytest.param(
            TEXT_FORM,
            {"answer": "ok", "other_answer": OTHER_TEXT},
            "not_allowed",
            id="other-on-a-text-node",
        ),
        pytest.param(
            BOOLEAN_FORM,
            {"decision": "approved", "other_answer": OTHER_TEXT},
            "not_allowed",
            id="other-on-a-boolean-node",
        ),
    ],
)
def test_an_answer_that_does_not_fit_the_form_is_refused_and_the_request_stays_open(
    system_client, acme, admin_acme, member_only, redis_client_mock, form, body, code
):
    session, approver, request_id = _waiting_request(
        system_client, acme, admin_acme, member_only, form
    )

    response = answer(approver, request_id, body)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert code in [item["code"] for item in error_items(response.json())], response.content
    assert [(row["id"], row["status"]) for row in list_requests(approver).data["results"]] == [
        (request_id, "pending")
    ]
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.WAIT_FOR_USER


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "body", "sent_answer", "other_option_selected"),
    [
        pytest.param(TEXT_FORM, {"answer": "ok"}, "ok", None, id="text"),
        pytest.param(
            ONE_ANSWER,
            {"answer": "Partial refund"},
            ["Partial refund"],
            None,
            id="one-option-as-a-list",
        ),
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"other_answer": OTHER_TEXT},
            [OTHER_TEXT],
            True,
            id="other-as-the-only-option",
        ),
        pytest.param(
            ONE_ANSWER_OR_OTHER,
            {"answer": "Partial refund"},
            ["Partial refund"],
            False,
            id="listed-option-where-other-is-offered",
        ),
    ],
)
def test_an_answer_resumes_the_session_with_an_answered_decision(
    system_client,
    acme,
    admin_acme,
    member_only,
    names,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    form,
    body,
    sent_answer,
    other_option_selected,
):
    session, approver, request_id = _waiting_request(
        system_client, acme, admin_acme, member_only, form
    )
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        response = answer(approver, request_id, body)

    assert response.status_code == status.HTTP_200_OK, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    assert payload["id"] == session.id
    decision = dict(payload["resume"]["decision"])
    decision.pop("decided_at")
    # Crew gets whether the approver picked "Other"; null when the form does not offer it.
    assert decision.pop("other_option_selected") is other_option_selected
    assert decision == {
        "decision": "answered",
        "answer": sent_answer,
        "comment": None,
        "decided_by": {"kind": "member", "user_id": member_only.id},
        "decided_by_display": "Mia Member",
    }


def _resume_publish_fails(redis_client_mock, on_schema_channel):
    """Make the publish of the resume to crew run `on_schema_channel`; other channels work."""
    from django.conf import settings

    def publish(channel, message):
        if channel == settings.SESSION_SCHEMA_CHANNEL:
            on_schema_channel()
        return 2

    redis_client_mock.publish.side_effect = publish


def _redis_down(session):
    def fail():
        import redis

        raise redis.ConnectionError("Redis is down")

    return fail


def _stopped_meanwhile_then_fails(session):
    def fail():
        Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.STOP)
        raise RuntimeError("the publish failed")

    return fail


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_publish_fail", "expected_status"),
    [
        # The resume-retry sweep sends it again later; an error would end the session.
        pytest.param(_redis_down, "pending", id="redis-error-leaves-it-pending"),
        pytest.param(
            _stopped_meanwhile_then_fails,
            "stop",
            id="failure-after-a-stop-meanwhile-keeps-the-stop",
        ),
    ],
)
def test_a_resume_that_cannot_be_published(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    make_publish_fail,
    expected_status,
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    _resume_publish_fails(redis_client_mock, make_publish_fail(session))

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(approver, request_id, "approved")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert Session.objects.get(pk=session.pk).status == expected_status


@pytest.mark.django_db
def test_a_decision_drops_the_undelivered_paused_notice_and_sends_the_chat_nothing(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    django_capture_on_commit_callbacks,
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = running_session(graph)
    callback = register_chat_callback(session)
    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)

    with django_capture_on_commit_callbacks(execute=True):
        assert decide(approver, request_id, "approved").status_code == status.HTTP_200_OK

    assert notice_of(callback).status == "dropped"
    assert send_due_callbacks() == []
    # The chat learns of the resume from its own poll; the final callback still waits.
    stored = SessionCallback.objects.get(pk=callback.pk)
    assert (stored.status, stored.encrypted_secret) == ("registered", callback.encrypted_secret)


# --- The storage accounts a resume attempt issues ---------------------------------------
# Only the storage backend's admin API is faked; the accounts are real rows.


@pytest.fixture
def storage_backend(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
    ):
        yield fake


@pytest.fixture
def waiting_flow_with_storage(system_client, acme, admin_acme, member_only):
    """A session paused at a Human node whose Approved route runs Python, which uses storage."""
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        approved_next_node_id=pay_out.id,
    )
    connect(graph, start.id, node["id"])
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    return session, approver, request_id_of(approver, session)


def _accounts_of(session) -> list[str]:
    return list(
        TemporaryStorageAccount.objects.filter(session_id=session.pk).values_list(
            "access_key", flat=True
        )
    )


def _issued_access_keys(storage_backend) -> list[str]:
    return [f"temp-access-{number}" for number in range(1, len(storage_backend.created) + 1)]


@pytest.mark.django_db
def test_a_stop_landing_while_the_resume_is_built_publishes_nothing_and_revokes_its_accounts(
    waiting_flow_with_storage,
    storage_backend,
    redis_client_mock,
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    session, approver, request_id = waiting_flow_with_storage
    issue_accounts = session_credential_service.issue_session_accounts
    issued_before_the_stop = []

    def issue_then_stop(**kwargs):
        accounts = issue_accounts(**kwargs)
        issued_before_the_stop.extend(_accounts_of(session))
        # The Stop button commits between the accounts being issued and the publish.
        Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.STOP)
        return accounts

    monkeypatch.setattr(session_credential_service, "issue_session_accounts", issue_then_stop)
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(approver, request_id, "approved")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert issued_before_the_stop, "the resume issued no storage account to revoke"
    assert published_on(redis_client_mock, django_settings.SESSION_SCHEMA_CHANNEL) == []
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP
    assert sorted(storage_backend.deleted) == sorted(issued_before_the_stop)
    assert _accounts_of(session) == []


def _nobody_listening():
    return 0


def _redis_fails():
    import redis

    raise redis.ConnectionError("Redis is down")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "publish_to_crew",
    [
        pytest.param(_redis_fails, id="redis-error"),
        pytest.param(_nobody_listening, id="no-crew-received-it"),
    ],
)
def test_a_resume_crew_did_not_get_revokes_its_accounts_and_stays_pending(
    waiting_flow_with_storage,
    storage_backend,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    publish_to_crew,
):
    session, approver, request_id = waiting_flow_with_storage

    def publish(channel, message):
        if channel == django_settings.SESSION_SCHEMA_CHANNEL:
            return publish_to_crew()
        return 2

    redis_client_mock.publish.side_effect = publish

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(approver, request_id, "approved")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING
    assert storage_backend.created, "the resume issued no storage account to revoke"
    assert sorted(storage_backend.deleted) == sorted(_issued_access_keys(storage_backend))
    assert _accounts_of(session) == []
