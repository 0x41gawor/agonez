"""T-MIG-10: migration 0019 changes no Execution read model (T2.3, ``06``).

Merge #6 ran the comparison across 0019: every run of the newest dump without 0019 read
through the API, 0019 by the real runner, everything read again by the same code
(``golden.py`` documents what is read, the normaliser and the allow-lists; results in
``handoff/T2.3.md``). Since T3.1 the read code needs a converted database, so both tests convert
first: ``test_mig_10`` checks that the current code reads every converted run, and compares
the reads with a capture saved by earlier code when ``AGONEZ_GOLDEN_BASELINE`` names one
(``AGONEZ_GOLDEN_SAVE`` writes one; ``golden.py``, "Re-running with later code"). Nothing here
depends on particular ids, so the module also checks a fresh dump (``AGONEZ_TEST_DB_DUMP``).
``pytest -s`` prints how often each allowed difference occurred.
"""

import os
from collections import Counter
from pathlib import Path

import httpx
import pytest
from conftest import RUN_PLAN_CONVERSION, FrozenClock, apply_migrations
from golden import (
    ADDITIVE_FIELDS,
    Capture,
    Scope,
    capture,
    compare,
    load,
    mask_lineage_keys,
    observation_scope,
    save,
    session_not_current,
    settle,
    unanswered,
)
from psycopg import AsyncConnection
from test_migration_0019 import legacy_run_ids, reference_map, whole_database

from agonez_api.core.config import Settings

pytestmark = pytest.mark.before_migration(RUN_PLAN_CONVERSION)

SAVE_ENV = "AGONEZ_GOLDEN_SAVE"
BASELINE_ENV = "AGONEZ_GOLDEN_BASELINE"


def _require_meaningful(reads: Capture, scope: Scope) -> None:
    """The comparison is about something: the reads answer, and answer with content."""
    assert unanswered(reads) == []
    statuses = Counter((read.kind, document["status"]) for read, document in reads.items())
    print(f"HTTP answers: {sorted((kind, str(code), n) for (kind, code), n in statuses.items())}")
    for kind in ("mobile prescription", "mobile fallback preview"):
        assert statuses[(kind, 200)] > 0, kind
    assert any(run.workouts for run in scope.runs), "no workout in the dump"
    previews = {(read.run_id, read.at) for read in reads if read.kind == "mobile fallback preview"}
    pending = {(run.run_id, f"session {session}") for run in scope.runs for session in run.pending}
    assert pending and pending <= previews


async def _bound_to_older_revisions(db: AsyncConnection) -> set[tuple[int, int]]:
    """``(run id, session id)`` of sessions bound to an older applied revision than the current."""
    rows = await (
        await db.execute(
            """
            SELECT session.plan_run_id, session.id
            FROM exec.workout_sessions AS session
            JOIN exec.plan_runs AS run ON run.id = session.plan_run_id
            JOIN plans.day_prescriptions AS day ON day.id = session.source_plan_day_id
            WHERE day.revision_id <> (
                SELECT applied.id FROM plans.plan_revisions AS applied
                WHERE applied.plan_id = run.run_plan_id AND applied.status = 'RELEASED'
                ORDER BY applied.revision_no DESC LIMIT 1
            )
            """
        )
    ).fetchall()
    return {(row["plan_run_id"], row["id"]) for row in rows}


def _nothing_retired_or_unapplied(reads: Capture) -> None:
    """No Apply ran on a converted dump: no track is retired and no working copy differs."""
    flags: Counter[tuple[str, object]] = Counter()
    for read, document in reads.items():
        body = document["body"]
        if document["status"] != 200:
            continue
        if read.kind == "exec overview":
            flags[("has_unapplied_changes", body["run"]["has_unapplied_changes"])] += 1
        elif read.kind == "exec plan-runs":
            for item in body["items"]:
                flags[("has_unapplied_changes", item["has_unapplied_changes"])] += 1
        elif read.kind == "exec workout-traces":
            flags.update(("retired", item["retired"]) for item in body["items"])
        elif read.kind == "exec workout-trace":
            flags[("retired", body["workout"]["retired"])] += 1
            flags.update(("retired", item["retired"]) for item in body["columns"])
        elif read.kind == "exec exercise-trace":
            flags[("retired", body["trace"]["retired"])] += 1
    print(f"T3.1 flags: {dict(flags)}")
    assert set(flags) == {("has_unapplied_changes", False), ("retired", False)}, flags


async def _points_carry_their_prescribed_exercise(db: AsyncConnection, reads: Capture) -> None:
    """The values of T3.5's point fields, which a baseline comparison only sees as added."""
    rows = await (
        await db.execute(
            """
            SELECT session.plan_run_id, performance.exercise_unit_track_id AS track_id,
                   mc.ordinal, exercise.id AS exercise_id, exercise.name AS exercise_name
            FROM exec.exercise_unit_performances AS performance
            JOIN exec.exercise_unit_prescriptions AS prescription
              ON prescription.id = performance.prescribed_exercise_unit_id
            JOIN exec.workout_unit_prescriptions AS workout
              ON workout.id = prescription.workout_unit_prescription_id
            JOIN exec.workout_sessions AS session ON session.id = workout.workout_session_id
            JOIN exec.microcycles AS mc ON mc.id = session.microcycle_id
            JOIN core.exercises AS exercise
              ON exercise.id = prescription.prescribed_exercise_id
            """
        )
    ).fetchall()
    expected = {
        (row["plan_run_id"], row["track_id"], row["ordinal"]): (
            row["exercise_id"],
            row["exercise_name"],
        )
        for row in rows
    }
    checked = 0
    for read, document in reads.items():
        if read.kind != "exec load-series":
            continue
        for series in document["body"]["series"]:
            for point in series["points"]:
                key = (read.run_id, series["exercise_trace_id"], point["microcycle_ordinal"])
                assert (point["exercise_id"], point["exercise_name"]) == expected[key], key
                checked += 1
    print(f"load-series points with their prescribed exercise: {checked}")
    assert checked


async def test_mig_10_conversion_changes_no_execution_read_model(
    db: AsyncConnection,
    client: httpx.AsyncClient,
    settings: Settings,
    clock: FrozenClock,
    tmp_path: Path,
) -> None:
    """T-MIG-10 with the current code (T3.1 and later): convert, then read everything.

    The comparison across 0019 itself needs the read code of merge #6, which could still read
    a database without 0019; it passed there (``handoff/T2.3.md``). From T3.1 on this test
    checks that the current code reads every converted run (every read answers, two captures
    are equal, no read writes), and compares the reads with a capture saved by earlier code
    when ``AGONEZ_GOLDEN_BASELINE`` names one (``golden.py``, "Re-running with later code").
    ``AGONEZ_GOLDEN_SAVE`` writes the capture for the next comparison.
    """
    legacy = await legacy_run_ids(db)
    assert legacy, "the dump holds no legacy run"
    scope = await observation_scope(db)
    assert set(legacy) <= {run.run_id for run in scope.runs}

    await apply_migrations(settings, tmp_path / "versions", through=RUN_PLAN_CONVERSION)
    mapping = await reference_map(db)
    assert sorted({run_id for run_id, _, _ in mapping}) == legacy

    await settle(client, clock, scope)
    first = await capture(client, db, clock, scope)
    database = await whole_database(db)
    current = mask_lineage_keys(await capture(client, db, clock, scope))
    compare(mask_lineage_keys(first), current).require_clean("the capture is not stable")
    assert await whole_database(db) == database, "a read wrote to the database"
    _require_meaningful(current, scope)
    _nothing_retired_or_unapplied(current)
    await _points_carry_their_prescribed_exercise(db, current)

    baseline = os.environ.get(BASELINE_ENV)
    if baseline:
        result = compare(
            load(Path(baseline)),
            current,
            allowed=ADDITIVE_FIELDS,
            documents=(session_not_current(await _bound_to_older_revisions(db)),),
        )
        print(result.summary())
        result.require_clean(f"the reads differ from {baseline}")

    target = os.environ.get(SAVE_ENV)
    if target:
        save(current, Path(target))


async def test_the_golden_comparison_reports_a_wrong_conversion(
    db: AsyncConnection,
    client: httpx.AsyncClient,
    settings: Settings,
    clock: FrozenClock,
    tmp_path: Path,
) -> None:
    """The normaliser and the allow-list are not blind: three faults, each reported."""
    legacy = await legacy_run_ids(db)
    everything = await observation_scope(db, legacy)
    run_id = next(run.run_id for run in everything.runs if run.pending)
    scope = await observation_scope(db, [run_id])
    session = min(scope.runs[0].pending)

    # Since T3.1 the code reads converted databases only: both captures follow 0019.
    await apply_migrations(settings, tmp_path / "versions", through=RUN_PLAN_CONVERSION)
    await settle(client, clock, scope)
    before = await capture(client, db, clock, scope)

    # 1. A valid but wrong target: the run starts from its working copy.
    await db.execute(
        """
        UPDATE exec.plan_runs AS pr
        SET initial_plan_revision_id = rev.id
        FROM plans.plan_revisions AS rev
        WHERE pr.id = %s AND rev.plan_id = pr.run_plan_id AND rev.status = 'DRAFT'
        """,
        (run_id,),
    )
    # 2. A pending session bound to another day of the same revision.
    await db.execute(
        """
        UPDATE exec.workout_sessions AS ws
        SET source_plan_day_id = (
            SELECT other.id FROM plans.day_prescriptions AS own
            JOIN plans.day_prescriptions AS other
              ON other.revision_id = own.revision_id AND other.id <> own.id
            WHERE own.id = ws.source_plan_day_id
            ORDER BY other.ordinal LIMIT 1
        )
        WHERE ws.id = %s
        """,
        (session,),
    )
    # 3. A copy that is not equal to its source.
    await db.execute(
        """
        UPDATE plans.set_infra_prescriptions AS item
        SET rep_max = item.rep_max + 1
        FROM plans.exercise_variants AS ev
        JOIN plans.exercise_slots AS es ON es.id = ev.slot_id
        JOIN plans.workout_unit_prescriptions AS wu ON wu.id = es.workout_unit_id
        JOIN plans.day_prescriptions AS dp ON dp.id = wu.day_id
        JOIN plans.plan_revisions AS rev ON rev.id = dp.revision_id
        JOIN exec.plan_runs AS pr ON pr.run_plan_id = rev.plan_id
        WHERE item.exercise_variant_id = ev.id AND pr.id = %s
        """,
        (run_id,),
    )

    result = compare(before, await capture(client, db, clock, scope), allowed=ADDITIVE_FIELDS)
    found = {(item.read.kind, item.generic_path) for item in result.unexpected}
    assert {
        ("exec overview", "$.run.initial_revision.plan_revision_id"),
        ("exec overview", "$.run.initial_revision.revision_no"),
        ("stored rows", "$.plan_runs.*.initial_plan_revision_id"),
        ("stored rows", "$.workout_sessions.*.source_plan_day_id"),
        ("exec calendar", "$.sessions[*].day_ordinal"),
        ("exec exercise-trace", "$.trace.current_plan.sets[*].rep_max"),
        ("mobile fallback preview", "$.exercises[*].sets[*].rep_max"),
    } <= found, result.report()
    with pytest.raises(AssertionError, match="unexpected difference"):
        result.require_clean("the faults must fail the comparison")
