"""Apply: sessions, tracks, validation (T3.3; ``03`` §2-§5, §7, §8, §12; ``04`` §1.3).

T-INT-AP-01…17 of ``07``. Apply has no route until T3.4, so the tests call
``RunPlanService.apply``; every other step (editing the working copy, mobile, the run reads)
goes through the HTTP API. Runs here have no saved analysis prescriptions: rebasing them is
T3.4, and Apply refuses them until then (``test_a_saved_analysis_prescription_waits_for_t3_4``).

The week plan: Push A (Mon), Pull A (Tue), rest, Legs (Thu), rest, Push B (Sat), rest; runs start
on the frozen Monday 2027-01-04, so microcycle ``k`` starts on 2027-01-04 + 7 (k - 1).
"""

from dataclasses import dataclass
from datetime import date, timedelta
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
    finalize_session,
    make_library_plan,
    rest,
    snapshot_tables,
    table_names,
    training,
)
from conftest import FrozenClock
from plan_trees import read_tree
from psycopg import AsyncConnection
from test_identity import Draft, edit_working_copy, new_slot, renumber, workout
from test_run_creation import (
    RUNS,
    CreatedRun,
    all_rows,
    create_run,
    fingerprint,
    one,
    plan_snapshot,
    run_snapshot,
)

from agonez_api.modules.execution.errors import ExecutionAPIError
from agonez_api.modules.execution.run_plan import RunPlanService
from agonez_api.modules.execution.run_plan_schemas import RunPlanApply, RunPlanApplyResult
from agonez_api.modules.plans.executability import APPLY_LEAD

DEVICE_HEADERS = {"X-Agonez-Device-Id": str(DEVICE_ID)}
Row = dict[str, Any]


@pytest.fixture
async def slugs(db: AsyncConnection) -> list[str]:
    return await exercise_slugs(db, 8)


@pytest.fixture
async def week(client: httpx.AsyncClient, slugs: list[str]) -> dict[str, Any]:
    bench, fly, row, squat, press, pec_deck, *_ = slugs
    return await make_library_plan(
        client,
        PlanSpec(
            name="Week plan",
            days=(
                training("Push A", SlotSpec(bench), SlotSpec(fly, sets=(SetSpec(),) * 2)),
                training("Pull A", SlotSpec(row)),
                rest(),
                training("Legs", SlotSpec(squat)),
                rest(),
                training("Push B", SlotSpec(press), SlotSpec(pec_deck)),
                rest(),
            ),
        ),
    )


# --- Helpers --------------------------------------------------------------------------------


async def apply(
    service: RunPlanService,
    run: CreatedRun,
    *,
    note: str | None = None,
    dry_run: bool = False,
    **overrides: int,
) -> RunPlanApplyResult:
    """Apply the working copy with the versions the run-plan state shows."""
    state = await service.get_state(run.run_id)
    fields: dict[str, Any] = {
        "draft_lock_version": state.draft.lock_version,
        "expected_applied_revision_id": state.current_revision.plan_revision_id,
        "note": note,
        "dry_run": dry_run,
        **overrides,
    }
    return await service.apply(run.run_id, RunPlanApply(**fields))


async def refused(
    service: RunPlanService, run_id: int, payload: RunPlanApply, status: int, code: str
) -> ExecutionAPIError:
    with pytest.raises(ExecutionAPIError) as raised:
        await service.apply(run_id, payload)
    assert (raised.value.status_code, raised.value.code) == (status, code), raised.value.details
    return raised.value


async def sessions_of(db: AsyncConnection, run_id: int) -> dict[tuple[str, int], Row]:
    """The run's sessions by (workout track name, microcycle ordinal)."""
    rows = await all_rows(
        db,
        """
        SELECT session.id, session.status::text AS status, session.scheduled_date,
               session.source_plan_day_id, session.source_plan_workout_unit_id,
               session.workout_unit_track_id AS track_id, track.name AS workout,
               mc.ordinal AS microcycle, day.revision_id,
               unit.day_id = day.id AND unit.lineage_key = track.plan_lineage_key AS by_lineage
        FROM exec.workout_sessions AS session
        JOIN exec.workout_unit_tracks AS track ON track.id = session.workout_unit_track_id
        JOIN exec.microcycles AS mc ON mc.id = session.microcycle_id
        JOIN plans.day_prescriptions AS day ON day.id = session.source_plan_day_id
        JOIN plans.workout_unit_prescriptions AS unit
          ON unit.id = session.source_plan_workout_unit_id
        WHERE session.plan_run_id = %s
        ORDER BY session.id
        """,
        run_id,
    )
    return {(row["workout"], row["microcycle"]): row for row in rows}


async def workout_tracks(db: AsyncConnection, run_id: int) -> dict[str, int]:
    rows = await all_rows(
        db, "SELECT id, name FROM exec.workout_unit_tracks WHERE plan_run_id = %s", run_id
    )
    return {row["name"]: row["id"] for row in rows}


async def exercise_track(db: AsyncConnection, run: CreatedRun, workout_name: str, slug: str) -> int:
    """The exercise track of ``slug`` in ``workout_name``, as created from revision 1."""
    row = await one(
        db,
        """
        SELECT exercise_track.id
        FROM exec.exercise_unit_tracks AS exercise_track
        JOIN exec.workout_unit_tracks AS workout_track
          ON workout_track.id = exercise_track.workout_unit_track_id
        JOIN plans.exercise_slots AS slot ON slot.lineage_key = exercise_track.plan_lineage_key
        JOIN plans.workout_unit_prescriptions AS unit
          ON unit.id = slot.workout_unit_id AND unit.lineage_key = workout_track.plan_lineage_key
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        JOIN plans.exercise_variants AS variant
          ON variant.slot_id = slot.id AND variant.variant_type = 'DEFAULT'
        JOIN core.exercises AS exercise ON exercise.id = variant.exercise_id
        WHERE exercise_track.plan_run_id = %s AND workout_track.name = %s
          AND exercise.slug = %s AND day.revision_id = %s
        """,
        run.run_id,
        workout_name,
        slug,
        run.released_id,
    )
    return int(row["id"])


async def reconcile(
    client: httpx.AsyncClient, clock: FrozenClock, run: CreatedRun, on: date
) -> None:
    """Move the clock; the overview applies the date-owned transitions (missed sessions)."""
    clock.today = on
    expect(await client.get(f"{RUNS}/{run.run_id}/overview"))


async def perform(
    client: httpx.AsyncClient, clock: FrozenClock, run: CreatedRun, session: Row
) -> None:
    """Complete a session through the mobile API on its scheduled date."""
    await reconcile(client, clock, run, session["scheduled_date"])
    await finalize_session(client, session["id"], session["scheduled_date"])


async def prepare(client: httpx.AsyncClient, session_id: int) -> Row:
    return expect(
        await client.post(
            f"/api/v1/mobile/sessions/{session_id}/prescription/fallback", headers=DEVICE_HEADERS
        )
    )


async def start(client: httpx.AsyncClient, session_id: int, on: date) -> httpx.Response:
    prescription = await prepare(client, session_id)
    return await client.post(
        "/api/v1/mobile/workouts",
        headers=DEVICE_HEADERS,
        json={
            "workout_id": str(uuid4()),
            "session_id": session_id,
            "prescription_version": prescription["prescription_version"],
            "started_at": f"{on.isoformat()}T17:00:00+00:00",
            "allow_missing_loads": True,
        },
    )


async def set_status(
    client: httpx.AsyncClient, run: CreatedRun, session: Row, status: str
) -> httpx.Response:
    return await client.patch(
        f"{RUNS}/{run.run_id}/sessions/{session['id']}", json={"status": status}
    )


def slugs_of(prescription: Row) -> list[str]:
    return [item["exercise"]["slug"] for item in prescription["exercises"]]


async def session_snapshot(db: AsyncConnection, session_ids: list[int]) -> dict[str, str]:
    """Every row of these sessions: the session, its prescriptions and its performance."""
    workouts = "SELECT id FROM exec.workout_unit_prescriptions WHERE workout_session_id = ANY(%s)"
    exercises = (
        f"SELECT id FROM exec.exercise_unit_prescriptions "
        f"WHERE workout_unit_prescription_id IN ({workouts})"
    )
    performances = (
        f"SELECT id FROM exec.workout_unit_performances "
        f"WHERE workout_unit_prescription_id IN ({workouts})"
    )
    exercise_performances = (
        f"SELECT id FROM exec.exercise_unit_performances "
        f"WHERE workout_unit_performance_id IN ({performances})"
    )
    ids = (session_ids,)
    where = {
        "exec.workout_sessions": ("row_.id = ANY(%s)", ids),
        "exec.workout_unit_prescriptions": ("row_.workout_session_id = ANY(%s)", ids),
        "exec.exercise_unit_prescriptions": (
            f"row_.workout_unit_prescription_id IN ({workouts})",
            ids,
        ),
        "exec.set_prescriptions": (f"row_.exercise_unit_prescription_id IN ({exercises})", ids),
        "exec.workout_unit_performances": (
            f"row_.workout_unit_prescription_id IN ({workouts})",
            ids,
        ),
        "exec.exercise_unit_performances": (
            f"row_.workout_unit_performance_id IN ({performances})",
            ids,
        ),
        "exec.set_performances": (
            f"row_.exercise_unit_performance_id IN ({exercise_performances})",
            ids,
        ),
    }
    return await snapshot_tables(db, where, where=where)


@dataclass(frozen=True)
class Before:
    """The run just before an Apply (after the date-owned transitions)."""

    sessions: dict[int, Row]
    microcycles: dict[int, Row]
    draft: Row
    current_revision_id: int
    events: int


async def capture(client: httpx.AsyncClient, db: AsyncConnection, run: CreatedRun) -> Before:
    expect(await client.get(f"{RUNS}/{run.run_id}/overview"))
    sessions = {row["id"]: row for row in (await sessions_of(db, run.run_id)).values()}
    microcycles = {
        row["id"]: row
        for row in await all_rows(
            db,
            "SELECT id, starts_on, plan_revision_id FROM exec.microcycles WHERE plan_run_id = %s",
            run.run_id,
        )
    }
    draft = await one(
        db,
        """
        SELECT id, revision_no, lock_version FROM plans.plan_revisions
        WHERE plan_id = %s AND status = 'DRAFT'
        """,
        run.plan_id,
    )
    current = await one(
        db,
        """
        SELECT id FROM plans.plan_revisions WHERE plan_id = %s AND status = 'RELEASED'
        ORDER BY revision_no DESC LIMIT 1
        """,
        run.plan_id,
    )
    events = await one(
        db,
        """
        SELECT count(*) AS n FROM exec.plan_run_events
        WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
        """,
        run.run_id,
    )
    return Before(sessions, microcycles, draft, current["id"], events["n"])


async def check_invariants(
    db: AsyncConnection, run: CreatedRun, before: Before, result: RunPlanApplyResult
) -> None:
    """Post-Apply invariants 1, 2a, 4, 5, 6 and 7 of ``03`` §12."""
    new = result.applied_revision.plan_revision_id
    today = result.effective_on
    assert new is not None and not result.dry_run
    # 1. Scheduled sessions are always pending: each is bound to the new revision by lineage.
    stray = await all_rows(
        db,
        """
        SELECT session.id FROM exec.workout_sessions AS session
        JOIN exec.workout_unit_tracks AS track ON track.id = session.workout_unit_track_id
        JOIN plans.workout_unit_prescriptions AS unit
          ON unit.id = session.source_plan_workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = session.source_plan_day_id
        WHERE session.plan_run_id = %s AND session.status = 'scheduled'
          AND NOT (day.revision_id = %s AND unit.day_id = day.id
                   AND unit.lineage_key = track.plan_lineage_key)
        """,
        run.run_id,
        new,
    )
    assert stray == []
    # 2a. No cancellation deleted, re-dated or changed; only scheduled sessions from today on
    # are deleted. 5. No new session in the past.
    after = {row["id"]: row for row in (await sessions_of(db, run.run_id)).values()}
    for session_id, row in before.sessions.items():
        if row["status"] == "cancelled":
            kept = after[session_id]
            assert (kept["status"], kept["scheduled_date"]) == ("cancelled", row["scheduled_date"])
    for session_id in set(before.sessions) - set(after):
        gone = before.sessions[session_id]
        assert gone["status"] == "scheduled" and gone["scheduled_date"] >= today
    assert all(
        row["scheduled_date"] >= today for key, row in after.items() if key not in before.sessions
    )
    # 4. Every unit and slot of the new revision has exactly one track.
    untracked = await all_rows(
        db,
        """
        SELECT unit.id AS unit_id, slot.id AS slot_id,
               (SELECT count(*) FROM exec.workout_unit_tracks AS track
                WHERE track.plan_run_id = %s
                  AND track.plan_lineage_key = unit.lineage_key) AS workout_tracks,
               (SELECT count(*) FROM exec.exercise_unit_tracks AS exercise_track
                JOIN exec.workout_unit_tracks AS track
                  ON track.id = exercise_track.workout_unit_track_id
                WHERE track.plan_run_id = %s AND track.plan_lineage_key = unit.lineage_key
                  AND exercise_track.plan_lineage_key = slot.lineage_key) AS exercise_tracks
        FROM plans.workout_unit_prescriptions AS unit
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        JOIN plans.exercise_slots AS slot ON slot.workout_unit_id = unit.id
        WHERE day.revision_id = %s
        """,
        run.run_id,
        run.run_id,
        new,
    )
    assert untracked and all(
        (row["workout_tracks"], row["exercise_tracks"]) == (1, 1) for row in untracked
    ), untracked
    # 6. Only microcycles that start after today move to the new revision.
    for row in await all_rows(
        db,
        "SELECT id, starts_on, plan_revision_id FROM exec.microcycles WHERE plan_run_id = %s",
        run.run_id,
    ):
        expected = (
            new if row["starts_on"] > today else before.microcycles[row["id"]]["plan_revision_id"]
        )
        assert row["plan_revision_id"] == expected, row
    # 7. Exactly one new event; the draft is renumbered and its lock moved on.
    events = await all_rows(
        db,
        """
        SELECT from_plan_revision_id, to_plan_revision_id, metadata FROM exec.plan_run_events
        WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
        ORDER BY id
        """,
        run.run_id,
    )
    assert len(events) == before.events + 1
    assert (events[-1]["from_plan_revision_id"], events[-1]["to_plan_revision_id"]) == (
        before.current_revision_id,
        new,
    )
    impact = result.impact
    assert impact is not None
    assert events[-1]["metadata"]["impact"] == {
        "sessions_rebound": impact.sessions.rebound,
        "sessions_added": impact.sessions.added,
        "sessions_removed": impact.sessions.removed,
        "sessions_retained": impact.sessions.retained,
        "exercises_added": len(impact.exercises.added),
        "exercises_retired": len(impact.exercises.retired),
        "analysis_rebased": impact.prescriptions.analysis_rebased,
        "analysis_discarded": len(impact.prescriptions.analysis_discarded),
    }
    draft = await one(
        db,
        "SELECT id, revision_no, lock_version, based_on_revision_id, status::text AS status "
        "FROM plans.plan_revisions WHERE id = %s",
        before.draft["id"],
    )
    assert draft == {
        "id": before.draft["id"],
        "revision_no": result.applied_revision.revision_no + 1,
        "lock_version": before.draft["lock_version"] + 1,
        "based_on_revision_id": new,
        "status": "DRAFT",
    }


def change_reps(workout_name: str, position: int, low: int, high: int) -> Any:
    def change(draft: Draft) -> None:
        variant = workout(draft, workout_name)["exercise_slots"][position]["variants"][0]
        for item in variant["sets"]:
            item["reps"] = {**item["reps"], "min": low, "max": high}

    return change


def move_day(source: int, target: int) -> Any:
    """Swap two days, e.g. a workout with the rest day it moves to."""

    def change(draft: Draft) -> None:
        days = draft["days"]
        days[source], days[target] = days[target], days[source]
        renumber(days)

    return change


def remove_workout(workout_name: str) -> Any:
    def change(draft: Draft) -> None:
        day = next(
            day for day in draft["days"] if day["workout_unit"] == workout(draft, workout_name)
        )
        day["workout_unit"] = None

    return change


def set_count(workout_name: str, position: int, count: int) -> Any:
    def change(draft: Draft) -> None:
        sets = workout(draft, workout_name)["exercise_slots"][position]["variants"][0]["sets"]
        while len(sets) < count:
            sets.append({**sets[-1], "id": None})
        del sets[count:]
        renumber(sets)

    return change


def replace_exercise(workout_name: str, position: int, slug: str) -> Any:
    def change(draft: Draft) -> None:
        workout(draft, workout_name)["exercise_slots"][position]["variants"][0]["exercise_slug"] = (
            slug
        )

    return change


def combine(*changes: Any) -> Any:
    def change(draft: Draft) -> None:
        for item in changes:
            item(draft)

    return change


WEEK_SESSIONS = (("Push A", 0), ("Pull A", 1), ("Legs", 3), ("Push B", 5))


# --- T-INT-AP-01 / 16: what an Apply may touch ------------------------------------------------


async def test_int_ap_01_16_a_content_edit_rebinds_only_pending_sessions(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    s = await sessions_of(db, run.run_id)
    expect(await set_status(client, run, s["Pull A", 1], "cancelled"))  # past at the Apply
    await perform(client, clock, run, s["Push B", 1])
    await perform(client, clock, run, s["Push A", 2])  # Push A 1 is missed before it
    await reconcile(client, clock, run, s["Legs", 2]["scheduled_date"])  # Wed 14
    expect(await start(client, s["Legs", 2]["id"], clock.today), 201)  # Legs 1 is missed before
    expect(await set_status(client, run, s["Push B", 3], "cancelled"))  # a future cancellation
    executed = [("Push B", 1), ("Push A", 2), ("Legs", 2)]
    settled = [("Push A", 1), ("Pull A", 1), ("Legs", 1)]
    pending = [
        ("Pull A", 2),
        ("Push B", 2),
        ("Push A", 3),
        ("Pull A", 3),
        ("Legs", 3),
        ("Push B", 3),
    ]
    untouched_ids = [s[key]["id"] for key in executed + settled]
    untouched = await session_snapshot(db, untouched_ids)
    await edit_working_copy(client, run, change_reps("Push A", 0, 8, 12))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run, note="More reps on the bench")

    assert result.impact is not None
    assert result.impact.sessions.model_dump() == {
        "rebound": 6,
        "redated": 0,
        "added": 0,
        "removed": 0,
        "retained": 0,
        "redate_skipped": 0,
        "deferred_to_next_microcycle": 0,
        "untouched_executed": 3,
    }
    assert result.impact.in_progress_session is not None
    assert result.impact.in_progress_session.model_dump() == {
        "session_id": s["Legs", 2]["id"],
        "workout_name": "Legs",
        "keeps_revision_no": 1,
    }
    assert result.impact.workouts.model_dump() == {"added": [], "retired": []}
    assert result.impact.exercises.model_dump() == {"added": [], "retired": []}
    assert result.impact.prescriptions.fallback_cleared == 0
    new = result.applied_revision.plan_revision_id
    after = await sessions_of(db, run.run_id)
    for key in pending:
        assert (after[key]["revision_id"], after[key]["by_lineage"]) == (new, True), key
        kept = before.sessions[s[key]["id"]]
        assert (after[key]["status"], after[key]["scheduled_date"]) == (
            kept["status"],
            kept["scheduled_date"],
        ), key
    assert [before.sessions[s[key]["id"]]["status"] for key in (("Pull A", 2), ("Push B", 3))] == [
        "missed",
        "cancelled",
    ]
    for key in executed + settled:
        assert after[key]["revision_id"] == run.released_id, key
    assert await session_snapshot(db, untouched_ids) == untouched
    await check_invariants(db, run, before, result)

    # The rebound sessions execute the new revision; the recoverable miss can be caught up.
    sets = (await prepare(client, s["Push A", 3]["id"]))["exercises"][0]["sets"]
    assert {(item["rep_min"], item["rep_max"]) for item in sets} == {(8, 12)}
    expect(
        await client.post(
            f"/api/v1/mobile/sessions/{s['Pull A', 2]['id']}/prescription/fallback",
            headers=DEVICE_HEADERS,
        )
    )
    # The settled miss stays history.
    refusal = await client.post(
        f"/api/v1/mobile/sessions/{s['Push A', 1]['id']}/prescription/fallback",
        headers=DEVICE_HEADERS,
    )
    assert expect(refusal, 422)["error"]["details"]["reason"] == "session_not_current"


# --- T-INT-AP-02 / 03: sets ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("position", "count"),
    [pytest.param(1, 3, id="ap_02_add_a_set"), pytest.param(0, 2, id="ap_03_remove_a_set")],
)
async def test_int_ap_02_03_set_changes_reach_pending_sessions_only(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
    position: int,
    count: int,
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    await perform(client, clock, run, s["Push A", 1])
    completed = await session_snapshot(db, [s["Push A", 1]["id"]])
    released = await read_tree(db, run.released_id)
    track = await exercise_track(db, run, "Push A", slugs[position])
    await edit_working_copy(client, run, set_count("Push A", position, count))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
    assert following["target"]["session_id"] == s["Push A", 2]["id"]
    assert len(following["plan_sets"]) == count
    prescription = await prepare(client, s["Push A", 2]["id"])
    exercise = next(
        item for item in prescription["exercises"] if item["exercise_track_id"] == track
    )
    assert len(exercise["sets"]) == count
    # History and the old revision's rows stay as they were (RESTRICT is never needed).
    assert await session_snapshot(db, [s["Push A", 1]["id"]]) == completed
    assert await read_tree(db, run.released_id) == released
    await check_invariants(db, run, before, result)


# --- T-INT-AP-04 … 07: exercises --------------------------------------------------------------


async def test_int_ap_04_a_replaced_exercise_keeps_its_track(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    pec_deck, cable_fly = slugs[5], slugs[6]
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    track = await exercise_track(db, run, "Push B", pec_deck)
    await edit_working_copy(client, run, replace_exercise("Push B", 1, cable_fly))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    assert result.impact.exercises.model_dump() == {"added": [], "retired": []}
    prescription = await prepare(client, s["Push B", 1]["id"])
    replaced = next(
        item for item in prescription["exercises"] if item["exercise_track_id"] == track
    )
    assert replaced["exercise"]["slug"] == cable_fly
    notes = await all_rows(
        db,
        """
        SELECT exercise.slug FROM exec.exercise_setup_notes AS note
        JOIN core.exercises AS exercise ON exercise.id = note.exercise_id
        WHERE note.exercise_unit_track_id = %s ORDER BY exercise.slug
        """,
        track,
    )
    assert {row["slug"] for row in notes} == {pec_deck, cable_fly}
    await check_invariants(db, run, before, result)


async def test_int_ap_05_an_added_exercise_gets_a_track_and_a_setup_note(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    extra = slugs[7]
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    tracks = await workout_tracks(db, run.run_id)
    existing = {
        row["id"]
        for row in await all_rows(
            db, "SELECT id FROM exec.exercise_unit_tracks WHERE plan_run_id = %s", run.run_id
        )
    }

    def add(draft: Draft) -> None:
        slots = workout(draft, "Pull A")["exercise_slots"]
        slots.append(new_slot(slots[0], extra))
        renumber(slots)

    await edit_working_copy(client, run, add)
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    added = await all_rows(
        db,
        """
        SELECT id, workout_unit_track_id, name, logical_key, plan_lineage_key::text AS lineage
        FROM exec.exercise_unit_tracks WHERE plan_run_id = %s AND id <> ALL(%s)
        """,
        run.run_id,
        list(existing),
    )
    assert len(added) == 1
    (track,) = added
    assert track["workout_unit_track_id"] == tracks["Pull A"]
    assert track["logical_key"] == track["lineage"]  # an Apply labels it with its lineage
    name = (await one(db, "SELECT name FROM core.exercises WHERE slug = %s", extra))["name"]
    assert result.impact is not None
    assert [item.model_dump() for item in result.impact.exercises.added] == [
        {
            "exercise_trace_id": track["id"],
            "workout_trace_id": tracks["Pull A"],
            "workout_name": "Pull A",
            "name": name,
        }
    ]
    note = await one(
        db,
        """
        SELECT count(*) AS n FROM exec.exercise_setup_notes AS note
        JOIN core.exercises AS exercise ON exercise.id = note.exercise_id
        WHERE note.exercise_unit_track_id = %s AND exercise.slug = %s
        """,
        track["id"],
        extra,
    )
    assert note == {"n": 1}
    for microcycle in (1, 2):
        prescription = await prepare(client, s["Pull A", microcycle]["id"])
        assert prescription["exercises"][-1]["exercise_track_id"] == track["id"]
        assert slugs_of(prescription)[-1] == extra
    await check_invariants(db, run, before, result)


async def test_int_ap_06_a_removed_exercise_is_retired_and_keeps_its_history(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    fly = slugs[1]
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    tracks = await workout_tracks(db, run.run_id)
    await perform(client, clock, run, s["Push A", 1])
    track = await exercise_track(db, run, "Push A", fly)
    trace_before = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}"))

    def remove(draft: Draft) -> None:
        slots = workout(draft, "Push A")["exercise_slots"]
        del slots[1]
        renumber(slots)

    await edit_working_copy(client, run, remove)
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    assert [item.model_dump() for item in result.impact.exercises.retired] == [
        {
            "exercise_trace_id": track,
            "workout_trace_id": tracks["Push A"],
            "workout_name": "Push A",
            "name": trace_before["trace"]["display_name"],
        }
    ]
    trace = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}"))
    assert trace["trace"]["retired"] is True
    assert trace["exposures"] == trace_before["exposures"] and len(trace["exposures"]) == 1
    assert (
        expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))["state"]
        == "none"
    )
    assert slugs_of(await prepare(client, s["Push A", 2]["id"])) == [slugs[0]]
    await check_invariants(db, run, before, result)


async def test_int_ap_07_reordered_exercises_keep_their_tracks(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    bench, fly = slugs[:2]
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    tracks = {slug: await exercise_track(db, run, "Push A", slug) for slug in (bench, fly)}
    count = await one(
        db, "SELECT count(*) AS n FROM exec.exercise_unit_tracks WHERE plan_run_id = %s", run.run_id
    )

    def reverse(draft: Draft) -> None:
        slots = workout(draft, "Push A")["exercise_slots"]
        slots.reverse()
        renumber(slots)

    await edit_working_copy(client, run, reverse)
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert (
        await one(
            db,
            "SELECT count(*) AS n FROM exec.exercise_unit_tracks WHERE plan_run_id = %s",
            run.run_id,
        )
        == count
    )
    assert result.impact is not None and result.impact.exercises.model_dump() == {
        "added": [],
        "retired": [],
    }
    prescription = await prepare(client, s["Push A", 2]["id"])
    assert [
        (item["ordinal"], item["exercise_track_id"], item["exercise"]["slug"])
        for item in prescription["exercises"]
    ] == [
        (0, tracks[fly], fly),
        (1, tracks[bench], bench),
    ]
    await check_invariants(db, run, before, result)


# --- T-INT-AP-08 … 10: workouts ---------------------------------------------------------------


def arms(slug: str) -> Any:
    """The rest day of position 2 (Wednesday) becomes the workout "Arms"."""

    def change(draft: Draft) -> None:
        donor = workout(draft, "Pull A")
        unit = {
            **{key: value for key, value in donor.items() if key != "lineage_key"},
            "id": None,
            "name": "Arms",
            "exercise_slots": [new_slot(donor["exercise_slots"][0], slug)],
        }
        unit["exercise_slots"][0]["ordinal"] = 0
        draft["days"][2]["workout_unit"] = unit

    return change


async def test_int_ap_08_an_added_workout_gets_sessions_from_today_on(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    await reconcile(client, clock, run, date(2027, 1, 7))  # Thursday: this Wednesday is past
    await edit_working_copy(client, run, arms(slugs[7]))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    tracks = await workout_tracks(db, run.run_id)
    assert result.impact is not None
    assert [item.model_dump() for item in result.impact.workouts.added] == [
        {"workout_trace_id": tracks["Arms"], "name": "Arms"}
    ]
    assert result.impact.exercises.added == []  # reported with its workout
    assert (result.impact.sessions.added, result.impact.sessions.deferred_to_next_microcycle) == (
        2,
        0,
    )
    after = await sessions_of(db, run.run_id)
    assert [
        (key[1], row["scheduled_date"], row["status"])
        for key, row in after.items()
        if key[0] == "Arms"
    ] == [
        (2, date(2027, 1, 13), "scheduled"),
        (3, date(2027, 1, 20), "scheduled"),
    ]
    exercise_tracks = await all_rows(
        db,
        "SELECT id FROM exec.exercise_unit_tracks WHERE workout_unit_track_id = %s",
        tracks["Arms"],
    )
    assert len(exercise_tracks) == 1
    assert slugs_of(await prepare(client, after["Arms", 2]["id"])) == [slugs[7]]
    await check_invariants(db, run, before, result)


async def test_int_ap_08_a_new_workout_on_a_taken_day_starts_next_microcycle(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """Legs moves Thu -> Fri and Arms takes Thursday, on Tuesday of microcycle 1: this week's
    Legs keeps Thursday, so this week's Arms is deferred (``03`` §5.3)."""
    run = await create_run(client, db, week["revision_id"], clock, 3)
    await reconcile(client, clock, run, date(2027, 1, 5))

    def change(draft: Draft) -> None:
        move_day(3, 4)(draft)
        donor = workout(draft, "Pull A")
        draft["days"][3]["workout_unit"] = {
            **{key: value for key, value in donor.items() if key != "lineage_key"},
            "id": None,
            "name": "Arms",
            "exercise_slots": [{**new_slot(donor["exercise_slots"][0], slugs[7]), "ordinal": 0}],
        }

    await edit_working_copy(client, run, change)
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    sessions = result.impact.sessions
    assert (sessions.added, sessions.deferred_to_next_microcycle, sessions.redated) == (2, 1, 2)
    after = await sessions_of(db, run.run_id)
    assert after["Legs", 1]["scheduled_date"] == date(2027, 1, 7)
    assert [after["Legs", ordinal]["scheduled_date"] for ordinal in (2, 3)] == [
        date(2027, 1, 15),
        date(2027, 1, 22),
    ]
    assert ("Arms", 1) not in after
    assert [after["Arms", ordinal]["scheduled_date"] for ordinal in (2, 3)] == [
        date(2027, 1, 14),
        date(2027, 1, 21),
    ]
    await check_invariants(db, run, before, result)


async def test_int_ap_09_17b_a_removed_workout_keeps_its_history(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 4)
    s = await sessions_of(db, run.run_id)
    tracks = await workout_tracks(db, run.run_id)
    await perform(client, clock, run, s["Pull A", 1])  # Tue 5, completed
    expect(await set_status(client, run, s["Pull A", 3], "cancelled"))  # Tue 19, future
    await reconcile(
        client, clock, run, date(2027, 1, 13)
    )  # Pull A 2 (Tue 12) is a recoverable miss
    kept = [("Pull A", 1), ("Pull A", 2), ("Pull A", 3)]
    history = await session_snapshot(db, [s[key]["id"] for key in kept])
    await edit_working_copy(client, run, remove_workout("Pull A"))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    assert (result.impact.sessions.removed, result.impact.sessions.retained) == (1, 2)
    assert [item.model_dump() for item in result.impact.workouts.retired] == [
        {
            "workout_trace_id": tracks["Pull A"],
            "name": "Pull A",
            "sessions_removed": 1,
            "sessions_retained": 2,
        }
    ]
    assert result.impact.exercises.retired == []  # reported with its workout
    after = await sessions_of(db, run.run_id)
    assert ("Pull A", 4) not in after
    assert await session_snapshot(db, [s[key]["id"] for key in kept]) == history
    assert [(after[key]["status"], after[key]["revision_id"]) for key in kept] == [
        ("completed", run.released_id),
        ("missed", run.released_id),
        ("cancelled", run.released_id),
    ]
    await check_invariants(db, run, before, result)

    # T-INT-AP-17 (b): the cancellation cannot be undone, the miss cannot be caught up.
    refusal = expect(await set_status(client, run, s["Pull A", 3], "scheduled"), 409)["error"]
    assert (refusal["code"], refusal["details"]) == (
        "session_workout_removed",
        {"session_id": s["Pull A", 3]["id"]},
    )
    assert (await sessions_of(db, run.run_id))["Pull A", 3]["status"] == "cancelled"
    missed = await client.post(
        f"/api/v1/mobile/sessions/{s['Pull A', 2]['id']}/prescription/fallback",
        headers=DEVICE_HEADERS,
    )
    assert expect(missed, 422)["error"]["details"]["reason"] == "session_not_current"
    traces = expect(await client.get(f"{RUNS}/{run.run_id}/workout-traces"))["items"]
    assert [(item["workout_name"], item["retired"]) for item in traces][-1] == ("Pull A", True)


async def test_int_ap_10_a_moved_workout_changes_day_from_the_next_microcycle(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    """v1 limitation: day changes take effect from the next microcycle."""
    run = await create_run(client, db, week["revision_id"], clock, 4)
    s = await sessions_of(db, run.run_id)
    expect(await set_status(client, run, s["Legs", 3], "cancelled"))  # Thu 21
    await reconcile(client, clock, run, date(2027, 1, 12))  # Tue of microcycle 2
    await edit_working_copy(client, run, move_day(3, 4))  # Legs: Thursday -> Friday
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    assert result.impact is not None
    # Nothing was performed yet: every session is pending (the misses are recoverable, Q3).
    assert (result.impact.sessions.redated, result.impact.sessions.rebound) == (1, 16)
    after = await sessions_of(db, run.run_id)
    assert [
        (after["Legs", ordinal]["status"], after["Legs", ordinal]["scheduled_date"])
        for ordinal in (1, 2, 3, 4)
    ] == [
        ("missed", date(2027, 1, 7)),  # a recoverable miss is rebound, never re-dated
        ("scheduled", date(2027, 1, 14)),  # the current microcycle keeps its dates
        ("cancelled", date(2027, 1, 21)),  # a cancellation never moves
        ("scheduled", date(2027, 1, 29)),  # Friday from the next microcycle on
    ]
    new = result.applied_revision.plan_revision_id
    assert all(after["Legs", ordinal]["revision_id"] == new for ordinal in (1, 2, 3, 4))
    for name, day in WEEK_SESSIONS:  # the others keep their days
        if name != "Legs":
            assert after[name, 4]["scheduled_date"] == date(2027, 1, 25) + timedelta(days=day)
    await check_invariants(db, run, before, result)


# --- T-INT-AP-11 / 12: the worked example of 03 §8 ---------------------------------------------


async def test_int_ap_11_12_mid_week_modification(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """Week 3, Wednesday: Pec Deck -> Cable Fly in Push B, a 4th Squat set, Legs Thu -> Fri."""
    squat, pec_deck, cable_fly = slugs[3], slugs[5], slugs[6]
    run = await create_run(client, db, week["revision_id"], clock, 4)
    s = await sessions_of(db, run.run_id)
    await perform(client, clock, run, s["Push A", 3])  # Mon 18
    await reconcile(client, clock, run, date(2027, 1, 20))  # Wed 20: Pull A (Tue 19) missed
    fly_track = await exercise_track(db, run, "Push B", pec_deck)
    await edit_working_copy(
        client,
        run,
        combine(replace_exercise("Push B", 1, cable_fly), set_count("Legs", 0, 4), move_day(3, 4)),
    )
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    new = result.applied_revision.plan_revision_id
    after = await sessions_of(db, run.run_id)
    w3 = {name: after[name, 3] for name, _ in WEEK_SESSIONS}
    assert (w3["Push A"]["status"], w3["Push A"]["revision_id"]) == ("completed", run.released_id)
    assert (
        w3["Pull A"]["status"],
        w3["Pull A"]["scheduled_date"],
        w3["Pull A"]["revision_id"],
    ) == (
        "missed",
        date(2027, 1, 19),
        new,
    )
    assert (w3["Legs"]["scheduled_date"], w3["Legs"]["revision_id"]) == (date(2027, 1, 21), new)
    legs = await prepare(client, w3["Legs"]["id"])
    assert (slugs_of(legs), len(legs["exercises"][0]["sets"])) == ([squat], 4)
    push_b = await prepare(client, w3["Push B"]["id"])
    replaced = push_b["exercises"][1]
    assert (replaced["exercise_track_id"], replaced["exercise"]["slug"]) == (fly_track, cable_fly)
    assert (after["Legs", 4]["scheduled_date"], after["Legs", 4]["revision_id"]) == (
        date(2027, 1, 29),
        new,
    )
    for name, day in WEEK_SESSIONS:
        if name != "Legs":
            assert (after[name, 4]["scheduled_date"], after[name, 4]["revision_id"]) == (
                date(2027, 1, 25) + timedelta(days=day),
                new,
            )
    # Pull A 1 and 2 were never followed by a performed Pull A: recoverable, rebound (Q3).
    assert all(after["Pull A", ordinal]["revision_id"] == new for ordinal in (1, 2))
    # Microcycles 1-3 started on revision 1; 4 moves to revision 2 (T-INT-AP-12).
    microcycles = await all_rows(
        db,
        "SELECT plan_revision_id FROM exec.microcycles WHERE plan_run_id = %s ORDER BY ordinal",
        run.run_id,
    )
    assert [row["plan_revision_id"] for row in microcycles] == [run.released_id] * 3 + [new]
    event = await one(
        db,
        """
        SELECT mc.ordinal, event.from_plan_revision_id, event.to_plan_revision_id
        FROM exec.plan_run_events AS event
        JOIN exec.microcycles AS mc ON mc.id = event.microcycle_id
        WHERE event.plan_run_id = %s AND event.event_type = 'plan_revision_changed'
        """,
        run.run_id,
    )
    assert event == {
        "ordinal": 3,
        "from_plan_revision_id": run.released_id,
        "to_plan_revision_id": new,
    }
    timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
    assert [
        item["ordinal"] for item in timeline["microcycles"] if item["revision_changed_here"]
    ] == [3]
    assert result.effective_on == date(2027, 1, 20)
    await check_invariants(db, run, before, result)


async def test_int_ap_12_a_run_that_has_not_started_follows_completely(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    clock.today = date(2027, 1, 1)  # the run starts on Monday 4
    run = await create_run(client, db, week["revision_id"], FrozenClock(date(2027, 1, 4)), 2)
    await edit_working_copy(client, run, move_day(3, 4))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    new = result.applied_revision.plan_revision_id
    assert result.state.run_status == "scheduled"
    microcycles = await all_rows(
        db,
        "SELECT plan_revision_id FROM exec.microcycles WHERE plan_run_id = %s ORDER BY ordinal",
        run.run_id,
    )
    assert [row["plan_revision_id"] for row in microcycles] == [new, new]
    after = await sessions_of(db, run.run_id)
    assert [after["Legs", ordinal]["scheduled_date"] for ordinal in (1, 2)] == [
        date(2027, 1, 8),
        date(2027, 1, 15),
    ]
    event = await one(
        db,
        """
        SELECT mc.ordinal FROM exec.plan_run_events AS event
        JOIN exec.microcycles AS mc ON mc.id = event.microcycle_id
        WHERE event.plan_run_id = %s AND event.event_type = 'plan_revision_changed'
        """,
        run.run_id,
    )
    assert event == {"ordinal": 1}
    await check_invariants(db, run, before, result)


# --- T-INT-AP-13: the event and the working copy -----------------------------------------------


async def test_int_ap_13_one_event_and_a_renumbered_working_copy(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Legs", 0, 3, 5))
    released = await read_tree(db, run.released_id)
    edited = await fingerprint(db, run.draft_id)
    stale_editor = expect(await client.get(f"/api/plans/{run.plan_id}/draft"))
    run_before = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]

    result = await apply(run_plan_service, run, note="  Heavier legs  ")

    new = result.applied_revision.plan_revision_id
    assert new is not None
    assert (result.previous_revision.model_dump(), result.applied_revision.revision_no) == (
        {"plan_revision_id": run.released_id, "revision_no": 1},
        2,
    )
    revision = await one(
        db,
        "SELECT plan_id, revision_no, status::text AS status, based_on_revision_id, released_at "
        "FROM plans.plan_revisions WHERE id = %s",
        new,
    )
    assert (revision["plan_id"], revision["revision_no"], revision["status"]) == (
        run.plan_id,
        2,
        "RELEASED",
    )
    assert revision["based_on_revision_id"] == run.released_id
    assert revision["released_at"] == result.applied_revision.released_at
    assert await fingerprint(db, new) == edited == await fingerprint(db, run.draft_id)
    assert await read_tree(db, run.released_id) == released
    event = await one(
        db,
        """
        SELECT title, details, metadata, from_plan_revision_id, to_plan_revision_id
        FROM exec.plan_run_events
        WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
        """,
        run.run_id,
    )
    assert event["title"] == "Run plan modified" and event["details"] == "Heavier legs"
    assert (event["from_plan_revision_id"], event["to_plan_revision_id"]) == (run.released_id, new)
    assert {key: value for key, value in event["metadata"].items() if key != "impact"} == {
        "kind": "run_plan_applied",
        "_source": "system",
    }
    state = result.state
    assert (state.current_revision.plan_revision_id, state.draft.revision_no) == (new, 3)
    assert state.draft.has_unapplied_changes is False
    assert state.history[0].note == "Heavier legs" and state.history[0].impact is not None
    assert state.history[0].impact.sessions_rebound == 8  # 4 workouts x 2 microcycles
    # A stale editor reloads (its lock version is gone); the run header refreshes.
    expect(await client.put(f"/api/plans/{run.plan_id}/draft", json=stale_editor), 409)
    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    assert header["version"] != run_before["version"]
    assert header["current_revision"] == {"plan_revision_id": new, "revision_no": 2}
    events = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["latest_events"]
    assert [item["event_type"] for item in events].count("plan_revision_changed") == 1


# --- T-INT-AP-14 / 15, T-API-AP-01: refusals ----------------------------------------------------


def drop_day(draft: Draft) -> None:
    draft["days"].pop()


def rest_only(draft: Draft) -> None:
    for day in draft["days"]:
        day["workout_unit"] = None


def no_exercises(draft: Draft) -> None:
    workout(draft, "Legs")["exercise_slots"] = []


def no_default(draft: Draft) -> None:
    workout(draft, "Push A")["exercise_slots"][1]["variants"] = []


def no_sets(draft: Draft) -> None:
    workout(draft, "Push B")["exercise_slots"][0]["variants"][0]["sets"] = []


@pytest.mark.parametrize(
    ("change", "code", "path", "day", "slot"),
    [
        (drop_day, "day_count_changed", "days", None, None),
        (rest_only, "no_workouts", "days", None, None),
        (no_exercises, "workout_without_exercises", "days.3.workout_unit", 3, None),
        (no_default, "slot_without_exercise", "days.0.workout_unit.exercise_slots.1", 0, 1),
        (no_sets, "exercise_without_sets", "days.5.workout_unit.exercise_slots.0", 5, 0),
    ],
)
async def test_int_ap_14_a_working_copy_that_cannot_be_executed_is_refused(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    change: Any,
    code: str,
    path: str,
    day: int | None,
    slot: int | None,
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change)
    state = await run_plan_service.get_state(run.run_id)
    before = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    error = await refused(
        run_plan_service,
        run.run_id,
        RunPlanApply(
            draft_lock_version=state.draft.lock_version,
            expected_applied_revision_id=state.current_revision.plan_revision_id,
        ),
        422,
        "run_plan_not_executable",
    )

    (issue,) = error.details["issues"]
    assert (issue["code"], issue["path"], issue["day_ordinal"], issue["slot_ordinal"]) == (
        code,
        path,
        day,
        slot,
    )
    assert error.message.startswith(APPLY_LEAD) and issue["message"] in error.message
    if code == "day_count_changed":
        assert (error.details["expected_days"], error.details["actual_days"]) == (7, 6)
    else:
        assert set(error.details) == {"issues"}
    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == before


async def test_int_ap_14_duplicate_lineage_is_refused(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    """Defensive: no editor path produces it (``03`` §3)."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await db.execute(
        """
        UPDATE plans.exercise_slots AS slot SET lineage_key = first.lineage_key
        FROM plans.exercise_slots AS first, plans.workout_unit_prescriptions AS unit,
             plans.day_prescriptions AS day
        WHERE unit.id = slot.workout_unit_id AND day.id = unit.day_id AND day.revision_id = %s
          AND first.workout_unit_id = slot.workout_unit_id AND first.ordinal = 0
          AND slot.ordinal = 1 AND unit.name = 'Push A'
        """,
        (run.draft_id,),
    )
    state = await run_plan_service.get_state(run.run_id)

    error = await refused(
        run_plan_service,
        run.run_id,
        RunPlanApply(
            draft_lock_version=state.draft.lock_version,
            expected_applied_revision_id=state.current_revision.plan_revision_id,
        ),
        422,
        "run_plan_not_executable",
    )

    assert {issue["code"] for issue in error.details["issues"]} == {"duplicate_lineage"}


@pytest.mark.parametrize("ended", ["completed", "cancelled"])
async def test_int_ap_15_an_ended_run_cannot_apply(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    ended: str,
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Legs", 0, 3, 5))
    state = await run_plan_service.get_state(run.run_id)
    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}", json={"status": ended, "expected_version": header["version"]}
        )
    )
    before = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    for lock in (state.draft.lock_version, state.draft.lock_version + 1):  # status first
        error = await refused(
            run_plan_service,
            run.run_id,
            RunPlanApply(
                draft_lock_version=lock,
                expected_applied_revision_id=state.current_revision.plan_revision_id,
            ),
            409,
            "run_plan_not_modifiable",
        )
        assert error.details == {"run_status": ended}
    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == before


async def test_int_ap_15_t_api_ap_01_every_refusal_has_its_code_and_details(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    """``04`` §1.3 errors at the service (the route and its envelope come with T3.4)."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    state = await run_plan_service.get_state(run.run_id)
    current = state.current_revision.plan_revision_id
    lock = state.draft.lock_version
    for run_id in (99_999_999, 99_999_999_999):
        await refused(
            run_plan_service,
            run_id,
            RunPlanApply(draft_lock_version=1, expected_applied_revision_id=1),
            404,
            "plan_run_not_found",
        )
    unchanged = await refused(
        run_plan_service,
        run.run_id,
        RunPlanApply(draft_lock_version=lock, expected_applied_revision_id=current),
        422,
        "run_plan_unchanged",
    )
    assert unchanged.details == {}
    # An id that never was this run's current revision is a conflict, even with nothing to
    # apply: only an id that once was current can be a replay.
    for unknown in (run.draft_id, current + 10_000):
        conflict = await refused(
            run_plan_service,
            run.run_id,
            RunPlanApply(draft_lock_version=lock, expected_applied_revision_id=unknown),
            409,
            "run_plan_revision_conflict",
        )
        assert conflict.details == {
            "current_applied_revision_id": current,
            "current_revision_no": 1,
        }

    await edit_working_copy(client, run, change_reps("Legs", 0, 3, 5))
    stale = await refused(
        run_plan_service,
        run.run_id,
        RunPlanApply(draft_lock_version=lock, expected_applied_revision_id=current),
        409,
        "draft_version_conflict",
    )
    assert stale.details == {"current_lock_version": lock + 1}


# --- T-INT-AP-17: athlete cancellations --------------------------------------------------------


async def test_int_ap_17_a_c_a_cancellation_of_a_kept_workout_is_rebound_in_place(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    s = await sessions_of(db, run.run_id)
    cancelled = s["Legs", 2]  # Thu 14, a future microcycle
    expect(await set_status(client, run, cancelled, "cancelled"))
    await edit_working_copy(client, run, combine(move_day(3, 4), change_reps("Legs", 0, 3, 5)))
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    after = (await sessions_of(db, run.run_id))["Legs", 2]
    new = result.applied_revision.plan_revision_id
    assert (after["status"], after["scheduled_date"]) == ("cancelled", date(2027, 1, 14))
    assert (after["revision_id"], after["by_lineage"]) == (new, True)
    assert (await sessions_of(db, run.run_id))["Legs", 3]["scheduled_date"] == date(2027, 1, 22)
    await check_invariants(db, run, before, result)

    # (a) Un-cancelled, it executes the current revision (on its own date).
    expect(await set_status(client, run, cancelled, "scheduled"))
    sets = (await prepare(client, cancelled["id"]))["exercises"][0]["sets"]
    assert {(item["rep_min"], item["rep_max"]) for item in sets} == {(3, 5)}
    expect(await set_status(client, run, cancelled, "cancelled"))
    # (c) Once its date has passed it counts as cancelled, as without the change.
    await reconcile(client, clock, run, date(2027, 1, 17))
    attendance = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))["microcycles"][1][
        "attendance"
    ]
    assert (attendance["due"], attendance["cancelled"], attendance["missed"]) == (4, 1, 3)


async def test_int_ap_17_c_a_retained_cancellation_counts_as_cancelled(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    s = await sessions_of(db, run.run_id)
    expect(await set_status(client, run, s["Pull A", 2], "cancelled"))
    await edit_working_copy(client, run, remove_workout("Pull A"))

    result = await apply(run_plan_service, run)

    assert result.impact is not None and result.impact.sessions.retained == 1
    await reconcile(client, clock, run, date(2027, 1, 17))
    attendance = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))["microcycles"][1][
        "attendance"
    ]
    # Push A, Legs and Push B missed; the athlete's Pull A cancellation stays a cancellation.
    assert (attendance["due"], attendance["cancelled"], attendance["missed"]) == (4, 1, 3)


@pytest.mark.parametrize("cancelled", ["Push A", "Pull A"])
async def test_a_moved_session_shares_its_day_with_a_retained_cancellation(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    cancelled: str,
) -> None:
    """``03`` §5.1: the cancellation keeps its date and the timeline shows the other session
    (the real-Apply counterpart of T3.5's T-INT-AN-07)."""
    moved = "Pull A" if cancelled == "Push A" else "Push A"
    run = await create_run(client, db, week["revision_id"], clock, 3)
    s = await sessions_of(db, run.run_id)
    expect(await set_status(client, run, s[cancelled, 2], "cancelled"))
    await edit_working_copy(client, run, move_day(0, 1))  # Push A and Pull A exchange days
    before = await capture(client, db, run)

    result = await apply(run_plan_service, run)

    after = await sessions_of(db, run.run_id)
    day = s[cancelled, 2]["scheduled_date"]
    assert (after[cancelled, 2]["status"], after[cancelled, 2]["scheduled_date"]) == (
        "cancelled",
        day,
    )
    assert (after[moved, 2]["status"], after[moved, 2]["scheduled_date"]) == ("scheduled", day)
    timeline = expect(await client.get(f"{RUNS}/{run.run_id}/microcycles"))
    shown = next(
        item["session"]
        for item in timeline["microcycles"][1]["days"]
        if item["date"] == day.isoformat()
    )
    assert (shown["session_id"], shown["status"]) == (after[moved, 2]["id"], "scheduled")
    await check_invariants(db, run, before, result)


# --- Replay, dry run, prescriptions --------------------------------------------------------------


async def test_a_replayed_apply_is_already_applied(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Legs", 0, 3, 5))
    state = await run_plan_service.get_state(run.run_id)
    payload = RunPlanApply(
        draft_lock_version=state.draft.lock_version,
        expected_applied_revision_id=state.current_revision.plan_revision_id,
    )
    first = await run_plan_service.apply(run.run_id, payload)
    after_first = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    replay = await run_plan_service.apply(run.run_id, payload)

    assert (replay.already_applied, replay.impact) == (True, None)
    assert replay.previous_revision.model_dump() == {
        "plan_revision_id": run.released_id,
        "revision_no": 1,
    }
    assert replay.applied_revision == first.applied_revision
    assert replay.state == await run_plan_service.get_state(run.run_id)
    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == after_first
    # Once the working copy changes again, the stale request is a conflict.
    await edit_working_copy(client, run, change_reps("Legs", 0, 4, 6))
    await refused(run_plan_service, run.run_id, payload, 409, "run_plan_revision_conflict")


async def test_a_dry_run_changes_nothing_and_reports_the_same_impact(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 3)
    await reconcile(client, clock, run, date(2027, 1, 7))
    await edit_working_copy(
        client, run, combine(arms(slugs[7]), move_day(3, 4), remove_workout("Push B"))
    )
    state = await run_plan_service.get_state(run.run_id)
    tables = await table_names(db, "plans", "exec")
    everything = await snapshot_tables(db, tables)

    dry = await apply(run_plan_service, run, dry_run=True)

    assert await snapshot_tables(db, tables) == everything
    assert dry.dry_run is True and dry.already_applied is False
    assert dry.applied_revision.model_dump() == {
        "plan_revision_id": None,
        "revision_no": 2,
        "released_at": None,
    }
    assert dry.state == state
    real = await apply(run_plan_service, run)
    assert dry.impact is not None and real.impact is not None
    assert dry.impact.sessions == real.impact.sessions
    assert [item.name for item in dry.impact.workouts.added] == ["Arms"]
    assert [item.workout_trace_id for item in dry.impact.workouts.added] == [None]
    assert real.impact.workouts.added[0].workout_trace_id is not None
    assert dry.impact.workouts.retired == real.impact.workouts.retired
    assert real.applied_revision.revision_no == 2


async def test_a_prepared_fallback_is_cleared_and_prepared_again_from_the_new_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    old = await prepare(client, s["Push A", 1]["id"])
    assert len(old["exercises"]) == 2
    await edit_working_copy(client, run, change_reps("Push A", 0, 8, 12))

    result = await apply(run_plan_service, run)

    assert result.impact is not None and result.impact.prescriptions.fallback_cleared == 2
    assert (
        await all_rows(
            db,
            "SELECT id FROM exec.workout_unit_prescriptions WHERE workout_session_id = %s",
            s["Push A", 1]["id"],
        )
        == []
    )
    again = await prepare(client, s["Push A", 1]["id"])
    assert again["prescription_version"] != old["prescription_version"]
    assert {(item["rep_min"], item["rep_max"]) for item in again["exercises"][0]["sets"]} == {
        (8, 12)
    }
    bound = await one(
        db,
        """
        SELECT source_plan_revision_id FROM exec.workout_unit_prescriptions
        WHERE workout_session_id = %s
        """,
        s["Push A", 1]["id"],
    )
    assert bound["source_plan_revision_id"] == result.applied_revision.plan_revision_id


async def test_a_saved_analysis_prescription_waits_for_t3_4(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
) -> None:
    """Rebasing or discarding it (``03`` §6) is T3.4; until then Apply refuses, changing nothing."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    track = await exercise_track(db, run, "Push A", slugs[0])
    following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
    expect(
        await client.put(
            f"{RUNS}/{run.run_id}/sessions/{following['target']['session_id']}/exercise-prescriptions/{track}",
            json={
                "based_on_exercise_performance_id": None,
                "sets": [
                    {"ordinal": item["ordinal"], "load_kg": 40.0} for item in following["plan_sets"]
                ],
            },
        )
    )
    await edit_working_copy(client, run, change_reps("Push A", 0, 8, 12))
    before = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    with pytest.raises(NotImplementedError, match="T3.4"):
        await apply(run_plan_service, run)

    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == before
