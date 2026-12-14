import json
from datetime import timedelta

import fakeredis
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tables.models import ApprovalRequest, SessionCheckpoint, SessionStorageFile, StorageFile
from tables.models.graph_models import Graph, GraphOrganization, StartNode
from tables.models.session_models import Session
from tables.services import redis_pubsub


@pytest.fixture
def pubsub_with_redis(monkeypatch):
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    # avoid a live Redis connection in __init__
    monkeypatch.setattr(
        redis_pubsub.RedisPubSub, "_create_redis_client", lambda self: redis_client
    )
    # the handler calls close_old_connections(), which would drop the test's
    # transactional DB connection — no-op it so the handler runs to completion
    monkeypatch.setattr(redis_pubsub, "close_old_connections", lambda: None)
    yield redis_pubsub.RedisPubSub(), redis_client


@pytest.fixture
def running_session(default_org):
    graph = Graph.objects.create(name="pubsub", org=default_org)
    yield Session.objects.create(
        graph=graph, status=Session.SessionStatus.RUN, variables={}
    )


def _status_message(session_id, status, **status_data):
    return {
        "data": json.dumps(
            {"session_id": session_id, "status": status, "status_data": status_data}
        )
    }


def _store_final_variables(redis_client, session_id, variables):
    redis_client.set(
        f"session:{session_id}:final_variables", json.dumps(variables), ex=900
    )


def _fail_with_a_database_error(*args, **kwargs):
    # A real failing statement: on Postgres it aborts the enclosing transaction,
    # which is what a plain mocked exception would not reproduce.
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 / 0")


@pytest.mark.django_db
def test_end_status_stores_variables_read_from_the_final_variables_key(
    pubsub_with_redis, running_session
):
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(
        redis_client, running_session.id, {"final_result": "done", "counter": 3}
    )

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.END)
    )

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.finished_at is not None
    assert running_session.status_data["variables"] == {
        "final_result": "done",
        "counter": 3,
    }
    assert "total_token_usage" in running_session.status_data
    # The key is left to expire, so a second reader still finds it.
    assert redis_client.exists(f"session:{running_session.id}:final_variables")


@pytest.mark.django_db
def test_end_status_handled_twice_keeps_the_variables(
    pubsub_with_redis, running_session
):
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(redis_client, running_session.id, {"final_result": "done"})
    message = _status_message(running_session.id, Session.SessionStatus.END)

    pubsub.session_status_handler(message)
    pubsub.session_status_handler(message)

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.status_data["variables"] == {"final_result": "done"}


@pytest.mark.django_db
def test_run_status_stores_no_variables(pubsub_with_redis, running_session):
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(redis_client, running_session.id, {"final_result": "stale"})

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.RUN)
    )

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.RUN
    assert "variables" not in running_session.status_data


@pytest.mark.django_db
def test_end_status_without_stored_variables_still_ends_the_session(
    pubsub_with_redis, running_session
):
    pubsub, _ = pubsub_with_redis

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.END)
    )

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.finished_at is not None
    assert "variables" not in running_session.status_data


@pytest.mark.django_db
def test_run_then_end_writes_back_declared_org_paths(default_org, pubsub_with_redis):
    pubsub, redis_client = pubsub_with_redis
    graph = Graph.objects.create(
        name="pubsub", org=default_org, enable_persistent_variables=True
    )
    StartNode.objects.create(
        graph=graph,
        variables={
            "variables": {"counter": 0},
            "persistent_variables": {"organization": ["counter"], "user": []},
        },
    )
    GraphOrganization.objects.create(graph=graph, persistent_variables={})
    session = Session.objects.create(
        graph=graph, status=Session.SessionStatus.PENDING, variables={}
    )

    # The real sequence: the session row is still RUN when `end` arrives.
    pubsub.session_status_handler(
        _status_message(session.id, Session.SessionStatus.RUN)
    )
    _store_final_variables(redis_client, session.id, {"counter": 11})
    pubsub.session_status_handler(
        _status_message(session.id, Session.SessionStatus.END)
    )

    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {
        "counter": 11
    }


@pytest.mark.django_db
def test_error_status_links_the_files_the_session_wrote(
    default_org, pubsub_with_redis, running_session
):
    pubsub, redis_client = pubsub_with_redis
    storage_file = StorageFile.objects.create(
        org=default_org, path="report.txt", name="report.txt"
    )
    redis_client.sadd(
        f"session:{running_session.id}:storage_mutations",
        f"{default_org.id}:report.txt",
    )

    pubsub.session_status_handler(
        _status_message(
            running_session.id, Session.SessionStatus.ERROR, error="node crashed"
        )
    )

    assert list(
        SessionStorageFile.objects.filter(session=running_session).values_list(
            "storage_file_id", flat=True
        )
    ) == [storage_file.id]


@pytest.mark.django_db
def test_status_update_for_concurrently_deleted_session_skips_persist(
    default_org, pubsub_with_redis, running_session, mocker
):
    """The bulk_delete race: the row is still there when the handler locks it,
    but gone by its UPDATE, which then affects 0 rows."""
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(redis_client, running_session.id, {"counter": 1})
    StorageFile.objects.create(org=default_org, path="report.txt", name="report.txt")
    redis_client.sadd(
        f"session:{running_session.id}:storage_mutations",
        f"{default_org.id}:report.txt",
    )

    real_filter = redis_pubsub.Session.objects.filter

    def _filter_returning_zero_update(*args, **kwargs):
        queryset = real_filter(*args, **kwargs)
        mocker.patch.object(queryset, "update", return_value=0)
        return queryset

    mocker.patch.object(
        redis_pubsub.Session.objects,
        "filter",
        side_effect=_filter_returning_zero_update,
    )

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.END)
    )

    assert not SessionStorageFile.objects.filter(session=running_session).exists()


@pytest.mark.django_db
def test_end_status_is_committed_when_persisting_results_hits_a_database_error(
    default_org, pubsub_with_redis, running_session, mocker
):
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(redis_client, running_session.id, {"final_result": "done"})
    storage_file = StorageFile.objects.create(
        org=default_org, path="report.txt", name="report.txt"
    )
    redis_client.sadd(
        f"session:{running_session.id}:storage_mutations",
        f"{default_org.id}:report.txt",
    )
    mocker.patch.object(
        pubsub.persistent_variables_service,
        "persist_session_results",
        side_effect=_fail_with_a_database_error,
    )

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.END)
    )

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.finished_at is not None
    assert running_session.status_data["variables"] == {"final_result": "done"}
    # The failed step does not take the next one down with it.
    assert list(
        SessionStorageFile.objects.filter(session=running_session).values_list(
            "storage_file_id", flat=True
        )
    ) == [storage_file.id]


@pytest.mark.django_db
def test_end_status_is_committed_when_linking_storage_files_hits_a_database_error(
    default_org, pubsub_with_redis, running_session, mocker
):
    pubsub, redis_client = pubsub_with_redis
    _store_final_variables(redis_client, running_session.id, {"final_result": "done"})
    StorageFile.objects.create(org=default_org, path="report.txt", name="report.txt")
    redis_client.sadd(
        f"session:{running_session.id}:storage_mutations",
        f"{default_org.id}:report.txt",
    )
    # _save_session_storage_files swallows this error itself, so only the
    # savepoint around it can keep the aborted transaction from undoing `end`.
    mocker.patch.object(
        redis_pubsub.SessionStorageFile.objects,
        "bulk_create",
        side_effect=_fail_with_a_database_error,
    )

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.END)
    )

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.finished_at is not None
    assert running_session.status_data["variables"] == {"final_result": "done"}
    assert not SessionStorageFile.objects.filter(session=running_session).exists()


@pytest.mark.django_db
def test_status_handler_locks_the_session_without_reading_its_large_json_fields(
    pubsub_with_redis, running_session
):
    pubsub, _redis_client = pubsub_with_redis

    with CaptureQueriesContext(connection) as captured:
        pubsub.session_status_handler(
            _status_message(running_session.id, Session.SessionStatus.STOP)
        )

    [locking_query] = [
        query["sql"] for query in captured.captured_queries if "FOR NO KEY UPDATE" in query["sql"]
    ]
    for large_field in ("variables", "status_data"):
        assert f'"tables_session"."{large_field}"' not in locking_query
    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.STOP


def _set_status_updated_at(session, moment):
    Session.objects.filter(pk=session.pk).update(status_updated_at=moment)


@pytest.mark.django_db
def test_status_change_restarts_the_time_to_live_clock(pubsub_with_redis, running_session):
    pubsub, _redis_client = pubsub_with_redis
    an_hour_ago = timezone.now() - timedelta(hours=1)
    Session.objects.filter(pk=running_session.pk).update(status=Session.SessionStatus.PENDING)
    _set_status_updated_at(running_session, an_hour_ago)

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.RUN)
    )

    running_session.refresh_from_db()
    assert running_session.status_updated_at > an_hour_ago + timedelta(minutes=59)


@pytest.mark.django_db
def test_repeated_status_does_not_restart_the_time_to_live_clock(
    pubsub_with_redis, running_session
):
    pubsub, _redis_client = pubsub_with_redis
    an_hour_ago = timezone.now() - timedelta(hours=1)
    _set_status_updated_at(running_session, an_hour_ago)

    pubsub.session_status_handler(_status_message(running_session.id, Session.SessionStatus.RUN))

    running_session.refresh_from_db()
    assert running_session.status_updated_at == an_hour_ago


@pytest.mark.django_db
def test_end_status_links_every_written_file_with_one_lookup(
    default_org, pubsub_with_redis, running_session
):
    pubsub, redis_client = pubsub_with_redis
    written_files = [
        StorageFile.objects.create(org=default_org, path=path, name=path.rsplit("/", 1)[-1])
        for path in ("report.txt", "data/table.csv", "data/chart.png")
    ]
    redis_client.sadd(
        f"session:{running_session.id}:storage_mutations",
        *(f"{default_org.id}:{storage_file.path}" for storage_file in written_files),
        f"{default_org.id}:deleted-before-the-end.txt",
        "not-an-entry",
    )

    with CaptureQueriesContext(connection) as captured:
        pubsub.session_status_handler(
            _status_message(running_session.id, Session.SessionStatus.END)
        )

    storage_file_reads = [
        query["sql"]
        for query in captured.captured_queries
        if query["sql"].startswith('SELECT "tables_storagefile"')
    ]
    assert len(storage_file_reads) == 1
    assert set(
        SessionStorageFile.objects.filter(session=running_session).values_list(
            "storage_file_id", flat=True
        )
    ) == {storage_file.id for storage_file in written_files}


@pytest.mark.django_db
def test_a_run_whose_flow_was_binned_still_records_its_end(pubsub_with_redis, running_session):
    pubsub, redis_client = pubsub_with_redis
    flow = running_session.graph
    flow.enable_persistent_variables = True
    flow.save(update_fields=["enable_persistent_variables"])
    StartNode.objects.create(
        graph=flow,
        variables={
            "variables": {"counter": 0},
            "persistent_variables": {"organization": ["counter"], "user": []},
        },
    )
    GraphOrganization.objects.create(graph=flow, persistent_variables={})
    flow.delete()
    _store_final_variables(redis_client, running_session.id, {"counter": 5})

    pubsub.session_status_handler(_status_message(running_session.id, Session.SessionStatus.END))

    running_session.refresh_from_db()
    assert running_session.status == Session.SessionStatus.END
    assert running_session.finished_at is not None
    assert running_session.graph_id == flow.pk
    # The binned flow's stored values stay as they were when it was binned.
    assert list(
        GraphOrganization.all_objects.filter(graph=flow).values_list("persistent_variables", flat=True)
    ) == [{}]


def _paused(session, status):
    """Put `session` in `status` with the pending request and checkpoint of a pause."""
    Session.objects.filter(pk=session.pk).update(status=status)
    request = ApprovalRequest.objects.create(
        session=session,
        interrupt_id="interrupt-1",
        runtime_node_name="Refund approval #1 #1",
        message="Approve the refund?",
    )
    SessionCheckpoint.objects.create(
        session=session,
        encrypted_data="encrypted checkpoint",
        checkpoint_format="langgraph-jsonplus/1",
        langgraph_version="1.2.11",
        crew_envelope={"tokens_used": 0, "remembered_outputs": []},
        interrupt_id="interrupt-1",
    )
    return request


@pytest.mark.django_db
def test_crews_timeout_of_a_session_waiting_for_approval_is_ignored(
    pubsub_with_redis, running_session
):
    # Crew does not hold a waiting session, so its time-to-live sweep publishes `expired`
    # for it as it does for a session crew lost.
    pubsub, _ = pubsub_with_redis
    request = _paused(running_session, Session.SessionStatus.WAIT_FOR_USER)

    pubsub.session_status_handler(
        _status_message(running_session.id, Session.SessionStatus.EXPIRED)
    )

    running_session.refresh_from_db()
    request.refresh_from_db()
    assert running_session.status == Session.SessionStatus.WAIT_FOR_USER
    assert running_session.finished_at is None
    assert request.status == ApprovalRequest.Status.PENDING
    assert SessionCheckpoint.objects.filter(session=running_session).exists()


# `expired` over `wait_for_user` is never stored (see the test above), so it is not a row here.
@pytest.mark.parametrize("finished", ["stop", "error", "end"])
@pytest.mark.django_db
def test_a_finished_status_over_a_waiting_session_cancels_its_open_request(
    pubsub_with_redis, running_session, finished
):
    pubsub, _ = pubsub_with_redis
    request = _paused(running_session, Session.SessionStatus.WAIT_FOR_USER)

    pubsub.session_status_handler(_status_message(running_session.id, finished))

    running_session.refresh_from_db()
    request.refresh_from_db()
    assert running_session.status == finished
    assert request.status == ApprovalRequest.Status.CANCELLED
    assert request.decided_at is not None
    assert request.decided_by_user_id is None


@pytest.mark.parametrize(
    ("stored", "late"),
    [
        pytest.param("pending", "wait_for_user", id="pause-status-after-the-decision"),
        # Django writes `wait_for_user` to the row before it publishes it.
        pytest.param("run", "wait_for_user", id="wait-for-user-django-never-stored"),
        pytest.param("wait_for_user", "run", id="run-after-the-pause"),
        pytest.param("wait_for_user", "pending", id="pending-after-the-pause"),
        *[
            pytest.param(finished, active, id=f"{active}-does-not-revive-{finished}")
            for finished in ("stop", "end", "error", "expired")
            for active in ("run", "pending")
        ],
        pytest.param("end", "expired", id="expired-does-not-replace-end"),
        pytest.param("error", "expired", id="expired-does-not-replace-error"),
    ],
)
@pytest.mark.django_db
def test_a_late_status_does_not_move_the_session_back(
    pubsub_with_redis, running_session, stored, late
):
    pubsub, _ = pubsub_with_redis
    Session.objects.filter(pk=running_session.pk).update(status=stored)

    pubsub.session_status_handler(_status_message(running_session.id, late))

    running_session.refresh_from_db()
    assert running_session.status == stored


@pytest.mark.parametrize(
    ("incoming", "checkpoint_kept"),
    [
        pytest.param("pending", True, id="kept-while-pending-for-a-resume-retry"),
        pytest.param("run", False, id="deleted-once-crew-runs-it-again"),
        pytest.param("end", False, id="deleted-on-end"),
        pytest.param("error", False, id="deleted-on-error"),
        pytest.param("stop", False, id="deleted-on-stop"),
        pytest.param("expired", False, id="deleted-on-expired"),
    ],
)
@pytest.mark.django_db
def test_the_checkpoint_of_a_decided_session_is_released_once_it_runs_or_ends(
    pubsub_with_redis, running_session, incoming, checkpoint_kept
):
    pubsub, _ = pubsub_with_redis
    # Decided: Django set the session `pending` and sent the resume to crew.
    _paused(running_session, Session.SessionStatus.PENDING)

    pubsub.session_status_handler(_status_message(running_session.id, incoming))

    running_session.refresh_from_db()
    assert running_session.status == incoming
    assert SessionCheckpoint.objects.filter(session=running_session).exists() is checkpoint_kept
