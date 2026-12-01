"""Pure decisions of a run-plan Apply (T3.3, T3.4; ``03`` §1, §2, §5, §6) and its request model."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from agonez_api.modules.execution.run_plan_apply import (
    ApplyImpact,
    Redate,
    SessionClass,
    classify_sessions,
    discarded_prescription,
    event_microcycle,
    rebase_reason,
    rebound_date,
)
from agonez_api.modules.execution.run_plan_schemas import (
    RunPlanApply,
    RunPlanApplyImpact,
    RunPlanDiscardedPrescription,
    RunPlanImpactSummary,
)

TODAY = date(2027, 1, 13)
CURRENT = 7  # the run's current revision before the Apply
OLDER = 6


def session(
    session_id: int,
    status: str,
    *,
    track: int = 1,
    microcycle: int = 1,
    days: int = 0,
    revision: int = CURRENT,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "workout_track_id": track,
        "microcycle_ordinal": microcycle,
        "status": status,
        "scheduled_date": TODAY + timedelta(days=days),
        "bound_revision_id": revision,
    }


def classes(*sessions: dict[str, Any]) -> dict[int, SessionClass]:
    return classify_sessions(list(sessions), today=TODAY, current_revision_id=CURRENT)


def test_executed_sessions_are_never_pending() -> None:
    assert classes(session(1, "completed", days=-3), session(2, "in_progress")) == {
        1: SessionClass.EXECUTED,
        2: SessionClass.EXECUTED,
    }


def test_scheduled_sessions_are_pending() -> None:
    assert classes(session(1, "scheduled"), session(2, "scheduled", days=5)) == {
        1: SessionClass.PENDING,
        2: SessionClass.PENDING,
    }


def test_a_cancellation_is_pending_while_it_can_be_undone() -> None:
    assert classes(
        session(1, "cancelled"),  # today: can still be un-cancelled
        session(2, "cancelled", track=2, days=4),
        session(3, "cancelled", track=3, days=-1),  # past
        session(4, "cancelled", track=4, days=4, revision=OLDER),  # retained by an Apply
    ) == {
        1: SessionClass.PENDING,
        2: SessionClass.PENDING,
        3: SessionClass.SETTLED,
        4: SessionClass.SETTLED,
    }


def test_only_recoverable_missed_sessions_are_pending() -> None:
    """Q3: exactly the missed occurrences that mobile start would accept."""
    assert classes(
        # Track 1: a miss before a completed exposure is settled; the one after it is not.
        session(1, "missed", microcycle=1, days=-14),
        session(2, "completed", microcycle=2, days=-7),
        session(3, "missed", microcycle=3, days=-1),
        session(4, "scheduled", microcycle=4, days=6),
        # Track 2: never executed, but only the last miss can still be caught up — the day
        # the athlete was due to train this workout again has come and gone for the other.
        session(5, "missed", track=2, microcycle=1, days=-13),
        session(6, "missed", track=2, microcycle=2, days=-6),
        # ...unless it is bound to an older revision (a workout an Apply removed).
        session(7, "missed", track=3, microcycle=2, days=-6, revision=OLDER),
        # Track 4: a miss before an in-progress exposure is settled.
        session(8, "missed", track=4, microcycle=1, days=-12),
        session(9, "in_progress", track=4, microcycle=2),
    ) == {
        1: SessionClass.SETTLED,
        2: SessionClass.EXECUTED,
        3: SessionClass.PENDING,
        4: SessionClass.PENDING,
        5: SessionClass.SETTLED,
        6: SessionClass.PENDING,
        7: SessionClass.SETTLED,
        8: SessionClass.SETTLED,
        9: SessionClass.EXECUTED,
    }


MONDAY = date(2027, 1, 18)  # a future microcycle's first day


def moved(**overrides: Any) -> tuple[date, Redate]:
    arguments: dict[str, Any] = {
        "status": "scheduled",
        "scheduled_date": MONDAY + timedelta(days=3),
        "microcycle_starts_on": MONDAY,
        "day_ordinal": 4,
        "today": TODAY,
        "executed_dates": set(),
        **overrides,
    }
    return rebound_date(**arguments)


def test_a_future_microcycle_follows_the_new_day() -> None:
    assert moved() == (MONDAY + timedelta(days=4), Redate.REDATED)
    assert moved(status="missed") == (MONDAY + timedelta(days=4), Redate.REDATED)
    assert moved(day_ordinal=3) == (MONDAY + timedelta(days=3), Redate.KEPT)


def test_the_current_microcycle_keeps_its_dates() -> None:
    """v1 limitation (``01`` §10): day changes take effect from the next microcycle."""
    starts = TODAY - timedelta(days=2)
    assert moved(microcycle_starts_on=starts, scheduled_date=TODAY + timedelta(days=1)) == (
        TODAY + timedelta(days=1),
        Redate.KEPT,
    )
    # A microcycle starting today is the current one too.
    assert moved(microcycle_starts_on=TODAY, scheduled_date=TODAY) == (TODAY, Redate.KEPT)


def test_a_cancellation_never_moves() -> None:
    assert moved(status="cancelled") == (MONDAY + timedelta(days=3), Redate.KEPT)


def test_an_executed_session_on_the_new_day_keeps_the_old_date() -> None:
    held = {MONDAY + timedelta(days=4)}
    assert moved(executed_dates=held) == (MONDAY + timedelta(days=3), Redate.SKIPPED)


def test_the_event_goes_to_the_current_or_the_nearest_microcycle() -> None:
    microcycles = [
        {"id": 10 + ordinal, "ordinal": ordinal, "starts_on": start, "ends_on": end}
        for ordinal, (start, end) in enumerate(
            [(date(2027, 1, 4), date(2027, 1, 10)), (date(2027, 1, 11), date(2027, 1, 17))],
            start=1,
        )
    ]
    assert event_microcycle(microcycles, date(2027, 1, 13))["ordinal"] == 2
    assert event_microcycle(microcycles, date(2027, 1, 4))["ordinal"] == 1
    assert event_microcycle(microcycles, date(2026, 12, 30))["ordinal"] == 1  # not started
    assert event_microcycle(list(reversed(microcycles)), date(2027, 3, 1))["ordinal"] == 2


def test_the_event_summary_has_exactly_the_keys_of_the_history_entry() -> None:
    """``handoff/T3.2.md``: any other key makes ``GET …/run-plan`` answer 500."""
    impact = ApplyImpact(rebound=4, added=2, removed=1, retained=1, analysis_rebased=0)
    impact.exercises_added.append({"exercise_trace_id": 1})
    summary = impact.summary()
    assert set(summary) == set(RunPlanImpactSummary.model_fields)
    assert RunPlanImpactSummary.model_validate(summary).model_dump() == {
        "sessions_rebound": 4,
        "sessions_added": 2,
        "sessions_removed": 1,
        "sessions_retained": 1,
        "exercises_added": 1,
        "exercises_retired": 0,
        "analysis_rebased": 0,
        "analysis_discarded": 0,
    }


def test_a_dry_run_reports_no_ids_for_the_rows_it_rolled_back() -> None:
    impact = ApplyImpact(rebound=1)
    impact.workouts_added.append({"workout_trace_id": 41, "name": "Arms"})
    impact.exercises_added.append(
        {"exercise_trace_id": 90, "workout_trace_id": 7, "workout_name": "Push", "name": "Fly"}
    )
    impact.exercises_retired.append(
        {"exercise_trace_id": 88, "workout_trace_id": 7, "workout_name": "Push", "name": "Dip"}
    )

    real = RunPlanApplyImpact.model_validate(impact.report(rolled_back=False))
    dry = RunPlanApplyImpact.model_validate(impact.report(rolled_back=True))

    assert real.workouts.added[0].workout_trace_id == 41
    assert real.exercises.added[0].exercise_trace_id == 90
    assert dry.workouts.added[0].workout_trace_id is None
    assert dry.exercises.added[0].exercise_trace_id is None
    assert dry.exercises.added[0].workout_trace_id == 7  # an existing workout
    assert dry.exercises.retired == real.exercises.retired
    assert dry.sessions == real.sessions


def test_t_api_ap_02_an_apply_has_no_effective_date() -> None:
    """v1 limitation: no scheduled modifications (``extra = forbid``)."""
    body = {"draft_lock_version": 3, "expected_applied_revision_id": 12}
    assert RunPlanApply.model_validate(body).dry_run is False
    for extra in ({"effective_from": "2027-02-01"}, {"effective_on": "2027-02-01"}):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            RunPlanApply.model_validate({**body, **extra})
    for invalid in (
        {"draft_lock_version": 0},
        {"expected_applied_revision_id": 0},
        {"note": "x" * 501},
    ):
        with pytest.raises(ValidationError):
            RunPlanApply.model_validate({**body, **invalid})


# --- T-UNIT-PRX-01: rebase or discard a saved analysis prescription (03 §6) ----------------


def test_unit_prx_01_rebase_reason_for_each_case() -> None:
    slot = {"exercise_id": 7}
    working = ["working", "working", "working"]

    def reason(slot_row: dict[str, int] | None, exercise: int, saved: list[str]) -> str | None:
        return rebase_reason(
            slot=slot_row,
            slot_set_roles=working if slot_row else [],
            prescribed_exercise_id=exercise,
            prescribed_set_roles=saved,
        )

    assert reason(slot, 7, working) is None
    assert reason(None, 7, working) == "slot_removed"
    assert reason(slot, 8, working) == "exercise_changed"
    assert reason(slot, 7, working[:2]) == "set_structure_changed"
    assert reason(slot, 7, [*working, "working"]) == "set_structure_changed"
    assert reason(slot, 7, ["rampup", "working", "working"]) == "set_structure_changed"
    assert reason(slot, 7, ["working", "working", "rampup"]) == "set_structure_changed"
    # The checks run in that order: a replaced exercise with other sets is exercise_changed.
    assert reason(slot, 8, working[:1]) == "exercise_changed"


def test_unit_prx_01_equal_roles_with_other_rep_ranges_are_compatible() -> None:
    """Only the roles count; reps, RIR, model and load step are refreshed by the rebase."""
    assert (
        rebase_reason(
            slot={"exercise_id": 3, "rep_min": 8, "rep_max": 12},
            slot_set_roles=("rampup", "working_topset", "working_backoff"),
            prescribed_exercise_id=3,
            prescribed_set_roles=["rampup", "working_topset", "working_backoff"],
        )
        is None
    )


def test_a_discarded_prescription_reports_its_loads_in_set_order() -> None:
    row = discarded_prescription(
        session_id=5,
        scheduled_date=date(2027, 1, 9),
        prescription={
            "exercise_track_id": 12,
            "name": "Pec deck",
            "sets": [
                {"prescribed_load_kg": Decimal("40.000")},
                {"prescribed_load_kg": None},
                {"prescribed_load_kg": Decimal("37.500")},
            ],
        },
        reason="exercise_changed",
    )
    assert row == {
        "session_id": 5,
        "scheduled_date": date(2027, 1, 9),
        "exercise_trace_id": 12,
        "name": "Pec deck",
        "reason": "exercise_changed",
        "loads_kg": [40.0, None, 37.5],
    }
    assert RunPlanDiscardedPrescription.model_validate(row).loads_kg == [40.0, None, 37.5]
