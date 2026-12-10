"""The market check's child process: its limits stop a file that costs too much, the parent reads
only how it ended, and the child runs without django_app's code or environment.

The real child sets a 1 GiB address-space limit, which macOS refuses, so the tests that run it are
Linux only (production runs in the Linux image). The tests of how the parent reads the child's
end use small stand-in scripts and run anywhere; the ones that misbehave under the limits load the
real child's `set_limits` first, so the limits they hit are the ones the parent asked for.
"""

import copy
import json
import os
import sys
import textwrap
from pathlib import Path

import pytest
from epicstaff_plugin.signing import generate_secret_key
from plugins.exceptions import MarketError
from plugins.market.market_check_child import MAX_PINNED_KEYS
from plugins.market.market_fetcher import FetchedMarketFile
from plugins.market.market_isolated_check import CHILD_SCRIPT, IsolatedMarketCheck
from plugins.market.market_sync_job import MarketSyncJob
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import MarketListing, MarketSource

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_URL,
    MarketFolder,
    market,
    market_key,
    market_server,
    run_sync,
)

requires_linux = pytest.mark.skipif(
    sys.platform != "linux",
    reason="The check's child sets a 1 GiB address-space limit, which only Linux allows; "
    "production runs it in the Linux image",
)
DJANGO_APP_ROOT = Path(__file__).resolve().parents[2]
INDEX_CAP = 16 * 1024 * 1024


@pytest.fixture
def tmp_path(tmp_path_factory) -> Path:
    """A new directory for each test: the suite's own `tmp_path` is one shared folder, where a
    marker another run left would pass for this test's."""
    return tmp_path_factory.mktemp("isolated-check")


def _files(market: MarketFolder, *kinds: str) -> dict:
    names = {"market": "market.json", "index": "index.json", "revocations": "revocations.json"}
    return {
        kind: FetchedMarketFile(raw=market.read(names[kind]), signature=market.read(f"{names[kind]}.minisig"))
        for kind in kinds
    }


def _script(tmp_path: Path, body: str) -> Path:
    """A stand-in child: `body` after the real child's limits are set from the parent's arguments
    (when `body` calls `set_limits`), written where nothing else can be imported from."""
    path = tmp_path / "stand_in_child.py"
    path.write_text(
        "import os, runpy, signal, sys, time\n"
        f"child = runpy.run_path({str(CHILD_SCRIPT)!r})\n"
        "def set_limits():\n"
        "    child['set_limits'](int(sys.argv[1]), int(sys.argv[2]))\n"
        + textwrap.dedent(body)
    )
    return path


def _refusal(check: IsolatedMarketCheck, files: dict, keys) -> MarketError:
    with pytest.raises(MarketError) as raised:
        check.check(files, keys)
    return raised.value


@pytest.fixture
def near_cap_index(market, market_key):
    """The market with one real plugin entry, repeated under new ids until index.json is just under
    its 16 MiB cap, signed with the market's key."""
    market.publish("weather", "0.1.0")
    document = json.loads(market.read("index.json"))
    [entry] = document["plugins"]
    entry_bytes = len(json.dumps(entry)) + 2
    count = (INDEX_CAP - len(json.dumps(document))) // entry_bytes
    document["plugins"] = [{**copy.deepcopy(entry), "id": f"p{number:07d}"} for number in range(count)]
    document["sequence"] += 1
    raw = json.dumps(document).encode("utf-8")
    while len(raw) > INDEX_CAP:
        document["plugins"].pop()
        raw = json.dumps(document).encode("utf-8")
    market.sign_index_by_hand(raw, document["sequence"])
    return market


# ---- the real child ----


@requires_linux
def test_a_valid_index_near_its_cap_is_checked_within_the_default_limits(near_cap_index, market_key):
    files = _files(near_cap_index, "market", "index", "revocations")
    assert len(files["index"].raw) > INDEX_CAP - 64 * 1024

    IsolatedMarketCheck().check(files, [market_key.public_key])


@requires_linux
def test_files_the_child_refuses_still_end_it_normally_for_the_parent_to_judge(market, market_key):
    files = _files(market, "market", "index", "revocations")

    # Signed by a key the source does not trust: the parent's own read refuses it, not the child.
    IsolatedMarketCheck().check(files, [generate_secret_key().public_key])


@requires_linux
def test_input_that_breaks_the_framing_is_a_crash_not_a_pass(market, market_key):
    files = {"index": FetchedMarketFile(raw=b"x" * (INDEX_CAP + 1), signature=b"")}

    refusal = _refusal(IsolatedMarketCheck(), files, [market_key.public_key])

    assert refusal.failure_code == "market_sync_error"


@requires_linux
@pytest.mark.django_db
@pytest.mark.usefixtures("plugins_enabled")
def test_a_sync_through_the_real_child_stores_the_listings(superadmin_client, market, market_server, market_key):
    market.publish("weather", "0.1.0")
    market.publish("radar", "1.0.0")
    response = superadmin_client.post(
        "/api/admin/plugin-market-sources/",
        {"url": MARKET_URL, "public_key": market_key.public_key.to_text()},
        format="json",
    )
    source_id = response.json()["id"]

    # The job as the worker builds it, with the real check: no stand-in for the child.
    run_sync(source_id, job=MarketSyncJob(service=MarketSyncService(check=IsolatedMarketCheck())))

    source = MarketSource.objects.get(pk=source_id)
    assert (source.sync_status, source.sync_error_code) == ("ok", None)
    assert sorted(MarketListing.objects.filter(source_id=source_id).values_list("plugin_identifier", flat=True)) == [
        "radar",
        "weather",
    ]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS is the host that refuses the 1 GiB address-space limit")
def test_on_a_host_that_refuses_the_limits_the_real_child_checks_nothing(market, market_key):
    refusal = _refusal(IsolatedMarketCheck(), _files(market, "market"), [market_key.public_key])

    assert refusal.failure_code == "market_sync_error"
    assert refusal.message.startswith("The market check needs a Linux host that allows its resource limits")


# ---- how the parent reads the child's end ----


def test_the_child_runs_isolated_with_only_path_and_lang(tmp_path, market, market_key):
    report = tmp_path / "report.json"
    probe = _script(
        tmp_path,
        f"""
        import importlib.util, json
        sys.stdin.buffer.read()
        found = {{name: importlib.util.find_spec(name) is not None
                 for name in ("epicstaff_plugin", "plugins", "django_app", "tables", "rbac")}}
        with open({str(report)!r}, "w") as file:
            json.dump({{"environment": sorted(os.environ), "isolated": sys.flags.isolated,
                       "found": found, "path": sys.path, "cwd": os.getcwd()}}, file)
        """,
    )

    IsolatedMarketCheck(child_script=probe).check(_files(market, "market"), [market_key.public_key])

    seen = json.loads(report.read_text())
    # macOS adds __CF_USER_TEXT_ENCODING to every process it starts; Linux adds nothing.
    assert [name for name in seen["environment"] if name != "__CF_USER_TEXT_ENCODING"] == ["LANG", "PATH"]
    assert seen["isolated"] == 1
    assert seen["found"] == {
        "epicstaff_plugin": True,
        "plugins": False,
        "django_app": False,
        "tables": False,
        "rbac": False,
    }
    assert str(DJANGO_APP_ROOT) not in seen["path"] and str(CHILD_SCRIPT.parent) not in seen["path"]
    assert seen["cwd"] == "/"


def test_the_real_child_script_imports_without_django_app_on_its_path(tmp_path):
    report = tmp_path / "report.json"
    # The real child's own imports (epicstaff_plugin) run under the parent's flags and
    # environment, from where it lies inside django_app.
    probe = _script(
        tmp_path,
        f"""
        sys.stdin.buffer.read()
        with open({str(report)!r}, "w") as file:
            file.write(str(sorted(name for name in sys.modules if name.split(".")[0] in
                                  ("plugins", "django", "django_app", "tables", "epicstaff_plugin"))))
        """,
    )

    IsolatedMarketCheck(child_script=probe).check({}, [])

    imported = report.read_text()
    assert "'epicstaff_plugin.market_signing'" in imported
    assert "'plugins" not in imported and "'django" not in imported and "'tables" not in imported


def test_a_child_ended_by_sigxcpu_is_over_the_cpu_limit_and_names_its_last_file(tmp_path, market, market_key):
    script = _script(
        tmp_path,
        """
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b"market\\nindex\\n")
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGXCPU)
        """,
    )

    refusal = _refusal(
        IsolatedMarketCheck(cpu_seconds=30, child_script=script), _files(market, "market"), [market_key.public_key]
    )

    assert (refusal.failure_code, refusal.message) == (
        "market_over_limit",
        "Checking index.json used more than 30 seconds of CPU time, so EpicStaff stopped it.",
    )


def test_a_child_out_of_memory_is_over_the_memory_limit(tmp_path, market, market_key):
    script = _script(
        tmp_path,
        """
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b"revocations\\n")
        sys.stdout.flush()
        os._exit(child["EXIT_OUT_OF_MEMORY"])
        """,
    )

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    assert (refusal.failure_code, refusal.message) == (
        "market_over_limit",
        "Checking revocations.json needed more than 1024 MiB of memory, so EpicStaff stopped it.",
    )


def test_a_child_past_the_wall_clock_limit_is_killed(tmp_path, market, market_key):
    script = _script(
        tmp_path,
        """
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b"market\\n")
        sys.stdout.flush()
        time.sleep(30)
        """,
    )

    refusal = _refusal(
        IsolatedMarketCheck(wall_seconds=1, child_script=script), _files(market, "market"), [market_key.public_key]
    )

    assert (refusal.failure_code, refusal.message) == (
        "market_over_limit",
        "Checking market.json took longer than 1 seconds, so EpicStaff stopped it.",
    )


def test_a_child_that_never_reads_its_input_is_killed_at_the_wall_clock_limit(tmp_path, market_key):
    script = _script(tmp_path, "time.sleep(30)\n")
    # More than a pipe holds, so the parent's write waits on the child.
    files = {"index": FetchedMarketFile(raw=b"x" * (4 * 1024 * 1024), signature=b"")}

    refusal = _refusal(IsolatedMarketCheck(wall_seconds=1, child_script=script), files, [market_key.public_key])

    assert refusal.message == "Checking the market's files took longer than 1 seconds, so EpicStaff stopped it."


@pytest.mark.parametrize("ending", ["sys.exit(7)", "os.kill(os.getpid(), signal.SIGSEGV)", "raise RuntimeError('x')"])
def test_a_child_that_ends_any_other_way_is_an_unexpected_error_with_a_reference(
    tmp_path, market, market_key, log_messages, ending
):
    script = _script(tmp_path, f"sys.stdin.buffer.read()\n{ending}\n")

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    assert refusal.failure_code == "market_sync_error"
    reference = refusal.message.removeprefix("Checking the market's files stopped unexpectedly (reference ")
    assert len(reference) == len("0123456789ab).") and reference.endswith(").")
    assert any(f"(reference {reference[:-2]})" in message for message in log_messages)


def test_a_refused_limit_ends_the_real_child_before_it_reads_anything(tmp_path, market, market_key):
    # The real child's main, on a host whose setrlimit refuses: it must not go on to check.
    script = _script(
        tmp_path,
        """
        import resource, types

        def refuse(*args):
            raise ValueError("current limit exceeds maximum limit")

        limits = {name: getattr(resource, name) for name in dir(resource) if name.startswith("RLIMIT_")}
        child["set_limits"].__globals__["resource"] = types.SimpleNamespace(**limits, setrlimit=refuse)
        os._exit(child["main"](sys.argv[1:]))
        """,
    )

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    assert (refusal.failure_code, refusal.message) == (
        "market_sync_error",
        "The market check needs a Linux host that allows its resource limits (CPU time, memory, files); "
        "this host refused them, so nothing was checked.",
    )


def test_a_child_that_aborts_is_reported_as_possibly_out_of_memory(tmp_path, market, market_key, log_messages):
    script = _script(
        tmp_path,
        """
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b"index\\n")
        sys.stdout.flush()
        os.abort()
        """,
    )

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    assert refusal.failure_code == "market_sync_error"
    assert refusal.message.startswith("Checking index.json aborted, possibly because it ran out of memory (reference ")


def test_more_pinned_keys_than_the_child_reads_is_refused_without_starting_it(tmp_path, market):
    started = tmp_path / "started"
    script = _script(tmp_path, f"open({str(started)!r}, 'w').close()\n")
    keys = [generate_secret_key().public_key for _ in range(MAX_PINNED_KEYS + 1)]

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), keys)

    assert (refusal.failure_code, refusal.message) == (
        "market_sync_error",
        f"This source pins {MAX_PINNED_KEYS + 1} keys; the market check reads at most {MAX_PINNED_KEYS}.",
    )
    assert not started.exists()


def test_as_many_pinned_keys_as_the_child_reads_are_passed_to_it(tmp_path, market):
    script = _script(tmp_path, "sys.stdin.buffer.read()\n")
    keys = [generate_secret_key().public_key for _ in range(MAX_PINNED_KEYS)]

    IsolatedMarketCheck(child_script=script).check(_files(market, "market"), keys)


def test_nothing_the_child_writes_beyond_its_progress_line_is_read(tmp_path, market, market_key):
    script = _script(
        tmp_path,
        """
        sys.stdin.buffer.read()
        sys.stdout.buffer.write(b"index\\n" + b"accepted: every plugin verified\\n" * 1000)
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGXCPU)
        """,
    )

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    # Only a known file kind names the file; the rest is never used.
    assert refusal.message.startswith("Checking index.json used more than")


# ---- the limits as the real child sets them ----


@requires_linux
def test_a_child_spinning_under_the_real_limits_is_stopped_by_sigxcpu(tmp_path, market, market_key):
    script = _script(tmp_path, "set_limits()\nsys.stdin.buffer.read()\nwhile True:\n    pass\n")

    refusal = _refusal(
        IsolatedMarketCheck(cpu_seconds=1, child_script=script), _files(market, "market"), [market_key.public_key]
    )

    assert refusal.message.endswith("used more than 1 seconds of CPU time, so EpicStaff stopped it.")


@requires_linux
def test_a_child_allocating_two_gibibytes_under_the_real_limits_runs_out_of_memory(tmp_path, market, market_key):
    script = _script(
        tmp_path,
        """
        set_limits()
        sys.stdin.buffer.read()
        try:
            data = bytearray(2 * 1024 * 1024 * 1024)
        except MemoryError:
            os._exit(child["EXIT_OUT_OF_MEMORY"])
        """,
    )

    refusal = _refusal(IsolatedMarketCheck(child_script=script), _files(market, "market"), [market_key.public_key])

    assert refusal.message.endswith("needed more than 1024 MiB of memory, so EpicStaff stopped it.")


@requires_linux
def test_the_real_limits_forbid_writing_files_and_opening_many(tmp_path, market, market_key):
    report = tmp_path / "report.txt"
    report.write_text("")
    # Exit 0 (the check passes) only if both are refused; any other status fails the check.
    script = _script(
        tmp_path,
        f"""
        report = open({str(report)!r}, "a")
        set_limits()
        sys.stdin.buffer.read()
        try:
            report.write("written")
            report.flush()
            os._exit(9)
        except OSError:
            pass
        try:
            [open("/dev/null") for _ in range(32)]
            os._exit(10)
        except OSError:
            os._exit(0)
        """,
    )

    IsolatedMarketCheck(child_script=script).check(_files(market, "market"), [market_key.public_key])

    assert report.read_text() == ""
