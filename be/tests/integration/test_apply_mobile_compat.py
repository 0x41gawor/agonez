"""Mobile execution after an Apply (T3.4; ``03`` §6, §7; T-MOB-01…05 of ``07``).

The week plan of ``test_apply_sessions.py``; runs start on the frozen Monday 2027-01-04.
"""

from datetime import date, datetime, time, timezone
from typing import Any
from uuid import uuid4

import httpx
from builders import complete_workout, expect
from conftest import FrozenClock
from psycopg import AsyncConnection
from test_apply_prescriptions import BENCH_LOADS, add_slot, save_analysis
from test_apply_sessions import (
    DEVICE_HEADERS,
    apply,
    arms,
    change_reps,
    combine,
    exercise_track,
    perform,
    prepare,
    reconcile,
    remove_workout,
    replace_exercise,
    sessions_of,
    slugs,
    start,
    week,
)
from test_identity import edit_working_copy
from test_run_creation import CreatedRun, all_rows, create_run, one

from agonez_api.modules.execution.run_plan import RunPlanService

__all__ = ["slugs", "week"]  # fixtures shared with the session tests

MOBILE = "/api/v1/mobile"


async def context(client: httpx.AsyncClient, run: CreatedRun, on: date) -> dict[str, Any]:
    return expect(
        await client.get(
            f"{MOBILE}/context",
            params={"plan_run_id": run.run_id, "date": on.isoformat()},
            headers=DEVICE_HEADERS,
        )
    )


async def test_t_mob_01_02_context_and_start_after_a_rebase_with_a_new_slot(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """R6 regression: analysis rows that match the new structure plus a new, unprescribed slot."""
    today = date(2027, 1, 4)
    run = await create_run(client, db, week["revision_id"], clock, 2)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    session_id = (await save_analysis(client, run, bench, BENCH_LOADS))["session_id"]
    await prepare(client, session_id)  # the fly as a plan-fallback row
    before = (await context(client, run, today))["expected_session"]
    assert before["session_id"] == session_id
    # Complete, but "ready" also needs every row to be an analysis with loads (mobile service).
    assert before["prescription"]["source"] == "hybrid"
    assert (before["prescription"]["exercise_count"], before["prescription"]["set_count"]) == (2, 5)
    await edit_working_copy(
        client, run, combine(change_reps("Push A", 0, 8, 12), add_slot("Push A", slugs[6]))
    )

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    assert result.impact.prescriptions.fallback_cleared == 1
    assert result.impact.prescriptions.analysis_rebased == 1
    # T-MOB-01: still today's session, measured against the new structure, new version.
    after = (await context(client, run, today))["expected_session"]
    assert after["session_id"] == session_id
    readiness = after["prescription"]
    assert readiness["readiness"] == "missing"
    assert (readiness["exercise_count"], readiness["expected_exercise_count"]) == (1, 3)
    assert (readiness["set_count"], readiness["expected_set_count"]) == (3, 8)
    assert readiness["prescription_version"] != before["prescription"]["prescription_version"]

    # T-MOB-02: prepare keeps the analysis row and fills the rest; the start succeeds.
    prepared = await prepare(client, session_id)
    assert [item["source"] for item in prepared["exercises"]] == [
        "analysis",
        "plan_fallback",
        "plan_fallback",
    ]
    assert [item["prescribed_load_kg"] for item in prepared["exercises"][0]["sets"]] == BENCH_LOADS
    assert {(item["rep_min"], item["rep_max"]) for item in prepared["exercises"][0]["sets"]} == {
        (8, 12)
    }
    complete = (await context(client, run, today))["expected_session"]["prescription"]
    assert (complete["exercise_count"], complete["expected_exercise_count"]) == (3, 3)
    assert (complete["set_count"], complete["expected_set_count"]) == (8, 8)
    assert expect(await start(client, session_id, today), 201)["status"] == "in_progress"


async def test_t_mob_03_a_workout_in_progress_finishes_on_its_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    today = date(2027, 1, 4)
    run = await create_run(client, db, week["revision_id"], clock, 2)
    session_id = (await sessions_of(db, run.run_id))["Push A", 1]["id"]
    prescription = await prepare(client, session_id)
    workout_id = uuid4()
    started_at = datetime.combine(today, time(17, 0), tzinfo=timezone.utc)
    snapshot = expect(
        await client.post(
            f"{MOBILE}/workouts",
            headers=DEVICE_HEADERS,
            json={
                "workout_id": str(workout_id),
                "session_id": session_id,
                "prescription_version": prescription["prescription_version"],
                "started_at": started_at.isoformat(),
                "allow_missing_loads": True,
            },
        ),
        201,
    )
    await edit_working_copy(
        client,
        run,
        combine(change_reps("Push A", 0, 8, 12), replace_exercise("Push A", 1, slugs[6])),
    )

    result = await apply(run_plan_service, run)

    assert result.impact is not None and result.impact.in_progress_session is not None
    assert result.impact.in_progress_session.session_id == session_id
    assert result.impact.in_progress_session.keeps_revision_no == 1
    # The running workout still shows the old definition, alternatives included. Setup notes
    # are live, not frozen at start: the replaced slot now also holds a note for its new
    # exercise (Apply creates one per exercise a slot can hold).
    running = expect(await client.get(f"{MOBILE}/workouts/{workout_id}", headers=DEVICE_HEADERS))

    def frozen(prescribed: dict[str, Any]) -> dict[str, Any]:
        exercises = [
            {key: value for key, value in item.items() if key != "setup_notes"}
            for item in prescribed["exercises"]
        ]
        return {**prescribed, "exercises": exercises}

    assert frozen(running["prescription"]) == frozen(snapshot["prescription"])
    assert running["prescription"]["prescription_version"] == prescription["prescription_version"]
    finished = await complete_workout(client, workout_id, snapshot, prescription, started_at)
    assert finished["status"] == "completed"
    bound = await one(
        db,
        """
        SELECT session.status::text AS status, day.revision_id
        FROM exec.workout_sessions AS session
        JOIN plans.day_prescriptions AS day ON day.id = session.source_plan_day_id
        WHERE session.id = %s
        """,
        session_id,
    )
    assert bound == {"status": "completed", "revision_id": run.released_id}
    performed = await all_rows(
        db,
        """
        SELECT exercise.actual_exercise_id, set_rows.rep_min_prescribed
        FROM exec.exercise_unit_performances AS exercise
        JOIN exec.workout_unit_performances AS workout
          ON workout.id = exercise.workout_unit_performance_id
        JOIN exec.workout_unit_prescriptions AS prescribed
          ON prescribed.id = workout.workout_unit_prescription_id
        CROSS JOIN LATERAL (
            SELECT min(item.rep_min) AS rep_min_prescribed FROM exec.set_prescriptions AS item
            WHERE item.exercise_unit_prescription_id = exercise.prescribed_exercise_unit_id
        ) AS set_rows
        WHERE prescribed.workout_session_id = %s
        ORDER BY exercise.id
        """,
        session_id,
    )
    assert [row["rep_min_prescribed"] for row in performed] == [6, 6]  # the old reps


async def test_t_mob_04_a_missed_session_of_a_removed_workout_cannot_start(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    missed = (await sessions_of(db, run.run_id))["Pull A", 1]
    await reconcile(client, clock, run, date(2027, 1, 6))  # Tuesday's Pull A is missed
    await edit_working_copy(client, run, remove_workout("Pull A"))

    result = await apply(run_plan_service, run)

    assert result.impact is not None and result.impact.sessions.retained == 1
    started = await client.post(
        f"{MOBILE}/workouts",
        headers=DEVICE_HEADERS,
        json={
            "workout_id": str(uuid4()),
            "session_id": missed["id"],
            "prescription_version": "rx-stale",
            "started_at": "2027-01-06T17:00:00+00:00",
            "allow_missing_loads": True,
        },
    )
    assert started.status_code == 409, started.text
    prepared = await client.post(
        f"{MOBILE}/sessions/{missed['id']}/prescription/fallback", headers=DEVICE_HEADERS
    )
    error = expect(prepared, 422)["error"]
    assert (error["code"], error["details"]["reason"]) == (
        "fallback_unavailable",
        "session_not_current",
    )
    days = (await context(client, run, date(2027, 1, 6)))["alternatives"]
    assert missed["id"] not in {item["session_id"] for item in days}


async def test_t_mob_05_a_new_workout_is_executed_like_any_other(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, arms(slugs[7]))

    result = await apply(run_plan_service, run)

    assert result.impact is not None and result.impact.sessions.added == 2
    wednesday = date(2027, 1, 6)
    expected = (await context(client, run, wednesday))["expected_session"]
    session = (await sessions_of(db, run.run_id))["Arms", 1]
    assert (expected["session_id"], expected["workout_unit_name"]) == (session["id"], "Arms")
    prepared = await prepare(client, session["id"])
    (exercise,) = prepared["exercises"]
    catalog = await one(db, "SELECT id FROM core.exercises WHERE slug = %s", slugs[7])
    assert [note["exercise_id"] for note in exercise["setup_notes"]] == [catalog["id"]]
    await perform(client, clock, run, session)
    assert (await sessions_of(db, run.run_id))["Arms", 1]["status"] == "completed"
