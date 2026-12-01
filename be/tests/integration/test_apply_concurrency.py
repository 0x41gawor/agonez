"""Apply under concurrency and failure (T3.3, T3.4; ``02`` §5, ``03`` §11; T-CONC, T-FAIL).

Each test holds one lock in a second transaction to put two requests in a known order: the
request it blocks waits (seen in ``pg_stat_activity``), the other one is started next and
queues behind it, then the lock is released. Apply's lock order is advisory -> run -> run
plan -> draft -> the run's sessions in id order; mobile start takes the advisory lock and then
its session, a draft save the run plan row, a PWA save its session row. The date-owned
transitions of every run read (``lifecycle.reconcile_run_dates``) lock sessions in id order too.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, TypeVar
from uuid import uuid4

import httpx
import psycopg
import pytest
from builders import expect, snapshot_tables, table_names
from conftest import FrozenClock
from psycopg import AsyncConnection, errors
from test_apply_prescriptions import save_analysis
from test_apply_sessions import (
    DEVICE_HEADERS,
    apply,
    change_reps,
    exercise_track,
    prepare,
    refused,
    replace_exercise,
    session_snapshot,
    sessions_of,
    set_count,
    slugs,
    week,
)
from test_identity import edit_working_copy
from test_run_creation import RUNS, CreatedRun, all_rows, create_run, fingerprint, one

from agonez_api.core.database import DatabasePool
from agonez_api.modules.execution import run_plan_repository
from agonez_api.modules.execution.errors import ExecutionAPIError
from agonez_api.modules.execution.run_plan import RunPlanService
from agonez_api.modules.execution.run_plan_schemas import RunPlanApply, RunPlanApplyResult

__all__ = ["slugs", "week"]  # fixtures shared with the session tests

T = TypeVar("T")
LOCKS = ("advisory", "run", "plan", "draft", "sessions")


@dataclass(frozen=True)
class Target:
    run: CreatedRun
    first_session: int
    last_session: int


async def target(db: AsyncConnection, run: CreatedRun) -> Target:
    row = await one(
        db,
        """
        SELECT min(id) AS first, max(id) AS last FROM exec.workout_sessions
        WHERE plan_run_id = %s
        """,
        run.run_id,
    )
    return Target(run, row["first"], row["last"])


def lock_statement(lock: str, at: Target, *, nowait: bool = False) -> tuple[str, tuple[Any, ...]]:
    """``sessions``: Apply's last session lock (held) or its first one (probed)."""
    if lock == "advisory":
        function = "pg_try_advisory_xact_lock" if nowait else "pg_advisory_xact_lock"
        return f"SELECT {function}(674202114, %s) AS taken", (at.run.run_id,)
    table, row_id = {
        "run": ("exec.plan_runs", at.run.run_id),
        "plan": ("plans.workout_plans", at.run.plan_id),
        "draft": ("plans.plan_revisions", at.run.draft_id),
        "sessions": ("exec.workout_sessions", at.first_session if nowait else at.last_session),
    }[lock]
    suffix = " NOWAIT" if nowait else ""
    return f"SELECT id FROM {table} WHERE id = %s FOR UPDATE{suffix}", (row_id,)


async def is_free(db: AsyncConnection, lock: str, at: Target) -> bool:
    statement, params = lock_statement(lock, at, nowait=True)
    try:
        row = await one(db, statement, *params)
    except errors.LockNotAvailable:
        return False
    return bool(row.get("taken", True))


@asynccontextmanager
async def holding(
    pool: DatabasePool, statement: str, params: tuple[Any, ...]
) -> AsyncIterator[AsyncConnection]:
    """Another transaction holding a lock until the block ends (then it commits)."""
    async with pool.connection() as connection:
        async with connection.transaction():
            await connection.execute(statement, params)
            yield connection


def holding_lock(pool: DatabasePool, lock: str, at: Target) -> Any:
    return holding(pool, *lock_statement(lock, at))


def session_lock(session_id: int) -> tuple[str, tuple[Any, ...]]:
    return "SELECT id FROM exec.workout_sessions WHERE id = %s FOR UPDATE", (session_id,)


async def until_waiting(db: AsyncConnection, tasks: list["asyncio.Task[Any]"]) -> None:
    """Until each task's request waits for a lock (none may have finished)."""
    for _ in range(250):
        for task in tasks:
            assert not task.done(), f"a request did not wait: {task.result()!r}"
        waiting = await one(
            db,
            """
            SELECT count(*) AS backends FROM pg_stat_activity
            WHERE datname = current_database() AND wait_event_type = 'Lock'
            """,
        )
        if waiting["backends"] >= len(tasks):
            return
        await asyncio.sleep(0.02)
    pytest.fail("the requests never waited for a lock")


def task(awaitable: Awaitable[T]) -> "asyncio.Task[T]":
    async def run() -> T:
        return await awaitable

    return asyncio.create_task(run())


async def payload_for(service: RunPlanService, run: CreatedRun) -> RunPlanApply:
    state = await service.get_state(run.run_id)
    return RunPlanApply(
        draft_lock_version=state.draft.lock_version,
        expected_applied_revision_id=state.current_revision.plan_revision_id,
    )


async def applied_revisions(db: AsyncConnection, run: CreatedRun) -> list[int]:
    rows = await all_rows(
        db,
        """
        SELECT id FROM plans.plan_revisions
        WHERE plan_id = %s AND status = 'RELEASED'
        ORDER BY id
        """,
        run.plan_id,
    )
    return [row["id"] for row in rows]


async def change_events(db: AsyncConnection, run: CreatedRun) -> int:
    row = await one(
        db,
        """
        SELECT count(*) AS n FROM exec.plan_run_events
        WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
        """,
        run.run_id,
    )
    return int(row["n"])


@pytest.fixture
async def edited(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
) -> CreatedRun:
    """A two-microcycle week run whose working copy changes the Legs rep range."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Legs", 0, 3, 5))
    return run


# --- Lock order -------------------------------------------------------------------------------


@pytest.mark.parametrize("held", LOCKS)
async def test_apply_takes_its_locks_in_the_documented_order(
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
    held: str,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, held, at):
        pending = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [pending])
        position = LOCKS.index(held)
        taken = {name: not await is_free(db, name, at) for name in LOCKS if name != held}
        assert taken == {name: LOCKS.index(name) < position for name in LOCKS if name != held}

    result = await asyncio.wait_for(pending, 10)
    assert result.already_applied is False


# --- T-CONC-01: two Applies --------------------------------------------------------------------


async def test_t_conc_01_two_applies_make_one_revision(
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, "advisory", at):
        tasks = [task(run_plan_service.apply(edited.run_id, payload)) for _ in range(2)]
        await until_waiting(db, tasks)

    results: list[RunPlanApplyResult] = await asyncio.wait_for(asyncio.gather(*tasks), 20)
    assert sorted(result.already_applied for result in results) == [False, True]
    revisions = await applied_revisions(db, edited)
    assert len(revisions) == 2
    assert {result.applied_revision.plan_revision_id for result in results} == {revisions[-1]}
    assert await change_events(db, edited) == 1


# --- T-CONC-02: Apply and a draft save ------------------------------------------------------


async def test_t_conc_02_a_save_that_commits_first_makes_the_apply_stale(
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, "plan", at) as saving:  # as save_draft does
        await saving.execute(
            "UPDATE plans.plan_revisions SET lock_version = lock_version + 1 WHERE id = %s",
            (edited.draft_id,),
        )
        pending = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [pending])

    with pytest.raises(ExecutionAPIError) as raised:
        await asyncio.wait_for(pending, 10)
    assert (raised.value.code, raised.value.details) == (
        "draft_version_conflict",
        {"current_lock_version": payload.draft_lock_version + 1},
    )
    assert await applied_revisions(db, edited) == [edited.released_id]


async def test_t_conc_02_a_save_waits_for_the_apply_and_must_reload(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)
    loaded = await fingerprint(db, edited.draft_id)
    editor = expect(await client.get(f"/api/plans/{edited.plan_id}/draft"))
    editor["days"][3]["workout_unit"]["exercise_slots"][0]["variants"][0]["sets"].pop()

    async with holding_lock(pool, "sessions", at):  # Apply waits holding the plan locks
        applying = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [applying])
        saving = task(client.put(f"/api/plans/{edited.plan_id}/draft", json=editor))
        await until_waiting(db, [applying, saving])

    result = await asyncio.wait_for(applying, 10)
    refusal = await asyncio.wait_for(saving, 10)
    assert refusal.status_code == 409, refusal.text  # never a half-applied draft
    new = result.applied_revision.plan_revision_id
    assert new is not None and await fingerprint(db, new) == loaded
    assert await fingerprint(db, edited.draft_id) == loaded


# --- Apply and a discard -------------------------------------------------------------------


async def test_a_discard_that_waits_for_the_apply_is_stale(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, "sessions", at):
        applying = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [applying])
        discarding = task(
            client.post(
                f"{RUNS}/{edited.run_id}/run-plan/discard",
                json={"draft_lock_version": payload.draft_lock_version},
            )
        )
        await until_waiting(db, [applying, discarding])

    result = await asyncio.wait_for(applying, 10)
    refusal = expect(await asyncio.wait_for(discarding, 10), 409)["error"]
    assert (refusal["code"], refusal["details"]) == (
        "draft_version_conflict",
        {"current_lock_version": payload.draft_lock_version + 1},
    )
    assert (
        result.state.current_revision.plan_revision_id == result.applied_revision.plan_revision_id
    )


async def test_an_apply_that_waits_for_a_discard_is_stale(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, "draft", at):  # the discard waits holding the advisory lock
        discarding = task(
            client.post(
                f"{RUNS}/{edited.run_id}/run-plan/discard",
                json={"draft_lock_version": payload.draft_lock_version},
            )
        )
        await until_waiting(db, [discarding])
        applying = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [discarding, applying])

    expect(await asyncio.wait_for(discarding, 10))
    with pytest.raises(ExecutionAPIError) as raised:
        await asyncio.wait_for(applying, 10)
    assert (raised.value.code, raised.value.details) == (
        "draft_version_conflict",
        {"current_lock_version": payload.draft_lock_version + 1},
    )
    assert await applied_revisions(db, edited) == [edited.released_id]


# --- T-CONC-03: Apply and mobile workout start -------------------------------------------------


async def start_request(
    client: httpx.AsyncClient, session_id: int, version: str, on: str
) -> httpx.Response:
    return await client.post(
        "/api/v1/mobile/workouts",
        headers=DEVICE_HEADERS,
        json={
            "workout_id": str(uuid4()),
            "session_id": session_id,
            "prescription_version": version,
            "started_at": f"{on}T17:00:00+00:00",
            "allow_missing_loads": True,
        },
    )


async def test_t_conc_03_a_start_that_wins_keeps_its_session(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    today = (await sessions_of(db, edited.run_id))["Push A", 1]  # scheduled for today
    prescription = await prepare(client, today["id"])
    payload = await payload_for(run_plan_service, edited)

    async with holding(pool, *session_lock(today["id"])):  # start waits holding the advisory lock
        starting = task(
            start_request(
                client, today["id"], prescription["prescription_version"], clock.today.isoformat()
            )
        )
        await until_waiting(db, [starting])
        applying = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [starting, applying])

    expect(await asyncio.wait_for(starting, 10), 201)
    started = await session_snapshot(db, [today["id"]])
    result = await asyncio.wait_for(applying, 10)

    assert result.impact is not None and result.impact.in_progress_session is not None
    assert result.impact.in_progress_session.session_id == today["id"]
    assert result.impact.sessions.untouched_executed == 1
    assert await session_snapshot(db, [today["id"]]) == started
    assert (await sessions_of(db, edited.run_id))["Push A", 1]["revision_id"] == edited.released_id


async def test_t_conc_03_a_start_that_loses_prepares_again(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    clock: FrozenClock,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    today = (await sessions_of(db, edited.run_id))["Push A", 1]
    prescription = await prepare(client, today["id"])
    payload = await payload_for(run_plan_service, edited)
    on = clock.today.isoformat()

    async with holding_lock(pool, "sessions", at):  # Apply waits holding the advisory lock
        applying = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [applying])
        starting = task(
            start_request(client, today["id"], prescription["prescription_version"], on)
        )
        await until_waiting(db, [applying, starting])

    result = await asyncio.wait_for(applying, 10)
    refusal = expect(await asyncio.wait_for(starting, 10), 422)["error"]
    assert refusal["code"] in {"prescription_missing", "prescription_changed"}
    assert result.impact is not None and result.impact.prescriptions.fallback_cleared == 2

    again = await prepare(client, today["id"])
    expect(await start_request(client, today["id"], again["prescription_version"], on), 201)
    bound = await one(
        db,
        """
        SELECT source_plan_revision_id FROM exec.workout_unit_prescriptions
        WHERE workout_session_id = %s
        """,
        today["id"],
    )
    assert bound["source_plan_revision_id"] == result.applied_revision.plan_revision_id


# --- T-CONC-04: Apply and a PWA save (without saved prescriptions; rebasing them is T3.4) ------


async def test_t_conc_04_a_pwa_save_waits_and_meets_the_new_plan(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    clock: FrozenClock,
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    at = await target(db, run)
    track = (
        await one(
            db,
            """
            SELECT exercise_track.id FROM exec.exercise_unit_tracks AS exercise_track
            JOIN exec.workout_unit_tracks AS workout_track
              ON workout_track.id = exercise_track.workout_unit_track_id
            WHERE workout_track.plan_run_id = %s AND workout_track.name = 'Legs'
            """,
            run.run_id,
        )
    )["id"]
    following = expect(await client.get(f"{RUNS}/{run.run_id}/exercise-traces/{track}/next"))
    assert len(following["plan_sets"]) == 3
    await edit_working_copy(client, run, set_count("Legs", 0, 4))
    payload = await payload_for(run_plan_service, run)

    async with holding_lock(pool, "sessions", at):  # Apply already holds the Legs session
        applying = task(run_plan_service.apply(run.run_id, payload))
        await until_waiting(db, [applying])
        saving = task(
            client.put(
                f"{RUNS}/{run.run_id}/sessions/{following['target']['session_id']}"
                f"/exercise-prescriptions/{track}",
                json={
                    "based_on_exercise_performance_id": None,
                    "sets": [
                        {"ordinal": item["ordinal"], "load_kg": 50.0}
                        for item in following["plan_sets"]
                    ],
                },
            )
        )
        await until_waiting(db, [applying, saving])

    await asyncio.wait_for(applying, 10)
    refusal = expect(await asyncio.wait_for(saving, 10), 422)["error"]
    assert (refusal["code"], refusal["details"]["expected_count"]) == ("set_count_mismatch", 4)
    assert (
        await all_rows(
            db,
            "SELECT id FROM exec.workout_unit_prescriptions WHERE workout_session_id = %s",
            following["target"]["session_id"],
        )
        == []
    )


@pytest.mark.parametrize("outcome", ["rebased", "discarded"])
async def test_t_conc_04_a_pwa_save_of_a_saved_prescription_meets_its_new_version(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    week: dict[str, Any],
    slugs: list[str],
    clock: FrozenClock,
    outcome: str,
) -> None:
    """The second half of T-CONC-04 (T3.4): the editor holds the version saved before the
    Apply. Rebased or discarded, the row changed, so the save is ``version_conflict``.
    (``stale_basis`` cannot follow from an Apply: the basis is the track's latest finalized
    performance, which Apply never writes.)"""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    at = await target(db, run)
    bench = await exercise_track(db, run, "Push A", slugs[0])
    saved = await save_analysis(client, run, bench, [40.0, 42.5, 45.0])
    change = (
        change_reps("Push A", 0, 8, 12)
        if outcome == "rebased"
        else replace_exercise("Push A", 0, slugs[6])
    )
    await edit_working_copy(client, run, change)
    payload = await payload_for(run_plan_service, run)
    url = f"{RUNS}/{run.run_id}/sessions/{saved['session_id']}/exercise-prescriptions/{bench}"
    edit = {
        "based_on_exercise_performance_id": None,
        "expected_version": saved["version"],
        "sets": [{"ordinal": ordinal, "load_kg": 50.0} for ordinal in range(3)],
    }
    assert saved["session_id"] < at.last_session

    async with holding_lock(pool, "sessions", at):  # Apply holds the Push A session already
        applying = task(run_plan_service.apply(run.run_id, payload))
        await until_waiting(db, [applying])
        saving = task(client.put(url, json=edit))
        await until_waiting(db, [applying, saving])

    result = await asyncio.wait_for(applying, 10)
    error = expect(await asyncio.wait_for(saving, 10), 409)["error"]
    assert error["code"] == "version_conflict"
    assert result.impact is not None
    if outcome == "rebased":
        assert result.impact.prescriptions.analysis_rebased == 1
        current = error["details"]["current"]
        assert current is not None and current["version"] != saved["version"]
        # Reloading gives the rebased row, whose new version is accepted.
        expect(await client.put(url, json={**edit, "expected_version": current["version"]}))
    else:
        assert [item.reason for item in result.impact.prescriptions.analysis_discarded] == [
            "exercise_changed"
        ]
        assert error["details"] == {"current": None}
        expect(await client.put(url, json={**edit, "expected_version": None}))


# --- Lock order of the date-owned transitions (handoff/T3.3.md "Known gaps") ----------------


@pytest.mark.parametrize("reader", ["desktop", "mobile"])
async def test_reconcile_locks_sessions_in_id_order(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    week: dict[str, Any],
    clock: FrozenClock,
    reader: str,
) -> None:
    """A reconcile marking sessions missed locks them in id order, as Apply does, so the two
    cannot deadlock. The held row (the higher id) comes first in every other order a scan
    could use: it gets the earlier date, and the lower id is moved physically behind it."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    s = await sessions_of(db, run.run_id)
    lower, higher = s["Push A", 1]["id"], s["Pull A", 1]["id"]
    assert lower < higher
    await db.execute(
        """
        UPDATE exec.workout_sessions
        SET scheduled_date = CASE WHEN id = %s THEN %s::date ELSE %s::date END
        WHERE id IN (%s, %s)
        """,
        (higher, date(2027, 1, 4), date(2027, 1, 5), lower, higher),
    )
    await db.execute(
        "UPDATE exec.workout_sessions SET updated_at = updated_at WHERE id = %s", (lower,)
    )
    clock.today = date(2027, 1, 6)  # Monday's and Tuesday's sessions become missed
    url = (
        f"{RUNS}/{run.run_id}/overview"
        if reader == "desktop"
        else f"/api/v1/mobile/context?plan_run_id={run.run_id}&date=2027-01-06"
    )

    async with holding(pool, *session_lock(higher)):
        reading = task(client.get(url, headers=DEVICE_HEADERS))
        await until_waiting(db, [reading])
        with pytest.raises(errors.LockNotAvailable):
            await db.execute(
                "SELECT id FROM exec.workout_sessions WHERE id = %s FOR UPDATE NOWAIT",
                (lower,),
            )

    expect(await asyncio.wait_for(reading, 10))
    after = await sessions_of(db, run.run_id)
    assert (after["Push A", 1]["status"], after["Pull A", 1]["status"]) == ("missed", "missed")


# --- T-CONC-05 and a deleted run ------------------------------------------------------------


async def test_t_conc_05_a_stale_client_gets_the_current_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    stale = await payload_for(run_plan_service, edited)
    first = await apply(run_plan_service, edited)
    await edit_working_copy(client, edited, change_reps("Legs", 0, 4, 6))

    error = await refused(
        run_plan_service,
        edited.run_id,
        stale.model_copy(update={"draft_lock_version": stale.draft_lock_version + 2}),
        409,
        "run_plan_revision_conflict",
    )

    assert error.details == {
        "current_applied_revision_id": first.applied_revision.plan_revision_id,
        "current_revision_no": 2,
    }


async def test_a_run_deleted_while_the_apply_waits_is_not_found(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
) -> None:
    at = await target(db, edited)
    payload = await payload_for(run_plan_service, edited)

    async with holding_lock(pool, "advisory", at):
        pending = task(run_plan_service.apply(edited.run_id, payload))
        await until_waiting(db, [pending])
        expect(await client.delete(f"{RUNS}/{edited.run_id}"), 204)

    with pytest.raises(ExecutionAPIError) as raised:
        await asyncio.wait_for(pending, 10)
    assert (raised.value.status_code, raised.value.code) == (404, "plan_run_not_found")


# --- T-FAIL-01 / 02: a failed Apply changes nothing -------------------------------------------


async def test_t_fail_01_a_failure_after_the_copy_rolls_everything_back(
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = await payload_for(run_plan_service, edited)
    tables = await table_names(db, "plans", "exec")
    before = await snapshot_tables(db, tables)

    async def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("reconciliation failed after the revision copy")

    monkeypatch.setattr(run_plan_repository, "_ensure_sessions", fail)
    with pytest.raises(RuntimeError, match="reconciliation failed"):
        await run_plan_service.apply(edited.run_id, payload)

    assert await snapshot_tables(db, tables) == before


async def test_t_fail_02_a_constraint_violation_rolls_back_and_a_retry_succeeds(
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    edited: CreatedRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = await payload_for(run_plan_service, edited)
    tables = await table_names(db, "plans", "exec")
    before = await snapshot_tables(db, tables)
    reconcile_sessions = run_plan_repository._reconcile_sessions

    async def forget_occurrences(*args: Any, **kwargs: Any) -> Any:
        _, occupied = await reconcile_sessions(*args, **kwargs)
        return set(), occupied  # every existing session is created a second time

    monkeypatch.setattr(run_plan_repository, "_reconcile_sessions", forget_occurrences)
    with pytest.raises(psycopg.errors.UniqueViolation, match="workout_sessions_occurrence_unique"):
        await run_plan_service.apply(edited.run_id, payload)
    assert await snapshot_tables(db, tables) == before

    monkeypatch.undo()
    result = await run_plan_service.apply(edited.run_id, payload)
    assert result.already_applied is False and result.applied_revision.revision_no == 2
