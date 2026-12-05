"""Apply: prescriptions of pending sessions (T3.4; ``03`` §6, §7, §12 invariants 3 and 8).

T-INT-RX-01…12, T-IMM-01 and T-IMM-02 of ``07``. Saved analysis prescriptions go through the
desktop API (``PUT …/exercise-prescriptions/{trace}``), prepared fallbacks through mobile, the
working copy through the Plans API; Apply through ``RunPlanService.apply`` (the route itself
is covered by ``test_apply_route.py``).

The week plan of ``test_apply_sessions.py``: Push A (Mon: bench 3 sets, fly 2 sets), Pull A
(Tue), rest, Legs (Thu), rest, Push B (Sat: press, pec deck), rest. Runs start on the frozen
Monday 2027-01-04, which stays "today" unless a test moves the clock.
"""

import copy
from datetime import date
from typing import Any

import httpx
import pytest
from builders import expect, snapshot_tables, table_names
from conftest import FrozenClock
from psycopg import AsyncConnection
from test_apply_sessions import (
    apply,
    arms,
    capture,
    change_reps,
    check_invariants,
    combine,
    exercise_track,
    perform,
    prepare,
    reconcile,
    remove_workout,
    replace_exercise,
    session_snapshot,
    sessions_of,
    set_count,
    slugs,
    start,
    week,
)
from test_identity import Draft, edit_working_copy, renumber, workout
from test_run_creation import RUNS, CreatedRun, all_rows, create_run, fingerprint, one

from agonez_api.modules.execution.run_plan import RunPlanService
from agonez_api.modules.execution.run_plan_schemas import RunPlanApplyResult

__all__ = ["slugs", "week"]  # fixtures shared with the session tests

Row = dict[str, Any]
BENCH_LOADS = [40.0, 42.5, 45.0]


# --- Helpers --------------------------------------------------------------------------------


async def save_analysis(
    client: httpx.AsyncClient,
    run: CreatedRun,
    track: int,
    loads: list[float | None],
    *,
    comment: str | None = None,
    set_comments: list[str | None] | None = None,
) -> Row:
    """Save a post-workout analysis for the track's next target; the saved prescription."""
    following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
    session_id = following["target"]["session_id"]
    comments = set_comments or [None] * len(loads)
    written = expect(
        await client.put(
            f"{RUNS}/{run.run_id}/sessions/{session_id}/exercise-prescriptions/{track}",
            json={
                "based_on_exercise_performance_id": (
                    following["basis"]["exercise_performance_id"] if following["basis"] else None
                ),
                "prescription_comment": comment,
                "sets": [
                    {"ordinal": item["ordinal"], "load_kg": load, "comment": text}
                    for item, load, text in zip(
                        following["plan_sets"], loads, comments, strict=True
                    )
                ],
            },
        )
    )
    return {"session_id": session_id, **written["next"]["prescription"]}


async def next_of(client: httpx.AsyncClient, run: CreatedRun, track: int) -> Row:
    return expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))


async def assert_retired_save_refused(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run: CreatedRun,
    session_id: int,
    track: int,
    loads: list[float],
) -> None:
    """``…/next`` offers no target and a save for ``session_id`` is refused, writing nothing."""
    following = await next_of(client, run, track)
    # Whichever of the two leaves no target: nothing scheduled, or only misses behind it.
    assert following["state"] == "none"
    assert following["blocked_reason"] in {"no_future_session", "remaining_occurrences_missed"}
    tables = await table_names(db, "plans", "exec")
    everything = await snapshot_tables(db, tables)

    response = await client.put(
        f"{RUNS}/{run.run_id}/sessions/{session_id}/exercise-prescriptions/{track}",
        json={
            "based_on_exercise_performance_id": (
                following["basis"]["exercise_performance_id"] if following["basis"] else None
            ),
            "sets": [{"ordinal": index, "load_kg": load} for index, load in enumerate(loads)],
        },
    )

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert (error["code"], error["details"]) == (
        "not_next_session",
        {"current_target_session_id": None},
    )
    assert await snapshot_tables(db, tables) == everything


async def exercise_rows(db: AsyncConnection, session_id: int) -> list[Row]:
    """The session's exercise prescriptions with their sets, in ordinal order."""
    return await all_rows(
        db,
        """
        SELECT exercise.id, exercise.exercise_unit_track_id AS track_id, exercise.ordinal,
               exercise.generation_source::text AS source, exercise.prescription_comment,
               exercise.source_plan_exercise_slot_id AS slot_id,
               exercise.source_plan_exercise_variant_id AS variant_id,
               exercise.updated_at, day.revision_id AS slot_revision_id,
               (SELECT json_agg(json_build_object(
                    'load', item.prescribed_load_kg, 'comment', item.prescription_comment,
                    'rep_min', item.rep_min, 'rep_max', item.rep_max,
                    'role', item.set_role_snapshot, 'source_set_id', item.source_plan_set_infra_id
                ) ORDER BY item.ordinal)
                FROM exec.set_prescriptions AS item
                WHERE item.exercise_unit_prescription_id = exercise.id) AS sets
        FROM exec.exercise_unit_prescriptions AS exercise
        JOIN exec.workout_unit_prescriptions AS prescription
          ON prescription.id = exercise.workout_unit_prescription_id
        JOIN plans.exercise_slots AS slot ON slot.id = exercise.source_plan_exercise_slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE prescription.workout_session_id = %s
        ORDER BY exercise.ordinal
        """,
        session_id,
    )


async def workout_prescription(db: AsyncConnection, session_id: int) -> Row | None:
    rows = await all_rows(
        db,
        """
        SELECT id, source_plan_revision_id, source_plan_workout_unit_id, name_snapshot,
               prescription_comment, updated_at
        FROM exec.workout_unit_prescriptions WHERE workout_session_id = %s
        """,
        session_id,
    )
    return rows[0] if rows else None


async def exercise_name(db: AsyncConnection, slug: str) -> str:
    return str((await one(db, "SELECT name FROM core.exercises WHERE slug = %s", slug))["name"])


async def check_prescriptions_follow(
    db: AsyncConnection, run: CreatedRun, revision_id: int
) -> None:
    """Invariant 3 of ``03`` §12, and no orphan workout prescription (T-INT-RX-07).

    Every exercise prescription of a session bound to ``revision_id`` (the pending ones)
    references a slot, variant and sets of that revision, with the plan's set roles; every
    workout prescription of the run has an exercise prescription or a workout comment.
    """
    rows = await all_rows(
        db,
        """
        SELECT exercise.id, slot_day.revision_id AS slot_revision_id,
               variant.slot_id = slot.id AS variant_of_slot,
               prescription.source_plan_revision_id,
               prescription.source_plan_workout_unit_id = session.source_plan_workout_unit_id
                   AS workout_of_session,
               (SELECT array_agg(item.set_role_snapshot::text ORDER BY item.ordinal)
                FROM exec.set_prescriptions AS item
                WHERE item.exercise_unit_prescription_id = exercise.id) AS saved_roles,
               (SELECT array_agg(planned.role::text ORDER BY planned.ordinal)
                FROM plans.set_infra_prescriptions AS planned
                WHERE planned.exercise_variant_id = variant.id) AS plan_roles,
               (SELECT bool_and(planned.exercise_variant_id = variant.id)
                FROM exec.set_prescriptions AS item
                JOIN plans.set_infra_prescriptions AS planned
                  ON planned.id = item.source_plan_set_infra_id
                WHERE item.exercise_unit_prescription_id = exercise.id) AS sets_of_variant
        FROM exec.exercise_unit_prescriptions AS exercise
        JOIN exec.workout_unit_prescriptions AS prescription
          ON prescription.id = exercise.workout_unit_prescription_id
        JOIN exec.workout_sessions AS session ON session.id = prescription.workout_session_id
        JOIN plans.day_prescriptions AS session_day ON session_day.id = session.source_plan_day_id
        JOIN plans.exercise_slots AS slot ON slot.id = exercise.source_plan_exercise_slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS slot_day ON slot_day.id = unit.day_id
        JOIN plans.exercise_variants AS variant
          ON variant.id = exercise.source_plan_exercise_variant_id
        WHERE session.plan_run_id = %s AND session_day.revision_id = %s
          AND session.status IN ('scheduled', 'missed', 'cancelled')
        """,
        run.run_id,
        revision_id,
    )
    for row in rows:
        assert row["slot_revision_id"] == revision_id, row
        assert row["source_plan_revision_id"] == revision_id, row
        assert row["variant_of_slot"] and row["workout_of_session"], row
        assert row["saved_roles"] == row["plan_roles"] and row["sets_of_variant"], row
    orphans = await all_rows(
        db,
        """
        SELECT prescription.id FROM exec.workout_unit_prescriptions AS prescription
        JOIN exec.workout_sessions AS session ON session.id = prescription.workout_session_id
        WHERE session.plan_run_id = %s AND prescription.prescription_comment IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM exec.exercise_unit_prescriptions AS exercise
              WHERE exercise.workout_unit_prescription_id = prescription.id
          )
        """,
        run.run_id,
    )
    assert orphans == []


async def applied(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    service: RunPlanService,
    run: CreatedRun,
) -> RunPlanApplyResult:
    """Apply and check invariants 1-7 and 3."""
    before = await capture(client, db, run)
    result = await apply(service, run)
    await check_invariants(db, run, before, result)
    assert result.applied_revision.plan_revision_id is not None
    await check_prescriptions_follow(db, run, result.applied_revision.plan_revision_id)
    return result


def remove_slot(workout_name: str, position: int) -> Any:
    def change(draft: Draft) -> None:
        slots = workout(draft, workout_name)["exercise_slots"]
        del slots[position]
        renumber(slots)

    return change


def swap_slots(workout_name: str) -> Any:
    def change(draft: Draft) -> None:
        slots = workout(draft, workout_name)["exercise_slots"]
        slots.reverse()
        renumber(slots)

    return change


def set_role(workout_name: str, position: int, ordinal: int, role: str) -> Any:
    def change(draft: Draft) -> None:
        variant = workout(draft, workout_name)["exercise_slots"][position]["variants"][0]
        variant["sets"][ordinal]["role"] = role

    return change


def add_slot(workout_name: str, slug: str) -> Any:
    """A new last slot (new lineage) in ``workout_name``, shaped like its first one."""

    def change(draft: Draft) -> None:
        slots = workout(draft, workout_name)["exercise_slots"]
        slot = copy.deepcopy(slots[0])
        slot["id"] = None
        slot.pop("lineage_key", None)
        slot["variants"] = slot["variants"][:1]
        slot["variants"][0]["id"] = None
        slot["variants"][0]["exercise_slug"] = slug
        for item in slot["variants"][0]["sets"]:
            item["id"] = None
        slots.append(slot)
        renumber(slots)

    return change


# --- T-INT-RX-01 / 02: fallback rows go, compatible analysis rows follow ----------------------


async def test_int_rx_01_02_fallback_rows_go_and_a_compatible_analysis_is_rebased(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    fly = await exercise_track(db, run, "Push A", slugs[1])
    session_id = (await sessions_of(db, run.run_id))["Push A", 1]["id"]
    await prepare(client, session_id)  # bench and fly as plan-fallback rows
    saved = await save_analysis(
        client,
        run,
        bench,
        BENCH_LOADS,
        comment="Pause the first rep",
        set_comments=["easy", None, "grind"],
    )
    assert saved["session_id"] == session_id
    old_rows = {row["track_id"]: row for row in await exercise_rows(db, session_id)}
    assert {row["source"] for row in old_rows.values()} == {"analysis", "plan_fallback"}
    old_workout = await workout_prescription(db, session_id)
    assert old_workout is not None
    await edit_working_copy(
        client, run, combine(change_reps("Push A", 0, 8, 12), change_reps("Push A", 1, 12, 15))
    )

    result = await applied(client, db, run_plan_service, run)

    new = result.applied_revision.plan_revision_id
    assert result.impact is not None
    assert result.impact.prescriptions.model_dump() == {
        "fallback_cleared": 1,
        "analysis_rebased": 1,
        "analysis_discarded": [],
    }
    (rebased,) = await exercise_rows(db, session_id)
    kept = old_rows[bench]
    # The same row, loads and comments kept; plan-derived parts from the new revision.
    assert (rebased["id"], rebased["track_id"], rebased["source"]) == (
        kept["id"],
        bench,
        "analysis",
    )
    assert rebased["prescription_comment"] == "Pause the first rep"
    assert [(item["load"], item["comment"]) for item in rebased["sets"]] == [
        (40.0, "easy"),
        (42.5, None),
        (45.0, "grind"),
    ]
    assert {(item["rep_min"], item["rep_max"]) for item in rebased["sets"]} == {(8, 12)}
    assert rebased["slot_revision_id"] == new != kept["slot_revision_id"]
    assert rebased["slot_id"] != kept["slot_id"] and rebased["variant_id"] != kept["variant_id"]
    assert rebased["updated_at"] > kept["updated_at"]
    rebound = await workout_prescription(db, session_id)
    assert rebound is not None
    assert (rebound["id"], rebound["source_plan_revision_id"]) == (old_workout["id"], new)
    assert rebound["updated_at"] > old_workout["updated_at"]
    # The desktop sees the same loads under a new version.
    following = await next_of(client, run, bench)
    assert following["prescription"]["version"] != saved["version"]
    assert [item["load_kg"] for item in following["prescription"]["sets"]] == BENCH_LOADS
    assert {(item["rep_min"], item["rep_max"]) for item in following["plan_sets"]} == {(8, 12)}

    # Prepare again: the analysis row stays, the fly is generated from the new revision.
    again = await prepare(client, session_id)
    by_track = {item["exercise_track_id"]: item for item in again["exercises"]}
    assert [item["prescribed_load_kg"] for item in by_track[bench]["sets"]] == BENCH_LOADS
    assert {(item["rep_min"], item["rep_max"]) for item in by_track[fly]["sets"]} == {(12, 15)}
    assert expect(await start(client, session_id, date(2027, 1, 4)), 201)


# --- T-INT-RX-03 / 04 / 05 / 07: incompatible analysis rows are discarded ----------------------


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(
            lambda slugs: replace_exercise("Push A", 0, slugs[6]),
            "exercise_changed",
            id="rx_03_exercise_replaced",
        ),
        pytest.param(
            lambda slugs: set_count("Push A", 0, 4), "set_structure_changed", id="rx_04_set_added"
        ),
        pytest.param(
            lambda slugs: set_count("Push A", 0, 2), "set_structure_changed", id="rx_04_set_removed"
        ),
        pytest.param(
            lambda slugs: set_role("Push A", 0, 0, "rampup"),
            "set_structure_changed",
            id="rx_04_set_role_changed",
        ),
        pytest.param(
            lambda slugs: remove_slot("Push A", 0), "slot_removed", id="rx_05_slot_removed"
        ),
    ],
)
async def test_int_rx_03_04_05_07_an_incompatible_analysis_is_discarded_and_reported(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
    change: Any,
    reason: str,
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    saved = await save_analysis(client, run, bench, BENCH_LOADS)
    session = (await sessions_of(db, run.run_id))["Push A", 1]
    await edit_working_copy(client, run, change(slugs))

    result = await applied(client, db, run_plan_service, run)

    assert result.impact is not None
    assert result.impact.prescriptions.model_dump() == {
        "fallback_cleared": 0,
        "analysis_rebased": 0,
        "analysis_discarded": [
            {
                "session_id": saved["session_id"],
                "scheduled_date": session["scheduled_date"],
                "exercise_trace_id": bench,
                "name": await exercise_name(db, slugs[0]),
                "reason": reason,
                "loads_kg": BENCH_LOADS,
            }
        ],
    }
    # T-INT-RX-07: the workout prescription had nothing else, so it is gone too.
    assert await exercise_rows(db, saved["session_id"]) == []
    assert await workout_prescription(db, saved["session_id"]) is None
    if reason == "slot_removed":
        assert [item.exercise_trace_id for item in result.impact.exercises.retired] == [bench]
    else:
        following = await next_of(client, run, bench)
        assert following["prescription"] is None
        assert following["target"]["session_id"] == saved["session_id"]
    # The session is still prepared and started from the new revision.
    assert expect(await start(client, saved["session_id"], date(2027, 1, 4)), 201)


async def test_int_rx_07_a_workout_comment_keeps_its_workout_prescription(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """Deviation from ``03`` §6 (see handoff/T3.4.md): the athlete's workout comment stays."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    saved = await save_analysis(client, run, bench, BENCH_LOADS)
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}/sessions/{saved['session_id']}/prescription",
            json={
                "prescription_comment": "Short on time",
                "expected_version": saved["workout_prescription_version"],
            },
        )
    )
    old = await workout_prescription(db, saved["session_id"])
    assert old is not None
    await edit_working_copy(client, run, replace_exercise("Push A", 0, slugs[6]))

    result = await applied(client, db, run_plan_service, run)

    assert result.impact is not None
    assert [item.reason for item in result.impact.prescriptions.analysis_discarded] == [
        "exercise_changed"
    ]
    kept = await workout_prescription(db, saved["session_id"])
    assert kept is not None and await exercise_rows(db, saved["session_id"]) == []
    assert (kept["id"], kept["prescription_comment"]) == (old["id"], "Short on time")
    assert kept["source_plan_revision_id"] == result.applied_revision.plan_revision_id
    assert kept["updated_at"] > old["updated_at"]
    prepared = await prepare(client, saved["session_id"])
    assert len(prepared["exercises"]) == 2
    assert expect(await start(client, saved["session_id"], date(2027, 1, 4)), 201)


# --- T-INT-RX-06: a removed workout's saved analysis -------------------------------------------


async def test_int_rx_06_a_removed_workout_reports_its_saved_analysis(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    press = await exercise_track(db, run, "Push B", slugs[4])
    pec_deck = await exercise_track(db, run, "Push B", slugs[5])
    saved = await save_analysis(client, run, press, [60.0, 62.5, 65.0])
    session = (await sessions_of(db, run.run_id))["Push B", 1]
    assert saved["session_id"] == session["id"]
    await prepare(client, session["id"])  # pec deck as a plan-fallback row
    await edit_working_copy(client, run, remove_workout("Push B"))

    result = await applied(client, db, run_plan_service, run)

    assert result.impact is not None
    assert result.impact.sessions.removed == 2
    assert result.impact.prescriptions.model_dump() == {
        "fallback_cleared": 0,  # deleted with the session, never prepared again
        "analysis_rebased": 0,
        "analysis_discarded": [
            {
                "session_id": session["id"],
                "scheduled_date": session["scheduled_date"],
                "exercise_trace_id": press,
                "name": await exercise_name(db, slugs[4]),
                "reason": "workout_removed",
                "loads_kg": [60.0, 62.5, 65.0],
            }
        ],
    }
    assert pec_deck not in {
        item["exercise_trace_id"]
        for item in result.impact.prescriptions.model_dump()["analysis_discarded"]
    }
    assert ("Push B", 1) not in await sessions_of(db, run.run_id)


# --- T-INT-RX-08: reordered rebased rows ----------------------------------------------------


async def test_int_rx_08_reordered_rebased_rows_swap_ordinals(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    fly = await exercise_track(db, run, "Push A", slugs[1])
    session_id = (await save_analysis(client, run, bench, BENCH_LOADS))["session_id"]
    await save_analysis(client, run, fly, [12.0, 14.0])
    before = [
        (row["id"], row["track_id"], row["ordinal"]) for row in await exercise_rows(db, session_id)
    ]
    assert [item[1:] for item in before] == [(bench, 0), (fly, 1)]
    await edit_working_copy(client, run, swap_slots("Push A"))

    result = await applied(client, db, run_plan_service, run)

    assert result.impact is not None
    assert result.impact.prescriptions.analysis_rebased == 2
    after = [
        (row["id"], row["track_id"], row["ordinal"]) for row in await exercise_rows(db, session_id)
    ]
    assert after == [(before[1][0], fly, 0), (before[0][0], bench, 1)]
    prepared = await prepare(client, session_id)
    assert [item["exercise_track_id"] for item in prepared["exercises"]] == [fly, bench]
    assert [item["prescribed_load_kg"] for item in prepared["exercises"][1]["sets"]] == BENCH_LOADS


# --- T-INT-RX-09 and invariant 8: a dry run ---------------------------------------------------


def comparable(result: RunPlanApplyResult) -> dict[str, Any]:
    """The impact without the ids of the tracks the Apply created (``null`` in a dry run)."""
    assert result.impact is not None
    impact = result.impact.model_dump()
    for item in (*impact["workouts"]["added"], *impact["exercises"]["added"]):
        item.pop("workout_trace_id" if "exercise_trace_id" not in item else "exercise_trace_id")
    return impact


async def test_int_rx_09_inv_8_a_dry_run_changes_nothing_and_reports_the_real_impact(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    s = await sessions_of(db, run.run_id)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    fly = await exercise_track(db, run, "Push A", slugs[1])
    press = await exercise_track(db, run, "Push B", slugs[4])
    await perform(client, clock, run, s["Push A", 1])  # executed: untouched
    clock.today = date(2027, 1, 5)
    await save_analysis(client, run, bench, BENCH_LOADS)  # Push A 2: rebased
    await save_analysis(client, run, fly, [10.0, 10.0])  # Push A 2: discarded
    await save_analysis(client, run, press, [50.0, 50.0, 50.0])  # Push B 1: workout removed
    await prepare(client, s["Pull A", 1]["id"])  # today: fallback cleared
    await edit_working_copy(
        client,
        run,
        combine(
            change_reps("Push A", 0, 5, 8),
            replace_exercise("Push A", 1, slugs[6]),
            add_slot("Legs", slugs[7]),
            remove_workout("Push B"),
            arms(slugs[7]),
        ),
    )
    state = await run_plan_service.get_state(run.run_id)
    tables = await table_names(db, "plans", "exec")
    everything = await snapshot_tables(db, tables)

    dry = await apply(run_plan_service, run, dry_run=True)

    # Invariant 8: nothing changed, in any table of either schema.
    assert await snapshot_tables(db, tables) == everything
    assert dry.state == state
    assert dry.applied_revision.plan_revision_id is None
    assert dry.impact is not None
    assert {item.exercise_trace_id for item in dry.impact.exercises.added} == {None}
    assert {item.workout_trace_id for item in dry.impact.workouts.added} == {None}

    real = await applied(client, db, run_plan_service, run)

    assert comparable(dry) == comparable(real)
    assert dry.applied_revision.revision_no == real.applied_revision.revision_no
    assert dry.previous_revision == real.previous_revision
    assert dry.effective_on == real.effective_on
    prescriptions = real.impact.prescriptions if real.impact else None
    assert prescriptions is not None
    assert prescriptions.fallback_cleared == 1
    assert prescriptions.analysis_rebased == 1
    assert sorted(
        (item.exercise_trace_id, item.reason) for item in prescriptions.analysis_discarded
    ) == sorted([(fly, "exercise_changed"), (press, "workout_removed")])
    event = await one(
        db,
        """
        SELECT metadata FROM exec.plan_run_events
        WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
        ORDER BY id DESC LIMIT 1
        """,
        run.run_id,
    )
    assert event["metadata"]["impact"]["analysis_rebased"] == 1
    assert event["metadata"]["impact"]["analysis_discarded"] == 2


# --- T-INT-RX-11 / 12: no save for a retired exercise --------------------------------------


async def test_int_rx_11_a_save_for_an_exercise_removed_from_a_kept_workout_is_refused(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    fly = await exercise_track(db, run, "Push A", slugs[1])
    session_id = (await sessions_of(db, run.run_id))["Push A", 1]["id"]
    await edit_working_copy(client, run, remove_slot("Push A", 0))
    result = await applied(client, db, run_plan_service, run)
    rebound = (await sessions_of(db, run.run_id))["Push A", 1]
    assert (rebound["id"], rebound["revision_id"]) == (
        session_id,
        result.applied_revision.plan_revision_id,
    )

    await assert_retired_save_refused(client, db, run, session_id, bench, BENCH_LOADS)

    # The exercise that stayed is still saved for the same session.
    assert (await save_analysis(client, run, fly, [12.0, 14.0]))["session_id"] == session_id


async def test_int_rx_12_a_save_for_a_retired_exercise_on_an_older_revision_is_refused(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    press = await exercise_track(db, run, "Push B", slugs[4])
    # Sunday: Push B of week 1 is missed and recoverable, so Apply retains it as it was.
    await reconcile(client, clock, run, date(2027, 1, 10))
    old = (await sessions_of(db, run.run_id))["Push B", 1]
    assert old["status"] == "missed"
    await edit_working_copy(client, run, remove_workout("Push B"))
    await applied(client, db, run_plan_service, run)
    assert (await sessions_of(db, run.run_id))["Push B", 1] == old

    await assert_retired_save_refused(client, db, run, old["id"], press, [60.0, 62.5, 65.0])


# --- T-INT-RX-10: completed workouts never change -------------------------------------------


async def test_int_rx_10_a_completed_workout_survives_three_applies(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    completed = (await save_analysis(client, run, bench, BENCH_LOADS))["session_id"]
    s = await sessions_of(db, run.run_id)
    assert s["Push A", 1]["id"] == completed
    await perform(client, clock, run, s["Push A", 1])
    clock.today = date(2027, 1, 5)
    await save_analysis(client, run, bench, [50.0, 50.0, 50.0])  # Push A 2, pending
    preserved = await session_snapshot(db, [completed])
    plan_r1 = await fingerprint(db, run.released_id)

    for change in (
        change_reps("Push A", 0, 8, 12),
        set_count("Push A", 0, 4),
        replace_exercise("Push A", 0, slugs[6]),
    ):
        await edit_working_copy(client, run, change)
        await applied(client, db, run_plan_service, run)
        assert await session_snapshot(db, [completed]) == preserved

    assert (await sessions_of(db, run.run_id))["Push A", 1]["revision_id"] == run.released_id
    assert await fingerprint(db, run.released_id) == plan_r1


# --- T-IMM-01 / 02: RELEASED revisions never change ----------------------------------------


async def revision_rows(db: AsyncConnection, revision_id: int) -> dict[str, str]:
    """Every row of one revision (its header and tree), hashed."""
    days = "SELECT id FROM plans.day_prescriptions WHERE revision_id = %s"
    units = f"SELECT id FROM plans.workout_unit_prescriptions WHERE day_id IN ({days})"
    slots = f"SELECT id FROM plans.exercise_slots WHERE workout_unit_id IN ({units})"
    variants = f"SELECT id FROM plans.exercise_variants WHERE slot_id IN ({slots})"
    by = (revision_id,)
    where = {
        "plans.day_prescriptions": ("row_.revision_id = %s", by),
        "plans.workout_unit_prescriptions": (f"row_.day_id IN ({days})", by),
        "plans.exercise_slots": (f"row_.workout_unit_id IN ({units})", by),
        "plans.exercise_variants": (f"row_.slot_id IN ({slots})", by),
        "plans.set_infra_prescriptions": (f"row_.exercise_variant_id IN ({variants})", by),
    }
    rows = await snapshot_tables(db, where, where=where)
    # The header without based_on_revision_id: that reference is ON DELETE SET NULL (0001), so
    # deleting the library plan a run was copied from clears it on the run plan's revision 1.
    header = await one(
        db,
        """
        SELECT plan_id, revision_no, status::text AS status, released_at, lock_version,
               created_at, updated_at
        FROM plans.plan_revisions WHERE id = %s
        """,
        revision_id,
    )
    return {**rows, "header": repr(sorted(header.items()))}


async def test_t_imm_01_a_draft_save_cannot_reach_released_rows(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    released = expect(await client.get(f"{RUNS}/{run.run_id}/run-plan/revisions/{run.released_id}"))
    draft = expect(await client.get(f"/api/plans/{run.plan_id}/draft"))
    before = await revision_rows(db, run.released_id)

    def day(item: Draft) -> Draft:
        return next(entry for entry in item["days"] if entry["workout_unit"])

    def released_ids(kind: str) -> Any:
        def change(target: Draft) -> None:
            source = day(released)
            into = day(target)
            unit, slot = into["workout_unit"], into["workout_unit"]["exercise_slots"][0]
            variant = slot["variants"][0]
            source_unit = source["workout_unit"]
            source_slot = source_unit["exercise_slots"][0]
            if kind == "day":
                into["id"] = source["id"]
            elif kind == "unit":
                unit["id"] = source_unit["id"]
            elif kind == "slot":
                slot["id"] = source_slot["id"]
            elif kind == "variant":
                variant["id"] = source_slot["variants"][0]["id"]
            else:
                variant["sets"][0]["id"] = source_slot["variants"][0]["sets"][0]["id"]

        return change

    for kind in ("day", "unit", "slot", "variant", "set"):
        target = copy.deepcopy(draft)
        released_ids(kind)(target)
        refusal = expect(await client.put(f"/api/plans/{run.plan_id}/draft", json=target), 422)
        assert "does not belong to this draft" in str(refusal), (kind, refusal)
        assert await revision_rows(db, run.released_id) == before, kind


async def test_t_imm_02_released_revisions_stay_as_applied_through_a_lifecycle(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    library_revision = week["revision_id"]
    captured: dict[int, tuple[str, dict[str, str]]] = {}

    async def keep(revision_id: int) -> None:
        captured[revision_id] = (
            await fingerprint(db, revision_id),
            await revision_rows(db, revision_id),
        )

    await keep(run.released_id)
    await save_analysis(client, run, bench, BENCH_LOADS)
    for change in (change_reps("Push A", 0, 8, 12), set_count("Legs", 0, 4)):
        await edit_working_copy(client, run, change)
        result = await apply(run_plan_service, run)
        assert result.applied_revision.plan_revision_id is not None
        await keep(result.applied_revision.plan_revision_id)
    # A discarded edit, a promotion of the run plan, a second run from the library plan,
    # library edits and the library plan's deletion.
    await edit_working_copy(client, run, replace_exercise("Push B", 0, slugs[6]))
    state = await run_plan_service.get_state(run.run_id)
    expect(
        await client.post(
            f"{RUNS}/{run.run_id}/run-plan/discard",
            json={"draft_lock_version": state.draft.lock_version},
        )
    )
    promoted = expect(
        await client.post(f"/api/plans/{run.plan_id}/duplicate", json={"name": "Promoted"}),
        201,
    )
    other = await create_run(client, db, library_revision, clock, 2)
    await keep(other.released_id)
    library = expect(await client.get(f"/api/plans/{week['id']}/draft"))
    workout(library, "Legs")["name"] = "Legs (library)"
    expect(await client.put(f"/api/plans/{week['id']}/draft", json=library))
    expect(await client.delete(f"{RUNS}/{other.run_id}"), 204)
    expect(await client.delete(f"/api/plans/{week['id']}"), 204)
    expect(await client.delete(f"/api/plans/{promoted['id']}"), 204)

    for revision_id, (definition, rows) in captured.items():
        if revision_id == other.released_id:
            continue  # deleted with its run
        assert await fingerprint(db, revision_id) == definition, revision_id
        assert await revision_rows(db, revision_id) == rows, revision_id
    statuses = await all_rows(
        db,
        "SELECT id, status::text AS status FROM plans.plan_revisions WHERE id = ANY(%s)",
        [revision_id for revision_id in captured if revision_id != other.released_id],
    )
    assert {row["status"] for row in statuses} == {"RELEASED"}
    assert len(statuses) == len(captured) - 1


# --- T-INT-RX-13: annotating a historical exposure ------------------------------------------


async def test_int_rx_13_a_comment_only_write_reaches_a_locked_exposure(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """The loads of a trained exposure are frozen; the coach's note on it is not.

    ``PUT`` refuses the session outright once it is no longer ``scheduled``/``missed``.
    ``PATCH`` is the way back in, and it must leave every prescribed load alone.
    """
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    saved = await save_analysis(client, run, bench, BENCH_LOADS, comment="Keep the bar slow")
    session_id = saved["session_id"]
    await perform(client, clock, run, (await sessions_of(db, run.run_id))[("Push A", 1)])
    before = (await exercise_rows(db, session_id))[0]
    patch = f"{RUNS}/{run.run_id}/sessions/{session_id}/exercise-prescriptions/{bench}"

    # The full write is closed: that is what makes a comment-only route worth having.
    refused = await client.put(
        patch,
        json={
            "based_on_exercise_performance_id": None,
            "prescription_comment": "Too late",
            "sets": [{"ordinal": index, "load_kg": 60.0} for index in range(len(BENCH_LOADS))],
        },
    )
    assert expect(refused, 409)["error"]["code"] == "session_locked"

    written = expect(
        await client.patch(
            patch,
            json={
                "prescription_comment": "He was short on sleep",
                "expected_version": saved["version"],
            },
        )
    )

    after = (await exercise_rows(db, session_id))[0]
    assert written["prescription_comment"] == "He was short on sleep"
    assert after["prescription_comment"] == "He was short on sleep"
    assert [item["load"] for item in after["sets"]] == [item["load"] for item in before["sets"]]
    assert after["updated_at"] > before["updated_at"]

    # The version moved with the write, so the stale one the page still holds is refused.
    stale = await client.patch(
        patch, json={"prescription_comment": "Third", "expected_version": saved["version"]}
    )
    assert expect(stale, 409)["error"]["code"] == "version_conflict"
    assert expect(stale, 409)["error"]["details"]["current"]["version"] == written["version"]
    assert (await exercise_rows(db, session_id))[0]["prescription_comment"] == (
        "He was short on sleep"
    )
