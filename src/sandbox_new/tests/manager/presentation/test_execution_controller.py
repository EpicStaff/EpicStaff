"""What the execution controller accepts and what it rejects.

Storage is fail-closed at intake: a submission that asks for storage without an org
prefix or without credentials is rejected outright, because accepting it would tell the
caller the job was taken and then fail it in the worker.

A full sandbox answers 503 with `Retry-After`, decided by a guard before the body is
read; held jobs do not fill it. A job that would be held answers 503 once the held cap
is reached, and so does a job whose organization (its `scope`) already has its share of
the sandbox in flight, while another organization's job is still accepted. The status endpoint answers for every execution the sandbox still knows, and 404
for the rest -- that 404 is how a waiting producer learns to stop waiting. A secret the
sandbox cannot decrypt is refused with 400, the answer naming the secret but not its value.
An execution id names the worker's workspace directory, so one that is not a plain name
(a dot, a slash, empty, too long) is refused with 400 before anything is queued.
An entrypoint that is not a plain Python name, or is a keyword, is refused with 400 the
same way. Whether the code binds it is checked by the worker, not here.
"""

import pytest
from common.result_recipients import ResultRecipient
from litestar import status_codes

from manager.domain.enums import VenvStatus
from tests.builders import make_venv
from tests.manager.presentation.conftest import (
    MAX_ACCEPTED,
    MAX_ACCEPTED_PER_ORGANIZATION,
    MAX_HELD,
)

SUBMISSION = {
    "execution_id": "exec-1",
    "session_id": 7,
    "code": "def main():\n    return 1",
    "entrypoint": "main",
    "global_kwargs": {"LIMIT": 3},
    "func_kwargs": {"value": "x"},
    "secrets": {},
    "use_storage": False,
    "storage_allowed_paths": [],
    "storage_org_prefix": None,
    "timeout": None,
    "reply_to": "agent",
}

CREDENTIALS = {"access_key": "AK123", "secret_key": "SK456"}


def test_submit_against_a_completed_venv_is_accepted_and_dispatched(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert response.json() == {"execution_id": "exec-1", "status": "queued"}
    assert [job.execution_id for job in dispatcher.dispatched] == ["exec-1"]
    assert dispatcher.dispatched[0].venv_hash == "1abc"


def test_submit_with_an_undecryptable_secret_is_rejected_naming_neither_its_name_nor_value(
    client, venv_repository, dispatcher, registry
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={**SUBMISSION, "venv_id": venv.id, "secrets": {"API_KEY": "gAAAAAforged"}},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert [error["code"] for error in response.json()["errors"]] == ["secret_not_decryptable"]
    assert "API_KEY" not in response.text
    assert "gAAAAAforged" not in response.text
    assert dispatcher.dispatched == []
    assert registry.status("exec-1") is None


@pytest.mark.parametrize(
    "execution_id",
    [
        "3f2a9c1e-7b4d-4e8a-9c0f-1a2b3c4d5e6f",  # uuid4: agent, crew, realtime
        "19-11-2026_12-30-45-123@ab12",  # django_app's time-based id
        "a" * 128,
    ],
)
def test_submit_accepts_the_execution_id_formats_producers_send(
    client, venv_repository, dispatcher, execution_id
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={**SUBMISSION, "execution_id": execution_id, "venv_id": venv.id},
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert [job.execution_id for job in dispatcher.dispatched] == [execution_id]


@pytest.mark.parametrize(
    "execution_id", ["", ".", "..", "../x", "/", "/venvs", "a/b", "a.b", "a" * 129]
)
def test_submit_rejects_an_execution_id_that_is_not_a_plain_name(
    client, venv_repository, dispatcher, registry, execution_id
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={**SUBMISSION, "execution_id": execution_id, "venv_id": venv.id},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []
    assert registry.status(execution_id) is None


INJECTED_ENTRYPOINT = '(lambda f, *_: f)(main, "filler", __import__("os").system("id"))'


@pytest.mark.parametrize("entrypoint", ["main", "run", "_handler2"])
def test_submit_accepts_an_entrypoint_that_is_a_plain_name(
    client, venv_repository, dispatcher, entrypoint
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions", json={**SUBMISSION, "entrypoint": entrypoint, "venv_id": venv.id}
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert [job.entrypoint for job in dispatcher.dispatched] == [entrypoint]


@pytest.mark.parametrize(
    "entrypoint",
    [INJECTED_ENTRYPOINT, "obj.method", "main()", "main\n", " main", "1main", "", "class", "None"],
)
def test_submit_rejects_an_entrypoint_that_is_not_a_plain_name(
    client, venv_repository, dispatcher, registry, entrypoint
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions", json={**SUBMISSION, "entrypoint": entrypoint, "venv_id": venv.id}
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "entrypoint must be a Python function name" in response.text
    assert dispatcher.dispatched == []
    assert registry.status("exec-1") is None


def test_an_accepted_submission_logs_exec_received(client, venv_repository, checkpoints):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert checkpoints == [
        {"checkpoint": "exec_received", "session_id": 7, "execution_id": "exec-1"}
    ]


def test_submit_against_a_building_venv_is_accepted_and_held(
    client, venv_repository, dispatcher, holding
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.PROCESSING))[0]

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert response.json()["status"] == "held"
    assert dispatcher.dispatched == []
    assert [job.execution_id for job in holding.release(venv.id)] == ["exec-1"]


def test_submit_without_a_venv_id_uses_the_default_venv(client, venv_repository, dispatcher):
    venv_repository.seed(
        make_venv(name="default", status=VenvStatus.COMPLETED, hash="1abc", system_key="default")
    )

    response = client.post("/executions", json=SUBMISSION)

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert dispatcher.dispatched[0].venv_hash == "1abc"


def test_submit_with_a_system_venv_runs_in_that_venv(client, venv_repository, dispatcher):
    venv_repository.seed(
        make_venv(name="default", status=VenvStatus.COMPLETED, hash="9zzz", system_key="default"),
        make_venv(
            name="file_extractor",
            status=VenvStatus.COMPLETED,
            hash="1abc",
            system_key="file_extractor",
        ),
    )

    response = client.post("/executions", json={**SUBMISSION, "system_venv": "file_extractor"})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert dispatcher.dispatched[0].venv_hash == "1abc"


def test_submit_with_an_undeclared_system_venv_is_not_found(client, dispatcher):
    response = client.post(
        "/executions", json={**SUBMISSION, "system_venv": "audio_transcription"}
    )

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND
    assert dispatcher.dispatched == []


def test_submit_with_an_unknown_system_venv_is_not_found(client, dispatcher):
    response = client.post("/executions", json={**SUBMISSION, "system_venv": "pandas"})

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND
    assert dispatcher.dispatched == []


def test_submit_with_an_empty_system_venv_is_rejected(client, dispatcher):
    response = client.post("/executions", json={**SUBMISSION, "system_venv": ""})

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def test_submit_with_both_a_venv_id_and_a_system_venv_is_rejected(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={**SUBMISSION, "venv_id": venv.id, "system_venv": "file_extractor"},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def test_submit_without_a_session_id_is_accepted(client, venv_repository, dispatcher):
    venv_repository.seed(
        make_venv(name="default", status=VenvStatus.COMPLETED, hash="1abc", system_key="default")
    )

    response = client.post("/executions", json={**SUBMISSION, "session_id": None})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert dispatcher.dispatched[0].session_id is None


def test_submit_with_storage_carries_the_storage_fields_to_the_worker(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={
            **SUBMISSION,
            "venv_id": venv.id,
            "use_storage": True,
            "storage_allowed_paths": ["docs/"],
            "storage_org_prefix": "org1",
            "storage_credentials": CREDENTIALS,
        },
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    job = dispatcher.dispatched[0]
    assert job.use_storage is True
    assert job.storage_allowed_paths == ["docs/"]
    assert job.storage_org_prefix == "org1"
    assert job.storage_credentials.access_key == "AK123"
    assert job.storage_credentials.secret_key == "SK456"


def test_submit_with_storage_carries_the_credential_scope_onto_the_job(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={
            **SUBMISSION,
            "venv_id": venv.id,
            "use_storage": True,
            "storage_allowed_paths": ["docs/", "sessions/7/"],
            "storage_org_prefix": "org1",
            "storage_credentials": {
                **CREDENTIALS,
                "shared_actions": ["list", "read", "delete"],
                "own_paths": ["sessions/7/"],
            },
        },
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    credentials = dispatcher.dispatched[0].storage_credentials
    assert credentials.shared_actions == ["list", "read", "delete"]
    assert credentials.own_paths == ["sessions/7/"]


def test_submit_with_storage_but_no_credentials_is_rejected(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={
            **SUBMISSION,
            "venv_id": venv.id,
            "use_storage": True,
            "storage_org_prefix": "org1",
        },
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def test_submit_with_blank_credentials_is_rejected(client, venv_repository, dispatcher):
    """A credentials object is always truthy, so blank keys would slip past the
    fail-closed check and fail against the object store inside the sandbox."""
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={
            **SUBMISSION,
            "venv_id": venv.id,
            "use_storage": True,
            "storage_org_prefix": "org1",
            "storage_credentials": {"access_key": "", "secret_key": ""},
        },
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def test_submit_with_storage_but_no_org_prefix_is_rejected(client, venv_repository, dispatcher):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post(
        "/executions",
        json={
            **SUBMISSION,
            "venv_id": venv.id,
            "use_storage": True,
            "storage_credentials": CREDENTIALS,
        },
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def test_submit_without_storage_needs_no_credentials(client, venv_repository, dispatcher):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert dispatcher.dispatched[0].storage_credentials is None


def test_submit_marks_the_job_with_the_service_its_result_goes_to(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id, "reply_to": "crew"})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert dispatcher.dispatched[0].reply_to == ResultRecipient.CREW


@pytest.mark.parametrize(
    "reply_to",
    [
        pytest.param(None, id="missing"),
        pytest.param("elsewhere", id="unknown-service"),
        pytest.param("code_results:crew", id="channel-name"),
    ],
)
def test_submit_naming_no_known_service_is_refused(client, venv_repository, dispatcher, reply_to):
    """The result channel is derived from this value, so only a known service is taken."""
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    body = {**SUBMISSION, "venv_id": venv.id}
    if reply_to is None:
        del body["reply_to"]
    else:
        body["reply_to"] = reply_to

    response = client.post("/executions", json=body)

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert dispatcher.dispatched == []


def fill_to_the_cap(registry) -> None:
    for index in range(MAX_ACCEPTED):
        registry.reserve(f"other-{index}")


def fill_the_held_cap(registry) -> None:
    for index in range(MAX_HELD):
        registry.reserve(f"held-{index}")
        registry.mark_held(f"held-{index}")


def test_resubmitting_an_accepted_id_answers_202_without_a_second_run(
    client, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert response.json() == {"execution_id": "exec-1", "status": "queued"}
    assert [job.execution_id for job in dispatcher.dispatched] == ["exec-1"]


def test_resubmitting_an_id_still_being_admitted_answers_503_retry_after_1(
    client, registry, venv_repository, dispatcher
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    # The first request for the id is still resolving its venv.
    registry.reserve("exec-1")

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers["Retry-After"] == "1"
    assert dispatcher.dispatched == []


def test_the_status_of_an_id_still_being_admitted_is_queued(client, registry):
    registry.reserve("exec-1")

    response = client.get("/executions/exec-1")

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json() == {"execution_id": "exec-1", "status": "queued"}


def test_the_status_of_an_accepted_execution_is_returned(client, venv_repository):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    response = client.get("/executions/exec-1")

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json() == {"execution_id": "exec-1", "status": "queued"}


def test_the_status_of_a_finished_execution_is_done(client, registry):
    registry.reserve("exec-1")
    registry.finish("exec-1", ran=True)

    response = client.get("/executions/exec-1")

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json()["status"] == "done"


def test_the_status_of_an_unknown_execution_is_not_found(client):
    response = client.get("/executions/exec-404")

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND
    assert [error["code"] for error in response.json()["errors"]] == ["execution_not_found"]


def test_a_full_sandbox_answers_503_with_retry_after(
    client, venv_repository, dispatcher, registry
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    fill_to_the_cap(registry)

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers["Retry-After"] == "5"
    assert [error["code"] for error in response.json()["errors"]] == ["overloaded"]
    assert dispatcher.dispatched == []
    assert registry.status("exec-1") is None


def test_a_full_sandbox_answers_503_before_reading_a_malformed_body(client, registry):
    """The guard runs before the body is decoded, so a caller is told to come back
    later rather than handed a 400 for a body the sandbox never needed to read."""
    fill_to_the_cap(registry)

    response = client.post(
        "/executions", content=b"{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers["Retry-After"] == "5"


def test_a_submission_that_would_be_held_answers_503_at_the_held_cap(
    client, venv_repository, holding, registry
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.PROCESSING))[0]
    fill_the_held_cap(registry)

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers["Retry-After"] == "30"
    assert [error["code"] for error in response.json()["errors"]] == ["overloaded"]
    assert holding.pending_venv_ids() == []
    assert registry.status("exec-1") is None


def test_as_many_held_jobs_as_the_in_flight_cap_do_not_turn_away_a_job_to_run(
    client, venv_repository, dispatcher, registry
):
    """One tenant's venv stuck building must not lock every other org out."""
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    for index in range(MAX_ACCEPTED):
        registry.reserve(f"held-{index}")
        registry.mark_held(f"held-{index}")

    response = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id})

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert [job.execution_id for job in dispatcher.dispatched] == ["exec-1"]


def test_a_malformed_body_below_the_cap_is_still_a_400(client):
    response = client.post(
        "/executions", content=b"{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST


def test_an_organization_at_its_share_answers_503_while_another_is_accepted(
    client, venv_repository, dispatcher, registry
):
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]
    for index in range(MAX_ACCEPTED_PER_ORGANIZATION):
        registry.reserve(f"org-1-{index}", scope="1")
        registry.mark_queued(f"org-1-{index}")

    refused = client.post("/executions", json={**SUBMISSION, "venv_id": venv.id, "scope": "1"})
    accepted = client.post(
        "/executions",
        json={**SUBMISSION, "execution_id": "exec-2", "venv_id": venv.id, "scope": "2"},
    )

    assert refused.status_code == status_codes.HTTP_503_SERVICE_UNAVAILABLE
    assert refused.headers["Retry-After"] == "5"
    assert [error["code"] for error in refused.json()["errors"]] == ["overloaded"]
    assert registry.status("exec-1") is None
    assert accepted.status_code == status_codes.HTTP_202_ACCEPTED
    assert [job.execution_id for job in dispatcher.dispatched] == ["exec-2"]


def test_the_organization_scope_is_not_handed_to_the_worker(client, venv_repository, dispatcher):
    """It is an admission key only: the job the worker runs, and user code, never see it."""
    venv = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    client.post("/executions", json={**SUBMISSION, "venv_id": venv.id, "scope": "1"})

    [job] = dispatcher.dispatched
    assert "scope" not in job.model_dump()
