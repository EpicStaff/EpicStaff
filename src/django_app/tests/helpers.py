import json
import queue
import threading
from concurrent.futures import Executor, Future
from io import BytesIO
from time import monotonic, sleep
from typing import Any, Callable

from asgiref.sync import async_to_sync
from django.db import connection

from tables.models.graph_models import Edge, EndNode, Graph, StartNode


def data_to_json_file(data, filename):
    json_bytes = json.dumps(data, indent=4).encode("utf-8")
    file_obj = BytesIO(json_bytes)
    file_obj.name = filename
    file_obj.seek(0)
    return file_obj


def start_to_end_graph(name: str, org) -> Graph:
    """A flow that runs and uses nothing: a start node wired to an end node.

    run_session refuses a start node that leads nowhere."""
    graph = Graph.objects.create(name=name, org=org)
    start_node = StartNode.objects.create(graph=graph, variables={})
    end_node = EndNode.objects.create(graph=graph, output_map={})
    Edge.objects.create(graph=graph, start_node_id=start_node.pk, end_node_id=end_node.pk)
    return graph


def run_concurrently(targets: list[Callable]) -> list:
    """Runs each callable in `targets` in its own real thread (own DB
    connection each), synchronized to start together via a Barrier to
    maximize actual lock contention, and returns the collected per-thread
    results (return value, or the raised exception) in completion order.
    """
    n = len(targets)
    results: "queue.Queue" = queue.Queue()
    barrier = threading.Barrier(n)

    def _worker(target: Callable):
        try:
            barrier.wait(timeout=10)
            results.put(target())
        except Exception as exc:  # noqa: BLE001 - surfaced to the test via queue
            results.put(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=_worker, args=(t,)) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    return [results.get(timeout=1) for _ in range(n)]


class ConcurrentCall:
    """One call in its own thread and database connection, for a test of what waits for what.

    Only for a `django_db(transaction=True)` test: the call sees committed rows only."""

    _TIMEOUT_SECONDS = 15

    def __init__(self, call: Callable[[], Any]):
        self._call = call
        self._future: Future = Future()
        self._backend_pid: queue.Queue[int] = queue.Queue()
        # daemon: a call that never ends fails its test, not the whole run.
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"SET lock_timeout = '{self._TIMEOUT_SECONDS}s'")
                cursor.execute("SELECT pg_backend_pid()")
                self._backend_pid.put(cursor.fetchone()[0])
            self._future.set_result(self._call())
        except BaseException as error:  # noqa: BLE001 - raised again by result()
            self._future.set_exception(error)
        finally:
            connection.close()

    def start_and_wait_until_blocked(self) -> None:
        """Start the call and return once it waits for a lock another connection holds."""
        self._thread.start()
        backend_pid = self._backend_pid.get(timeout=self._TIMEOUT_SECONDS)
        deadline = monotonic() + self._TIMEOUT_SECONDS
        while monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_blocking_pids(%s)", [backend_pid])
                if cursor.fetchone()[0]:
                    return
            if self._future.done():
                raise AssertionError(f"The call never waited for a lock: {self._future}")
            sleep(0.02)
        raise AssertionError("The call neither finished nor waited for a lock")

    def result(self) -> Any:
        """Return what the call returned, or raise what it raised."""
        return self._future.result(timeout=self._TIMEOUT_SECONDS)


class InlineExecutor(Executor):
    """Run each submitted callable at once, on the calling thread.

    Background jobs then finish before `submit` returns, inside the test's
    database transaction, so tests stay deterministic and see their effects.
    """

    def submit(self, fn, /, *args, **kwargs):
        future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)
        return future


def _unrestricted_export_policy():
    from rbac.access.effective import EffectivePermissions
    from import_export.permissions import ExportAccessPolicy

    return ExportAccessPolicy(
        EffectivePermissions(is_superadmin=True, role=None, by_resource={}), org_id=None
    )


UNRESTRICTED_EXPORT_POLICY = _unrestricted_export_policy()


def id_mapper_without_secret_binding():
    """An IDMapper for a test that runs a strategy saving Python code and is not about secrets.

    Every caller of such a strategy has to choose a secret binder; `NoSecretBinding` saves
    the code bound to no secret and creates none."""
    from import_export.id_mapper import IDMapper
    from tables.services.secrets.declaration_binder import NoSecretBinding

    id_mapper = IDMapper()
    id_mapper.secret_binder = NoSecretBinding()
    return id_mapper


def streamed_chunks(response) -> list[bytes]:
    """The chunks of a streaming response, collected the way a server sends them.

    Views stream through an async iterator, which the sync test client leaves unread."""

    async def collect():
        return [chunk async for chunk in response]

    return async_to_sync(collect)()


def streamed_body(response) -> bytes:
    return b"".join(streamed_chunks(response))
