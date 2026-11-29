"""Destructive run-plan lifecycle acceptance scenario (T6.1, ``07`` §5 E2E-01…06).

The gate before the run-plan UI is enabled. It drives a disposable deployment over HTTP only
(desktop ``/api/v1/exec``, ``/api/v1/mobile``, ``/api/plans``; no frontend, no database access)
and checks the numbers, not only the status codes. It creates and deletes plans and runs and
finalizes workouts, so run it only against a database restored from a backup into a scratch
container, never against production:

    RUN_PLAN_ALLOW_DESTRUCTIVE_TEST=1 \
    RUN_PLAN_API_BASE_URL=http://127.0.0.1:18161 \
    .venv/bin/python tests/live_run_plan_scenarios.py

The base URL must be ``http://127.0.0.1`` on a port from 18161 to 18169 (the ports of the T6.1
disposable deployments); anything else is refused before the first request. The checks are
``assert`` statements: do not run it with ``python -O``.

Scenario (``T`` = the API's ``as_of``; one microcycle = 7 days, two microcycles):

- E2E-01: a new library plan "Push A" (day 0, three exercises) / "Pull A" (day 2, two) /
  "Legs A" (day 4, two), rest days 1, 3, 5, 6; a run from it starting ``T``; the coach saves
  next prescriptions on the desktop (Push A ×3 for microcycle 2, Pull A slot 0, Legs A slot 0);
  the phone prepares, starts, records and finalizes session 1 (Push A on ``T``).
- E2E-02: the run plan's working copy: Push A slot 0 gets another exercise, Push A slot 1 a
  fourth set, the rest day 1 gets a new workout "Arms", "Legs A" is removed, Pull A loses
  slot 1 and moves from day 2 to day 3. Dry run, then Apply with a note; exact impact counts;
  session 1's prescription and performance unchanged (hash and ETag); a prescription save for
  the retired exercise is refused (409 ``not_next_session``); the analysis queue has no last
  summary for the replaced exercise.
- E2E-03: the phone prepares Push A of microcycle 2 with the new structure (replaced exercise
  without a load default, four sets on slot 1, slot 2's rebased loads), starts it off schedule
  and finalizes it.
- E2E-04: the library plan is edited and then deleted: the run is unaffected.
- E2E-05: the run's current definition is promoted to a library plan, a second run starts from
  it, a change is applied to the second run: the first run and the promoted plan are unaffected.
- E2E-06: the first run is deleted: its run plan is gone, the promoted plan remains.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

BASE_URL = os.getenv("RUN_PLAN_API_BASE_URL", "http://127.0.0.1:18161")
ALLOWED_PORTS = range(18161, 18170)
DEVICE = UUID("00000000-0000-4000-8000-0000000006e1")
TAG = uuid4().hex[:6]
RUNS = "/api/v1/exec/plan-runs"
MICROCYCLE_DAYS = 7
APPLY_NOTE = "T6.1: new Push A exercise, a fourth set, Arms added, Legs A removed, Pull A moved"

Json = Any


# --- HTTP --------------------------------------------------------------------------------------


def guard() -> None:
    """Refuse to run unless explicitly allowed and pointed at a disposable local deployment.

    ``SystemExit``, not ``assert``: the guard must also hold under ``python -O``.
    """
    if os.getenv("RUN_PLAN_ALLOW_DESTRUCTIVE_TEST") != "1":
        raise SystemExit("Refusing to mutate a database without RUN_PLAN_ALLOW_DESTRUCTIVE_TEST=1")
    url = urllib.parse.urlsplit(BASE_URL)
    if url.scheme != "http" or url.hostname != "127.0.0.1":
        raise SystemExit(f"Refusing base URL {BASE_URL!r}: only http://127.0.0.1 is allowed")
    if url.port not in ALLOWED_PORTS or url.path not in ("", "/") or url.query or url.username:
        raise SystemExit(
            f"Refusing base URL {BASE_URL!r}: only http://127.0.0.1:<18161-18169> is allowed"
            " (disposable deployments)"
        )


def request(
    method: str, path: str, payload: Json = None, headers: dict[str, str] | None = None
) -> tuple[int, Json, dict[str, str]]:
    body = json.dumps(payload).encode() if payload is not None else None
    outgoing_headers = {
        "Accept-Language": "en",
        "X-Agonez-Client": "live-run-plan-acceptance/1",
        "X-Agonez-Device-Id": str(DEVICE),
    }
    if body is not None:
        outgoing_headers["Content-Type"] = "application/json"
    outgoing_headers.update(headers or {})
    outgoing = urllib.request.Request(
        BASE_URL.rstrip("/") + path, data=body, headers=outgoing_headers, method=method
    )
    try:
        with urllib.request.urlopen(outgoing, timeout=60) as response:
            content = response.read()
            return (
                response.status,
                json.loads(content) if content else None,
                {key.lower(): value for key, value in response.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        content = exc.read()
        try:
            decoded = json.loads(content) if content else None
        except ValueError:
            decoded = content.decode(errors="replace")[:500]
        return exc.code, decoded, {key.lower(): value for key, value in exc.headers.items()}


def expect(method: str, path: str, status: int = 200, payload: Json = None) -> Json:
    actual, body, _ = request(method, path, payload)
    assert actual == status, f"{method} {path}: expected {status}, got {actual}: {body}"
    return body


def error_of(method: str, path: str, status: int, code: str, payload: Json = None) -> Json:
    """The Execution envelope's ``error`` of a refusal with this status and code."""
    body = expect(method, path, status, payload)
    assert body["error"]["code"] == code, body
    return body["error"]


def digest(value: Json) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def check(condition: bool, message: str, *context: Any) -> None:
    assert condition, f"{message}: {context}" if context else message


def same(actual: Any, wanted: Any, message: str) -> None:
    assert actual == wanted, f"{message}:\n  expected {wanted!r}\n  actual   {actual!r}"


# --- Plan payloads -----------------------------------------------------------------------------


def set_payload(ordinal: int) -> dict[str, Any]:
    return {
        "id": None,
        "ordinal": ordinal,
        "reps": {"min": 6, "max": 10},
        "rir": "RIR2",
        "role": "working",
    }


def slot_payload(ordinal: int, slug: str, sets: int = 3) -> dict[str, Any]:
    return {
        "id": None,
        "ordinal": ordinal,
        "name": None,
        "description": None,
        "goal": None,
        "role": "PRIMARY_PROGRESSIVE",
        "volume_axis": None,
        "target_muscle_slugs": [],
        "variants": [
            {
                "id": None,
                "ordinal": 0,
                "variant_type": "DEFAULT",
                "exercise_slug": slug,
                "sets": [set_payload(index) for index in range(sets)],
            }
        ],
    }


def unit_payload(name: str, slugs: list[str]) -> dict[str, Any]:
    return {
        "id": None,
        "name": name,
        "description": None,
        "warmup_notes": None,
        "stretch_notes": None,
        "exercise_slots": [slot_payload(index, slug) for index, slug in enumerate(slugs)],
    }


def day_payload(ordinal: int, workout: tuple[str, list[str]] | None) -> dict[str, Any]:
    return {
        "id": None,
        "ordinal": ordinal,
        "weekday": None,
        "name": workout[0] if workout else "Rest",
        "description": None,
        "icon": None,
        "workout_unit": unit_payload(*workout) if workout else None,
    }


def workout_of(draft: Json, name: str) -> dict[str, Any]:
    return next(
        day["workout_unit"]
        for day in draft["days"]
        if day["workout_unit"] and day["workout_unit"]["name"] == name
    )


def renumber(items: list[dict[str, Any]]) -> None:
    for ordinal, item in enumerate(items):
        item["ordinal"] = ordinal


def definition(artifact: Json) -> list[Any]:
    """A plan definition without row ids: what a promotion must copy exactly."""
    return [
        (
            day["ordinal"],
            day["workout_unit"] and day["workout_unit"]["name"],
            [
                (
                    slot["ordinal"],
                    slot["role"],
                    [
                        (
                            variant["variant_type"],
                            variant["exercise_slug"],
                            [
                                (item["ordinal"], item["reps"], item["rir"], item["role"])
                                for item in variant["sets"]
                            ],
                        )
                        for variant in slot["variants"]
                    ],
                )
                for slot in (day["workout_unit"] or {"exercise_slots": []})["exercise_slots"]
            ],
        )
        for day in artifact["days"]
    ]


# --- Reads -------------------------------------------------------------------------------------


def exercise_slugs(count: int) -> list[str]:
    """Catalog slugs the library already prescribes (executable plans use them), in order."""
    slugs: list[str] = []
    plans = expect("GET", "/api/plans")["items"]
    for plan in sorted(plans, key=lambda item: item["id"]):
        if plan["scope"] != "library":
            continue
        for day in expect("GET", f"/api/plans/{plan['id']}/draft")["days"]:
            for slot in (day["workout_unit"] or {"exercise_slots": []})["exercise_slots"]:
                for variant in slot["variants"]:
                    slug = variant["exercise_slug"]
                    if variant["variant_type"] == "DEFAULT" and variant["sets"] and slug:
                        if slug not in slugs:
                            slugs.append(slug)
    check(len(slugs) >= count, f"the library prescribes only {len(slugs)} exercises")
    return slugs[:count]


def sessions_of(run_id: int) -> list[tuple[str, int, str, str]]:
    """``(workout, microcycle, date, status)`` of every session, in calendar order."""
    overview = expect("GET", f"{RUNS}/{run_id}/overview")
    rows = [
        (item["workout_name"], cycle["ordinal"], item["scheduled_date"], item["status"])
        for cycle in overview["microcycles"]
        for item in cycle["sessions"]
    ]
    return sorted(rows, key=lambda row: (row[2], row[0]))


def session_ids(run_id: int) -> dict[tuple[str, int], int]:
    overview = expect("GET", f"{RUNS}/{run_id}/overview")
    return {
        (item["workout_name"], cycle["ordinal"]): item["session_id"]
        for cycle in overview["microcycles"]
        for item in cycle["sessions"]
    }


def queue_rows(run_id: int) -> dict[tuple[str, int], dict[str, Any]]:
    """Analysis queue exercises by ``(workout, slot ordinal)``."""
    queue = expect("GET", f"{RUNS}/{run_id}/analysis/queue")
    return {
        (workout["workout_name"], item["slot_ordinal"]): item
        for workout in queue["workouts"]
        for item in workout["exercises"]
    }


def run_view(run_id: int) -> dict[str, Any]:
    """Everything the desktop shows of a run, for "unaffected" comparisons."""
    base = f"{RUNS}/{run_id}"
    state = expect("GET", f"{base}/run-plan")
    queue = expect("GET", f"{base}/analysis/queue")
    traces = sorted(
        {
            item["exercise_trace_id"]
            for workout in queue["workouts"]
            for item in workout["exercises"]
        }
    )
    workouts = expect("GET", f"{base}/workout-traces")
    return {
        "overview": expect("GET", f"{base}/overview"),
        "run_plan": state,
        "revisions": {
            entry["plan_revision_id"]: expect(
                "GET", f"{base}/run-plan/revisions/{entry['plan_revision_id']}"
            )
            for entry in state["history"]
        },
        "working_copy": expect("GET", f"/api/plans/{state['run_plan']['plan_id']}/draft"),
        "microcycles": expect("GET", f"{base}/microcycles"),
        "calendar": expect("GET", f"{base}/calendar"),
        "events": expect("GET", f"{base}/events"),
        "queue": queue,
        "workout_traces": workouts,
        "workout_trace": {
            item["workout_trace_id"]: expect(
                "GET", f"{base}/workout-traces/{item['workout_trace_id']}"
            )
            for item in workouts["items"]
        },
        "exercise_traces": {
            trace: expect("GET", f"{base}/exercise-traces/{trace}") for trace in traces
        },
        "load_series": expect("GET", f"{base}/load-series"),
    }


def without_source_plan(view: dict[str, Any]) -> dict[str, Any]:
    """The view with the library-plan links blanked (deleting the library plan clears them)."""
    view = copy.deepcopy(view)
    view["overview"]["run"]["source_plan"] = None
    view["run_plan"]["source_plan"] = None
    view["working_copy"]["source_plan_id"] = None
    for revision in view["revisions"].values():
        revision["source_plan_id"] = None
    return view


def assert_unchanged(before: dict[str, Any], after: dict[str, Any], message: str) -> None:
    changed = differences(before, after)
    assert not changed, f"{message}: {len(changed)} differences:\n  " + "\n  ".join(changed[:40])


# --- Mobile ------------------------------------------------------------------------------------


def prepare(session_id: int) -> Json:
    return expect("POST", f"/api/v1/mobile/sessions/{session_id}/prescription/fallback")


def start(
    prescription: Json,
    on: date,
    *,
    off_schedule: bool = False,
    expected_session_id: int | None = None,
    missing: bool = True,
) -> tuple[UUID, Json]:
    workout_id = uuid4()
    payload: dict[str, Any] = {
        "workout_id": str(workout_id),
        "session_id": prescription["session_id"],
        "prescription_version": prescription["prescription_version"],
        "started_at": f"{on.isoformat()}T17:00:00+00:00",
        "allow_missing_loads": missing,
    }
    if off_schedule:
        payload["off_schedule"] = {
            "mode": "next_track_exposure",
            "acknowledged": True,
            "selected_from": "live_t61",
            "expected_session_id": expected_session_id,
        }
    snapshot = expect("POST", "/api/v1/mobile/workouts", 201, payload)
    retry = expect("POST", "/api/v1/mobile/workouts", 200, payload)
    same(retry["workout_id"], snapshot["workout_id"], "start retry returns the same workout")
    return workout_id, snapshot


def record_and_finalize(
    workout_id: UUID, snapshot: Json, prescription: Json, on: date, loads: list[float]
) -> Json:
    """Perform every prescribed set (``loads[i]`` for exercise ``i`` when it has no load)."""
    at = f"{on.isoformat()}T17:00:00+00:00"
    performance_ids = {
        item["exercise_prescription_id"]: item["exercise_performance_id"]
        for item in snapshot["performance"]["exercises"]
    }
    operations: list[dict[str, Any]] = []
    for index, exercise in enumerate(prescription["exercises"]):
        for item in exercise["sets"]:
            load = item["prescribed_load_kg"]
            operations.append(
                {
                    "type": "upsert_set",
                    "data": {
                        "set_performance_id": str(
                            uuid5(workout_id, f"set:{item['set_prescription_id']}")
                        ),
                        "exercise_performance_id": performance_ids[
                            exercise["exercise_prescription_id"]
                        ],
                        "exercise_prescription_id": exercise["exercise_prescription_id"],
                        "prescribed_set_id": item["set_prescription_id"],
                        "ordinal": item["ordinal"],
                        "status": "performed",
                        "load_kg": loads[index] if load is None else load,
                        "repetitions": item["rep_min"],
                        "rir": item["target_rir"],
                        "performed_at": at,
                    },
                }
            )
    operations.append({"type": "set_workout_comment", "data": {"comment": "T6.1 live"}})
    ops = [
        {"op_id": str(uuid4()), "seq": seq, "at": at, **item}
        for seq, item in enumerate(operations, start=1)
    ]
    path = f"/api/v1/mobile/workouts/{workout_id}"
    synced = expect(
        "POST",
        f"{path}/ops",
        200,
        {"lease_epoch": snapshot["lease"]["epoch"], "base_seq": 0, "ops": ops},
    )
    rejected = [item for item in synced["results"] if item["status"] != "applied"]
    same(rejected, [], "every operation is applied")
    finalize = {
        "lease_epoch": snapshot["lease"]["epoch"],
        "final_seq": len(ops),
        "finished_at": f"{on.isoformat()}T18:00:00+00:00",
        "unrecorded": "mark_not_performed",
        "acknowledged_incomplete": False,
    }
    finalized = expect("POST", f"{path}/finalize", 200, finalize)
    same(expect("POST", f"{path}/finalize", 200, finalize), finalized, "finalize retry")
    return finalized


def session_record(run_id: int, session_id: int, workout_id: UUID) -> tuple[Json, Json]:
    """A finalized session's prescription and performance, and the phone's whole snapshot.

    The phone's frozen snapshot (prescription without setup notes, performance) and every
    desktop exposure of the session (each exercise trace's ``exposures`` entry).
    """
    snapshot = expect("GET", f"/api/v1/mobile/workouts/{workout_id}")
    queue = expect("GET", f"{RUNS}/{run_id}/analysis/queue")
    traces = {item["exercise_trace_id"] for w in queue["workouts"] for item in w["exercises"]}
    workouts = expect("GET", f"{RUNS}/{run_id}/workout-traces")["items"]
    for workout in workouts:  # retired workouts are not in the queue
        detail = expect("GET", f"{RUNS}/{run_id}/workout-traces/{workout['workout_trace_id']}")
        traces |= {column["exercise_trace_id"] for column in detail.get("columns", [])}
    exposures = []
    for trace in sorted(traces):
        body = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace}")
        exposures += [
            {"trace": trace, **item}
            for item in body["exposures"]
            if item["session"]["session_id"] == session_id
        ]
    # Setup notes are standing notes, not part of the prescription ("not frozen at start",
    # editing one "never changes prescription_version"); an Apply adds an empty one for a new
    # exercise of the track, so they are left out.
    prescription = copy.deepcopy(snapshot["prescription"])
    for exercise in prescription["exercises"]:
        exercise.pop("setup_notes", None)
    record = {
        "status": snapshot["status"],
        "prescription": prescription,
        "performance": snapshot["performance"],
        "exposures": exposures,
    }
    return record, snapshot


def differences(before: Json, after: Json, path: str = "$") -> list[str]:
    """JSON paths where two values differ (for the failure message of a hash comparison)."""
    if isinstance(before, dict) and isinstance(after, dict):
        found: list[str] = []
        for key in sorted(set(before) | set(after), key=str):
            found += differences(before.get(key), after.get(key), f"{path}.{key}")
        return found
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        found = []
        for index, (left, right) in enumerate(zip(before, after, strict=True)):
            found += differences(left, right, f"{path}[{index}]")
        return found
    return [] if before == after else [f"{path}: {before!r} -> {after!r}"]


def same_record(before: Json, after: Json, message: str) -> None:
    """Equal hashes of two session records; the differing paths when not."""
    assert digest(before) == digest(after), (
        f"{message}: hash {digest(before)[:12]} -> {digest(after)[:12]}:\n  "
        + "\n  ".join(differences(before, after)[:40])
    )


# --- Scenario ----------------------------------------------------------------------------------


class Timer:
    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.last = self.started

    def lap(self, label: str) -> None:
        now = time.perf_counter()
        print(f"{label} passed ({now - self.last:.1f} s)")
        self.last = now


def main() -> None:
    guard()
    timer = Timer()
    as_of = date.fromisoformat(expect("GET", RUNS)["as_of"])
    a, b, c, d, e, f, g, h, replacement, spare = exercise_slugs(10)
    print(f"as_of {as_of}, base URL {BASE_URL}, tag {TAG}")

    # --- E2E-01: library plan -> run -> session 1 on the phone ---------------------------------
    created = expect("POST", "/api/plans", 201, {"name": f"T6.1 lifecycle {TAG}"})
    created["days"] = [
        day_payload(0, ("Push A", [a, b, c])),
        day_payload(1, None),
        day_payload(2, ("Pull A", [d, e])),
        day_payload(3, None),
        day_payload(4, ("Legs A", [f, g])),
        day_payload(5, None),
        day_payload(6, None),
    ]
    library = expect("PUT", f"/api/plans/{created['id']}/draft", 200, created)
    library_id = library["id"]
    same(library["scope"], "library", "new plan scope")
    overview = expect(
        "POST",
        RUNS,
        201,
        {
            "plan_revision_id": library["revision_id"],
            "name": f"T6.1 lifecycle run {TAG}",
            "starts_on": as_of.isoformat(),
            "microcycle_count": 2,
        },
    )
    run_id = overview["run"]["plan_run_id"]
    run_plan_id = overview["run"]["plan"]["plan_id"]
    check(run_plan_id != library_id, "the run executes its own copy", run_plan_id)
    same(overview["run"]["source_plan"]["plan_id"], library_id, "run source plan")
    same(overview["run"]["microcycle_duration_days"], MICROCYCLE_DAYS, "microcycle length")
    state = expect("GET", f"{RUNS}/{run_id}/run-plan")
    same(
        (
            state["run_status"],
            state["modifiable"],
            state["current_revision"]["revision_no"],
            state["draft"]["revision_no"],
            state["draft"]["has_unapplied_changes"],
            [entry["origin"] for entry in state["history"]],
        ),
        ("active", True, 1, 2, False, ["copied_from_library"]),
        "run-plan state of a new run",
    )
    same(
        expect("GET", f"/api/plans/{run_plan_id}/draft")["plan_run_id"],
        run_id,
        "working copy belongs to the run",
    )
    revision_1 = state["current_revision"]["plan_revision_id"]
    same(
        definition(expect("GET", f"{RUNS}/{run_id}/run-plan/revisions/{revision_1}")),
        definition(library),
        "revision 1 is the library definition",
    )
    day = timedelta(days=1)
    t = as_of
    same(
        sessions_of(run_id),
        [
            ("Push A", 1, str(t), "scheduled"),
            ("Pull A", 1, str(t + 2 * day), "scheduled"),
            ("Legs A", 1, str(t + 4 * day), "scheduled"),
            ("Push A", 2, str(t + 7 * day), "scheduled"),
            ("Pull A", 2, str(t + 9 * day), "scheduled"),
            ("Legs A", 2, str(t + 11 * day), "scheduled"),
        ],
        "sessions of the new run",
    )
    ids = session_ids(run_id)

    context = expect("GET", f"/api/v1/mobile/context?plan_run_id={run_id}")
    same(context["expected_session"]["session_id"], ids["Push A", 1], "expected session today")
    first = prepare(ids["Push A", 1])
    same(
        [(item["exercise"]["slug"], len(item["sets"])) for item in first["exercises"]],
        [(a, 3), (b, 3), (c, 3)],
        "session 1 prescription",
    )
    workout_1, snapshot = start(first, t)
    finalized = record_and_finalize(workout_1, snapshot, first, t, [60.0, 40.0, 25.0])
    same(
        (finalized["summary"]["prescribed_sets"], finalized["summary"]["performed_sets"]),
        (9, 9),
        "session 1 summary",
    )
    same(sessions_of(run_id)[0][3], "completed", "session 1 status")
    record_1, snapshot_1 = session_record(run_id, ids["Push A", 1], workout_1)
    print(f"session 1 recorded: hash {digest(record_1)[:12]}")

    # The coach's desktop work before the change: next prescriptions of five exercises.
    rows = queue_rows(run_id)
    trace = {key: row["exercise_trace_id"] for key, row in rows.items()}
    same(rows["Push A", 0]["last_summary"]["top_load_kg"], 60.0, "queue summary before the change")
    saved_loads = {
        ("Push A", 0): 62.5,  # its exercise is replaced: discarded (exercise_changed)
        ("Push A", 1): 42.5,  # gets a fourth set: discarded (set_structure_changed)
        ("Push A", 2): 27.5,  # unchanged: rebased with its loads
        ("Pull A", 0): 50.0,  # its workout moves: rebased
        ("Legs A", 0): 80.0,  # its workout is removed: discarded (workout_removed)
    }
    targets: dict[tuple[str, int], int] = {}
    for key, load in saved_loads.items():
        nxt = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace[key]}/next")
        same(nxt["state"], "editable", f"next of {key}")
        targets[key] = nxt["target"]["session_id"]
        expect(
            "PUT",
            f"{RUNS}/{run_id}/sessions/{targets[key]}/exercise-prescriptions/{trace[key]}",
            200,
            {
                "based_on_exercise_performance_id": (nxt["basis"] or {}).get(
                    "exercise_performance_id"
                ),
                "sets": [
                    {"ordinal": item["ordinal"], "load_kg": load, "comment": None}
                    for item in nxt["plan_sets"]
                ],
                "prescription_comment": "T6.1 coach",
                "expected_version": None,
            },
        )
    same(
        targets,
        {
            ("Push A", 0): ids["Push A", 2],
            ("Push A", 1): ids["Push A", 2],
            ("Push A", 2): ids["Push A", 2],
            ("Pull A", 0): ids["Pull A", 1],
            ("Legs A", 0): ids["Legs A", 1],
        },
        "prescription targets",
    )
    workout_tracks = {
        item["workout_name"]: item["workout_trace_id"]
        for item in expect("GET", f"{RUNS}/{run_id}/workout-traces")["items"]
    }
    timer.lap("E2E-01 library plan, run, session 1 on the phone")

    # --- E2E-02: edit the run plan, dry run, Apply -----------------------------------------------
    draft = expect("GET", f"/api/plans/{run_plan_id}/draft")
    same((draft["scope"], draft["plan_run_id"]), ("run", run_id), "working copy scope")
    push = workout_of(draft, "Push A")
    push["exercise_slots"][0]["variants"][0]["exercise_slug"] = replacement
    sets = push["exercise_slots"][1]["variants"][0]["sets"]
    sets.append({**sets[-1], "id": None})
    renumber(sets)
    pull = workout_of(draft, "Pull A")
    del pull["exercise_slots"][1]
    draft["days"][1]["workout_unit"] = unit_payload("Arms", [h])
    same(draft["days"][4]["workout_unit"]["name"], "Legs A", "day 4 holds Legs A")
    draft["days"][4]["workout_unit"] = None
    draft["days"][2], draft["days"][3] = draft["days"][3], draft["days"][2]
    renumber(draft["days"])
    saved = expect("PUT", f"/api/plans/{run_plan_id}/draft", 200, draft)
    state = expect("GET", f"{RUNS}/{run_id}/run-plan")
    same(state["draft"]["has_unapplied_changes"], True, "unapplied changes after the save")
    same(state["draft"]["lock_version"], saved["lock_version"], "draft lock version")
    payload = {
        "draft_lock_version": state["draft"]["lock_version"],
        "expected_applied_revision_id": state["current_revision"]["plan_revision_id"],
        "note": f"  {APPLY_NOTE}  ",
    }
    before_dry = run_view(run_id)
    dry = expect("POST", f"{RUNS}/{run_id}/run-plan/apply", 200, {**payload, "dry_run": True})
    assert_unchanged(before_dry, run_view(run_id), "a dry run changes nothing")
    same(
        (dry["dry_run"], dry["already_applied"], dry["applied_revision"]),
        (True, False, {"plan_revision_id": None, "revision_no": 2, "released_at": None}),
        "dry run result",
    )
    same(dry["state"], state, "dry run returns the unchanged state")

    applied = expect("POST", f"{RUNS}/{run_id}/run-plan/apply", 200, payload)
    impact = applied["impact"]
    same(applied["effective_on"], str(as_of), "effective on")
    same(
        applied["previous_revision"],
        {"plan_revision_id": payload["expected_applied_revision_id"], "revision_no": 1},
        "previous revision",
    )
    same(applied["applied_revision"]["revision_no"], 2, "applied revision number")
    same(
        impact["sessions"],
        {
            "rebound": 3,  # Pull A 1 and 2, Push A 2
            "redated": 1,  # Pull A 2: day 2 -> day 3 (microcycle 1 keeps its dates)
            "added": 2,  # Arms on days 1 and 8
            "removed": 2,  # Legs A 1 and 2
            "retained": 0,
            "redate_skipped": 0,
            "deferred_to_next_microcycle": 0,
            "untouched_executed": 1,  # session 1
        },
        "impact.sessions",
    )
    arms_track = impact["workouts"]["added"][0]["workout_trace_id"]
    same(
        impact["workouts"],
        {
            "added": [{"workout_trace_id": arms_track, "name": "Arms"}],
            "retired": [
                {
                    "workout_trace_id": workout_tracks["Legs A"],
                    "name": "Legs A",
                    "sessions_removed": 2,
                    "sessions_retained": 0,
                }
            ],
        },
        "impact.workouts",
    )
    check(isinstance(arms_track, int), "the new workout has a trace", arms_track)
    retired_exercise = impact["exercises"]["retired"]
    same(
        (impact["exercises"]["added"], [item["exercise_trace_id"] for item in retired_exercise]),
        ([], [trace["Pull A", 1]]),
        "impact.exercises (the replaced exercise keeps its track)",
    )
    same(
        (retired_exercise[0]["workout_trace_id"], retired_exercise[0]["workout_name"]),
        (workout_tracks["Pull A"], "Pull A"),
        "retired exercise's workout",
    )
    prescriptions = impact["prescriptions"]
    same(
        (prescriptions["fallback_cleared"], prescriptions["analysis_rebased"]),
        (0, 2),
        "fallback cleared, analysis rebased (Push A slot 2, Pull A slot 0)",
    )
    discarded = sorted(
        (
            item["session_id"],
            item["scheduled_date"],
            item["exercise_trace_id"],
            item["reason"],
            item["loads_kg"],
        )
        for item in prescriptions["analysis_discarded"]
    )
    same(
        discarded,
        sorted(
            [
                (
                    ids["Push A", 2],
                    str(t + 7 * day),
                    trace["Push A", 0],
                    "exercise_changed",
                    [62.5] * 3,
                ),
                (
                    ids["Push A", 2],
                    str(t + 7 * day),
                    trace["Push A", 1],
                    "set_structure_changed",
                    [42.5] * 3,
                ),
                (
                    ids["Legs A", 1],
                    str(t + 4 * day),
                    trace["Legs A", 0],
                    "workout_removed",
                    [80.0] * 3,
                ),
            ]
        ),
        "impact.prescriptions.analysis_discarded",
    )
    check(
        all(item["name"] for item in prescriptions["analysis_discarded"]),
        "discarded items are named",
        prescriptions["analysis_discarded"],
    )
    same(impact["in_progress_session"], None, "no workout in progress")

    def without_created_ids(value: Json) -> Json:
        value = copy.deepcopy(value)
        for item in value["workouts"]["added"]:
            item["workout_trace_id"] = None
        for item in value["exercises"]["added"]:
            item["exercise_trace_id"] = None
        return value

    same(dry["impact"], without_created_ids(impact), "the dry run reported the real impact")

    state = applied["state"]
    same(
        (
            state["current_revision"]["plan_revision_id"],
            state["current_revision"]["revision_no"],
            state["draft"]["revision_no"],
            state["draft"]["has_unapplied_changes"],
        ),
        (applied["applied_revision"]["plan_revision_id"], 2, 3, False),
        "state after Apply",
    )
    same(
        state["current_revision"]["summary"],
        {"days": 7, "workouts": 3, "exercises": 5, "sets": 16},
        "current revision summary",
    )
    entry = state["history"][0]
    same(
        (entry["origin"], entry["note"], entry["revision_no"]),
        ("applied", APPLY_NOTE, 2),
        "history entry",
    )
    same(
        entry["impact"],
        {
            "sessions_rebound": 3,
            "sessions_added": 2,
            "sessions_removed": 2,
            "sessions_retained": 0,
            "exercises_added": 0,
            "exercises_retired": 1,
            "analysis_rebased": 2,
            "analysis_discarded": 3,
        },
        "history impact summary",
    )
    same(
        sessions_of(run_id),
        [
            ("Push A", 1, str(t), "completed"),
            ("Arms", 1, str(t + day), "scheduled"),
            ("Pull A", 1, str(t + 2 * day), "scheduled"),
            ("Push A", 2, str(t + 7 * day), "scheduled"),
            ("Arms", 2, str(t + 8 * day), "scheduled"),
            ("Pull A", 2, str(t + 10 * day), "scheduled"),
        ],
        "sessions after Apply",
    )
    same(
        [(item["revision_no"], item["note"]) for item in state["history"]],
        [(2, APPLY_NOTE), (1, None)],
        "history",
    )
    events = expect("GET", f"{RUNS}/{run_id}/events")
    same(
        sum(1 for item in events["items"] if item["event_type"] == "plan_revision_changed"),
        1,
        "one change event",
    )
    replay = expect("POST", f"{RUNS}/{run_id}/run-plan/apply", 200, payload)
    same((replay["already_applied"], replay["impact"]), (True, None), "retry is a replay")

    # Session 1 is history: same prescription and performance, same snapshot version.
    record_after, snapshot_after = session_record(run_id, ids["Push A", 1], workout_1)
    same_record(record_1, record_after, "session 1 prescription/performance hash")
    # The snapshot's ETag hashes the whole body, standing setup notes included, so it changes
    # once (the Apply added the new exercise's empty note); nothing else may differ.
    same(
        [path for path in differences(snapshot_1, snapshot_after) if ".setup_notes" not in path],
        [],
        "session 1 snapshot differs in setup notes only",
    )

    # A save for the retired exercise is refused (FIX-retired-save) and writes nothing.
    retired_next = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace['Pull A', 1]}/next")
    same(
        (retired_next["state"], retired_next["blocked_reason"]),
        ("none", "no_future_session"),
        "next of the retired exercise",
    )
    pull_before = expect("GET", f"/api/v1/mobile/sessions/{ids['Pull A', 1]}/prescription")
    refusal = error_of(
        "PUT",
        f"{RUNS}/{run_id}/sessions/{ids['Pull A', 1]}/exercise-prescriptions/{trace['Pull A', 1]}",
        409,
        "not_next_session",
        {
            "based_on_exercise_performance_id": None,
            "sets": [{"ordinal": index, "load_kg": 30.0, "comment": None} for index in range(3)],
            "prescription_comment": "stale editor",
            "expected_version": None,
        },
    )
    same(refusal["details"], {"current_target_session_id": None}, "retired save refusal")
    same(
        expect("GET", f"/api/v1/mobile/sessions/{ids['Pull A', 1]}/prescription"),
        pull_before,
        "the refused save wrote nothing",
    )
    legs_next = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace['Legs A', 0]}/next")
    same(legs_next["state"], "none", "next of a removed workout's exercise")

    # The queue: the replaced exercise has no last summary (FIX-queue-summary).
    rows = queue_rows(run_id)
    same(
        sorted(rows),
        [("Arms", 0), ("Pull A", 0), ("Push A", 0), ("Push A", 1), ("Push A", 2)],
        "queue rows after Apply (retired ones left out)",
    )
    same(
        rows["Push A", 0]["exercise_trace_id"], trace["Push A", 0], "replaced slot keeps its track"
    )
    same(rows["Push A", 0]["last_summary"], None, "queue summary of the replaced exercise")
    same(rows["Push A", 1]["last_summary"]["top_load_kg"], 40.0, "kept exercise keeps its summary")
    same(rows["Pull A", 0]["prescription_saved"], True, "rebased Pull A prescription")
    traces_now = expect("GET", f"{RUNS}/{run_id}/workout-traces")["items"]
    same(
        [(item["workout_name"], item["retired"]) for item in traces_now][-1],
        ("Legs A", True),
        "removed workout listed last, retired",
    )
    timer.lap("E2E-02 edit, dry run, Apply")

    # --- E2E-03: the next Push A on the phone, with the new structure ----------------------------
    replaced_next = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace['Push A', 0]}/next")
    same(replaced_next["target"]["session_id"], ids["Push A", 2], "next of the replaced exercise")
    same(
        (
            replaced_next["prescription"],
            replaced_next["defaults"]["from_previous_prescription"],
            replaced_next["defaults"]["from_previous_performance"],
        ),
        (None, [None] * 3, [None] * 3),
        "the replaced exercise has no load default",
    )
    kept_next = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace['Push A', 1]}/next")
    same(len(kept_next["plan_sets"]), 4, "four sets on Push A slot 1")
    same(kept_next["defaults"]["from_previous_performance"][:3], [40.0] * 3, "kept defaults")

    context = expect("GET", f"/api/v1/mobile/context?plan_run_id={run_id}")
    expected_now = (context["expected_session"] or {}).get("session_id")
    second = prepare(ids["Push A", 2])
    same(
        [(item["exercise"]["slug"], len(item["sets"])) for item in second["exercises"]],
        [(replacement, 3), (b, 4), (c, 3)],
        "Push A 2 prescription: new structure",
    )
    same(second["source"], "hybrid", "rebased analysis row + plan fallback")
    loads = [
        [item["prescribed_load_kg"] for item in exercise["sets"]]
        for exercise in second["exercises"]
    ]
    same(loads[0], [None] * 3, "no load default for the replaced exercise")
    check(all(load is not None for load in loads[1]), "fallback loads for the kept exercise", loads)
    same(loads[2], [27.5] * 3, "rebased analysis loads")
    print(f"Push A 2 prepared loads per exercise: {loads}")
    workout_2, snapshot = start(second, t, off_schedule=True, expected_session_id=expected_now)
    same(snapshot["start_context"]["mode"], "next_track_exposure", "off-schedule start")
    finalized = record_and_finalize(workout_2, snapshot, second, t, [30.0, 40.0, 25.0])
    same(
        (finalized["summary"]["prescribed_sets"], finalized["summary"]["performed_sets"]),
        (10, 10),
        "Push A 2 summary",
    )
    rows = queue_rows(run_id)
    same(rows["Push A", 0]["last_summary"]["top_load_kg"], 30.0, "new exercise's own summary")
    trace_0 = expect("GET", f"{RUNS}/{run_id}/exercise-traces/{trace['Push A', 0]}")
    same(
        [
            (item["session"]["session_id"], item["prescription"]["exercise"]["slug"])
            for item in trace_0["exposures"]
        ],
        [(ids["Push A", 1], a), (ids["Push A", 2], replacement)],
        "one track, two exercises",
    )
    same_record(record_1, session_record(run_id, ids["Push A", 1], workout_1)[0], "session 1 hash")
    timer.lap("E2E-03 next session on the phone")

    # --- E2E-04: the library plan is edited and deleted: the run is unaffected -------------------
    before = run_view(run_id)
    edited = expect("GET", f"/api/plans/{library_id}/draft")
    workout_of(edited, "Push A")["exercise_slots"][2]["variants"][0]["exercise_slug"] = spare
    for item in workout_of(edited, "Pull A")["exercise_slots"][0]["variants"][0]["sets"]:
        item["reps"] = {"min": 1, "max": 3}
    edited["days"][6]["workout_unit"] = unit_payload("Library only", [spare])
    expect("PUT", f"/api/plans/{library_id}/draft", 200, edited)
    assert_unchanged(before, run_view(run_id), "run after the library edit")
    status, _, _ = request("DELETE", f"/api/plans/{library_id}")
    same(status, 204, "library plan delete")
    same(request("GET", f"/api/plans/{library_id}")[0], 404, "library plan gone")
    after = run_view(run_id)
    same(after["overview"]["run"]["source_plan"], None, "source plan link cleared")
    same(after["run_plan"]["source_plan"], None, "run-plan state source plan cleared")
    assert_unchanged(without_source_plan(before), after, "run after the library delete")
    timer.lap("E2E-04 library edit and delete")

    # --- E2E-05: promote, second run, Apply there: the first run is unaffected -------------------
    before = after
    current = state["current_revision"]["plan_revision_id"]
    promoted = expect(
        "POST",
        f"/api/plans/{run_plan_id}/duplicate",
        201,
        {"name": f"T6.1 promoted {TAG}", "source_revision_id": current},
    )
    promoted_id = promoted["id"]
    same(
        (promoted["scope"], promoted["source_plan_id"], promoted["plan_run_id"]),
        ("library", run_plan_id, None),
        "promoted plan",
    )
    same(
        definition(promoted),
        definition(expect("GET", f"{RUNS}/{run_id}/run-plan/revisions/{current}")),
        "promoted plan = the run's current definition",
    )
    listed = {item["id"]: item for item in expect("GET", "/api/plans")["items"]}
    check(promoted_id in listed and run_plan_id not in listed, "library list", sorted(listed))
    assert_unchanged(before, run_view(run_id), "first run after the promotion")
    promoted_draft = expect("GET", f"/api/plans/{promoted_id}/draft")
    second_run = expect(
        "POST",
        RUNS,
        201,
        {
            "plan_revision_id": promoted["revision_id"],
            "name": f"T6.1 second run {TAG}",
            "starts_on": as_of.isoformat(),
            "microcycle_count": 2,
        },
    )
    run_2 = second_run["run"]["plan_run_id"]
    run_2_plan = second_run["run"]["plan"]["plan_id"]
    same(second_run["run"]["source_plan"]["plan_id"], promoted_id, "second run source")
    check(run_2_plan not in (promoted_id, run_plan_id), "second run plan", run_2_plan)
    same(
        sessions_of(run_2),
        [
            ("Push A", 1, str(t), "scheduled"),
            ("Arms", 1, str(t + day), "scheduled"),
            ("Pull A", 1, str(t + 3 * day), "scheduled"),
            ("Push A", 2, str(t + 7 * day), "scheduled"),
            ("Arms", 2, str(t + 8 * day), "scheduled"),
            ("Pull A", 2, str(t + 10 * day), "scheduled"),
        ],
        "second run's sessions follow the promoted definition",
    )
    second_draft = expect("GET", f"/api/plans/{run_2_plan}/draft")
    for item in workout_of(second_draft, "Arms")["exercise_slots"][0]["variants"][0]["sets"]:
        item["reps"] = {"min": 12, "max": 15}
    workout_of(second_draft, "Arms")["exercise_slots"].append(slot_payload(1, spare, sets=2))
    expect("PUT", f"/api/plans/{run_2_plan}/draft", 200, second_draft)
    state_2 = expect("GET", f"{RUNS}/{run_2}/run-plan")
    applied_2 = expect(
        "POST",
        f"{RUNS}/{run_2}/run-plan/apply",
        200,
        {
            "draft_lock_version": state_2["draft"]["lock_version"],
            "expected_applied_revision_id": state_2["current_revision"]["plan_revision_id"],
            "note": "T6.1 second run",
        },
    )
    same(
        applied_2["impact"]["sessions"],
        {
            "rebound": 6,
            "redated": 0,
            "added": 0,
            "removed": 0,
            "retained": 0,
            "redate_skipped": 0,
            "deferred_to_next_microcycle": 0,
            "untouched_executed": 0,
        },
        "second run impact.sessions",
    )
    added_2 = applied_2["impact"]["exercises"]["added"]
    same(
        [(item["workout_name"], isinstance(item["exercise_trace_id"], int)) for item in added_2],
        [("Arms", True)],
        "second run adds one exercise to Arms",
    )
    same(applied_2["impact"]["workouts"], {"added": [], "retired": []}, "second run workouts")
    arms_2 = prepare(session_ids(run_2)["Arms", 1])
    same(
        [(item["exercise"]["slug"], len(item["sets"])) for item in arms_2["exercises"]],
        [(h, 3), (spare, 2)],
        "second run executes its change",
    )
    same([item["rep_min"] for item in arms_2["exercises"][0]["sets"]], [12] * 3, "second run reps")
    assert_unchanged(before, run_view(run_id), "first run after the second run's Apply")
    same(expect("GET", f"/api/plans/{promoted_id}/draft"), promoted_draft, "promoted plan")
    arms_1 = expect(
        "GET", f"/api/v1/mobile/sessions/{session_ids(run_id)['Arms', 1]}/prescription/fallback"
    )
    same(
        [(item["exercise"]["slug"], len(item["sets"])) for item in arms_1["exercises"]],
        [(h, 3)],
        "first run's Arms unchanged",
    )
    timer.lap("E2E-05 promotion, second run, Apply on the second run")

    # --- E2E-06: delete the first run: its run plan goes, the promoted plan stays ---------------
    before_2 = run_view(run_2)
    status, _, _ = request("DELETE", f"{RUNS}/{run_id}")
    same(status, 204, "first run delete")
    error_of("GET", f"{RUNS}/{run_id}/overview", 404, "plan_run_not_found")
    same(request("GET", f"/api/plans/{run_plan_id}")[0], 404, "its run plan is gone")
    same(request("GET", f"/api/plans/{run_plan_id}/draft")[0], 404, "its working copy is gone")
    kept = expect("GET", f"/api/plans/{promoted_id}")
    same(kept["source_plan_id"], None, "promoted plan's source link cleared")
    kept_draft = expect("GET", f"/api/plans/{promoted_id}/draft")
    same(
        {**kept_draft, "source_plan_id": run_plan_id},
        promoted_draft,
        "promoted plan otherwise unchanged",
    )
    check(
        promoted_id in {item["id"] for item in expect("GET", "/api/plans")["items"]},
        "promoted plan still listed",
    )
    check(
        run_id not in {item["plan_run_id"] for item in expect("GET", RUNS)["items"]},
        "first run not listed",
    )
    assert_unchanged(before_2, run_view(run_2), "second run after the first run's delete")
    timer.lap("E2E-06 run delete")

    # Clean-up of what is left (the database is disposable; this also shows both deletes work).
    same(request("DELETE", f"{RUNS}/{run_2}")[0], 204, "second run delete")
    same(request("DELETE", f"/api/plans/{promoted_id}")[0], 204, "promoted plan delete")
    print(
        "Run-plan lifecycle scenario E2E-01…06 passed in "
        f"{time.perf_counter() - timer.started:.1f} s"
        f" (runs {run_id}, {run_2}; plans {library_id}, {run_plan_id}, {promoted_id}, {run_2_plan})"
    )


if __name__ == "__main__":
    main()
