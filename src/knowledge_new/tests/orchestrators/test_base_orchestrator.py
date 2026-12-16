import asyncio
import io
import sys

import pytest
import settings
from application.commands import RunIndex, RunSearch
from application.orchestrators.base import AbstractOrchestrator
from bootstrap.logging_setup import configure_logging
from domain.errors import ArtifactStorageError, RagNotFoundError
from domain.models import NaiveSearchConfig
from loguru import logger
from tests.fakes.orchestrator import HeldTeardownOrchestrator

EMBEDDING_API_KEY = "sk-embedding-provider-key"
LLM_API_KEY = "sk-llm-provider-key"
RAG_ID = 42


class CancelledOrchestrator(AbstractOrchestrator):
    async def on_execute(self, command):
        raise asyncio.CancelledError()


@pytest.fixture
def log_messages():
    messages: list[str] = []
    sink_id = logger.add(messages.append, level="INFO", format="{message}")
    yield messages
    logger.remove(sink_id)


@pytest.mark.parametrize(
    "command",
    [
        RunIndex(
            rag_id=RAG_ID,
            document_ids=frozenset({1}),
            embedding_api_key=EMBEDDING_API_KEY,
            llm_api_key=LLM_API_KEY,
        ),
        RunSearch(
            rag_id=RAG_ID,
            query="query",
            search_config=NaiveSearchConfig(search_limit=5, similarity_threshold=0.3),
            embedding_api_key=EMBEDDING_API_KEY,
            llm_api_key=LLM_API_KEY,
        ),
    ],
    ids=["index", "search"],
)
async def test_cancel_log_names_the_rag_without_provider_keys(command, log_messages):
    with pytest.raises(asyncio.CancelledError):
        await CancelledOrchestrator(uow=None).execute(command)

    cancel_log = "".join(log_messages)
    assert f"rag_id={RAG_ID}" in cancel_log
    assert EMBEDDING_API_KEY not in cancel_log
    assert LLM_API_KEY not in cancel_log


def build_embedder(rag_id: int, api_key: str):
    raise RuntimeError("provider rejected the key")


class FailingOrchestrator(AbstractOrchestrator):
    async def on_execute(self, command):
        build_embedder(command.rag_id, command.embedding_api_key)


@pytest.fixture
def service_stderr(monkeypatch):
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(settings, "LOG_LEVEL", "INFO")
    configure_logging()
    yield stderr
    logger.configure(handlers=[{"sink": sys.__stderr__}])


async def test_failure_traceback_keeps_provider_keys_out_of_the_log(service_stderr):
    command = RunIndex(
        rag_id=RAG_ID,
        document_ids=frozenset({1}),
        embedding_api_key=EMBEDDING_API_KEY,
        llm_api_key=LLM_API_KEY,
    )

    with pytest.raises(RuntimeError):
        await FailingOrchestrator(uow=None).execute(command)

    error_log = service_stderr.getvalue()
    assert "provider rejected the key" in error_log
    assert "build_embedder" in error_log
    assert EMBEDDING_API_KEY not in error_log
    assert LLM_API_KEY not in error_log


class RaisingOrchestrator(AbstractOrchestrator):
    def __init__(self, error: Exception):
        super().__init__(uow=None)
        self.error = error
        self.handled_errors: list[Exception] = []

    async def on_execute(self, command):
        raise self.error

    async def on_error(self, command, error):
        self.handled_errors.append(error)


@pytest.fixture
def log_records():
    records = []
    sink_id = logger.add(records.append, level="DEBUG", format="{message}")
    yield records
    logger.remove(sink_id)


@pytest.mark.parametrize(
    ("error", "expected_level", "expect_traceback"),
    [
        pytest.param(RagNotFoundError(rag_id=RAG_ID), "WARNING", False, id="client-error"),
        pytest.param(
            ArtifactStorageError(failed_count=2, prefix=f"graphrag/rag_{RAG_ID}/"),
            "ERROR",
            True,
            id="server-side-domain-error",
        ),
    ],
)
async def test_a_failed_run_is_logged_at_the_level_of_who_caused_it(
    log_records, error, expected_level, expect_traceback
):
    orchestrator = RaisingOrchestrator(error)

    with pytest.raises(type(error)):
        await orchestrator.execute(
            RunIndex(rag_id=RAG_ID, document_ids=frozenset({1}), embedding_api_key=None)
        )

    (record,) = [entry.record for entry in log_records]
    assert record["level"].name == expected_level
    assert (record["exception"] is not None) is expect_traceback
    assert str(error) in record["message"]
    assert orchestrator.handled_errors == [error]


# A run's teardown (`on_cancel`/`on_error`) is held open by an event below, so a test can
# see what the task running `execute` does while the teardown is still going on.

COMMAND = "index RAG 1"


async def _let_the_loop_run() -> None:
    """Give every ready task many steps, so one that could end has ended."""
    for _ in range(20):
        await asyncio.sleep(0)


async def _wait_for(event: asyncio.Event) -> None:
    async with asyncio.timeout(2):
        await event.wait()


async def _end(task: asyncio.Task) -> None:
    """Wait for `task` to end, whatever it ends with; fails the test if it hangs."""
    async with asyncio.timeout(2):
        await asyncio.wait({task})


@pytest.fixture(autouse=True)
async def _release_held_teardowns():
    """A failed test leaves teardowns open; release them so the loop closes."""
    yield
    HeldTeardownOrchestrator.release_all()
    await _let_the_loop_run()


def _run(orchestrator: HeldTeardownOrchestrator) -> asyncio.Task:
    task = asyncio.create_task(orchestrator.execute(COMMAND))
    task.add_done_callback(lambda _: orchestrator.log.append("task ended"))
    return task


@pytest.mark.parametrize("cancels_during_teardown", [2, 3])
async def test_a_cancelled_run_ends_only_after_on_cancel_however_often_it_is_cancelled(
    cancels_during_teardown,
):
    log: list[str] = []
    orchestrator = HeldTeardownOrchestrator("run", log)
    task = _run(orchestrator)
    await _wait_for(orchestrator.started)

    task.cancel()
    await _wait_for(orchestrator.teardown_started)
    for _ in range(cancels_during_teardown):
        task.cancel()
        await _let_the_loop_run()

    assert not task.done()

    orchestrator.release_teardown.set()
    await _end(task)
    assert task.cancelled()
    assert log == ["run started", "run teardown started", "run teardown ended", "task ended"]


async def test_a_cancel_during_on_error_ends_the_run_cancelled_not_with_the_work_error():
    log: list[str] = []
    orchestrator = HeldTeardownOrchestrator("run", log, work_error=RuntimeError("work failed"))
    task = _run(orchestrator)
    await _wait_for(orchestrator.teardown_started)

    task.cancel()
    await _let_the_loop_run()

    assert not task.done()

    orchestrator.release_teardown.set()
    await _end(task)
    assert task.cancelled()
    assert log == ["run started", "run teardown started", "run teardown ended", "task ended"]


async def test_a_teardown_error_of_a_failed_run_is_raised_with_the_work_error_as_its_context():
    work_error = RuntimeError("work failed")
    teardown_error = OSError("storage unreachable")
    orchestrator = HeldTeardownOrchestrator(
        "run", [], work_error=work_error, teardown_error=teardown_error
    )
    orchestrator.release_teardown.set()

    with pytest.raises(OSError) as raised:
        await orchestrator.execute(COMMAND)

    assert raised.value is teardown_error
    assert raised.value.__context__ is work_error


@pytest.mark.parametrize(
    "work_error",
    [None, RuntimeError("work failed")],
    ids=["cancelled-run", "cancel-during-on-error"],
)
async def test_a_cancelled_run_ends_cancelled_even_when_its_teardown_fails(work_error):
    orchestrator = HeldTeardownOrchestrator(
        "run", [], work_error=work_error, teardown_error=OSError("storage unreachable")
    )
    task = _run(orchestrator)
    await _wait_for(orchestrator.started)
    if work_error is None:
        task.cancel()
    await _wait_for(orchestrator.teardown_started)
    if work_error is not None:
        task.cancel()
    await _let_the_loop_run()

    orchestrator.release_teardown.set()
    await _end(task)

    assert task.cancelled()


@pytest.mark.parametrize(
    "work_error", [None, RuntimeError("work failed")], ids=["cancelled-run", "failed-run"]
)
async def test_a_run_whose_teardown_task_is_cancelled_ends_cancelled(work_error):
    orchestrator = HeldTeardownOrchestrator("run", [], work_error=work_error)
    task = _run(orchestrator)
    await _wait_for(orchestrator.started)
    if work_error is None:
        task.cancel()
    await _wait_for(orchestrator.teardown_started)

    # As the loop does at shutdown; the teardown is never released.
    orchestrator.teardown_task.cancel()
    await _end(task)

    assert task.cancelled()
