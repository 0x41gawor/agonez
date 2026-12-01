"""Two pre-existing Execution 500s (outside the run-plan feature; handoff/FIX-500s.md).

1. The run overview's ``latest_exposure`` after a workout with an exercise added on the phone
   (no exercise track; handoff/T6.2.md "Unexpected findings" 1).
2. A desktop PWA save (``PUT …/exercise-prescriptions/{trace}``) with a set whose ``load_kg`` is
   ``null`` (``IndeterminateDatatype``; handoff/T3.4.md "Known gaps").
"""

from typing import Any

import httpx
import pytest
from builders import (
    PlanSpec,
    SlotSpec,
    exercise_slugs,
    expect,
    finalize_session,
    make_library_plan,
    make_run,
    rest,
    run_sessions,
    training,
)
from conftest import FrozenClock
from psycopg import AsyncConnection

RUNS = "/api/v1/exec/plan-runs"


@pytest.fixture
async def slugs(db: AsyncConnection) -> list[str]:
    """Press and fly are prescribed; the third exercise is the one added on the phone."""
    return await exercise_slugs(db, 3)


async def start_run(client: httpx.AsyncClient, clock: FrozenClock, slugs: list[str]) -> Any:
    press, fly, _ = slugs
    plan = await make_library_plan(
        client,
        PlanSpec(days=(training("Push", SlotSpec(press), SlotSpec(fly)), rest())),
    )
    return await make_run(client, plan["revision_id"], clock.today, 2)


async def tracks(db: AsyncConnection, run_id: int) -> list[int]:
    rows = await (
        await db.execute(
            "SELECT id FROM exec.exercise_unit_tracks WHERE plan_run_id = %s ORDER BY id",
            (run_id,),
        )
    ).fetchall()
    return [int(row["id"]) for row in rows]


async def test_overview_after_a_mobile_added_exercise(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    slugs: list[str],
) -> None:
    created = await start_run(client, clock, slugs)
    run_id = created["run"]["plan_run_id"]
    first = run_sessions(created)[0]
    added = await (
        await db.execute("SELECT id FROM core.exercises WHERE slug = %s", (slugs[2],))
    ).fetchone()
    assert added is not None

    workout = await finalize_session(
        client, first["session_id"], clock.today, added=[int(added["id"])]
    )
    assert workout.result["status"] == "completed"
    untracked = await (
        await db.execute(
            """
            SELECT count(*) AS count
            FROM exec.exercise_unit_performances AS exercise
            JOIN exec.workout_unit_performances AS performance
              ON performance.id = exercise.workout_unit_performance_id
            JOIN exec.workout_unit_prescriptions AS prescription
              ON prescription.id = performance.workout_unit_prescription_id
            WHERE prescription.workout_session_id = %s
              AND exercise.exercise_unit_track_id IS NULL
            """,
            (first["session_id"],),
        )
    ).fetchone()
    assert untracked is not None and untracked["count"] == 1  # the bug's precondition

    overview = expect(await client.get(f"{RUNS}/{run_id}/overview"))

    latest = overview["latest_exposure"]
    assert latest["session_id"] == first["session_id"]
    # Desktop reads are per exercise track; the added exercise has none, so it is not listed
    # (as in every other desktop read), and every listed row links to a trace.
    assert [item["exercise_trace_id"] for item in latest["exercises"]] == await tracks(db, run_id)
    assert all(item["exercise_trace_id"] is not None for item in latest["exercises"])


async def test_prescription_save_with_a_null_load(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    slugs: list[str],
) -> None:
    created = await start_run(client, clock, slugs)
    run_id = created["run"]["plan_run_id"]
    press = (await tracks(db, run_id))[0]
    following = expect(await client.get(f"{RUNS}/{run_id}/exercise-traces/{press}/next"))
    session_id = following["target"]["session_id"]
    loads = [40.0, None, 45.0]

    written = expect(
        await client.put(
            f"{RUNS}/{run_id}/sessions/{session_id}/exercise-prescriptions/{press}",
            json={
                "based_on_exercise_performance_id": None,
                "prescription_comment": None,
                "sets": [
                    {"ordinal": item["ordinal"], "load_kg": load, "comment": None}
                    for item, load in zip(following["plan_sets"], loads, strict=True)
                ],
            },
        )
    )

    assert [item["load_kg"] for item in written["next"]["prescription"]["sets"]] == loads
    rows = await (
        await db.execute(
            """
            SELECT item.prescribed_load_kg::float8 AS load, item.load_source::text AS source
            FROM exec.set_prescriptions AS item
            JOIN exec.exercise_unit_prescriptions AS exercise
              ON exercise.id = item.exercise_unit_prescription_id
            JOIN exec.workout_unit_prescriptions AS workout
              ON workout.id = exercise.workout_unit_prescription_id
            WHERE workout.workout_session_id = %s AND exercise.exercise_unit_track_id = %s
            ORDER BY item.ordinal
            """,
            (session_id, press),
        )
    ).fetchall()
    assert [(row["load"], row["source"]) for row in rows] == [
        (40.0, "analysis"),
        (None, None),
        (45.0, "analysis"),
    ]
