"""Behavior of the intake gate -- when a submission is refused with 503.

A job that would be queued is judged on the in-flight cap and, with no free worker
slot, also refused when the predicted queue wait, (queued + 1) / drain rate, exceeds the
queue timeout; a cold start (no drain rate yet) is judged on the cap only. A worker slot
is free while the executions in flight are fewer than the guaranteed slots the worker
reported, so a burst up to that many starts at once whatever the prediction says. A job
that would be held is judged on the held cap instead of the in-flight cap and the
prediction, and held jobs never count toward the in-flight cap -- otherwise one tenant's
venv stuck building could lock out every org.

An organization's accepted executions (reserved, held, queued or running, by the opaque
scope the producer sends) are also capped, for jobs to queue and jobs to hold alike, so
one organization cannot fill the in-flight or held places and turn the others away: its
next job is refused while another organization's is admitted. The held cap is judged
before it. The count drops as each of its executions finishes, whatever the outcome,
and a job without a scope is judged on the global caps alone.

The queue serves organizations in turn, so the predicted wait counts, ahead of a new
job, the running jobs, its own organization's waiting jobs and at most one more than
that from each other organization: one organization's backlog does not get another
organization's first job refused on the prediction.
"""

import pytest

from common.result_recipients import ResultRecipient
from manager.application.intake import IntakeGate, SandboxOverloadedError
from manager.application.registry import ExecutionRegistry

QUEUE_TIMEOUT = 10.0
# More guaranteed slots than any test puts in flight: a worker slot is always free.
PLENTY_OF_SLOTS = 1000


@pytest.fixture
def registry(clock) -> ExecutionRegistry:
    return ExecutionRegistry(clock=clock)


def build_gate(
    registry,
    *,
    guaranteed_slots: int | None = None,
    max_accepted: int = 300,
    max_held: int = 100,
    max_accepted_per_scope: int = 300,
) -> IntakeGate:
    return IntakeGate(
        registry,
        lambda: guaranteed_slots,
        max_accepted=max_accepted,
        max_held=max_held,
        max_accepted_per_scope=max_accepted_per_scope,
        queue_timeout=QUEUE_TIMEOUT,
    )


def drain_one_per_second(registry: ExecutionRegistry, clock) -> None:
    """Queue 20 jobs, then finish them one second apart: a drain rate of 20/19 per second.

    The sandbox is busy from the first job to the last completion -- 19 s -- and idle
    for the second after it, which the drain rate leaves out.
    """
    queue(registry, 20, prefix="done")
    for index in range(20):
        if index:
            clock.advance(1)
        registry.finish(f"done-{index}", ran=True)
    clock.advance(1)


def test_every_refusal_is_reported_to_the_observer_with_its_reason(registry):
    reasons = []
    gate = IntakeGate(
        registry,
        lambda: None,
        max_accepted=1,
        max_held=1,
        max_accepted_per_scope=300,
        queue_timeout=QUEUE_TIMEOUT,
        on_refusal=reasons.append,
    )
    queue(registry, 1)
    hold(registry, 1)
    reserve_caller(registry)

    with pytest.raises(SandboxOverloadedError):
        gate.check_capacity()
    with pytest.raises(SandboxOverloadedError):
        gate.admit("caller", scope=None, will_be_held=True)

    assert reasons == ["cap", "held_cap"]


def test_an_admitted_submission_reports_nothing_to_the_observer(registry):
    reasons = []
    gate = IntakeGate(
        registry,
        lambda: PLENTY_OF_SLOTS,
        max_accepted=300,
        max_held=100,
        max_accepted_per_scope=300,
        queue_timeout=QUEUE_TIMEOUT,
        on_refusal=reasons.append,
    )
    reserve_caller(registry)

    gate.admit("caller", scope=None, will_be_held=False)

    assert reasons == []


def queue(registry: ExecutionRegistry, count: int, *, prefix: str = "queued") -> None:
    for index in range(count):
        registry.reserve(f"{prefix}-{index}")
        registry.mark_queued(f"{prefix}-{index}")


def hold(registry: ExecutionRegistry, count: int) -> None:
    for index in range(count):
        registry.reserve(f"held-{index}")
        registry.mark_held(f"held-{index}")


def reserve_caller(registry: ExecutionRegistry) -> None:
    registry.reserve("caller")


def queue_for(registry: ExecutionRegistry, scope: str, count: int) -> list[str]:
    """Queue `count` executions of one organization; return their ids."""
    execution_ids = [f"{scope}-queued-{index}" for index in range(count)]
    for execution_id in execution_ids:
        registry.reserve(execution_id, scope=scope)
        registry.mark_queued(execution_id)
    return execution_ids


def admit_for(gate: IntakeGate, registry: ExecutionRegistry, scope: str | None, execution_id: str):
    """Reserve a submission of `scope` and judge it as a job to queue."""
    registry.reserve(execution_id, scope=scope)
    gate.admit(execution_id, scope=scope, will_be_held=False)


def test_check_capacity_refuses_at_the_cap_with_the_default_retry_after(registry):
    queue(registry, 2)

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry, max_accepted=2).check_capacity()

    assert raised.value.retry_after == 5


def test_check_capacity_lets_a_request_through_below_the_cap(registry):
    queue(registry, 1)

    build_gate(registry, max_accepted=2).check_capacity()


def test_admit_does_not_count_the_callers_own_reservation(registry):
    queue(registry, 1)
    reserve_caller(registry)

    build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=2).admit(
            "caller", scope=None, will_be_held=False
        )


def test_admit_refuses_at_the_cap_even_with_a_free_slot(registry):
    queue(registry, 2)
    reserve_caller(registry)

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=2).admit(
            "caller", scope=None, will_be_held=False
        )

    assert raised.value.retry_after == 5


def test_a_held_job_is_admitted_while_the_in_flight_cap_is_full(registry):
    queue(registry, 2)
    reserve_caller(registry)

    build_gate(registry, max_accepted=2, max_held=2).admit("caller", scope=None, will_be_held=True)


def test_a_held_job_is_refused_at_the_held_cap_with_a_30_second_retry_after(registry):
    hold(registry, 2)
    reserve_caller(registry)

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_held=2).admit(
            "caller", scope=None, will_be_held=True
        )

    assert raised.value.retry_after == 30


def test_a_held_job_is_admitted_just_below_the_held_cap(registry):
    hold(registry, 1)
    reserve_caller(registry)

    build_gate(registry, max_held=2).admit("caller", scope=None, will_be_held=True)


def test_a_job_to_queue_is_admitted_while_the_held_cap_is_full(registry):
    hold(registry, 2)
    reserve_caller(registry)

    build_gate(
        registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=2, max_held=2
    ).admit("caller", scope=None, will_be_held=False)


def test_check_capacity_does_not_count_held_jobs(registry):
    hold(registry, 5)

    build_gate(registry, max_accepted=2, max_held=5).check_capacity()


def test_a_free_slot_admits_whatever_the_prediction(registry, clock):
    drain_one_per_second(registry, clock)
    queue(registry, 50)
    reserve_caller(registry)

    build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS).admit("caller", scope=None, will_be_held=False)


def test_a_held_job_is_not_judged_on_the_prediction(registry, clock):
    drain_one_per_second(registry, clock)
    queue(registry, 50)
    reserve_caller(registry)

    build_gate(registry).admit("caller", scope=None, will_be_held=True)


def test_a_cold_start_is_judged_on_the_cap_only(registry):
    queue(registry, 50)
    reserve_caller(registry)

    build_gate(registry).admit("caller", scope=None, will_be_held=False)


def test_a_predicted_wait_within_the_queue_timeout_is_admitted(registry, clock):
    drain_one_per_second(registry, clock)
    # 9 ahead + the caller = 10 s at 1/s: exactly the timeout.
    queue(registry, 9)
    reserve_caller(registry)

    build_gate(registry).admit("caller", scope=None, will_be_held=False)


@pytest.mark.parametrize(
    ("queued", "retry_after"),
    [(10, 1), (12, 3), (100, 30)],
    ids=["just-over-is-at-least-1", "overshoot-rounded-up", "capped-at-30"],
)
def test_a_predicted_wait_over_the_queue_timeout_is_refused(
    registry, clock, queued, retry_after
):
    drain_one_per_second(registry, clock)
    queue(registry, queued)
    reserve_caller(registry)

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry).admit("caller", scope=None, will_be_held=False)

    assert raised.value.retry_after == retry_after


def test_a_drain_that_stalled_refuses_what_it_once_admitted(registry, clock):
    """Every slot held by a long job: nothing finishes, so the rate decays and the
    prediction refuses instead of switching off."""
    drain_one_per_second(registry, clock)
    queue(registry, 5)
    reserve_caller(registry)
    build_gate(registry).admit("caller", scope=None, will_be_held=False)

    # 20 completions over 79 s of work: about 0.25/s, so the caller and the 5 ahead
    # wait about 24 s.
    clock.advance(60)

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry).admit("caller", scope=None, will_be_held=False)

    assert raised.value.retry_after == 14


def test_a_burst_after_a_quiet_hour_is_judged_on_the_rate_before_it(registry, clock):
    """The hour with nothing to run is not counted as a slow drain: at 20/19 per second
    the caller and the 9 ahead wait about 9.5 s, inside the queue timeout."""
    drain_one_per_second(registry, clock)
    clock.advance(3600)
    queue(registry, 9)
    reserve_caller(registry)

    build_gate(registry).admit("caller", scope=None, will_be_held=False)


@pytest.mark.parametrize(
    ("reserved_by_others", "guaranteed_slots", "admitted"),
    [
        (0, 11, True),
        (0, 10, False),
        (1, 11, False),
        (1, 12, True),
        (0, None, False),
    ],
    ids=[
        "below-the-slots",
        "at-the-slots",
        "other-reservations-take-slots",
        "below-the-slots-with-a-reservation",
        "no-heartbeat-yet",
    ],
)
def test_a_free_worker_slot_admits_a_job_the_prediction_would_refuse(
    registry, clock, reserved_by_others, guaranteed_slots, admitted
):
    # 10 queued + the caller at 20/19 per second: about 10.5 s, over the queue timeout.
    drain_one_per_second(registry, clock)
    queue(registry, 10)
    for index in range(reserved_by_others):
        registry.reserve(f"other-{index}")
    reserve_caller(registry)
    gate = build_gate(registry, guaranteed_slots=guaranteed_slots)

    if admitted:
        gate.admit("caller", scope=None, will_be_held=False)
    else:
        with pytest.raises(SandboxOverloadedError):
            gate.admit("caller", scope=None, will_be_held=False)


def test_a_burst_right_after_a_heartbeat_gets_the_guaranteed_slots_and_no_more(
    registry, clock
):
    """The prediction alone admits 9 of the burst; the 16 guaranteed slots admit 16,
    and the 17th is judged on the prediction again."""
    drain_one_per_second(registry, clock)
    gate = build_gate(registry, guaranteed_slots=16)
    admitted = 0
    for index in range(20):
        execution_id = f"burst-{index}"
        registry.reserve(execution_id)
        try:
            gate.admit(execution_id, scope=None, will_be_held=False)
        except SandboxOverloadedError:
            registry.forget(execution_id)
            continue
        registry.mark_queued(execution_id)
        admitted += 1

    assert admitted == 16


def test_a_re_post_of_an_id_still_being_admitted_is_refused(registry):
    registry.reserve("exec-1")

    with pytest.raises(SandboxOverloadedError) as raised:
        build_gate(registry).check_not_in_progress("exec-1")

    assert raised.value.retry_after == 1


def test_a_post_of_an_id_not_being_admitted_passes(registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")

    build_gate(registry).check_not_in_progress("exec-1")
    build_gate(registry).check_not_in_progress("exec-2")


def refuse_on_the_cap_before_the_body(gate: IntakeGate, registry, clock) -> None:
    queue(registry, 1)
    gate.check_capacity()


def refuse_on_the_cap_after_the_body(gate: IntakeGate, registry, clock) -> None:
    queue(registry, 1)
    reserve_caller(registry)
    gate.admit("caller", scope=None, will_be_held=False)


def refuse_on_the_prediction(gate: IntakeGate, registry, clock) -> None:
    drain_one_per_second(registry, clock)
    queue(registry, 10)
    reserve_caller(registry)
    gate.admit("caller", scope=None, will_be_held=False)


def refuse_on_the_held_cap(gate: IntakeGate, registry, clock) -> None:
    hold(registry, 1)
    gate.admit("caller", scope=None, will_be_held=True)


def refuse_on_the_held_cap_and_the_organization_cap_together(
    gate: IntakeGate, registry, clock
) -> None:
    """Both full: the longer held-cap back-off wins."""
    registry.reserve("org-a-held", scope="org-a")
    registry.mark_held("org-a-held")
    registry.reserve("caller", scope="org-a")
    gate.admit("caller", scope="org-a", will_be_held=True)


def refuse_a_re_post_in_progress(gate: IntakeGate, registry, clock) -> None:
    reserve_caller(registry)
    gate.check_not_in_progress("caller")


def refuse_on_the_organization_cap(gate: IntakeGate, registry, clock) -> None:
    queue_for(registry, "org-a", 1)
    admit_for(gate, registry, "org-a", "caller")


def refusals_logged(checkpoints: list[dict]) -> list[dict]:
    return [item for item in checkpoints if item["checkpoint"] == "intake_refused"]


@pytest.mark.parametrize(
    ("refuse", "limits", "reason", "retry_after"),
    [
        (refuse_on_the_cap_before_the_body, {"max_accepted": 1}, "cap", 5),
        (refuse_on_the_cap_after_the_body, {"max_accepted": 1}, "cap", 5),
        (refuse_on_the_prediction, {}, "prediction", 1),
        (refuse_on_the_held_cap, {"max_held": 1}, "held_cap", 30),
        (
            refuse_on_the_held_cap_and_the_organization_cap_together,
            {"max_held": 1, "max_accepted_per_scope": 1},
            "held_cap",
            30,
        ),
        (refuse_a_re_post_in_progress, {}, "in_progress", 1),
        (refuse_on_the_organization_cap, {"max_accepted_per_scope": 1}, "org_cap", 5),
    ],
)
def test_each_refusal_is_logged_once_with_its_reason_and_retry_after(
    registry, clock, checkpoints, refuse, limits, reason, retry_after
):
    with pytest.raises(SandboxOverloadedError):
        refuse(build_gate(registry, **limits), registry, clock)

    assert refusals_logged(checkpoints) == [
        {"checkpoint": "intake_refused", "reason": reason, "retry_after": retry_after}
    ]


def test_an_admitted_submission_is_not_logged_as_a_refusal(registry, checkpoints):
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS)
    reserve_caller(registry)

    gate.check_not_in_progress("other")
    gate.check_capacity()
    gate.admit("caller", scope=None, will_be_held=False)

    assert refusals_logged(checkpoints) == []


# --- The per-organization cap -------------------------------------------------------


def test_an_organization_at_its_cap_is_refused_while_another_is_admitted(registry):
    """One organization's runs must not turn every other organization away."""
    queue_for(registry, "org-a", 2)
    gate = build_gate(
        registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=10, max_accepted_per_scope=2
    )

    with pytest.raises(SandboxOverloadedError) as raised:
        admit_for(gate, registry, "org-a", "org-a-next")
    admit_for(gate, registry, "org-b", "org-b-first")

    assert raised.value.retry_after == 5


def test_an_organization_below_its_cap_is_admitted(registry):
    queue_for(registry, "org-a", 1)
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted_per_scope=2)

    admit_for(gate, registry, "org-a", "org-a-next")


@pytest.mark.parametrize("ran", [True, False], ids=["result", "failure-or-timeout"])
def test_a_finished_execution_frees_its_organizations_share(registry, ran):
    [first, _] = queue_for(registry, "org-a", 2)
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted_per_scope=2)
    with pytest.raises(SandboxOverloadedError):
        admit_for(gate, registry, "org-a", "org-a-next")
    registry.forget("org-a-next")

    registry.finish(first, ran=ran)

    admit_for(gate, registry, "org-a", "org-a-next")


def test_a_running_execution_counts_against_its_organization(registry):
    [running] = queue_for(registry, "org-a", 1)
    registry.mark_assigned(running, boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted_per_scope=1)

    with pytest.raises(SandboxOverloadedError):
        admit_for(gate, registry, "org-a", "org-a-next")


def test_a_job_of_a_lost_worker_counts_until_its_failure_result_is_finished(registry):
    """Released assignments go back to queued until their failure result lands; the
    organization's share is freed then, not before and not never."""
    [lost] = queue_for(registry, "org-a", 1)
    registry.mark_assigned(lost, boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    registry.release_assignments_of_boots({"boot-1"})
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted_per_scope=1)

    with pytest.raises(SandboxOverloadedError):
        admit_for(gate, registry, "org-a", "org-a-next")
    registry.forget("org-a-next")
    registry.finish(lost, ran=False)

    admit_for(gate, registry, "org-a", "org-a-next")


@pytest.mark.parametrize(
    "occupants",
    [("held", "held"), ("held", "queued"), ("queued", "queued")],
    ids=["two-held", "one-held-one-queued", "two-queued"],
)
@pytest.mark.parametrize("will_be_held", [True, False], ids=["to-hold", "to-queue"])
def test_an_organizations_held_and_queued_jobs_together_reach_its_cap(
    registry, occupants, will_be_held
):
    """A held job joins the queue without being judged again, so it counts while held
    and a job to hold is judged on the cap too."""
    for index, state in enumerate(occupants):
        registry.reserve(f"org-a-{index}", scope="org-a")
        getattr(registry, f"mark_{state}")(f"org-a-{index}")
    gate = build_gate(registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted_per_scope=2)
    registry.reserve("org-a-next", scope="org-a")
    registry.reserve("org-b-first", scope="org-b")

    with pytest.raises(SandboxOverloadedError) as raised:
        gate.admit("org-a-next", scope="org-a", will_be_held=will_be_held)
    gate.admit("org-b-first", scope="org-b", will_be_held=will_be_held)

    assert raised.value.retry_after == 5


# --- The prediction when organizations take turns in the queue -----------------------


def queue_backlog_of_org_a(registry: ExecutionRegistry) -> None:
    """Org A holds all three worker slots and has 20 more jobs waiting.

    With a drain of 20/19 per second and a 10 s queue timeout, a job is admitted while
    at most 9 jobs are ahead of it.
    """
    for execution_id in queue_for(registry, "org-a", 3):
        registry.mark_assigned(execution_id, boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    for index in range(20):
        registry.reserve(f"org-a-waiting-{index}", scope="org-a")
        registry.mark_queued(f"org-a-waiting-{index}")


@pytest.mark.parametrize(
    ("org_b_waiting", "admitted"),
    # Ahead of org B's next job: 3 running + its own waiting + from org A's backlog
    # one more than that -- 4, 8 and 10 jobs.
    [(0, True), (2, True), (3, False)],
    ids=["first-job", "own-backlog-within-the-timeout", "own-backlog-over-the-timeout"],
)
def test_another_organizations_backlog_counts_only_up_to_its_turns(
    registry, clock, org_b_waiting, admitted
):
    drain_one_per_second(registry, clock)
    queue_backlog_of_org_a(registry)
    for index in range(org_b_waiting):
        registry.reserve(f"org-b-waiting-{index}", scope="org-b")
        registry.mark_queued(f"org-b-waiting-{index}")
    gate = build_gate(registry, guaranteed_slots=3)

    if admitted:
        admit_for(gate, registry, "org-b", "org-b-next")
    else:
        with pytest.raises(SandboxOverloadedError):
            admit_for(gate, registry, "org-b", "org-b-next")


def test_the_organization_with_the_backlog_is_refused_on_its_own_wait(registry, clock):
    drain_one_per_second(registry, clock)
    queue_backlog_of_org_a(registry)
    gate = build_gate(registry, guaranteed_slots=3)

    with pytest.raises(SandboxOverloadedError) as raised:
        admit_for(gate, registry, "org-a", "org-a-next")

    # 3 running + 20 waiting + the job itself at 20/19 per second: about 22.8 s.
    assert raised.value.retry_after == 13


@pytest.mark.parametrize(
    "occupied_by",
    [None, "org-a"],
    ids=["other-unscoped-jobs", "a-scoped-organization"],
)
def test_a_submission_without_a_scope_is_judged_on_the_global_caps_only(registry, occupied_by):
    for index in range(3):
        registry.reserve(f"busy-{index}", scope=occupied_by)
        registry.mark_queued(f"busy-{index}")
    gate = build_gate(
        registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=10, max_accepted_per_scope=2
    )

    admit_for(gate, registry, None, "unscoped")


def test_the_global_cap_still_refuses_an_organization_below_its_own_cap(registry):
    queue(registry, 2)
    gate = build_gate(
        registry, guaranteed_slots=PLENTY_OF_SLOTS, max_accepted=2, max_accepted_per_scope=2
    )

    with pytest.raises(SandboxOverloadedError):
        admit_for(gate, registry, "org-a", "org-a-first")
