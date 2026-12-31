"""Behavior of the Redis result publisher, against fakeredis.

The result payload shape is a contract with consumers that already exist (crew reads
``result_data``), so the assertions name every key. A result flagged for crew goes to
crew's own channel and nowhere else, which is what keeps crew from sifting through every
other service's results. Mutations go to their own channel and only when there is
something to report, whichever result channel carried the result.
"""

import asyncio
import json

import fakeredis.aioredis
import pytest

from common.contracts import ExecutionResultMessage, StorageMutationsMessage
from common.failure_codes import SandboxFailureCode
from common.result_recipients import ResultRecipient
from manager.infrastructure.transport.queue_job_failure_sink import QueueJobFailureSink
from manager.infrastructure.transport.redis_result_publisher import RedisResultPublisher

RESULT_CHANNEL = "code:results"
AGENT_RESULT_CHANNEL = "code:results:agent"
CREW_RESULT_CHANNEL = "code:results:crew"
MUTATION_CHANNEL = "storage:mutations"


async def next_payload(pubsub, *, attempts: int = 50) -> dict | None:
    """Poll the subscription until a message arrives, or give up.

    Proving a message is absent needs far fewer attempts than waiting for one: the
    publish is already awaited by the time we poll, so a handful of passes settles it.
    Polling the full count for every negative assertion would cost seconds per test.
    """
    for _ in range(attempts):
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05)
        if message is not None:
            return json.loads(message["data"])
    return None


@pytest.fixture
async def redis():
    client = fakeredis.aioredis.FakeRedis()
    yield client
    await client.aclose()


@pytest.fixture
def publisher(redis) -> RedisResultPublisher:
    return RedisResultPublisher(
        redis,
        result_channel=RESULT_CHANNEL,
        mutation_channel=MUTATION_CHANNEL,
    )


async def subscribe(redis, channel):
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel)
    return pubsub


async def test_the_result_payload_uses_the_keys_consumers_already_read(redis, publisher):
    pubsub = await subscribe(redis, AGENT_RESULT_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            result="42",
            stdout="out",
            stderr="err",
            returncode=0,
            reply_to=ResultRecipient.AGENT,
        )
    )

    assert await next_payload(pubsub) == {
        "execution_id": "exec-1",
        "result_data": "42",
        "stdout": "out",
        "stderr": "err",
        "returncode": 0,
        "error": None,
    }


@pytest.mark.parametrize(
    ("returncode", "failure_code", "outcome"),
    [
        (0, None, "ok"),
        (3, None, "failed"),
        # A failure that ran, or one with no BENCH label of its own, is just failed.
        (1, "server_error", "failed"),
        (1, "result_too_large", "failed"),
        (1, "venv_failed", "venv_failed"),
        (1, "dispatch_failed", "dispatch_failed"),
        (1, "hold_timeout", "hold_timeout"),
        (1, "worker_lost", "worker_lost"),
        (1, "overloaded", "overloaded"),
    ],
)
async def test_exec_published_reports_the_outcome_and_keeps_it_off_the_payload(
    redis, publisher, checkpoints, returncode, failure_code, outcome
):
    pubsub = await subscribe(redis, AGENT_RESULT_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            reply_to=ResultRecipient.AGENT,
            returncode=returncode,
            session_id=7,
            failure_code=failure_code,
        )
    )

    payload = await next_payload(pubsub)
    assert set(payload) == {
        "execution_id",
        "result_data",
        "stdout",
        "stderr",
        "returncode",
        "error",
    }
    assert checkpoints == [
        {
            "checkpoint": "exec_published",
            "session_id": 7,
            "execution_id": "exec-1",
            "outcome": outcome,
        }
    ]


async def test_mutations_are_published_on_their_own_channel(redis, publisher):
    results = await subscribe(redis, AGENT_RESULT_CHANNEL)
    mutations = await subscribe(redis, MUTATION_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            reply_to=ResultRecipient.AGENT,
            mutations=StorageMutationsMessage(
                org_prefix="org1", session_id=7, mutations=[{"path": "docs/a.txt"}]
            ),
        )
    )

    assert await next_payload(results) is not None
    assert await next_payload(mutations) == {
        "execution_id": "exec-1",
        "org_prefix": "org1",
        "session_id": 7,
        "mutations": [{"path": "docs/a.txt"}],
    }


async def test_no_mutation_message_without_mutations(redis, publisher):
    mutations = await subscribe(redis, MUTATION_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(execution_id="exec-1", reply_to=ResultRecipient.AGENT)
    )

    assert await next_payload(mutations, attempts=5) is None


async def test_no_mutation_message_for_an_empty_mutation_list(redis, publisher):
    mutations = await subscribe(redis, MUTATION_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            reply_to=ResultRecipient.AGENT,
            mutations=StorageMutationsMessage(org_prefix="org1", session_id=7, mutations=[]),
        )
    )

    assert await next_payload(mutations, attempts=5) is None


@pytest.mark.parametrize("recipient", list(ResultRecipient))
async def test_a_result_goes_only_to_the_channel_of_the_service_it_names(
    redis, publisher, recipient
):
    channels = {
        other: await subscribe(redis, f"{RESULT_CHANNEL}:{other}") for other in ResultRecipient
    }

    await publisher.publish(
        ExecutionResultMessage(execution_id="exec-1", result="42", returncode=0, reply_to=recipient)
    )

    assert (await next_payload(channels.pop(recipient)))["result_data"] == "42"
    for other_channel in channels.values():
        assert await next_payload(other_channel, attempts=5) is None


async def test_a_crew_result_still_reports_its_mutations_on_the_mutation_channel(redis, publisher):
    mutations = await subscribe(redis, MUTATION_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            reply_to=ResultRecipient.CREW,
            mutations=StorageMutationsMessage(
                org_prefix="org1", session_id=7, mutations=[{"path": "docs/a.txt"}]
            ),
        )
    )

    assert await next_payload(mutations) == {
        "execution_id": "exec-1",
        "org_prefix": "org1",
        "session_id": 7,
        "mutations": [{"path": "docs/a.txt"}],
    }


SERVER_ERROR = "The code couldn't run because of a server error."


async def test_a_job_the_manager_failed_is_published_with_its_error_and_an_empty_stderr(
    redis, publisher
):
    pubsub = await subscribe(redis, AGENT_RESULT_CHANNEL)
    result_queue: asyncio.Queue[ExecutionResultMessage] = asyncio.Queue()
    await QueueJobFailureSink(result_queue).fail(
        "exec-1",
        SandboxFailureCode.VENV_FAILED,
        session_id=7,
        reply_to=ResultRecipient.AGENT,
    )

    await publisher.publish(result_queue.get_nowait())

    payload = await next_payload(pubsub)
    assert payload["error"] == {"code": "venv_failed", "detail": "Couldn't install the libraries."}
    assert payload["stderr"] == ""
    assert payload["returncode"] == 1


@pytest.mark.parametrize(
    ("failure_code", "detail"),
    [
        ("timed_out", "The code ran longer than its time limit and was stopped."),
        # A code from a worker newer than this manager is still answered, as a server error.
        ("a_code_this_manager_does_not_know", SERVER_ERROR),
    ],
)
async def test_a_worker_failure_is_published_as_its_code_and_the_text_for_it(
    redis, publisher, failure_code, detail
):
    pubsub = await subscribe(redis, CREW_RESULT_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            returncode=1,
            failure_code=failure_code,
            reply_to=ResultRecipient.CREW,
        )
    )

    payload = await next_payload(pubsub)
    assert payload["error"] == {"code": failure_code, "detail": detail}


async def test_only_the_failures_a_user_can_do_nothing_about_read_as_a_server_error(
    redis, publisher
):
    """A new code gets a text of its own, or is added here on purpose."""
    pubsub = await subscribe(redis, AGENT_RESULT_CHANNEL)
    generic = set()
    for code in SandboxFailureCode:
        await publisher.publish(
            ExecutionResultMessage(
                execution_id="exec-1",
                returncode=1,
                failure_code=code,
                reply_to=ResultRecipient.AGENT,
            )
        )
        error = (await next_payload(pubsub))["error"]
        assert error["code"] == code
        if error["detail"] == SERVER_ERROR:
            generic.add(code)

    assert generic == {
        SandboxFailureCode.SERVER_ERROR,
        SandboxFailureCode.STORAGE_SCOPE_MISSING,
        SandboxFailureCode.VENV_MISSING,
        SandboxFailureCode.UNSAFE_CONTROL_FILE,
        SandboxFailureCode.DISPATCH_FAILED,
    }


async def test_a_result_the_sandbox_did_not_fail_is_published_without_an_error(
    redis, publisher
):
    pubsub = await subscribe(redis, AGENT_RESULT_CHANNEL)

    await publisher.publish(
        ExecutionResultMessage(
            execution_id="exec-1",
            returncode=1,
            stderr="Traceback ...",
            reply_to=ResultRecipient.AGENT,
        )
    )

    payload = await next_payload(pubsub)
    assert payload["error"] is None
    assert payload["stderr"] == "Traceback ..."
