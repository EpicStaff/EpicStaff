"""The intake metrics: executions that wait, that run and that are held, and refusals by reason."""

from prometheus_client import REGISTRY

from common.result_recipients import ResultRecipient
from manager.application.registry import ExecutionRegistry
from manager.presentation.monitoring.intake_collector import IntakeCollector, count_intake_refusal


def _values(collector: IntakeCollector) -> dict[str, float]:
    return {
        sample.name: sample.value for family in collector.collect() for sample in family.samples
    }


def test_reports_the_executions_that_wait_in_the_queue_and_the_held_ones():
    registry = ExecutionRegistry()
    for index in range(4):
        registry.reserve(f"queued-{index}")
        registry.mark_queued(f"queued-{index}")
    for index in range(2):
        registry.reserve(f"held-{index}")
        registry.mark_held(f"held-{index}")

    assert _values(IntakeCollector(registry)) == {
        "epicstaff_sandbox_executions_queued": 4,
        "epicstaff_sandbox_executions_running": 0,
        "epicstaff_sandbox_executions_held": 2,
    }


def test_an_execution_a_worker_took_is_running_and_no_longer_waits_in_the_queue():
    registry = ExecutionRegistry()
    for index in range(3):
        registry.reserve(f"queued-{index}")
        registry.mark_queued(f"queued-{index}")

    registry.mark_assigned("queued-0", boot_id="worker-run", reply_to=ResultRecipient.AGENT)

    assert _values(IntakeCollector(registry)) == {
        "epicstaff_sandbox_executions_queued": 2,
        "epicstaff_sandbox_executions_running": 1,
        "epicstaff_sandbox_executions_held": 0,
    }


def test_an_idle_intake_reports_zero_for_all():
    assert _values(IntakeCollector(ExecutionRegistry())) == {
        "epicstaff_sandbox_executions_queued": 0,
        "epicstaff_sandbox_executions_running": 0,
        "epicstaff_sandbox_executions_held": 0,
    }


def test_a_refusal_is_counted_under_its_reason():
    def refusals(reason: str) -> float:
        return REGISTRY.get_sample_value("epicstaff_sandbox_refusals_total", {"reason": reason}) or 0

    cap_before, held_cap_before = refusals("cap"), refusals("held_cap")

    count_intake_refusal("cap")

    assert refusals("cap") == cap_before + 1
    assert refusals("held_cap") == held_cap_before
