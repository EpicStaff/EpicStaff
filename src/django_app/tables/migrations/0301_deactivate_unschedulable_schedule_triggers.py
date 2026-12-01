"""Bring stored schedule state in line with the triggers the manager now builds.

1. Deactivate repeat schedules whose `every` is longer than one year. Before `every` had an
   upper bound, a schedule could be saved active with a value the manager now refuses to
   schedule. The manager skips such a node, so it never fires while Django still shows it
   active with a stale next run. Here the node becomes inactive with no next run, and
   re-activating it asks for a valid `every`.

2. Recompute `next_run_date_time` of the remaining active week and month schedules. Those
   used to be cron steps counted by calendar week and month number; they now count whole
   periods from the start (and a monthly start on the 29th-31st also runs in shorter months).
   The manager fires on the new dates at once, but Django only refreshes the stored next run
   after a run or a save, so until then the UI would show a date on which nothing runs and
   hide the real one - for up to a year on a yearly schedule.

The limits in step 1 are copied from the trigger strategies in `shared/schedule/` as they
were when this migration was written, so a later change there does not rewrite history.

Step 2 deliberately breaks that rule and calls the live `build_trigger`: the stored value
must equal the next fire of the trigger the manager runs today, and that trigger is the live
one. A frozen copy of the trigger code would be the only alternative, and it would be both a
large duplicate and wrong the moment the live trigger changes. If the live trigger changes
before this migration runs somewhere, recomputing with it is still the correct outcome.
"""

import zoneinfo
from datetime import UTC, datetime

from django.db import migrations
from django.db.models import Q
from src.shared.models import ScheduleTriggerNodePayload
from src.shared.schedule.trigger_builder import build_trigger

MAX_EVERY_BY_UNIT = {
    "seconds": 31_536_000,
    "minutes": 525_600,
    "hours": 8_760,
    "days": 365,
    "weeks": 52,
    "months": 12,
}

RECOMPUTED_UNITS = ("weeks", "months")


def deactivate_unschedulable_schedules(apps, schema_editor):
    schedule_trigger_node_model = apps.get_model("tables", "ScheduleTriggerNode")
    beyond_limit = Q()
    for unit, max_every in MAX_EVERY_BY_UNIT.items():
        beyond_limit |= Q(unit=unit, every__gt=max_every)
    # update() sends no post_save, so Manager is not told: it already skips these nodes.
    schedule_trigger_node_model.objects.filter(
        beyond_limit, run_mode="repeat", is_active=True
    ).update(is_active=False, next_run_date_time=None)


def _next_run_date_time(node, now: datetime) -> datetime | None:
    """Mirror ScheduleTriggerService._compute_next_run_date_time for a historical model row."""
    if node.start_date_time is None:
        return None
    if node.max_runs is not None and node.current_runs >= node.max_runs:
        return None
    try:
        node_timezone = zoneinfo.ZoneInfo(node.timezone or "UTC")
    except zoneinfo.ZoneInfoNotFoundError:
        node_timezone = zoneinfo.ZoneInfo("UTC")
    trigger = build_trigger(ScheduleTriggerNodePayload.model_validate(node), node_timezone)
    if trigger is None:
        return None
    next_fire = trigger.get_next_fire_time(None, now)
    return next_fire.astimezone(UTC) if next_fire else None


def recompute_week_and_month_next_runs(apps, schema_editor):
    schedule_trigger_node_model = apps.get_model("tables", "ScheduleTriggerNode")
    now = datetime.now(UTC)
    nodes = schedule_trigger_node_model.objects.filter(
        run_mode="repeat", is_active=True, unit__in=RECOMPUTED_UNITS
    )
    for node in nodes.iterator():
        next_run = _next_run_date_time(node, now)
        if next_run != node.next_run_date_time:
            # update() sends no post_save: Manager builds its own trigger and needs no echo.
            schedule_trigger_node_model.objects.filter(pk=node.pk).update(
                next_run_date_time=next_run
            )


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0300_clamp_chunk_overlap_to_half_size"),
    ]

    operations = [
        migrations.RunPython(deactivate_unschedulable_schedules, migrations.RunPython.noop),
        migrations.RunPython(recompute_week_and_month_next_runs, migrations.RunPython.noop),
    ]
