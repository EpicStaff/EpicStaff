"""Deleting a user keeps the sessions they started, but no stored copy of their email may
outlive the account: neither on the session principals (the root session and every child
session the principal was copied to) nor in the dashboard's daily session statistics."""

from datetime import UTC, date, datetime, timedelta

import pytest

from dashboard.models import DURATION_BUCKET_COUNT, DashboardSessionDailyStat
from dashboard.services.rollup import roll_up_days
from rbac.governance.users import UserManagementService
from tables.models import Graph, Session
from tables.models.session_models import SessionPrincipal

PASSWORD = "StrongPass123!"
DAY = date(2026, 11, 19)
Kind = SessionPrincipal.ActionKind


@pytest.fixture
def actor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="delete-actor@example.com", password=PASSWORD, is_superadmin=True
    )


@pytest.fixture
def deleted_user(db, django_user_model):
    return django_user_model.objects.create_user(email="leaving@example.com", password=PASSWORD)


@pytest.fixture
def other_user(db, django_user_model):
    return django_user_model.objects.create_user(email="staying@example.com", password=PASSWORD)


@pytest.fixture
def flow(default_org):
    return Graph.objects.create(name="Deleted user flow", org=default_org)


def _delete(actor, user) -> None:
    UserManagementService().delete_user(
        actor=actor, target_user_id=user.pk, verification_phrase=f"delete-{user.email}"
    )


def _finished_session(flow, parent=None) -> Session:
    finished_at = datetime(DAY.year, DAY.month, DAY.day, 12, tzinfo=UTC)
    return Session.objects.create(
        graph=flow,
        status=Session.SessionStatus.END,
        status_updated_at=finished_at,
        created_at=finished_at - timedelta(seconds=10),
        finished_at=finished_at,
        parent_session=parent,
    )


def _principal(session, kind, user) -> SessionPrincipal:
    return SessionPrincipal.objects.create(
        session=session,
        kind=kind,
        user=user,
        email=user.email,
        plugin_identifier="slack" if kind == Kind.PLUGIN else None,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("kind", [Kind.USER, Kind.API_KEY_USER, Kind.PLUGIN])
def test_deleting_a_user_clears_their_email_on_root_and_child_sessions(
    actor, deleted_user, other_user, flow, kind
):
    root = _finished_session(flow)
    child = _finished_session(flow, parent=root)
    deleted_users_principals = [
        _principal(root, kind, deleted_user).pk,
        _principal(child, kind, deleted_user).pk,
    ]
    others_principal = _principal(_finished_session(flow), kind, other_user).pk

    _delete(actor, deleted_user)

    assert list(
        SessionPrincipal.objects.filter(pk__in=deleted_users_principals)
        .order_by("pk")
        .values_list("kind", "user_id", "email")
    ) == [(kind, None, None), (kind, None, None)]
    assert SessionPrincipal.objects.get(pk=others_principal).email == "staying@example.com"


def _stat(org, source_kind, source_ref, source_name) -> DashboardSessionDailyStat:
    return DashboardSessionDailyStat.objects.create(
        org=org,
        day=DAY,
        graph_id=1,
        graph_name="Orders",
        status="end",
        trigger_type="manual",
        source_kind=source_kind,
        source_ref=source_ref,
        source_name=source_name,
        session_count=3,
        duration_histogram=[0] * DURATION_BUCKET_COUNT,
    )


@pytest.mark.django_db
def test_deleting_a_user_blanks_only_their_name_in_the_session_stats_and_keeps_the_counts(
    actor, deleted_user, other_user, default_org
):
    # API key ids and user ids come from separate sequences, so an API key row may share
    # the deleted user's ref; only the kind tells them apart.
    _stat(default_org, "user", str(deleted_user.pk), "leaving@example.com")
    _stat(default_org, "user", str(other_user.pk), "staying@example.com")
    _stat(default_org, "api_key_user", str(deleted_user.pk), "ci-key")
    _stat(default_org, "plugin", "slack", "slack")

    _delete(actor, deleted_user)

    assert {
        (stat.source_kind, stat.source_ref): (stat.source_name, stat.session_count)
        for stat in DashboardSessionDailyStat.objects.filter(org=default_org)
    } == {
        ("user", str(deleted_user.pk)): ("", 3),
        ("user", str(other_user.pk)): ("staying@example.com", 3),
        ("api_key_user", str(deleted_user.pk)): ("ci-key", 3),
        ("plugin", "slack"): ("slack", 3),
    }


@pytest.mark.django_db
def test_a_rollup_after_the_deletion_names_no_one_for_the_deleted_users_sessions(
    actor, deleted_user, other_user, flow, default_org
):
    _principal(_finished_session(flow), Kind.USER, deleted_user)
    _principal(_finished_session(flow), Kind.USER, other_user)

    _delete(actor, deleted_user)
    roll_up_days(default_org.id, DAY, DAY)

    assert {
        stat.source_name: stat.session_count
        for stat in DashboardSessionDailyStat.objects.filter(org=default_org, source_kind="user")
    } == {"": 1, "staying@example.com": 1}
