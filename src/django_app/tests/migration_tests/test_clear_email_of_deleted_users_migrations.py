"""The data migrations that remove the emails deleted accounts left behind.

The first clears the email on session principals whose user is gone; the second blanks
the name of user rows in the dashboard's daily session statistics that belong to no
existing user, keeping the rows and their counts.

The migrations' functions are called directly with the live app registry: they only
read fields that exist before and after them (makemigrations --check covers their
place in the migration graph).
"""

from datetime import UTC, date, datetime
from importlib import import_module

import pytest
from django.apps import apps
from django.db import connection

from dashboard.models import DURATION_BUCKET_COUNT, DashboardSessionDailyStat
from tables.models import Graph, Session
from tables.models.session_models import SessionPrincipal

principals_migration = import_module("tables.migrations.0323_clear_email_of_deleted_users_from_session_principals")
stats_migration = import_module("dashboard.migrations.0002_clear_email_of_deleted_users_from_session_stats")

PASSWORD = "StrongPass123!"
DAY = date(2026, 11, 19)


@pytest.fixture
def flow(default_org):
    return Graph.objects.create(name="Deleted user flow", org=default_org)


@pytest.fixture
def existing_user(db, django_user_model):
    return django_user_model.objects.create_user(email="staying@example.com", password=PASSWORD)


@pytest.fixture
def deleted_user_id(db, django_user_model):
    user = django_user_model.objects.create_user(email="leaving@example.com", password=PASSWORD)
    user_id = user.pk
    user.delete()
    return user_id


def _principal(flow, user, email) -> SessionPrincipal:
    session = Session.objects.create(
        graph=flow,
        status=Session.SessionStatus.END,
        status_updated_at=datetime(DAY.year, DAY.month, DAY.day, 12, tzinfo=UTC),
    )
    return SessionPrincipal.objects.create(
        session=session, kind=SessionPrincipal.ActionKind.USER, user=user, email=email
    )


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
        duration_seconds_sum=42,
        duration_histogram=[1] * DURATION_BUCKET_COUNT,
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
    )


def _run_stats_migration() -> None:
    # The migration takes a lock through the schema editor, so it needs a real one.
    with connection.schema_editor() as schema_editor:
        stats_migration.blank_source_name_of_deleted_users(apps, schema_editor)


@pytest.mark.django_db
def test_principals_without_a_user_lose_their_email_and_principals_with_one_keep_it(flow, existing_user):
    orphaned = _principal(flow, user=None, email="leaving@example.com")
    kept = _principal(flow, user=existing_user, email="staying@example.com")

    principals_migration.clear_email_of_principals_without_user(apps, None)

    orphaned.refresh_from_db()
    kept.refresh_from_db()
    assert orphaned.email is None
    assert kept.email == "staying@example.com"


@pytest.mark.django_db
def test_only_user_rows_of_no_existing_user_are_blanked(default_org, existing_user, deleted_user_id):
    # API key ids and user ids come from separate sequences, so an API key row may carry
    # a deleted user's id as its ref; only the kind marks a row as a user row.
    _stat(default_org, "user", "", "sessions-user-gone@example.com")
    _stat(default_org, "user", str(deleted_user_id), "leaving@example.com")
    _stat(default_org, "user", str(existing_user.pk), "staying@example.com")
    _stat(default_org, "api_key_user", str(deleted_user_id), "ci-key")
    _stat(default_org, "api_key_system", "", "system-key")
    _stat(default_org, "plugin", "slack", "slack")

    _run_stats_migration()

    assert {
        (stat.source_kind, stat.source_ref): stat.source_name
        for stat in DashboardSessionDailyStat.objects.filter(org=default_org)
    } == {
        ("user", ""): "",
        ("user", str(deleted_user_id)): "",
        ("user", str(existing_user.pk)): "staying@example.com",
        ("api_key_user", str(deleted_user_id)): "ci-key",
        ("api_key_system", ""): "system-key",
        ("plugin", "slack"): "slack",
    }


@pytest.mark.django_db
def test_a_blanked_row_keeps_its_counts(default_org, deleted_user_id):
    stat = _stat(default_org, "user", str(deleted_user_id), "leaving@example.com")

    _run_stats_migration()

    stat.refresh_from_db()
    assert stat.source_name == ""
    assert (
        stat.session_count,
        stat.duration_seconds_sum,
        stat.duration_histogram,
        stat.prompt_tokens,
        stat.completion_tokens,
        stat.total_tokens,
    ) == (3, 42, [1] * DURATION_BUCKET_COUNT, 100, 50, 150)
    assert DashboardSessionDailyStat.objects.filter(org=default_org).count() == 1
