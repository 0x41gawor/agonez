"""Run-plan state, revision read and discard (T3.2; ``04`` §1.1, §1.2, §1.4).

T-API-RP-01…07 and T-API-PLANS-06 of ``07`` (T-API-RP-08 is ``tests/test_openapi.py``), the
history entries, the discard lock order of ``02`` §5, and the converted runs of the dump.
``apply_working_copy`` (``test_identity.py``) runs the real Apply (T3.3); Apply's own tests are
``test_apply_sessions.py`` and ``test_apply_concurrency.py``.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from builders import expect, finalize_session, make_run, run_sessions
from conftest import FrozenClock
from plan_trees import bodies, read_tree
from psycopg import AsyncConnection, errors
from test_identity import apply_working_copy, edit_working_copy, new_slot, renumber, workout
from test_run_creation import (
    RUNS,
    CreatedRun,
    all_rows,
    create_run,
    fingerprint,
    library,
    one,
    plan_snapshot,
    run_snapshot,
    spare_exercise,
)

from agonez_api.core.database import DatabasePool
from agonez_api.modules.execution import run_plan_repository
from agonez_api.modules.execution.run_plan import RunPlanService

__all__ = ["library", "spare_exercise"]  # fixtures shared with the run creation tests

Draft = dict[str, Any]
HUGE_ID = 99_999_999_999  # out of the range of an integer column
JPEG = b"\xff\xd8\xff" + b"0" * 64


async def state(client: httpx.AsyncClient, run_id: int) -> dict[str, Any]:
    return expect(await client.get(f"{RUNS}/{run_id}/run-plan"))


async def discard(client: httpx.AsyncClient, run_id: int, lock_version: int) -> httpx.Response:
    return await client.post(
        f"{RUNS}/{run_id}/run-plan/discard", json={"draft_lock_version": lock_version}
    )


async def revision(client: httpx.AsyncClient, run_id: int, revision_id: int) -> httpx.Response:
    return await client.get(f"{RUNS}/{run_id}/run-plan/revisions/{revision_id}")


async def working_copy(client: httpx.AsyncClient, run: CreatedRun) -> Draft:
    return expect(await client.get(f"/api/plans/{run.plan_id}/draft"))


def error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    body = expect(response, status)["error"]
    assert body["code"] == code, body
    return body


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))  # Python 3.10


def definition(artifact: dict[str, Any]) -> Any:
    """An artifact's day tree without row ids."""

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: strip(item) for key, item in value.items() if key != "id"}
        if isinstance(value, list):
            return [strip(item) for item in value]
        return value

    return strip(artifact["days"])


def first_set(draft: Draft, name: str) -> dict[str, Any]:
    return workout(draft, name)["exercise_slots"][0]["variants"][0]["sets"][0]


def change_rep_range(draft: Draft) -> None:
    item = first_set(draft, "Upper")
    item["reps"] = {**item["reps"], "min": 5, "max": 8}


def restructure(spare: str) -> Any:
    """Rename a workout, drop one exercise, add another, change a rep range."""

    def change(draft: Draft) -> None:
        change_rep_range(draft)
        upper = workout(draft, "Upper")
        slots = upper["exercise_slots"]
        added = new_slot(slots[1], spare)
        del slots[1]
        slots.append(added)
        renumber(slots)
        workout(draft, "Lower")["name"] = "Legs"

    return change


def change_rep_range_of_legs(draft: Draft) -> None:
    item = first_set(draft, "Legs")
    item["reps"] = {**item["reps"], "min": 1, "max": 3}


async def test_api_rp_01_a_fresh_run_has_no_unapplied_changes(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)

    result = await state(client, run.run_id)

    rows = {
        row["revision_no"]: row
        for row in await all_rows(
            db,
            """
            SELECT id, revision_no, lock_version, released_at, updated_at
            FROM plans.plan_revisions WHERE plan_id = %s
            """,
            run.plan_id,
        )
    }
    released_at = result["current_revision"].pop("released_at")
    assert instant(released_at) == rows[1]["released_at"]
    assert result["history"][0].pop("released_at") == released_at
    assert instant(result["draft"].pop("updated_at")) == rows[2]["updated_at"]
    image = result["run_plan"].pop("image_url")
    assert image == (await working_copy(client, run))["image_url"]
    assert image.startswith(f"/api/plans/{run.plan_id}/image?v=")
    assert result == {
        "plan_run_id": run.run_id,
        "run_status": "active",
        "modifiable": True,
        "run_plan": {
            "plan_id": run.plan_id,
            "code": f"P{run.plan_id:03d}",
            "name": library["name"],
            "accent": "teal",
        },
        "source_plan": {
            "plan_id": library["id"],
            "code": f"P{library['id']:03d}",
            "name": library["name"],
        },
        "current_revision": {
            "plan_revision_id": run.released_id,
            "revision_no": 1,
            # Three days, one of them rest; the fallback's three sets are not counted.
            "summary": {"days": 3, "workouts": 2, "exercises": 3, "sets": 8},
        },
        "draft": {
            "plan_revision_id": run.draft_id,
            "revision_no": 2,
            "lock_version": rows[2]["lock_version"],
            "has_unapplied_changes": False,
        },
        "history": [
            {
                "plan_revision_id": run.released_id,
                "revision_no": 1,
                "origin": "copied_from_library",
                "note": None,
                "event_id": None,
                "impact": None,
            }
        ],
    }


async def test_api_rp_02_03_a_saved_change_is_unapplied_until_it_is_reverted(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    fresh = await state(client, run.run_id)
    original = await working_copy(client, run)

    await edit_working_copy(client, run, change_rep_range)

    changed = await state(client, run.run_id)
    assert changed["draft"]["has_unapplied_changes"] is True
    assert changed["draft"]["lock_version"] == fresh["draft"]["lock_version"] + 1
    assert changed["current_revision"] == fresh["current_revision"]
    assert changed["history"] == fresh["history"]
    overview = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))
    assert overview["run"]["has_unapplied_changes"] is True

    def revert(draft: Draft) -> None:
        first_set(draft, "Upper")["reps"] = first_set(original, "Upper")["reps"]

    await edit_working_copy(client, run, revert)

    reverted = await state(client, run.run_id)
    assert reverted["draft"]["has_unapplied_changes"] is False
    assert reverted["draft"]["lock_version"] == fresh["draft"]["lock_version"] + 2


async def test_api_rp_04_every_revision_of_the_run_plan_can_be_read(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    library: dict[str, Any],
    spare_exercise: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    original = await working_copy(client, run)
    await edit_working_copy(client, run, restructure(spare_exercise))
    edited = await working_copy(client, run)

    applied = expect(await revision(client, run.run_id, run.released_id))
    draft_response = await revision(client, run.run_id, run.draft_id)
    draft = expect(draft_response)

    assert (
        instant(applied["released_at"])
        == (
            await one(
                db, "SELECT released_at FROM plans.plan_revisions WHERE id = %s", run.released_id
            )
        )["released_at"]
    )
    assert (applied["status"], applied["revision_id"], applied["revision_no"]) == (
        "RELEASED",
        run.released_id,
        1,
    )
    assert (applied["id"], applied["scope"], applied["plan_run_id"]) == (
        run.plan_id,
        "run",
        run.run_id,
    )
    assert definition(applied) == definition(original) != definition(edited)
    # The working copy, read-only: the Plans API artifact plus its status.
    assert draft == {**edited, "status": "DRAFT", "released_at": None}
    assert "lineage_key" not in draft_response.text

    # After a second Apply both applied revisions stay readable, whatever the run's status.
    second = await apply_working_copy(run_plan_service, run)
    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}",
            json={"status": "cancelled", "expected_version": header["version"]},
        )
    )
    assert expect(await revision(client, run.run_id, run.released_id)) == applied
    newer = expect(await revision(client, run.run_id, second))
    assert (newer["status"], newer["revision_no"]) == ("RELEASED", 2)
    assert definition(newer) == definition(edited)


async def test_api_rp_04_other_plans_revisions_are_not_found(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    other = await create_run(client, db, library["revision_id"], clock)

    refusals = [
        error(
            await revision(client, run.run_id, revision_id),
            404,
            "plan_revision_not_found",
        )
        for revision_id in (
            library["revision_id"],
            other.released_id,
            other.draft_id,
            2_000_000_000,
            HUGE_ID,
        )
    ]
    # Nothing distinguishes another plan's revision from one that does not exist.
    assert all(refusal == refusals[0] for refusal in refusals)

    error(await revision(client, 2_000_000_000, run.released_id), 404, "plan_run_not_found")
    error(await client.get(f"{RUNS}/2000000000/run-plan"), 404, "plan_run_not_found")
    error(await discard(client, 2_000_000_000, 1), 404, "plan_run_not_found")


async def test_api_rp_05_discard_resets_the_working_copy_to_the_current_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    spare_exercise: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    first = run_sessions(run.overview)[0]
    await finalize_session(client, first["session_id"], clock.today)
    await edit_working_copy(client, run, restructure(spare_exercise))
    stale_editor = await working_copy(client, run)
    before = await state(client, run.run_id)
    assert before["draft"]["has_unapplied_changes"] is True
    released_tree = await read_tree(db, run.released_id)
    old_draft_tree = await read_tree(db, run.draft_id)
    library_before = await plan_snapshot(db, library["id"])
    run_before = await run_snapshot(db, run.run_id)
    plan_row = await one(db, "SELECT * FROM plans.workout_plans WHERE id = %s", run.plan_id)

    after = expect(await discard(client, run.run_id, before["draft"]["lock_version"]))

    assert after == await state(client, run.run_id)
    assert after["draft"].pop("updated_at") != before["draft"].pop("updated_at")
    assert after["draft"] == {
        **before["draft"],
        "lock_version": before["draft"]["lock_version"] + 1,
        "has_unapplied_changes": False,
    }
    assert {**after, "draft": before["draft"]} == before

    # The same definition as the applied revision, lineage keys and progression ids included.
    assert await fingerprint(db, run.draft_id) == await fingerprint(db, run.released_id)
    new_draft_tree = await read_tree(db, run.draft_id)
    assert bodies(new_draft_tree) == bodies(released_tree)
    # …in new rows: neither the old draft's ids nor the applied revision's.
    for entity in ("day", "workout_unit", "exercise_slot", "exercise_variant", "set_infra"):
        new_ids = {node.id for node in new_draft_tree[entity].values()}
        assert new_ids.isdisjoint(node.id for node in old_draft_tree[entity].values()), entity
        assert new_ids.isdisjoint(node.id for node in released_tree[entity].values()), entity

    # The applied revision, the plan row, the library plan and the run are untouched.
    assert await read_tree(db, run.released_id) == released_tree
    assert await one(db, "SELECT * FROM plans.workout_plans WHERE id = %s", run.plan_id) == (
        plan_row
    )
    assert await plan_snapshot(db, library["id"]) == library_before
    assert await run_snapshot(db, run.run_id) == run_before

    # An editor that still holds the discarded draft cannot save it back.
    expect(await client.put(f"/api/plans/{run.plan_id}/draft", json=stale_editor), 409)
    reloaded = await working_copy(client, run)
    expect(await client.put(f"/api/plans/{run.plan_id}/draft", json=reloaded))
    assert (await state(client, run.run_id))["draft"]["has_unapplied_changes"] is False


async def test_discard_goes_back_to_the_latest_applied_revision(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    library: dict[str, Any],
    spare_exercise: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, restructure(spare_exercise))
    second = await apply_working_copy(run_plan_service, run)
    released = {
        revision_id: await read_tree(db, revision_id) for revision_id in (run.released_id, second)
    }
    await edit_working_copy(client, run, change_rep_range_of_legs)
    before = await state(client, run.run_id)

    after = expect(await discard(client, run.run_id, before["draft"]["lock_version"]))

    draft_id = after["draft"]["plan_revision_id"]
    assert after["current_revision"]["plan_revision_id"] == second
    assert await fingerprint(db, draft_id) == await fingerprint(db, second)
    assert await fingerprint(db, draft_id) != await fingerprint(db, run.released_id)
    for revision_id, tree in released.items():
        assert await read_tree(db, revision_id) == tree


async def test_api_rp_06_discard_refuses_a_stale_lock_and_an_unchanged_draft(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    fresh = (await state(client, run.run_id))["draft"]["lock_version"]
    untouched = await plan_snapshot(db, run.plan_id)

    unchanged = error(await discard(client, run.run_id, fresh), 422, "run_plan_unchanged")
    assert unchanged["details"] == {}
    # The version is checked first: a stale client is told to reload, not that nothing changed.
    error(await discard(client, run.run_id, fresh + 1), 409, "draft_version_conflict")
    assert await plan_snapshot(db, run.plan_id) == untouched

    await edit_working_copy(client, run, change_rep_range)
    edited = await plan_snapshot(db, run.plan_id)
    for stale in (fresh, fresh + 2):
        refusal = error(await discard(client, run.run_id, stale), 409, "draft_version_conflict")
        assert refusal["details"] == {"current_lock_version": fresh + 1}

    url = f"{RUNS}/{run.run_id}/run-plan/discard"
    for body in (
        {},
        {"draft_lock_version": 0},
        {"draft_lock_version": None},
        {"draft_lock_version": fresh + 1, "force": True},
    ):
        error(await client.post(url, json=body), 422, "request_validation")
    error(await client.post(url), 422, "request_validation")
    assert await plan_snapshot(db, run.plan_id) == edited


@pytest.mark.parametrize("ended", ["completed", "cancelled"])
async def test_api_rp_07_an_ended_run_keeps_its_working_copy(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    ended: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, change_rep_range)
    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}",
            json={"status": ended, "expected_version": header["version"]},
        )
    )
    result = await state(client, run.run_id)
    assert (result["run_status"], result["modifiable"]) == (ended, False)
    assert result["draft"]["has_unapplied_changes"] is True
    before = await plan_snapshot(db, run.plan_id)

    lock = result["draft"]["lock_version"]
    for submitted in (lock, lock + 1):  # the status is checked before the version
        refusal = error(
            await discard(client, run.run_id, submitted), 409, "run_plan_not_modifiable"
        )
        assert refusal["details"] == {"run_status": ended}

    assert await plan_snapshot(db, run.plan_id) == before


async def test_a_scheduled_run_can_discard_and_becomes_active_on_its_start_date(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    start = clock.today + timedelta(days=7)
    overview = await make_run(client, library["revision_id"], start, 2)
    run_id = overview["run"]["plan_run_id"]
    plan_id = overview["run"]["plan"]["plan_id"]
    draft = expect(await client.get(f"/api/plans/{plan_id}/draft"))
    change_rep_range(draft)
    expect(await client.put(f"/api/plans/{plan_id}/draft", json=draft))

    scheduled = await state(client, run_id)
    assert (scheduled["run_status"], scheduled["modifiable"]) == ("scheduled", True)
    discarded = expect(await discard(client, run_id, scheduled["draft"]["lock_version"]))
    assert discarded["draft"]["has_unapplied_changes"] is False

    # Nothing else has read the run since: the state applies the date-owned transition itself.
    clock.today = start
    started = await state(client, run_id)
    assert (started["run_status"], started["modifiable"]) == ("active", True)


async def test_api_plans_06_identity_changes_are_immediate_and_survive_discard(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    cover = (await state(client, run.run_id))["run_plan"]["image_url"]

    def rename(draft: Draft) -> None:
        draft["name"] = "Upper focus"
        draft["accent"] = "rose"

    await edit_working_copy(client, run, rename)
    expect(
        await client.put(
            f"/api/plans/{run.plan_id}/image",
            content=JPEG,
            headers={"Content-Type": "image/jpeg"},
        )
    )

    renamed = await state(client, run.run_id)
    new_cover = renamed["run_plan"]["image_url"]
    assert new_cover != cover
    assert renamed["run_plan"] == {
        "plan_id": run.plan_id,
        "code": f"P{run.plan_id:03d}",
        "name": "Upper focus",
        "accent": "rose",
        "image_url": new_cover,
    }
    assert renamed["source_plan"]["name"] == library["name"]
    assert renamed["draft"]["has_unapplied_changes"] is False
    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    assert header["plan"]["name"] == "Upper focus"
    lock = renamed["draft"]["lock_version"]
    error(await discard(client, run.run_id, lock), 422, "run_plan_unchanged")

    await edit_working_copy(client, run, change_rep_range)
    discarded = expect(await discard(client, run.run_id, lock + 1))

    assert discarded["run_plan"] == renamed["run_plan"]
    artifact = await working_copy(client, run)
    assert (artifact["name"], artifact["accent"], artifact["image_url"]) == (
        "Upper focus",
        "rose",
        new_cover,
    )

    expect(await client.delete(f"/api/plans/{run.plan_id}/image"), 204)
    assert (await state(client, run.run_id))["run_plan"]["image_url"] is None


async def test_the_source_plan_is_null_once_the_library_plan_is_deleted(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    before = await state(client, run.run_id)

    expect(await client.delete(f"/api/plans/{library['id']}"), 204)

    assert await state(client, run.run_id) == {**before, "source_plan": None}


async def test_history_lists_applied_revisions_newest_first_with_their_events(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    run_plan_service: RunPlanService,
    clock: FrozenClock,
    library: dict[str, Any],
    spare_exercise: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, restructure(spare_exercise))
    second = await apply_working_copy(run_plan_service, run, note="Pec deck removed from the gym")
    await edit_working_copy(client, run, change_rep_range_of_legs)
    third = await apply_working_copy(run_plan_service, run)
    events = {
        row["to_plan_revision_id"]: row
        for row in await all_rows(
            db,
            """
            SELECT id, to_plan_revision_id FROM exec.plan_run_events
            WHERE plan_run_id = %s AND event_type = 'plan_revision_changed'
            """,
            run.run_id,
        )
    }
    assert set(events) == {second, third}

    result = await state(client, run.run_id)

    assert result["current_revision"]["plan_revision_id"] == third
    assert result["current_revision"]["revision_no"] == 3
    assert result["draft"]["revision_no"] == 4
    history = [
        {key: value for key, value in entry.items() if key != "released_at"}
        for entry in result["history"]
    ]
    # Two microcycles of Upper / rest / Lower, all four sessions still to come.
    nothing = {
        "sessions_added": 0,
        "sessions_removed": 0,
        "sessions_retained": 0,
        "analysis_rebased": 0,
        "analysis_discarded": 0,
    }
    assert history == [
        {
            "plan_revision_id": third,
            "revision_no": 3,
            "origin": "applied",
            "note": None,
            "event_id": events[third]["id"],
            "impact": {
                "sessions_rebound": 4,
                "exercises_added": 0,
                "exercises_retired": 0,
                **nothing,
            },
        },
        {
            "plan_revision_id": second,
            "revision_no": 2,
            "origin": "applied",
            "note": "Pec deck removed from the gym",
            "event_id": events[second]["id"],
            "impact": {
                "sessions_rebound": 4,
                "exercises_added": 1,
                "exercises_retired": 1,
                **nothing,
            },
        },
        {
            "plan_revision_id": run.released_id,
            "revision_no": 1,
            "origin": "copied_from_library",
            "note": None,
            "event_id": None,
            "impact": None,
        },
    ]


async def test_converted_runs_expose_their_state_and_revisions(
    client: httpx.AsyncClient,
    db: AsyncConnection,
) -> None:
    runs = await all_rows(db, "SELECT id, run_plan_id FROM exec.plan_runs ORDER BY id")
    assert runs
    with_change_events = 0
    for run in runs:
        result = await state(client, run["id"])
        assert result["modifiable"] is (result["run_status"] in {"scheduled", "active"})
        assert result["draft"]["has_unapplied_changes"] is False
        numbers = [entry["revision_no"] for entry in result["history"]]
        assert numbers == list(range(len(numbers), 0, -1))
        assert result["history"][-1]["origin"] == "copied_from_library"
        assert result["current_revision"]["revision_no"] == numbers[0]
        for entry in result["history"]:
            artifact = expect(await revision(client, run["id"], entry["plan_revision_id"]))
            assert artifact["status"] == "RELEASED" and artifact["id"] == run["run_plan_id"]
            if entry["event_id"] is not None:
                # A change event from before Apply existed: no impact summary.
                with_change_events += 1
                assert entry["origin"] == "applied" and entry["impact"] is None
        events = await all_rows(
            db,
            """
            SELECT id, details FROM exec.plan_run_events
            WHERE plan_run_id = %s AND event_type = 'plan_revision_changed' ORDER BY id
            """,
            run["id"],
        )
        assert sorted(
            (entry["event_id"], entry["note"])
            for entry in result["history"]
            if entry["event_id"] is not None
        ) == [(event["id"], event["details"]) for event in events]
        error(
            await discard(client, run["id"], result["draft"]["lock_version"]),
            422 if result["modifiable"] else 409,
            "run_plan_unchanged" if result["modifiable"] else "run_plan_not_modifiable",
        )
    # Run 1 of the dumps moved to a second revision, with its event.
    assert with_change_events >= 1


async def test_a_failed_discard_changes_nothing(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    library: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, change_rep_range)
    lock = (await state(client, run.run_id))["draft"]["lock_version"]
    before = await plan_snapshot(db, run.plan_id)

    async def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("copy failed after the draft was emptied")

    monkeypatch.setattr(run_plan_repository, "copy_revision", fail)
    with pytest.raises(RuntimeError, match="copy failed"):
        await discard(client, run.run_id, lock)

    assert await plan_snapshot(db, run.plan_id) == before


# --- Locking (``02`` §5): advisory -> run -> run plan -> draft ------------------------------

LOCKS = ("advisory", "run", "plan", "draft")


def lock_statement(lock: str, run: CreatedRun, *, nowait: bool = False) -> tuple[str, tuple]:
    if lock == "advisory":
        function = "pg_try_advisory_xact_lock" if nowait else "pg_advisory_xact_lock"
        return f"SELECT {function}(674202114, %s) AS taken", (run.run_id,)
    table, row_id = {
        "run": ("exec.plan_runs", run.run_id),
        "plan": ("plans.workout_plans", run.plan_id),
        "draft": ("plans.plan_revisions", run.draft_id),
    }[lock]
    suffix = " NOWAIT" if nowait else ""
    return f"SELECT id FROM {table} WHERE id = %s FOR UPDATE{suffix}", (row_id,)


async def is_free(db: AsyncConnection, lock: str, run: CreatedRun) -> bool:
    """Whether another transaction could take the lock now (``db`` is autocommit)."""
    statement, params = lock_statement(lock, run, nowait=True)
    try:
        row = await one(db, statement, *params)
    except errors.LockNotAvailable:
        return False
    return bool(row.get("taken", True))


@asynccontextmanager
async def holding(pool: DatabasePool, lock: str, run: CreatedRun) -> AsyncIterator[Any]:
    """Another transaction holding one of the locks until the block ends (then commits)."""
    async with pool.connection() as connection:
        async with connection.transaction():
            await connection.execute(*lock_statement(lock, run))
            yield connection


async def until_blocked(db: AsyncConnection, task: "asyncio.Task[httpx.Response]") -> None:
    for _ in range(250):
        assert not task.done(), f"the request did not wait: {task.result().text}"
        waiting = await one(
            db,
            """
            SELECT count(*) AS backends FROM pg_stat_activity
            WHERE datname = current_database() AND wait_event_type = 'Lock'
            """,
        )
        if waiting["backends"]:
            return
        await asyncio.sleep(0.02)
    pytest.fail("the request never waited for a lock")


@pytest.mark.parametrize("held", LOCKS)
async def test_discard_takes_its_locks_in_the_documented_order(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    clock: FrozenClock,
    library: dict[str, Any],
    held: str,
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, change_rep_range)
    lock = (await state(client, run.run_id))["draft"]["lock_version"]

    async with holding(pool, held, run):
        task = asyncio.create_task(discard(client, run.run_id, lock))
        await until_blocked(db, task)
        position = LOCKS.index(held)
        taken = {name: not await is_free(db, name, run) for name in LOCKS if name != held}
        assert taken == {name: LOCKS.index(name) < position for name in LOCKS if name != held}

    expect(await asyncio.wait_for(task, 10))


async def test_a_save_that_commits_first_makes_the_discard_stale(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, change_rep_range)
    lock = (await state(client, run.run_id))["draft"]["lock_version"]

    async with holding(pool, "plan", run) as saving:  # as save_draft does
        await saving.execute(
            "UPDATE plans.plan_revisions SET lock_version = lock_version + 1 WHERE id = %s",
            (run.draft_id,),
        )
        task = asyncio.create_task(discard(client, run.run_id, lock))
        await until_blocked(db, task)

    refusal = error(await asyncio.wait_for(task, 10), 409, "draft_version_conflict")
    assert refusal["details"] == {"current_lock_version": lock + 1}
    assert (await state(client, run.run_id))["draft"]["has_unapplied_changes"] is True


async def test_a_run_deleted_while_the_discard_waits_is_not_found(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    pool: DatabasePool,
    clock: FrozenClock,
    library: dict[str, Any],
) -> None:
    run = await create_run(client, db, library["revision_id"], clock)
    await edit_working_copy(client, run, change_rep_range)
    lock = (await state(client, run.run_id))["draft"]["lock_version"]

    async with holding(pool, "advisory", run):
        task = asyncio.create_task(discard(client, run.run_id, lock))
        await until_blocked(db, task)
        expect(await client.delete(f"{RUNS}/{run.run_id}"), 204)

    error(await asyncio.wait_for(task, 10), 404, "plan_run_not_found")
