"""``POST /api/v1/exec/plan-runs/{id}/run-plan/apply`` over HTTP (T3.4; ``04`` §1.3).

T-API-AP-01 (every refusal in the Execution error envelope) and T-API-AP-02 (no effective
date). The service-level behaviour is ``test_apply_sessions.py`` / ``test_apply_prescriptions.py``.
"""

from typing import Any

import httpx
from builders import expect
from conftest import FrozenClock
from psycopg import AsyncConnection
from test_apply_sessions import change_reps, drop_day, slugs, week
from test_identity import edit_working_copy
from test_run_creation import RUNS, CreatedRun, create_run, plan_snapshot, run_snapshot

from agonez_api.modules.plans.executability import APPLY_LEAD

__all__ = ["slugs", "week"]  # fixtures shared with the session tests


def apply_url(run_id: int) -> str:
    return f"{RUNS}/{run_id}/run-plan/apply"


async def versions(client: httpx.AsyncClient, run: CreatedRun) -> dict[str, int]:
    state = expect(await client.get(f"{RUNS}/{run.run_id}/run-plan"))
    return {
        "draft_lock_version": state["draft"]["lock_version"],
        "expected_applied_revision_id": state["current_revision"]["plan_revision_id"],
    }


def refusal(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The Execution envelope ``{"error": {code, message, details}}`` and nothing else."""
    body = expect(response, status)
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code, body
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return dict(body["error"])


async def test_apply_route_dry_run_apply_and_replay(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Push A", 0, 8, 12))
    payload = await versions(client, run)
    before = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    dry = expect(await client.post(apply_url(run.run_id), json={**payload, "dry_run": True}))

    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == before
    assert set(dry) == {
        "dry_run",
        "already_applied",
        "previous_revision",
        "applied_revision",
        "effective_on",
        "impact",
        "state",
    }
    assert (dry["dry_run"], dry["already_applied"]) == (True, False)
    assert dry["applied_revision"] == {
        "plan_revision_id": None,
        "revision_no": 2,
        "released_at": None,
    }
    assert dry["effective_on"] == clock.today.isoformat()
    assert set(dry["impact"]) == {
        "sessions",
        "workouts",
        "exercises",
        "prescriptions",
        "in_progress_session",
    }
    assert dry["state"]["draft"]["has_unapplied_changes"] is True

    real = expect(
        await client.post(apply_url(run.run_id), json={**payload, "note": "  More reps  "})
    )

    assert real["dry_run"] is False and real["impact"] == dry["impact"]
    applied_id = real["applied_revision"]["plan_revision_id"]
    assert applied_id is not None and real["applied_revision"]["released_at"] is not None
    assert real["previous_revision"] == {
        "plan_revision_id": payload["expected_applied_revision_id"],
        "revision_no": 1,
    }
    state = real["state"]
    assert state["current_revision"]["plan_revision_id"] == applied_id
    assert state["draft"]["has_unapplied_changes"] is False
    assert state["history"][0]["note"] == "More reps"
    assert (
        state["history"][0]["impact"]["sessions_rebound"] == (real["impact"]["sessions"]["rebound"])
    )
    # A retry of the same request is recognised and changes nothing (04 §3).
    replay = expect(await client.post(apply_url(run.run_id), json=payload))
    assert (replay["already_applied"], replay["impact"]) == (True, None)
    assert replay["applied_revision"]["plan_revision_id"] == applied_id


async def test_t_api_ap_01_every_refusal_uses_the_execution_envelope(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
) -> None:
    run = await create_run(client, db, week["revision_id"], clock, 2)
    payload = await versions(client, run)
    current = payload["expected_applied_revision_id"]

    for run_id in (99_999_999, 99_999_999_999):
        error = refusal(
            await client.post(apply_url(run_id), json=payload), 404, "plan_run_not_found"
        )
        assert error["details"] == {}
    error = refusal(
        await client.post(apply_url(run.run_id), json=payload), 422, "run_plan_unchanged"
    )
    assert error["details"] == {}
    error = refusal(
        await client.post(
            apply_url(run.run_id), json={**payload, "expected_applied_revision_id": run.draft_id}
        ),
        409,
        "run_plan_revision_conflict",
    )
    assert error["details"] == {"current_applied_revision_id": current, "current_revision_no": 1}

    await edit_working_copy(client, run, drop_day)
    error = refusal(
        await client.post(apply_url(run.run_id), json=payload), 409, "draft_version_conflict"
    )
    assert error["details"] == {"current_lock_version": payload["draft_lock_version"] + 1}
    payload = await versions(client, run)
    error = refusal(
        await client.post(apply_url(run.run_id), json=payload), 422, "run_plan_not_executable"
    )
    assert error["message"].startswith(APPLY_LEAD)
    assert (error["details"]["expected_days"], error["details"]["actual_days"]) == (7, 6)
    assert [issue["code"] for issue in error["details"]["issues"]] == ["day_count_changed"]
    assert set(error["details"]["issues"][0]) == {
        "code",
        "path",
        "day_ordinal",
        "slot_ordinal",
        "message",
    }

    for body in (
        {},
        {**payload, "draft_lock_version": 0},
        {**payload, "note": "x" * 501},
        {**payload, "dry_run": "sometimes"},
    ):
        error = refusal(
            await client.post(apply_url(run.run_id), json=body), 422, "request_validation"
        )
        assert error["details"]["issues"]

    header = expect(await client.get(f"{RUNS}/{run.run_id}/overview"))["run"]
    expect(
        await client.patch(
            f"{RUNS}/{run.run_id}",
            json={"status": "cancelled", "expected_version": header["version"]},
        )
    )
    error = refusal(
        await client.post(apply_url(run.run_id), json=payload), 409, "run_plan_not_modifiable"
    )
    assert error["details"] == {"run_status": "cancelled"}


async def test_t_api_ap_02_an_apply_has_no_effective_date(
    client: httpx.AsyncClient,
    db: AsyncConnection,
    clock: FrozenClock,
    week: dict[str, Any],
) -> None:
    """v1 limitation: no scheduled modifications. The extra field is refused, nothing is written."""
    run = await create_run(client, db, week["revision_id"], clock, 2)
    await edit_working_copy(client, run, change_reps("Push A", 0, 8, 12))
    payload = await versions(client, run)
    before = (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id))

    for extra in ({"effective_from": "2027-01-11"}, {"effective_on": "2027-01-11"}):
        error = refusal(
            await client.post(apply_url(run.run_id), json={**payload, **extra}),
            422,
            "request_validation",
        )
        assert [issue["type"] for issue in error["details"]["issues"]] == ["extra_forbidden"]

    assert (await plan_snapshot(db, run.plan_id), await run_snapshot(db, run.run_id)) == before
    state = expect(await client.get(f"{RUNS}/{run.run_id}/run-plan"))
    assert [entry["revision_no"] for entry in state["history"]] == [1]
