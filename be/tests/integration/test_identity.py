"""Lineage identity and revision binding in every read and write path (T3.1; ``02`` §3.4).

T-INT-ID-01…07 of ``07`` (T-INT-ID-08, the grep guard, is ``tests/test_identity_guard.py``).
A run's tracks are found by the lineage keys of its run plan's workout units and slots, in the
revision each session is bound to (or the current revision); positions come from the current
revision. Apply is T3.3: ``apply_working_copy`` below stands in for it with the minimum the
reads depend on (the working copy becomes the next applied revision; scheduled and missed
sessions of a workout that is still planned are rebound to it by lineage, Q3; scheduled
sessions of a removed workout are deleted, its missed ones keep their binding).
"""

import copy
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from builders import (
    DEVICE_ID,
    PlanSpec,
    SetSpec,
    SlotSpec,
    exercise_slugs,
    expect,
    make_library_plan,
    rest,
    training,
)
from conftest import FrozenClock
from psycopg import AsyncConnection
from test_run_creation import RUNS, CreatedRun, all_rows, create_run, one

DEVICE_HEADERS = {"X-Agonez-Device-Id": str(DEVICE_ID)}
Draft = dict[str, Any]


@pytest.fixture
async def slugs(db: AsyncConnection) -> list[str]:
    return await exercise_slugs(db, 5)


@pytest.fixture
async def library(client: httpx.AsyncClient, slugs: list[str]) -> dict[str, Any]:
    """Push (A 3 sets, B 2 sets, C 4 sets) / rest / Pull (D 3 sets): set counts tell slots apart."""
    a, b, c, d, _ = slugs
    return await make_library_plan(
        client,
        PlanSpec(
            name="Identity plan",
            days=(
                training(
                    "Push",
                    SlotSpec(a, sets=(SetSpec(),) * 3),
                    SlotSpec(b, sets=(SetSpec(),) * 2),
                    SlotSpec(c, sets=(SetSpec(),) * 4),
                ),
                rest(),
                training("Pull", SlotSpec(d)),
            ),
        ),
    )


async def edit_working_copy(client: httpx.AsyncClient, run: CreatedRun, change: Any) -> None:
    """GET the run plan's working copy, change it in place, PUT it back (the editor's path)."""
    draft = expect(await client.get(f"/api/plans/{run.plan_id}/draft"))
    change(draft)
    expect(await client.put(f"/api/plans/{run.plan_id}/draft", json=draft))


def workout(draft: Draft, name: str) -> dict[str, Any]:
    return next(
        day["workout_unit"]
        for day in draft["days"]
        if day["workout_unit"] and day["workout_unit"]["name"] == name
    )


def renumber(items: list[dict[str, Any]]) -> None:
    for ordinal, item in enumerate(items):
        item["ordinal"] = ordinal


def new_slot(like: dict[str, Any], exercise: str) -> dict[str, Any]:
    """A new slot (no ids, so a new lineage key) shaped like ``like``, for ``exercise``."""
    slot = copy.deepcopy(like)
    slot["id"] = None
    slot.pop("lineage_key", None)
    for variant in slot["variants"]:
        variant["id"] = None
        variant["exercise_slug"] = exercise
        for item in variant["sets"]:
            item["id"] = None
    slot["variants"] = slot["variants"][:1]
    return slot


async def apply_working_copy(db: AsyncConnection, run: CreatedRun) -> int:
    """Stand-in for Apply (T3.3): returns the new applied revision's id."""
    draft = await one(
        db,
        """
        SELECT id, revision_no FROM plans.plan_revisions
        WHERE plan_id = %s AND status = 'DRAFT'
        """,
        run.plan_id,
    )
    applied = draft["id"]
    await db.execute(
        "UPDATE plans.plan_revisions SET status = 'RELEASED', released_at = now() WHERE id = %s",
        (applied,),
    )
    working = await one(
        db,
        """
        INSERT INTO plans.plan_revisions (plan_id, revision_no, status, based_on_revision_id)
        VALUES (%s, %s, 'DRAFT', %s)
        RETURNING id
        """,
        run.plan_id,
        draft["revision_no"] + 1,
        applied,
    )
    await db.execute(
        "SELECT plans.copy_revision_tree(%s::integer, %s::integer, false)",
        (applied, working["id"]),
    )
    await db.execute(
        """
        UPDATE exec.workout_sessions AS session
        SET source_plan_day_id = unit.day_id, source_plan_workout_unit_id = unit.id
        FROM exec.workout_unit_tracks AS track,
             plans.workout_unit_prescriptions AS unit
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE session.plan_run_id = %s AND session.status IN ('scheduled', 'missed')
          AND track.id = session.workout_unit_track_id
          AND unit.lineage_key = track.plan_lineage_key AND day.revision_id = %s
        """,
        (run.run_id, applied),
    )
    await db.execute(
        """
        DELETE FROM exec.workout_sessions AS session
        USING plans.day_prescriptions AS day
        WHERE session.plan_run_id = %s AND session.status = 'scheduled'
          AND day.id = session.source_plan_day_id AND day.revision_id <> %s
        """,
        (run.run_id, applied),
    )
    return applied


async def exercise_tracks(db: AsyncConnection, run_id: int) -> list[int]:
    rows = await all_rows(
        db, "SELECT id FROM exec.exercise_unit_tracks WHERE plan_run_id = %s ORDER BY id", run_id
    )
    return [row["id"] for row in rows]


async def traces(client: httpx.AsyncClient, run_id: int, tracks: list[int]) -> dict[int, Any]:
    return {
        track: expect(await client.get(f"{RUNS}/{run_id}/exercise-traces/{track}"))["trace"]
        for track in tracks
    }


def exercise_of(trace: dict[str, Any]) -> str:
    return str(trace["current_plan"]["exercise"]["slug"])


async def test_int_id_01_reordered_slots_keep_each_track_on_its_exercise(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    slugs: list[str],
) -> None:
    a, b, c, d, _ = slugs
    run = await create_run(client, db, library["revision_id"], clock)
    tracks = await exercise_tracks(db, run.run_id)
    before = await traces(client, run.run_id, tracks)
    assert {exercise_of(item): item["slot_ordinal"] for item in before.values()} == {
        a: 0,
        b: 1,
        c: 2,
        d: 0,
    }

    def reverse(draft: Draft) -> None:
        slots = workout(draft, "Push")["exercise_slots"]
        slots.reverse()
        renumber(slots)

    await edit_working_copy(client, run, reverse)
    await apply_working_copy(db, run)

    after = await traces(client, run.run_id, tracks)
    assert {track: exercise_of(item) for track, item in after.items()} == {
        track: exercise_of(item) for track, item in before.items()
    }
    assert {exercise_of(item): item["slot_ordinal"] for item in after.values()} == {
        c: 0,
        b: 1,
        a: 2,
        d: 0,
    }
    sets = {a: 3, b: 2, c: 4, d: 3}
    for track, item in after.items():
        assert item["retired"] is False
        assert item["current_plan"]["plan_revision_no"] == 2
        assert len(item["current_plan"]["sets"]) == sets[exercise_of(item)]
        following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
        assert following["state"] == "editable"
        assert len(following["plan_sets"]) == sets[exercise_of(item)]


async def test_int_id_02_a_slot_inserted_first_takes_no_existing_track(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    slugs: list[str],
) -> None:
    a, b, c, d, e = slugs
    run = await create_run(client, db, library["revision_id"], clock)
    tracks = await exercise_tracks(db, run.run_id)
    before = await traces(client, run.run_id, tracks)

    def insert(draft: Draft) -> None:
        slots = workout(draft, "Push")["exercise_slots"]
        slots.insert(0, new_slot(slots[0], e))
        renumber(slots)

    await edit_working_copy(client, run, insert)
    revision = await apply_working_copy(db, run)

    after = await traces(client, run.run_id, tracks)
    assert {exercise_of(item): item["slot_ordinal"] for item in after.values()} == {
        a: 1,
        b: 2,
        c: 3,
        d: 0,
    }
    assert {track: exercise_of(item) for track, item in after.items()} == {
        track: exercise_of(item) for track, item in before.items()
    }
    # The new slot has a lineage key of its own: no track follows it (Apply creates one, T3.3).
    inserted = await one(
        db,
        """
        SELECT slot.lineage_key,
               EXISTS (
                   SELECT 1 FROM exec.exercise_unit_tracks AS track
                   WHERE track.plan_run_id = %s AND track.plan_lineage_key = slot.lineage_key
               ) AS tracked
        FROM plans.exercise_slots AS slot
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s AND unit.name = 'Push' AND slot.ordinal = 0
        """,
        run.run_id,
        revision,
    )
    assert inserted["tracked"] is False
    queue = expect(await client.get(f"{RUNS}/{run.run_id}/analysis/queue"))
    push = next(item for item in queue["workouts"] if item["workout_name"] == "Push")
    assert [item["slot_ordinal"] for item in push["exercises"]] == [1, 2, 3]


async def test_int_id_03_04_retired_tracks_and_sessions_of_an_older_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    slugs: list[str],
) -> None:
    a, b, c, d, _ = slugs
    run = await create_run(client, db, library["revision_id"], clock)
    tracks = await exercise_tracks(db, run.run_id)
    by_exercise = {
        exercise_of(item): track
        for track, item in (await traces(client, run.run_id, tracks)).items()
    }
    workouts = {
        item["workout_name"]: item["workout_trace_id"]
        for item in expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    }
    # Microcycle 2 starts: microcycle 1's Push and Pull become missed (recoverable).
    start = await one(db, "SELECT starts_on FROM exec.plan_runs WHERE id = %s", run.run_id)
    clock.today = start["starts_on"] + timedelta(days=3)
    expect(await client.get(f"{RUNS}/{run.run_id}/overview"))
    missed_pull = await one(
        db,
        """
        SELECT session.id FROM exec.workout_sessions AS session
        JOIN exec.workout_unit_tracks AS track ON track.id = session.workout_unit_track_id
        WHERE session.plan_run_id = %s AND track.name = 'Pull' AND session.status = 'missed'
        """,
        run.run_id,
    )

    def remove(draft: Draft) -> None:
        slots = workout(draft, "Push")["exercise_slots"]
        del slots[1]  # B
        renumber(slots)
        pull = next(day for day in draft["days"] if day["workout_unit"] == workout(draft, "Pull"))
        pull["workout_unit"] = None  # Pull becomes a rest day

    await edit_working_copy(client, run, remove)
    await apply_working_copy(db, run)

    # T-INT-ID-03: every read answers; retired tracks are flagged and keep their last plan.
    overview = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))
    assert [item["workout_name"] for item in overview["analysis_readiness"]["workouts"]] == ["Push"]
    queue = expect(await client.get(f"{RUNS}/{run.run_id}/analysis/queue"))
    assert [item["workout_trace_id"] for item in queue["workouts"]] == [workouts["Push"]]
    assert [item["exercise_trace_id"] for item in queue["workouts"][0]["exercises"]] == [
        by_exercise[a],
        by_exercise[c],
    ]
    retired = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{by_exercise[b]}"))
    assert retired["trace"]["retired"] is True
    assert exercise_of(retired["trace"]) == b
    assert retired["trace"]["current_plan"]["plan_revision_no"] == 1
    assert retired["trace"]["slot_ordinal"] == 1
    following = expect(
        await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{by_exercise[b]}/next")
    )
    assert (following["state"], following["target"], following["plan_sets"]) == ("none", None, [])
    active = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{by_exercise[c]}"))
    assert (active["trace"]["retired"], active["trace"]["slot_ordinal"]) == (False, 1)

    listing = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    assert [(item["workout_name"], item["retired"]) for item in listing] == [
        ("Push", False),
        ("Pull", True),
    ]
    push = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces/{workouts['Push']}"))
    assert [(item["exercise_trace_id"], item["retired"]) for item in push["columns"]] == [
        (by_exercise[a], False),
        (by_exercise[c], False),
        (by_exercise[b], True),
    ]
    pull = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces/{workouts['Pull']}"))
    assert (pull["workout"]["retired"], pull["workout"]["day_ordinal"]) == (True, 2)
    assert pull["columns"][0]["retired"] is True
    timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
    assert [item["workout_trace_id"] for item in timeline["day_columns"]] == [
        workouts["Push"],
        None,
        None,
    ]

    # T-INT-ID-04: the missed Pull session keeps its old binding; it is history now.
    on = {"date": clock.today.isoformat()}
    fallback = f"/api/v1/mobile/sessions/{missed_pull['id']}/prescription/fallback"
    for response in (
        await client.post(fallback, headers=DEVICE_HEADERS),
        await client.get(fallback, headers=DEVICE_HEADERS),
    ):
        error = expect(response, 422)["error"]
        assert error["code"] == "fallback_unavailable"
        assert error["details"] == {
            "session_id": missed_pull["id"],
            "reason": "session_not_current",
        }
    context = expect(
        await client.get(
            "/api/v1/mobile/context",
            params={"plan_run_id": run.run_id, **on},
            headers=DEVICE_HEADERS,
        )
    )
    offered = {item["session_id"] for item in context["alternatives"]}
    if context["expected_session"]:
        offered.add(context["expected_session"]["session_id"])
    assert missed_pull["id"] not in offered and offered
    start = await client.post(
        "/api/v1/mobile/workouts",
        headers=DEVICE_HEADERS,
        json={
            "workout_id": str(uuid4()),
            "session_id": missed_pull["id"],
            "prescription_version": "rx-none",
            "started_at": f"{clock.today.isoformat()}T17:00:00+00:00",
        },
    )
    assert expect(start, 409)["error"]["code"] == "not_next_track_exposure"


async def test_int_id_05_pwa_save_finds_the_slot_by_lineage(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    slugs: list[str],
) -> None:
    """C moves from position 2 to 0; ``slot:2`` would now name A (3 sets, not 4)."""
    c = slugs[2]
    run = await create_run(client, db, library["revision_id"], clock)
    tracks = await exercise_tracks(db, run.run_id)
    track = next(
        key
        for key, item in (await traces(client, run.run_id, tracks)).items()
        if exercise_of(item) == c
    )

    def reverse(draft: Draft) -> None:
        slots = workout(draft, "Push")["exercise_slots"]
        slots.reverse()
        renumber(slots)

    await edit_working_copy(client, run, reverse)
    revision = await apply_working_copy(db, run)
    following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
    session = following["target"]["session_id"]

    saved = expect(
        await client.put(
            f"{RUNS}/{run.run_id}/sessions/{session}/exercise-prescriptions/{track}",
            json={
                "based_on_exercise_performance_id": None,
                "sets": [{"ordinal": ordinal, "load_kg": 40.0} for ordinal in range(4)],
            },
        )
    )
    assert [item["load_kg"] for item in saved["next"]["prescription"]["sets"]] == [40.0] * 4
    rows = await one(
        db,
        """
        SELECT workout.source_plan_revision_id, slot_day.revision_id AS slot_revision_id,
               slot.lineage_key = track.plan_lineage_key AS same_lineage,
               variant.slot_id = slot.id AS variant_of_slot,
               exercise.prescribed_exercise_id = variant.exercise_id AS same_exercise
        FROM exec.exercise_unit_prescriptions AS exercise
        JOIN exec.workout_unit_prescriptions AS workout
          ON workout.id = exercise.workout_unit_prescription_id
        JOIN exec.exercise_unit_tracks AS track ON track.id = exercise.exercise_unit_track_id
        JOIN plans.exercise_slots AS slot ON slot.id = exercise.source_plan_exercise_slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS slot_day ON slot_day.id = unit.day_id
        JOIN plans.exercise_variants AS variant
          ON variant.id = exercise.source_plan_exercise_variant_id
        WHERE workout.workout_session_id = %s AND track.id = %s
        """,
        session,
        track,
    )
    assert rows == {
        "source_plan_revision_id": revision,
        "slot_revision_id": revision,
        "same_lineage": True,
        "variant_of_slot": True,
        "same_exercise": True,
    }


async def test_int_id_06_converted_run_transitions_per_exposure(
    client: httpx.AsyncClient,
    db: AsyncConnection,
) -> None:
    """A converted run whose sessions span two applied revisions (run 1 of the dumps)."""
    runs = await all_rows(
        db,
        """
        SELECT plan_run_id FROM exec.microcycles
        GROUP BY plan_run_id HAVING count(DISTINCT plan_revision_id) > 1
        ORDER BY plan_run_id
        """,
    )
    if not runs:
        pytest.skip("the dump has no run that spans two revisions")
    run_id = runs[0]["plan_run_id"]
    switch = await one(
        db,
        """
        SELECT mc.id, mc.ordinal, event.id AS event_id
        FROM exec.microcycles AS mc
        JOIN exec.microcycles AS previous
          ON previous.plan_run_id = mc.plan_run_id AND previous.ordinal = mc.ordinal - 1
        LEFT JOIN exec.plan_run_events AS event
          ON event.microcycle_id = mc.id AND event.event_type = 'plan_revision_changed'
        WHERE mc.plan_run_id = %s AND mc.plan_revision_id <> previous.plan_revision_id
        """,
        run_id,
    )
    expect(await client.get(f"{RUNS}/{run_id}/overview"))
    for track in await exercise_tracks(db, run_id):
        body = expect(await client.get(f"{RUNS}/{run_id}/exercise-traces/{track}"))
        assert [
            (item["before_microcycle_ordinal"], item["from_revision_no"], item["to_revision_no"])
            for item in body["revision_transitions"]
        ] == [(switch["ordinal"], 1, 2)], track
        assert body["revision_transitions"][0]["event_id"] == switch["event_id"]
        assert body["trace"]["continuity"]["revisions_spanned"] == [1, 2]
        assert body["trace"]["retired"] is False
    for item in expect(await client.get(f"{RUNS}/{run_id}/workout-traces"))["items"]:
        trace = expect(
            await client.get(f"{RUNS}/{run_id}/workout-traces/{item['workout_trace_id']}")
        )
        assert [
            (row["before_microcycle_ordinal"], row["from_revision_no"], row["to_revision_no"])
            for row in trace["revision_transitions"]
        ] == [(switch["ordinal"], 1, 2)]
    timeline = expect(await client.get(f"{RUNS}/{run_id}/microcycles"))
    assert [
        item["ordinal"] for item in timeline["microcycles"] if item["revision_changed_here"]
    ] == [switch["ordinal"]]


async def test_int_id_07_ordinals_are_current_positions(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    slugs: list[str],
) -> None:
    a, b, c, d, _ = slugs
    run = await create_run(client, db, library["revision_id"], clock)
    workouts = {
        item["workout_name"]: item["workout_trace_id"]
        for item in expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    }

    def move(draft: Draft) -> None:
        slots = workout(draft, "Push")["exercise_slots"]
        slots.reverse()
        renumber(slots)
        draft["days"][1], draft["days"][2] = draft["days"][2], draft["days"][1]  # Pull to day 1
        renumber(draft["days"])

    await edit_working_copy(client, run, move)
    await apply_working_copy(db, run)

    listing = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    assert [(item["workout_name"], item["day_ordinal"]) for item in listing] == [
        ("Push", 0),
        ("Pull", 1),
    ]
    queue = expect(await client.get(f"{RUNS}/{run.run_id}/analysis/queue"))
    assert [(item["workout_name"], item["day_ordinal"]) for item in queue["workouts"]] == [
        ("Push", 0),
        ("Pull", 1),
    ]
    assert [(item["name"], item["slot_ordinal"]) for item in queue["workouts"][0]["exercises"]] == [
        (name, ordinal) for ordinal, name in enumerate(await names(db, (c, b, a)))
    ]
    push = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces/{workouts['Push']}"))
    assert [item["slot_ordinal"] for item in push["columns"]] == [0, 1, 2]
    pull = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces/{workouts['Pull']}"))
    assert (pull["workout"]["day_ordinal"], pull["workout"]["retired"]) == (1, False)
    timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
    assert [item["workout_trace_id"] for item in timeline["day_columns"]] == [
        workouts["Push"],
        workouts["Pull"],
        None,
    ]


async def names(db: AsyncConnection, slugs: tuple[str, ...]) -> list[str]:
    rows = await all_rows(
        db, "SELECT slug, name FROM core.exercises WHERE slug = ANY(%s)", list(slugs)
    )
    by_slug = {row["slug"]: row["name"] for row in rows}
    return [by_slug[slug] for slug in slugs]
