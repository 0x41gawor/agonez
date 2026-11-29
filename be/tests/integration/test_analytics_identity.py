"""Exercise identity in defaults and analytics (T3.5; ``02`` §3.5, ``03`` §10).

T-INT-AN-01…08 of ``07``. Load defaults, load-series deltas and the analysis queue's last
summary never cross core exercise identity (D9); transitions, plan sets and the timeline
follow each session's bound revision. ``apply_working_copy`` of ``test_identity`` runs the
real Apply (T3.3), which also moves later microcycles to the new revision and writes the
change event.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from builders import (
    PlanSpec,
    SetSpec,
    SlotSpec,
    exercise_slugs,
    expect,
    finalize_session,
    make_library_plan,
    rest,
    training,
)
from conftest import FrozenClock
from psycopg import AsyncConnection
from test_identity import (
    Draft,
    apply_working_copy,
    edit_working_copy,
    exercise_tracks,
    renumber,
    workout,
)
from test_run_creation import RUNS, CreatedRun, all_rows, create_run, one

from agonez_api.modules.execution.run_plan import RunPlanService

MICROCYCLES = 4


@pytest.fixture
async def slugs(db: AsyncConnection) -> list[str]:
    return await exercise_slugs(db, 4)


@pytest.fixture
async def run(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    slugs: list[str],
) -> CreatedRun:
    """Four microcycles of Push (A 3 sets, B 2 sets) / rest / Pull (C 3 sets)."""
    a, b, c, _ = slugs
    library = await make_library_plan(
        client,
        PlanSpec(
            name="Analytics plan",
            days=(
                training("Push", SlotSpec(a), SlotSpec(b, sets=(SetSpec(),) * 2)),
                rest(),
                training("Pull", SlotSpec(c)),
            ),
        ),
    )
    return await create_run(client, db, library["revision_id"], clock, MICROCYCLES)


async def sessions(db: AsyncConnection, run_id: int, workout_name: str) -> list[dict[str, Any]]:
    """The workout's sessions, one per microcycle, in microcycle order."""
    return await all_rows(
        db,
        """
        SELECT session.id, session.scheduled_date, mc.ordinal AS microcycle_ordinal
        FROM exec.workout_sessions AS session
        JOIN exec.microcycles AS mc ON mc.id = session.microcycle_id
        JOIN exec.workout_unit_tracks AS track ON track.id = session.workout_unit_track_id
        WHERE session.plan_run_id = %s AND track.name = %s
        ORDER BY mc.ordinal
        """,
        run_id,
        workout_name,
    )


async def exercise_ids(db: AsyncConnection, slugs: list[str]) -> list[int]:
    return [
        (await one(db, "SELECT id FROM core.exercises WHERE slug = %s", slug))["id"]
        for slug in slugs
    ]


async def next_of(client: httpx.AsyncClient, run_id: int, track: int) -> dict[str, Any]:
    return expect(await client.get(f"{RUNS}/{run_id}/exercise-traces/{track}/next"))


async def save_loads(client: httpx.AsyncClient, run_id: int, track: int, load: float) -> None:
    """The analysis prescription of the track's next session: every set at ``load``."""
    following = await next_of(client, run_id, track)
    basis = following["basis"]
    expect(
        await client.put(
            f"{RUNS}/{run_id}/sessions/{following['target']['session_id']}"
            f"/exercise-prescriptions/{track}",
            json={
                "based_on_exercise_performance_id": (
                    basis["exercise_performance_id"] if basis else None
                ),
                "sets": [
                    {"ordinal": item["ordinal"], "load_kg": load} for item in following["plan_sets"]
                ],
            },
        )
    )


async def perform(
    client: httpx.AsyncClient,
    clock: FrozenClock,
    session: dict[str, Any],
    **kwargs: Any,
) -> None:
    clock.today = session["scheduled_date"]
    await finalize_session(client, session["id"], session["scheduled_date"], **kwargs)


async def series_of(
    client: httpx.AsyncClient, run_id: int, track: int, **params: str
) -> dict[str, Any]:
    body = expect(
        await client.get(
            f"{RUNS}/{run_id}/load-series", params={"exercise_trace_id": track, **params}
        )
    )
    (series,) = body["series"]
    return series


def summary(series: dict[str, Any]) -> tuple[Any, ...]:
    return (
        [(point["exercise_id"], point["value"]) for point in series["points"]],
        series["first_value"],
        series["latest_value"],
        series["delta_pct"],
    )


async def queue_rows(client: httpx.AsyncClient, run_id: int) -> dict[int, dict[str, Any]]:
    """The analysis queue's exercise rows by exercise track."""
    body = expect(await client.get(f"{RUNS}/{run_id}/analysis/queue"))
    return {
        item["exercise_trace_id"]: item
        for queued in body["workouts"]
        for item in queued["exercises"]
    }


def last_of(row: dict[str, Any]) -> tuple[Any, ...] | None:
    last = row["last_summary"]
    if last is None:
        return None
    return (
        last["microcycle_ordinal"],
        last["execution_mode"],
        last["top_load_kg"],
        len(last["reps"]),
    )


def replace_exercise(workout_name: str, position: int, slug: str, sets: int | None = None) -> Any:
    """Replace the exercise of a slot (same slot, so same track), optionally with fewer sets."""

    def change(draft: Draft) -> None:
        variant = workout(draft, workout_name)["exercise_slots"][position]["variants"][0]
        variant["exercise_slug"] = slug
        if sets is not None:
            del variant["sets"][sets:]
            renumber(variant["sets"])

    return change


async def change_microcycle(db: AsyncConnection, run: CreatedRun, applied: int) -> int:
    """The ordinal of the microcycle holding Apply's ``plan_revision_changed`` event."""
    event = await one(
        db,
        """
        SELECT mc.ordinal FROM exec.plan_run_events AS event
        JOIN exec.microcycles AS mc ON mc.id = event.microcycle_id
        WHERE event.plan_run_id = %s AND event.event_type = 'plan_revision_changed'
          AND event.to_plan_revision_id = %s
        """,
        run.run_id,
        applied,
    )
    return int(event["ordinal"])


async def test_int_an_01_a_replaced_exercise_has_no_load_defaults(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    replaced, kept, _ = (await exercise_tracks(db, run.run_id))[:3]
    push = await sessions(db, run.run_id, "Push")
    await save_loads(client, run.run_id, replaced, 40.0)
    await save_loads(client, run.run_id, kept, 30.0)
    await perform(client, clock, push[0])
    before = await next_of(client, run.run_id, replaced)
    assert before["defaults"]["from_previous_prescription"] == [40.0] * 3
    assert before["defaults"]["from_previous_performance"] == [40.0] * 3

    await edit_working_copy(client, run, replace_exercise("Push", 0, slugs[3]))
    await apply_working_copy(run_plan_service, run)

    after = await next_of(client, run.run_id, replaced)
    assert after["state"] == "editable"
    assert after["defaults"] == {
        "from_previous_prescription": [None] * 3,
        "from_previous_performance": [None] * 3,
        "from_seed_run": None,
    }
    # Readiness is per track and does not change: the old exposure stays the basis.
    assert after["basis"] == before["basis"]
    unchanged = await next_of(client, run.run_id, kept)
    assert unchanged["defaults"]["from_previous_prescription"] == [30.0] * 2
    assert unchanged["defaults"]["from_previous_performance"] == [30.0] * 2

    # The defaults return with the first exposure of the new exercise.
    await perform(client, clock, push[1], load_kg=22.5)
    following = await next_of(client, run.run_id, replaced)
    assert following["defaults"]["from_previous_prescription"] == [None] * 3
    assert following["defaults"]["from_previous_performance"] == [22.5] * 3


async def test_int_an_02_load_series_is_segmented_by_exercise(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    a, b, _, e = await exercise_ids(db, slugs)
    track, other = (await exercise_tracks(db, run.run_id))[:2]
    push = await sessions(db, run.run_id, "Push")
    for session, load in zip(push[:2], (40.0, 50.0), strict=True):
        await save_loads(client, run.run_id, track, load)
        await perform(client, clock, session)

    await edit_working_copy(client, run, replace_exercise("Push", 0, slugs[3]))
    await apply_working_copy(run_plan_service, run)

    # No exposure of the new exercise yet: the latest point's exercise is still the old one.
    assert summary(await series_of(client, run.run_id, track)) == (
        [(a, 40.0), (a, 50.0)],
        40.0,
        50.0,
        25.0,
    )
    await save_loads(client, run.run_id, track, 20.0)
    await perform(client, clock, push[2])
    assert summary(await series_of(client, run.run_id, track)) == (
        [(a, 40.0), (a, 50.0), (e, 20.0)],
        20.0,
        20.0,
        0.0,
    )
    await save_loads(client, run.run_id, track, 22.0)
    await perform(client, clock, push[3])

    series = await series_of(client, run.run_id, track)
    assert summary(series) == (
        [(a, 40.0), (a, 50.0), (e, 20.0), (e, 22.0)],
        20.0,
        22.0,
        10.0,
    )
    names = {
        row["id"]: row["name"]
        for row in await all_rows(
            db, "SELECT id, name FROM core.exercises WHERE id IN (%s, %s)", a, e
        )
    }
    assert [point["exercise_name"] for point in series["points"]] == [
        names[a],
        names[a],
        names[e],
        names[e],
    ]
    assert series["display_name"] == names[e]
    # Each segment is indexed to its own first exposure.
    assert summary(await series_of(client, run.run_id, track, normalize="first_exposure")) == (
        [(a, 100.0), (a, 125.0), (e, 100.0), (e, 110.0)],
        100.0,
        110.0,
        10.0,
    )
    body = expect(await client.get(f"{RUNS}/{run.run_id}/load-series"))
    (push_summary,) = [item for item in body["workout_summaries"] if item["workout_name"] == "Push"]
    kept = next(item for item in body["series"] if item["exercise_trace_id"] == other)
    assert {point["exercise_id"] for point in kept["points"]} == {b}
    assert push_summary["mean_delta_pct"] == round((10.0 + kept["delta_pct"]) / 2, 1)


async def test_int_an_03_past_exposures_keep_their_plan_and_next_shows_the_current_one(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    a, _, _, e = slugs
    track = (await exercise_tracks(db, run.run_id))[0]
    push = await sessions(db, run.run_id, "Push")
    await perform(client, clock, push[0])

    await edit_working_copy(client, run, replace_exercise("Push", 0, e, sets=2))
    await apply_working_copy(run_plan_service, run)

    body = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}"))
    (past,) = body["exposures"]
    assert past["prescription"]["exercise"]["slug"] == a
    assert len(past["prescription"]["sets"]) == 3
    assert body["trace"]["current_plan"]["exercise"]["slug"] == e
    assert len(body["trace"]["current_plan"]["sets"]) == 2
    assert len(body["next"]["plan_sets"]) == 2
    assert body["next"]["target"]["session_id"] == push[1]["id"]
    assert [
        (item["before_microcycle_ordinal"], item["from_revision_no"], item["to_revision_no"])
        for item in body["revision_transitions"]
    ] == [(push[1]["microcycle_ordinal"], 1, 2)]
    # Fewer sets also shorten the compared rep-range and RIR lists.
    assert body["revision_transitions"][0]["slot_changes"] == [
        "exercise",
        "set_count",
        "rep_range",
        "target_rir",
    ]


async def test_int_an_04_mid_microcycle_change_in_transitions_and_timeline(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    """Applied in microcycle 2 between its Push (done) and its Pull (pending)."""
    push = await sessions(db, run.run_id, "Push")
    pull = await sessions(db, run.run_id, "Pull")
    for session in (push[0], pull[0], push[1]):
        await perform(client, clock, session)
    clock.today = push[1]["scheduled_date"] + timedelta(days=1)

    def change(draft: Draft) -> None:
        replace_exercise("Pull", 0, slugs[3])(draft)
        draft["days"][1], draft["days"][2] = draft["days"][2], draft["days"][1]  # Pull to day 1
        renumber(draft["days"])

    await edit_working_copy(client, run, change)
    applied = await apply_working_copy(run_plan_service, run)
    here = await change_microcycle(db, run, applied)
    assert here == pull[1]["microcycle_ordinal"]

    workouts = {
        item["workout_name"]: item["workout_trace_id"]
        for item in expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    }
    # The first exposure on the new revision: this microcycle for Pull, the next one for Push.
    for name, first in (("Pull", here), ("Push", here + 1)):
        trace = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces/{workouts[name]}"))
        assert [
            (item["before_microcycle_ordinal"], item["from_revision_no"], item["to_revision_no"])
            for item in trace["revision_transitions"]
        ] == [(first, 1, 2)], name
        for column in trace["columns"]:
            exercise = expect(
                await client.get(
                    f"{RUNS}/{run.run_id}/exercise-traces/{column['exercise_trace_id']}"
                )
            )
            assert [
                item["before_microcycle_ordinal"] for item in exercise["revision_transitions"]
            ] == [first], name

    timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
    assert [item["workout_trace_id"] for item in timeline["day_columns"]] == [
        workouts["Push"],
        workouts["Pull"],
        None,
    ]
    assert [
        item["ordinal"] for item in timeline["microcycles"] if item["revision_changed_here"]
    ] == [here]
    # The microcycle in which the change happened still started on revision 1.
    assert [item["plan_revision_no"] for item in timeline["microcycles"]] == [1, 1, 2, 2]


async def test_int_an_05_attendance_is_unchanged_by_a_plan_change(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    push = await sessions(db, run.run_id, "Push")
    await perform(client, clock, push[0])
    clock.today = push[2]["scheduled_date"]  # microcycles 1 and 2 hold misses

    async def attendance() -> tuple[Any, Any]:
        overview = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))
        timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
        return overview["attendance"], [item["attendance"] for item in timeline["microcycles"]]

    before = await attendance()
    assert before[1][0]["completed"] == 1 and before[1][1]["missed"] == 2

    def change(draft: Draft) -> None:
        replace_exercise("Push", 0, slugs[3])(draft)
        pull = next(day for day in draft["days"] if day["workout_unit"] == workout(draft, "Pull"))
        pull["workout_unit"] = None  # its future sessions are removed

    await edit_working_copy(client, run, change)
    await apply_working_copy(run_plan_service, run)

    assert await attendance() == before


async def test_int_an_06_substitutions_stay_gaps_in_the_segment(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    a, _, _, e = await exercise_ids(db, slugs)
    track = (await exercise_tracks(db, run.run_id))[0]
    push = await sessions(db, run.run_id, "Push")
    await save_loads(client, run.run_id, track, 40.0)
    await perform(client, clock, push[0])
    await perform(client, clock, push[1], substitutes={0: e})

    # The substituted point has no value, belongs to the prescribed exercise and does not
    # change the delta. Its prescription is still a default; what was lifted is not.
    assert summary(await series_of(client, run.run_id, track)) == (
        [(a, 40.0), (a, None)],
        40.0,
        40.0,
        0.0,
    )
    following = await next_of(client, run.run_id, track)
    assert following["defaults"]["from_previous_prescription"] == [40.0] * 3
    assert following["defaults"]["from_previous_performance"] == [None] * 3

    await save_loads(client, run.run_id, track, 44.0)
    await perform(client, clock, push[2])
    assert summary(await series_of(client, run.run_id, track)) == (
        [(a, 40.0), (a, None), (a, 44.0)],
        40.0,
        44.0,
        10.0,
    )

    # A substituted latest point does not start a segment either.
    await perform(client, clock, push[3], substitutes={0: e})
    assert summary(await series_of(client, run.run_id, track))[1:] == (40.0, 44.0, 10.0)


async def test_int_an_06_a_substitute_adopted_by_the_plan_gives_no_defaults(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    e = (await exercise_ids(db, slugs))[3]
    track = (await exercise_tracks(db, run.run_id))[0]
    push = await sessions(db, run.run_id, "Push")
    await save_loads(client, run.run_id, track, 40.0)
    await perform(client, clock, push[0], substitutes={0: e})

    await edit_working_copy(client, run, replace_exercise("Push", 0, slugs[3]))
    await apply_working_copy(run_plan_service, run)

    defaults = (await next_of(client, run.run_id, track))["defaults"]
    assert defaults["from_previous_prescription"] == [None] * 3
    assert defaults["from_previous_performance"] == [None] * 3


@pytest.mark.parametrize("cancelled", ["Push", "Pull"])
async def test_int_an_07_a_retained_cancellation_does_not_hide_the_other_session(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run: CreatedRun,
    cancelled: str,
) -> None:
    """Either session may be the older row: the non-cancelled one is shown."""
    kept = "Pull" if cancelled == "Push" else "Push"
    first = {name: (await sessions(db, run.run_id, name))[0] for name in ("Push", "Pull")}
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}/sessions/{first[cancelled]['id']}",
            json={"status": "cancelled"},
        )
    )

    async def days() -> list[dict[str, Any]]:
        timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
        return timeline["microcycles"][0]["days"]

    alone = next(
        day["session"]
        for day in await days()
        if day["date"] == first[cancelled]["scheduled_date"].isoformat()
    )
    assert (alone["session_id"], alone["status"]) == (first[cancelled]["id"], "cancelled")

    # Apply re-dates a session onto the day of a retained cancellation (``03`` §5.1).
    await db.execute(
        "UPDATE exec.workout_sessions SET scheduled_date = %s WHERE id = %s",
        (first[cancelled]["scheduled_date"], first[kept]["id"]),
    )
    shared = next(
        day["session"]
        for day in await days()
        if day["date"] == first[cancelled]["scheduled_date"].isoformat()
    )
    assert (shared["session_id"], shared["status"]) == (first[kept]["id"], "scheduled")


async def test_int_an_08_the_queue_shows_no_summary_of_a_replaced_exercise(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    run: CreatedRun,
    slugs: list[str],
) -> None:
    a, _, _, e = await exercise_ids(db, slugs)
    names = {
        row["id"]: row["name"]
        for row in await all_rows(
            db, "SELECT id, name FROM core.exercises WHERE id IN (%s, %s)", a, e
        )
    }
    replaced, kept, _ = (await exercise_tracks(db, run.run_id))[:3]
    push = await sessions(db, run.run_id, "Push")
    first, second, third = (item["microcycle_ordinal"] for item in push[:3])
    await save_loads(client, run.run_id, replaced, 40.0)
    await save_loads(client, run.run_id, kept, 30.0)
    await perform(client, clock, push[0])
    before = await queue_rows(client, run.run_id)
    assert before[replaced]["name"] == names[a]
    assert last_of(before[replaced]) == (first, "as_prescribed", 40.0, 3)
    assert last_of(before[kept]) == (first, "as_prescribed", 30.0, 2)

    # The working copy alone changes nothing: the row still names the old exercise.
    await edit_working_copy(client, run, replace_exercise("Push", 0, slugs[3]))
    assert await queue_rows(client, run.run_id) == before
    await apply_working_copy(run_plan_service, run)

    after = await queue_rows(client, run.run_id)
    assert after[replaced]["name"] == names[e]
    assert after[replaced]["last_summary"] is None
    assert after[kept]["last_summary"] == before[kept]["last_summary"]

    # The new exercise's own summary appears with its first exposure.
    await save_loads(client, run.run_id, replaced, 20.0)
    await perform(client, clock, push[1])
    following = await queue_rows(client, run.run_id)
    assert following[replaced]["name"] == names[e]
    assert last_of(following[replaced]) == (second, "as_prescribed", 20.0, 3)

    # A substitution stays with its prescribed exercise, even if the substitute is the old one.
    await perform(client, clock, push[2], substitutes={0: a})
    substituted = (await queue_rows(client, run.run_id))[replaced]
    assert substituted["name"] == names[e]
    assert substituted["last_summary"] is not None
    assert (
        substituted["last_summary"]["microcycle_ordinal"],
        substituted["last_summary"]["execution_mode"],
    ) == (third, "substituted")
