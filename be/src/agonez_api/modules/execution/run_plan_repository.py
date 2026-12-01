"""Run plans: the private copy of a plan that a plan run executes (``02`` §3.2, §3.3; D1-D4).

Functions that take a ``connection`` work inside the caller's transaction; ``get_state``,
``get_revision``, ``discard`` and ``apply`` open their own. Run creation
(``ExecutionRepository.create_plan_run``) first locks and checks its source with
``lock_library_source``, then copies it with ``create_run_plan``; the run itself is inserted
afterwards and points at the copy (``plan_runs.run_plan_id``).

Operations that change a run plan's revisions lock in one order (``02`` §5, ``_lock_run_plan``):
the run's advisory lock (shared with mobile workout start) -> the ``plan_runs`` row -> the run
plan row (shared with draft saves) -> the DRAFT revision row; Apply then locks the run's
sessions in id order.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast
from uuid import UUID

from psycopg.types.json import Jsonb

from agonez_api.core.database import DatabasePool
from agonez_api.modules.execution.errors import (
    ExecutionAPIError,
    conflict,
    invalid,
    not_found,
)
from agonez_api.modules.execution.lifecycle import reconcile_run_dates
from agonez_api.modules.execution.run_plan_apply import (
    WORKOUT_REMOVED,
    ApplyImpact,
    Redate,
    SessionClass,
    classify_sessions,
    current_microcycle,
    discarded_prescription,
    event_microcycle,
    rebase_reason,
    rebound_date,
)
from agonez_api.modules.execution.run_plan_schemas import RunPlanApply, RunPlanDiscard
from agonez_api.modules.plans.executability import (
    APPLY_LEAD,
    DAY_COUNT_CHANGED,
    START_LEAD,
    ExecutabilityIssue,
    summarize_issues,
    validate_executable,
)
from agonez_api.modules.plans.fingerprint import definition_fingerprint
from agonez_api.modules.plans.repository import (
    DraftRows,
    RevisionCopyMap,
    copy_revision,
    load_revision_rows,
)

Row = dict[str, Any]

# First key of pg_advisory_xact_lock(_, plan_run_id); mobile workout start takes the same lock.
RUN_ADVISORY_LOCK = 674202114
# Apply and Discard are refused for runs in any other status (``02`` §3.7).
MODIFIABLE_RUN_STATUSES = frozenset({"scheduled", "active"})

# The run header of 04 §2, for a query with the run aliased as ``run``: the run plan, its
# library source (NULL once deleted) and the current revision (the latest applied one).
RUN_PLAN_HEADER_JOINS = """
    JOIN plans.workout_plans AS plan ON plan.id = run.run_plan_id
    LEFT JOIN plans.workout_plans AS source_plan ON source_plan.id = plan.source_plan_id
    JOIN LATERAL (
        SELECT applied.id, applied.revision_no
        FROM plans.plan_revisions AS applied
        WHERE applied.plan_id = run.run_plan_id AND applied.status = 'RELEASED'
        ORDER BY applied.revision_no DESC
        LIMIT 1
    ) AS current_revision ON TRUE
"""
RUN_PLAN_HEADER_COLUMNS = """
    plan.id AS plan_id, 'P' || lpad(plan.id::text, 3, '0') AS plan_code,
    plan.name AS plan_name,
    source_plan.id AS source_plan_id,
    'P' || lpad(source_plan.id::text, 3, '0') AS source_plan_code,
    source_plan.name AS source_plan_name,
    current_revision.id AS current_plan_revision_id,
    current_revision.revision_no AS current_revision_no
"""


@dataclass(frozen=True)
class CreatedRunPlan:
    plan_id: int
    released_revision_id: int  # r1, what the new run executes
    draft_revision_id: int  # r2, the working copy
    released_copy: RevisionCopyMap  # source revision row id -> r1 row id


@dataclass(frozen=True)
class RunPlanStateRows:
    """Everything ``RunPlanState`` (``04`` §1.1) is built from, read in one transaction."""

    run: Row  # run status, run plan identity, source plan, current revision id and number
    summary: Row  # days, workouts, exercises, sets of the current revision
    draft: Row
    has_unapplied_changes: bool
    history: list[Row]  # applied revisions, newest first, with their change events


@dataclass(frozen=True)
class LockedRunPlan:
    """The rows ``_lock_run_plan`` locked: the run and its run plan's working copy."""

    run: Row  # status, run_plan_id, microcycle_duration_days
    draft: Row  # id, revision_no, lock_version


@dataclass(frozen=True)
class ApplyOutcome:
    already_applied: bool
    previous_revision: Row  # plan_revision_id, revision_no
    applied_revision: Row  # plan_revision_id, revision_no, released_at
    effective_on: date
    impact: ApplyImpact | None  # None for an idempotent replay
    state: RunPlanStateRows  # after the Apply; before it for a dry run


@dataclass(frozen=True)
class AppliedTree:
    """The new applied revision, as reconciliation needs it (every slot has one DEFAULT)."""

    units: list[Row]  # id, day_id, day_ordinal, lineage_key, name, description
    slots_by_unit: dict[int, list[Row]]  # by ordinal: id, lineage_key, name, variant_id, ...
    exercises_by_slot: dict[int, list[int]]  # every variant's exercise, for setup notes
    set_roles_by_variant: dict[int, list[str]]  # DEFAULT variants: set roles by ordinal

    def unit_by_lineage(self) -> dict[UUID, Row]:
        return {cast(UUID, unit["lineage_key"]): unit for unit in self.units}


class RunPlanRepository:
    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    async def lock_library_source(self, connection: Any, revision_id: int) -> Row:
        """Lock the source plan ``FOR SHARE`` and check that a run may be created from it.

        The lock keeps a concurrent draft save (which locks the plan ``FOR UPDATE``) out
        until the copy is taken, so the copy is one consistent snapshot. Raises 404
        ``plan_revision_not_found``, 422 ``plan_revision_not_library`` for a run plan's
        revision, and 422 ``plan_not_executable`` with the issues of ``validate_executable``
        (``03`` §3 without the day-count rule; Q1).
        """
        source = await _fetch_optional(
            connection,
            """
            SELECT revision.id AS revision_id, plan.id AS plan_id, plan.name,
                   plan.description, plan.accent::text AS accent, plan.scope::text AS scope
            FROM plans.plan_revisions AS revision
            JOIN plans.workout_plans AS plan ON plan.id = revision.plan_id
            WHERE revision.id = %s
            FOR SHARE OF plan
            """,
            (revision_id,),
        )
        if source is None:
            raise not_found("plan_revision_not_found", "Plan revision was not found")
        if source["scope"] != "library":
            raise invalid(
                "plan_revision_not_library",
                "Runs are created from a plan in My Plans, not from another run's plan",
                {"plan_revision_id": revision_id, "plan_id": source["plan_id"]},
            )
        issues = validate_executable(await load_revision_rows(connection, revision_id))
        if issues:
            raise not_executable("plan_not_executable", issues)
        return source

    async def create_run_plan(self, connection: Any, *, source: Row) -> CreatedRunPlan:
        """Copy a locked library revision into a new run plan: r1 RELEASED and r2 DRAFT.

        ``source`` is the row ``lock_library_source`` returned. Name, description, accent
        and cover image are copied; progression ids and lineage keys are kept
        (``regenerate_progression_ids = false``), so the run's progression loops and track
        identities match the source.
        """
        plan = await _fetch_one(
            connection,
            """
            INSERT INTO plans.workout_plans (name, description, accent, scope, source_plan_id)
            VALUES (%s, %s, %s, 'run', %s)
            RETURNING id
            """,
            (source["name"], source["description"], source["accent"], source["plan_id"]),
        )
        plan_id = cast(int, plan["id"])
        async with connection.cursor() as cursor:
            await cursor.execute(
                """
                INSERT INTO plans.plan_images (plan_id, content_type, byte_size, checksum, data)
                SELECT %s, content_type, byte_size, checksum, data
                FROM plans.plan_images
                WHERE plan_id = %s
                """,
                (plan_id, source["plan_id"]),
            )
        released = await _fetch_one(
            connection,
            """
            INSERT INTO plans.plan_revisions
                (plan_id, revision_no, status, based_on_revision_id, released_at)
            VALUES (%s, 1, 'RELEASED', %s, now())
            RETURNING id
            """,
            (plan_id, source["revision_id"]),
        )
        released_id = cast(int, released["id"])
        released_copy = await copy_revision(
            connection,
            cast(int, source["revision_id"]),
            released_id,
            regenerate_progression_ids=False,
        )
        draft = await _fetch_one(
            connection,
            """
            INSERT INTO plans.plan_revisions (plan_id, revision_no, status, based_on_revision_id)
            VALUES (%s, 2, 'DRAFT', %s)
            RETURNING id
            """,
            (plan_id, released_id),
        )
        draft_id = cast(int, draft["id"])
        await copy_revision(connection, released_id, draft_id, regenerate_progression_ids=False)
        return CreatedRunPlan(plan_id, released_id, draft_id, released_copy)

    async def has_unapplied_changes(
        self, connection: Any, *, run_plan_id: int, current_revision_id: int
    ) -> bool:
        """Whether the working copy's definition differs from the current revision's.

        Plan identity fields (name, description, accent, cover) are not part of the
        definition fingerprint, so editing them never counts (``01`` D14, ``04`` §1.1).
        """
        draft = await _fetch_optional(
            connection,
            """
            SELECT id FROM plans.plan_revisions
            WHERE plan_id = %s AND status = 'DRAFT'
            """,
            (run_plan_id,),
        )
        if draft is None:
            return False
        draft_rows = await load_revision_rows(connection, cast(int, draft["id"]))
        current_rows = await load_revision_rows(connection, current_revision_id)
        return definition_fingerprint(draft_rows) != definition_fingerprint(current_rows)

    async def get_state(self, plan_run_id: int) -> RunPlanStateRows:
        """The run plan's state, from one snapshot. 404 ``plan_run_not_found``."""
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await _begin_snapshot(connection)
                return await self._load_state(connection, plan_run_id)

    async def get_revision(self, plan_run_id: int, revision_id: int) -> tuple[DraftRows, Row]:
        """One revision of this run's run plan: its tree, and its ``released_at``.

        The draft counts too. Any other id, whether unknown or another plan's, is the same 404
        ``plan_revision_not_found``, so a run URL never reveals other plans (``02`` §3.7).
        """
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await _begin_snapshot(connection)
                run = await _fetch_optional(
                    connection,
                    "SELECT run_plan_id FROM exec.plan_runs WHERE id = %s",
                    (plan_run_id,),
                )
                if run is None:
                    raise _run_not_found()
                revision = await _fetch_optional(
                    connection,
                    """
                    SELECT released_at FROM plans.plan_revisions
                    WHERE id = %s AND plan_id = %s
                    """,
                    (revision_id, run["run_plan_id"]),
                )
                if revision is None:
                    raise not_found(
                        "plan_revision_not_found",
                        "Plan revision was not found in this run's plan",
                    )
                return await load_revision_rows(connection, revision_id), revision

    async def discard(self, plan_run_id: int, payload: RunPlanDiscard) -> RunPlanStateRows:
        """Reset the working copy to the current applied revision (``04`` §1.4).

        The draft keeps its revision row and number; its tree is replaced by a copy of the
        current revision (new row ids, same lineage keys and progression ids) and its lock
        version moves on, so an editor holding the old draft cannot save over the result.
        Plan identity fields and the cover are not revision-scoped and stay.
        """
        async with self._pool.connection() as connection:
            async with connection.transaction():
                locked = await _lock_run_plan(connection, plan_run_id)
                run, draft = locked.run, locked.draft
                run_plan_id = cast(int, run["run_plan_id"])
                _require_modifiable(run)
                if payload.draft_lock_version != draft["lock_version"]:
                    raise _draft_version_conflict(draft)
                current = await _fetch_one(
                    connection,
                    """
                    SELECT id FROM plans.plan_revisions
                    WHERE plan_id = %s AND status = 'RELEASED'
                    ORDER BY revision_no DESC
                    LIMIT 1
                    """,
                    (run_plan_id,),
                )
                if not await self.has_unapplied_changes(
                    connection, run_plan_id=run_plan_id, current_revision_id=current["id"]
                ):
                    raise invalid("run_plan_unchanged", "There are no changes to discard")
                # draft["id"] is the row locked above with status = 'DRAFT', so no applied
                # revision can be emptied. Child rows cascade; exec never references a draft.
                await _execute(
                    connection,
                    "DELETE FROM plans.day_prescriptions WHERE revision_id = %s",
                    (draft["id"],),
                )
                await copy_revision(
                    connection, current["id"], draft["id"], regenerate_progression_ids=False
                )
                await _execute(
                    connection,
                    """
                    UPDATE plans.plan_revisions
                    SET lock_version = lock_version + 1, updated_at = now()
                    WHERE id = %s
                    """,
                    (draft["id"],),
                )
                return await self._load_state(connection, plan_run_id)

    async def apply(self, plan_run_id: int, payload: RunPlanApply, *, as_of: date) -> ApplyOutcome:
        """Apply the working copy to the run (``03`` §2-§5, ``04`` §1.3), in one transaction.

        The working copy becomes the next applied revision (a RELEASED copy; the draft keeps
        its row, moves to the following number and bumps its lock version). Execution then
        follows it as of ``as_of``: tracks by lineage, pending sessions rebound (Q3: recoverable
        missed sessions too), sessions of removed workouts deleted or retained, sessions for
        new workouts created, later microcycles moved to the new revision, one change event.
        Executed and settled sessions are never touched. A dry run does all of it and rolls
        it back, answering with the state from before the Apply.
        """
        async with self._pool.connection() as connection:
            async with connection.transaction(force_rollback=payload.dry_run):
                # The plans ordinal uniques and the session/performance consistency triggers
                # are deferrable; they are checked once everything is written (see the end).
                await _execute(connection, "SET CONSTRAINTS ALL DEFERRED")
                locked = await _lock_run_plan(connection, plan_run_id)
                run, draft = locked.run, locked.draft
                run_plan_id = cast(int, run["run_plan_id"])
                _require_modifiable(run)
                await _execute(
                    connection,
                    """
                    SELECT id FROM exec.workout_sessions
                    WHERE plan_run_id = %s
                    ORDER BY id
                    FOR UPDATE
                    """,
                    (plan_run_id,),
                )
                # 0. Date-owned states first, the same transitions as every run read.
                await reconcile_run_dates(connection, plan_run_id, as_of)

                # 1. Optimistic checks. The revision check runs first: a successful Apply
                # bumps the draft's lock version, so a replay is recognised before that one.
                current = await _current_revision(connection, run_plan_id)
                draft_rows = await load_revision_rows(connection, cast(int, draft["id"]))
                current_rows = await load_revision_rows(connection, cast(int, current["id"]))
                unchanged = definition_fingerprint(draft_rows) == definition_fingerprint(
                    current_rows
                )
                if payload.expected_applied_revision_id != current["id"]:
                    replayed = await _older_applied_revision(
                        connection, run_plan_id, payload.expected_applied_revision_id, current
                    )
                    if unchanged and replayed is not None:
                        return ApplyOutcome(
                            already_applied=True,
                            previous_revision=replayed,
                            applied_revision=_revision_ref(current, released=True),
                            effective_on=as_of,
                            impact=None,
                            state=await self._load_state(connection, plan_run_id),
                        )
                    raise conflict(
                        "run_plan_revision_conflict",
                        "The run's plan was changed by another Apply",
                        {
                            "current_applied_revision_id": current["id"],
                            "current_revision_no": current["revision_no"],
                        },
                    )
                if payload.draft_lock_version != draft["lock_version"]:
                    raise _draft_version_conflict(draft)
                if unchanged:
                    raise invalid("run_plan_unchanged", "There are no changes to apply")

                # 2. Executability, including the fixed day count (D13, Q2).
                expected_days = cast(int, run["microcycle_duration_days"])
                issues = validate_executable(draft_rows, expected_day_count=expected_days)
                if issues:
                    error = not_executable("run_plan_not_executable", issues)
                    if any(issue.code == DAY_COUNT_CHANGED for issue in issues):
                        error.details.update(
                            expected_days=expected_days, actual_days=len(draft_rows.days)
                        )
                    raise error
                before = (
                    await self._load_state(connection, plan_run_id) if payload.dry_run else None
                )

                # 3. Snapshot the working copy; 4. reconcile Execution with it.
                released = await self._release_working_copy(
                    connection,
                    run_plan_id=run_plan_id,
                    draft_id=cast(int, draft["id"]),
                    current=current,
                )
                impact = await _reconcile_execution(
                    connection,
                    plan_run_id=plan_run_id,
                    previous_revision_id=cast(int, current["id"]),
                    revision_id=cast(int, released["id"]),
                    today=as_of,
                    note=(payload.note or "").strip() or None,
                )
                # Deferred checks fail here, inside the request, for a dry run too.
                await _execute(connection, "SET CONSTRAINTS ALL IMMEDIATE")
                return ApplyOutcome(
                    already_applied=False,
                    previous_revision=_revision_ref(current, released=False),
                    applied_revision=(
                        {
                            "plan_revision_id": None,
                            "revision_no": released["revision_no"],
                            "released_at": None,
                        }
                        if payload.dry_run
                        else _revision_ref(released, released=True)
                    ),
                    effective_on=as_of,
                    impact=impact,
                    state=(
                        before
                        if before is not None
                        else await self._load_state(connection, plan_run_id)
                    ),
                )

    async def _release_working_copy(
        self, connection: Any, *, run_plan_id: int, draft_id: int, current: Row
    ) -> Row:
        """Copy the locked DRAFT into a new RELEASED revision numbered ``current + 1``.

        Only the draft's own row is updated (``status = 'DRAFT'``, locked by
        ``_lock_run_plan``): it moves to the next number, so its number is always the one its
        next Apply produces, and its lock version moves on, so an editor holding it reloads.
        No existing RELEASED row is written (D16); the new one is inserted and filled by
        ``plans.copy_revision_tree``, which refuses a non-empty target.
        """
        number = cast(int, current["revision_no"]) + 1
        # UNIQUE (plan_id, revision_no) is not deferrable: move the draft out of the way first.
        await _execute(
            connection,
            """
            UPDATE plans.plan_revisions
            SET revision_no = %s, lock_version = lock_version + 1, updated_at = now()
            WHERE id = %s AND status = 'DRAFT'
            """,
            (number + 1, draft_id),
        )
        released = await _fetch_one(
            connection,
            """
            INSERT INTO plans.plan_revisions
                (plan_id, revision_no, status, based_on_revision_id, released_at)
            VALUES (%s, %s, 'RELEASED', %s, now())
            RETURNING id, revision_no, released_at
            """,
            (run_plan_id, number, current["id"]),
        )
        await _execute(
            connection,
            """
            UPDATE plans.plan_revisions SET based_on_revision_id = %s
            WHERE id = %s AND status = 'DRAFT'
            """,
            (released["id"], draft_id),
        )
        await copy_revision(
            connection, draft_id, cast(int, released["id"]), regenerate_progression_ids=False
        )
        return released

    async def _load_state(self, connection: Any, plan_run_id: int) -> RunPlanStateRows:
        run = await _fetch_optional(
            connection,
            f"""
            SELECT run.id AS plan_run_id, run.status::text AS run_status,
                   {RUN_PLAN_HEADER_COLUMNS},
                   plan.accent::text AS plan_accent, image.checksum AS image_checksum
            FROM exec.plan_runs AS run
            {RUN_PLAN_HEADER_JOINS}
            LEFT JOIN plans.plan_images AS image ON image.plan_id = plan.id
            WHERE run.id = %s
            """,
            (plan_run_id,),
        )
        if run is None:
            raise _run_not_found()
        current_id = cast(int, run["current_plan_revision_id"])
        summary = await _fetch_one(
            connection,
            """
            SELECT count(DISTINCT day.id) AS days,
                   count(DISTINCT unit.id) AS workouts,
                   count(DISTINCT slot.id) AS exercises,
                   count(DISTINCT item.id) AS sets
            FROM plans.day_prescriptions AS day
            LEFT JOIN plans.workout_unit_prescriptions AS unit ON unit.day_id = day.id
            LEFT JOIN plans.exercise_slots AS slot ON slot.workout_unit_id = unit.id
            LEFT JOIN plans.exercise_variants AS variant
              ON variant.slot_id = slot.id AND variant.variant_type = 'DEFAULT'
            LEFT JOIN plans.set_infra_prescriptions AS item
              ON item.exercise_variant_id = variant.id
            WHERE day.revision_id = %s
            """,
            (current_id,),
        )
        draft = await _fetch_one(
            connection,
            """
            SELECT id, revision_no, lock_version, updated_at
            FROM plans.plan_revisions
            WHERE plan_id = %s AND status = 'DRAFT'
            """,
            (run["plan_id"],),
        )
        # An applied revision has at most one change event; revision 1 has none.
        history = await _fetch_all(
            connection,
            """
            SELECT revision.id AS plan_revision_id, revision.revision_no,
                   revision.released_at, event.id AS event_id, event.details AS note,
                   event.metadata -> 'impact' AS impact
            FROM plans.plan_revisions AS revision
            LEFT JOIN LATERAL (
                SELECT change.id, change.details, change.metadata
                FROM exec.plan_run_events AS change
                WHERE change.plan_run_id = %s
                  AND change.event_type = 'plan_revision_changed'
                  AND change.to_plan_revision_id = revision.id
                ORDER BY change.occurred_at DESC, change.id DESC
                LIMIT 1
            ) AS event ON TRUE
            WHERE revision.plan_id = %s AND revision.status = 'RELEASED'
            ORDER BY revision.revision_no DESC
            """,
            (plan_run_id, run["plan_id"]),
        )
        return RunPlanStateRows(
            run=run,
            summary=summary,
            draft=draft,
            has_unapplied_changes=await self.has_unapplied_changes(
                connection, run_plan_id=run["plan_id"], current_revision_id=current_id
            ),
            history=history,
        )


def _run_not_found() -> ExecutionAPIError:
    return not_found("plan_run_not_found", "Plan run was not found")


async def _lock_run_plan(connection: Any, plan_run_id: int) -> LockedRunPlan:
    """Take the run-plan locks in the documented order (``02`` §5).

    Advisory ``(674202114, run)`` -> ``plan_runs`` row -> run plan row -> its DRAFT revision.
    404 ``plan_run_not_found`` when the run does not exist, also when it was deleted while
    this transaction waited for a lock.
    """
    # Checked before locking: the advisory lock only accepts 32-bit ids.
    if (
        await _fetch_optional(
            connection, "SELECT id FROM exec.plan_runs WHERE id = %s", (plan_run_id,)
        )
        is None
    ):
        raise _run_not_found()
    await _execute(
        connection, "SELECT pg_advisory_xact_lock(%s, %s)", (RUN_ADVISORY_LOCK, plan_run_id)
    )
    run = await _fetch_optional(
        connection,
        """
        SELECT status::text AS status, run_plan_id, microcycle_duration_days
        FROM exec.plan_runs WHERE id = %s
        FOR UPDATE
        """,
        (plan_run_id,),
    )
    if run is None:  # deleted while this request waited
        raise _run_not_found()
    await _fetch_one(
        connection,
        "SELECT id FROM plans.workout_plans WHERE id = %s FOR UPDATE",
        (run["run_plan_id"],),
    )
    draft = await _fetch_one(
        connection,
        """
        SELECT id, revision_no, lock_version FROM plans.plan_revisions
        WHERE plan_id = %s AND status = 'DRAFT'
        FOR UPDATE
        """,
        (run["run_plan_id"],),
    )
    return LockedRunPlan(run, draft)


def _require_modifiable(run: Row) -> None:
    if run["status"] not in MODIFIABLE_RUN_STATUSES:
        raise conflict(
            "run_plan_not_modifiable",
            f"The plan of a {run['status']} run cannot be changed",
            {"run_status": run["status"]},
        )


def _draft_version_conflict(draft: Row) -> ExecutionAPIError:
    return conflict(
        "draft_version_conflict",
        "The working copy changed after it was loaded",
        {"current_lock_version": draft["lock_version"]},
    )


async def _current_revision(connection: Any, run_plan_id: int) -> Row:
    """The run's current revision: its applied revision with the highest number."""
    return await _fetch_one(
        connection,
        """
        SELECT id, revision_no, released_at FROM plans.plan_revisions
        WHERE plan_id = %s AND status = 'RELEASED'
        ORDER BY revision_no DESC
        LIMIT 1
        """,
        (run_plan_id,),
    )


async def _older_applied_revision(
    connection: Any, run_plan_id: int, revision_id: int, current: Row
) -> Row | None:
    """``revision_id`` when it is an applied revision of this run plan older than ``current``.

    Only such an id is "stale" (it was the current revision when the client loaded it), so
    only then can an unchanged working copy mean that the request was already applied.
    """
    row = await _fetch_optional(
        connection,
        """
        SELECT id AS plan_revision_id, revision_no FROM plans.plan_revisions
        WHERE id = %s AND plan_id = %s AND status = 'RELEASED' AND revision_no < %s
        """,
        (revision_id, run_plan_id, current["revision_no"]),
    )
    return row


def _revision_ref(revision: Row, *, released: bool) -> Row:
    ref = {"plan_revision_id": revision["id"], "revision_no": revision["revision_no"]}
    return {**ref, "released_at": revision["released_at"]} if released else ref


async def _reconcile_execution(
    connection: Any,
    *,
    plan_run_id: int,
    previous_revision_id: int,
    revision_id: int,
    today: date,
    note: str | None,
) -> ApplyImpact:
    """Make the run follow ``revision_id`` (``03`` §2 step 4, §4, §5)."""
    impact = ApplyImpact()
    tree = await _load_applied_tree(connection, revision_id)
    previous = await _lineage_outline(connection, previous_revision_id)
    microcycles = await _fetch_all(
        connection,
        """
        SELECT id, ordinal, starts_on, ends_on FROM exec.microcycles
        WHERE plan_run_id = %s
        ORDER BY ordinal
        """,
        (plan_run_id,),
    )
    track_by_unit = await _reconcile_tracks(connection, plan_run_id, tree, previous, impact)
    occurrences, occupied = await _reconcile_sessions(
        connection,
        plan_run_id=plan_run_id,
        previous_revision_id=previous_revision_id,
        revision_id=revision_id,
        tree=tree,
        today=today,
        impact=impact,
    )
    await _ensure_sessions(
        connection,
        plan_run_id=plan_run_id,
        tree=tree,
        track_by_unit=track_by_unit,
        microcycles=microcycles,
        occurrences=occurrences,
        occupied=occupied,
        today=today,
        impact=impact,
    )
    # A microcycle keeps the revision that was in effect when it started (D6).
    await _execute(
        connection,
        """
        UPDATE exec.microcycles SET plan_revision_id = %s, updated_at = clock_timestamp()
        WHERE plan_run_id = %s AND starts_on > %s
        """,
        (revision_id, plan_run_id, today),
    )
    await _execute(
        connection,
        """
        INSERT INTO exec.plan_run_events (
            plan_run_id, microcycle_id, event_type, occurred_at, title, details,
            from_plan_revision_id, to_plan_revision_id, metadata
        ) VALUES (
            %s, %s, 'plan_revision_changed', clock_timestamp(), 'Run plan modified', %s,
            %s, %s, %s
        )
        """,
        (
            plan_run_id,
            event_microcycle(microcycles, today)["id"],
            note,
            previous_revision_id,
            revision_id,
            Jsonb({"kind": "run_plan_applied", "_source": "system", "impact": impact.summary()}),
        ),
    )
    # Desktop clients holding the run's version refresh.
    await _execute(
        connection,
        "UPDATE exec.plan_runs SET updated_at = clock_timestamp() WHERE id = %s",
        (plan_run_id,),
    )
    return impact


async def _load_applied_tree(connection: Any, revision_id: int) -> AppliedTree:
    units = await _fetch_all(
        connection,
        """
        SELECT unit.id, unit.day_id, day.ordinal AS day_ordinal, unit.lineage_key,
               unit.name, unit.description
        FROM plans.workout_unit_prescriptions AS unit
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY day.ordinal
        """,
        (revision_id,),
    )
    slots = await _fetch_all(
        connection,
        """
        SELECT slot.id, slot.workout_unit_id, slot.lineage_key, slot.ordinal, slot.name,
               variant.id AS variant_id, variant.exercise_id,
               exercise.name AS exercise_name, variant.progression_id
        FROM plans.exercise_slots AS slot
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        JOIN plans.exercise_variants AS variant
          ON variant.slot_id = slot.id AND variant.variant_type = 'DEFAULT'
        JOIN core.exercises AS exercise ON exercise.id = variant.exercise_id
        WHERE day.revision_id = %s
        ORDER BY day.ordinal, slot.ordinal
        """,
        (revision_id,),
    )
    exercises = await _fetch_all(
        connection,
        """
        SELECT variant.slot_id, variant.exercise_id
        FROM plans.exercise_variants AS variant
        JOIN plans.exercise_slots AS slot ON slot.id = variant.slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        GROUP BY variant.slot_id, variant.exercise_id
        ORDER BY variant.slot_id, min(variant.ordinal)
        """,
        (revision_id,),
    )
    sets = await _fetch_all(
        connection,
        """
        SELECT item.exercise_variant_id, item.role::text AS role
        FROM plans.set_infra_prescriptions AS item
        JOIN plans.exercise_variants AS variant
          ON variant.id = item.exercise_variant_id AND variant.variant_type = 'DEFAULT'
        JOIN plans.exercise_slots AS slot ON slot.id = variant.slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY item.exercise_variant_id, item.ordinal
        """,
        (revision_id,),
    )
    set_roles_by_variant: dict[int, list[str]] = {}
    for item in sets:
        set_roles_by_variant.setdefault(cast(int, item["exercise_variant_id"]), []).append(
            cast(str, item["role"])
        )
    slots_by_unit: dict[int, list[Row]] = {}
    for slot in slots:
        slots_by_unit.setdefault(cast(int, slot["workout_unit_id"]), []).append(slot)
    exercises_by_slot: dict[int, list[int]] = {}
    for row in exercises:
        exercises_by_slot.setdefault(cast(int, row["slot_id"]), []).append(
            cast(int, row["exercise_id"])
        )
    return AppliedTree(units, slots_by_unit, exercises_by_slot, set_roles_by_variant)


async def _lineage_outline(connection: Any, revision_id: int) -> dict[UUID, set[UUID]]:
    """A revision's workout lineage keys, each with the lineage keys of its slots."""
    rows = await _fetch_all(
        connection,
        """
        SELECT unit.lineage_key AS unit_key, slot.lineage_key AS slot_key
        FROM plans.workout_unit_prescriptions AS unit
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        LEFT JOIN plans.exercise_slots AS slot ON slot.workout_unit_id = unit.id
        WHERE day.revision_id = %s
        """,
        (revision_id,),
    )
    outline: dict[UUID, set[UUID]] = {}
    for row in rows:
        keys = outline.setdefault(cast(UUID, row["unit_key"]), set())
        if row["slot_key"] is not None:
            keys.add(cast(UUID, row["slot_key"]))
    return outline


async def _reconcile_tracks(
    connection: Any,
    plan_run_id: int,
    tree: AppliedTree,
    previous: dict[UUID, set[UUID]],
    impact: ApplyImpact,
) -> dict[int, int]:
    """One workout track per unit and one exercise track per slot, by lineage (``03`` §4).

    Tracks are never deleted (history references them); an unknown lineage key gets a new
    track, labelled with the key's text. A track is retired by this Apply when its lineage
    was in the previous revision (under the same workout, for an exercise) and is not in the
    new one. Returns the workout track of each unit of the new revision.
    """
    workout_tracks = await _fetch_all(
        connection,
        """
        SELECT id, plan_lineage_key, name, description FROM exec.workout_unit_tracks
        WHERE plan_run_id = %s
        ORDER BY id
        """,
        (plan_run_id,),
    )
    exercise_tracks = await _fetch_all(
        connection,
        """
        SELECT id, workout_unit_track_id, plan_lineage_key, name FROM exec.exercise_unit_tracks
        WHERE plan_run_id = %s
        ORDER BY id
        """,
        (plan_run_id,),
    )
    workout_by_lineage = {cast(UUID, row["plan_lineage_key"]): row for row in workout_tracks}
    exercises_by_workout: dict[int, dict[UUID, Row]] = {}
    for row in exercise_tracks:
        exercises_by_workout.setdefault(cast(int, row["workout_unit_track_id"]), {})[
            cast(UUID, row["plan_lineage_key"])
        ] = row
    new_slots: dict[UUID, set[UUID]] = {}
    track_by_unit: dict[int, int] = {}
    for unit in tree.units:
        unit_key = cast(UUID, unit["lineage_key"])
        slots = tree.slots_by_unit.get(cast(int, unit["id"]), [])
        new_slots[unit_key] = {cast(UUID, slot["lineage_key"]) for slot in slots}
        track = workout_by_lineage.get(unit_key)
        if track is None:
            inserted = await _fetch_one(
                connection,
                """
                INSERT INTO exec.workout_unit_tracks (
                    plan_run_id, logical_key, plan_lineage_key, name, description
                ) VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (plan_run_id, str(unit_key), unit_key, unit["name"], unit["description"]),
            )
            track_id = cast(int, inserted["id"])
            impact.workouts_added.append({"workout_trace_id": track_id, "name": unit["name"]})
        else:
            track_id = cast(int, track["id"])
            if (track["name"], track["description"]) != (unit["name"], unit["description"]):
                await _execute(
                    connection,
                    "UPDATE exec.workout_unit_tracks SET name = %s, description = %s WHERE id = %s",
                    (unit["name"], unit["description"], track_id),
                )
        track_by_unit[cast(int, unit["id"])] = track_id
        known = exercises_by_workout.get(track_id, {})
        for slot in slots:
            slot_key = cast(UUID, slot["lineage_key"])
            name = slot["name"] or slot["exercise_name"]
            exercise_track = known.get(slot_key)
            if exercise_track is None:
                inserted = await _fetch_one(
                    connection,
                    """
                    INSERT INTO exec.exercise_unit_tracks (
                        plan_run_id, workout_unit_track_id, logical_key,
                        plan_lineage_key, name, source_progression_id
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (plan_run_id, track_id, str(slot_key), slot_key, name, slot["progression_id"]),
                )
                exercise_track_id = cast(int, inserted["id"])
                if track is not None:  # a new workout is reported as a whole
                    impact.exercises_added.append(
                        {
                            "exercise_trace_id": exercise_track_id,
                            "workout_trace_id": track_id,
                            "workout_name": unit["name"],
                            "name": name,
                        }
                    )
            else:
                exercise_track_id = cast(int, exercise_track["id"])
                if exercise_track["name"] != name:
                    await _execute(
                        connection,
                        "UPDATE exec.exercise_unit_tracks SET name = %s WHERE id = %s",
                        (name, exercise_track_id),
                    )
            # A "My setup" note per exercise the slot can hold, as at run creation.
            for exercise_id in tree.exercises_by_slot.get(cast(int, slot["id"]), []):
                await _execute(
                    connection,
                    """
                    INSERT INTO exec.exercise_setup_notes (exercise_unit_track_id, exercise_id)
                    VALUES (%s, %s)
                    ON CONFLICT ON CONSTRAINT exercise_setup_notes_slot_exercise_unique
                        DO NOTHING
                    """,
                    (exercise_track_id, exercise_id),
                )

    lineage_of_workout = {
        cast(int, row["id"]): cast(UUID, row["plan_lineage_key"]) for row in workout_tracks
    }
    unit_name = {cast(UUID, unit["lineage_key"]): unit["name"] for unit in tree.units}
    for row in workout_tracks:
        key = cast(UUID, row["plan_lineage_key"])
        if key in previous and key not in new_slots:
            impact.workouts_retired.append(
                {
                    "workout_trace_id": row["id"],
                    "name": row["name"],
                    "sessions_removed": 0,
                    "sessions_retained": 0,
                }
            )
    for row in exercise_tracks:
        workout_id = cast(int, row["workout_unit_track_id"])
        key = lineage_of_workout[workout_id]
        slot_key = cast(UUID, row["plan_lineage_key"])
        if key in new_slots and slot_key in previous.get(key, set()) - new_slots[key]:
            impact.exercises_retired.append(
                {
                    "exercise_trace_id": row["id"],
                    "workout_trace_id": workout_id,
                    "workout_name": unit_name[key],
                    "name": row["name"],
                }
            )
    return track_by_unit


async def _reconcile_sessions(
    connection: Any,
    *,
    plan_run_id: int,
    previous_revision_id: int,
    revision_id: int,
    tree: AppliedTree,
    today: date,
    impact: ApplyImpact,
) -> tuple[set[tuple[int, int]], Counter[date]]:
    """Rebind, delete or retain the pending sessions (``03`` §5.1, §5.2) and rebase the
    prescriptions of the rebound ones (``03`` §6).

    Returns the (microcycle, workout track) occurrences that remain and how many
    non-cancelled sessions each date holds, for creating the missing sessions.
    """
    sessions = await _fetch_all(
        connection,
        """
        SELECT session.id AS session_id, session.microcycle_id,
               mc.ordinal AS microcycle_ordinal, mc.starts_on AS microcycle_starts_on,
               session.workout_unit_track_id AS workout_track_id,
               track.plan_lineage_key AS workout_lineage_key,
               session.scheduled_date, session.status::text AS status,
               source_day.revision_id AS bound_revision_id,
               bound.revision_no AS bound_revision_no,
               source_unit.name AS bound_workout_name,
               prescription.id AS workout_prescription_id,
               prescription.prescription_comment AS workout_prescription_comment
        FROM exec.workout_sessions AS session
        JOIN exec.microcycles AS mc ON mc.id = session.microcycle_id
        JOIN exec.workout_unit_tracks AS track ON track.id = session.workout_unit_track_id
        JOIN plans.day_prescriptions AS source_day ON source_day.id = session.source_plan_day_id
        JOIN plans.plan_revisions AS bound ON bound.id = source_day.revision_id
        JOIN plans.workout_unit_prescriptions AS source_unit
          ON source_unit.id = session.source_plan_workout_unit_id
        LEFT JOIN exec.workout_unit_prescriptions AS prescription
          ON prescription.workout_session_id = session.id
        WHERE session.plan_run_id = %s
        ORDER BY session.id
        """,
        (plan_run_id,),
    )
    classes = classify_sessions(sessions, today=today, current_revision_id=previous_revision_id)
    prescriptions = await _saved_exercise_prescriptions(connection, plan_run_id)
    executed_dates: dict[int, set[date]] = {}
    occupied: Counter[date] = Counter()
    occurrences: set[tuple[int, int]] = set()
    for row in sessions:
        occurrences.add((cast(int, row["microcycle_id"]), cast(int, row["workout_track_id"])))
        if row["status"] != "cancelled":
            occupied[cast(date, row["scheduled_date"])] += 1
        if classes[cast(int, row["session_id"])] is SessionClass.EXECUTED:
            executed_dates.setdefault(cast(int, row["microcycle_id"]), set()).add(
                cast(date, row["scheduled_date"])
            )
    units = tree.unit_by_lineage()
    retired = {cast(int, entry["workout_trace_id"]): entry for entry in impact.workouts_retired}
    for row in sessions:
        session_id = cast(int, row["session_id"])
        kind = classes[session_id]
        if kind is SessionClass.EXECUTED:
            impact.untouched_executed += 1
            if row["status"] == "in_progress":
                impact.in_progress_session = {
                    "session_id": session_id,
                    "workout_name": row["bound_workout_name"],
                    "keeps_revision_no": row["bound_revision_no"],
                }
            continue
        if kind is SessionClass.SETTLED:
            continue
        workout = retired.get(cast(int, row["workout_track_id"]))
        unit = units.get(cast(UUID, row["workout_lineage_key"]))
        if unit is None:
            if row["status"] == "scheduled":
                # A projection, not history: delete it (prescriptions cascade). Never turn it
                # into a cancellation, which would count against adherence later. Loads the
                # athlete saved for it are reported; prepared fallback rows just go.
                for prescription in prescriptions.get(row["workout_prescription_id"], []):
                    if prescription["generation_source"] != "plan_fallback":
                        impact.analysis_discarded.append(
                            discarded_prescription(
                                session_id=session_id,
                                scheduled_date=cast(date, row["scheduled_date"]),
                                prescription=prescription,
                                reason=WORKOUT_REMOVED,
                            )
                        )
                await _execute(
                    connection, "DELETE FROM exec.workout_sessions WHERE id = %s", (session_id,)
                )
                occurrences.discard((row["microcycle_id"], row["workout_track_id"]))
                occupied[row["scheduled_date"]] -= 1
                impact.removed += 1
                if workout is not None:
                    workout["sessions_removed"] += 1
            else:
                # An athlete cancellation or a recoverable miss keeps its old binding, status
                # and date; it is settled from now on (not startable, not un-cancellable).
                impact.retained += 1
                if workout is not None:
                    workout["sessions_retained"] += 1
            continue
        scheduled_date, redate = rebound_date(
            status=cast(str, row["status"]),
            scheduled_date=cast(date, row["scheduled_date"]),
            microcycle_starts_on=cast(date, row["microcycle_starts_on"]),
            day_ordinal=cast(int, unit["day_ordinal"]),
            today=today,
            executed_dates=executed_dates.get(cast(int, row["microcycle_id"]), set()),
        )
        await _execute(
            connection,
            """
            UPDATE exec.workout_sessions
            SET source_plan_day_id = %s, source_plan_workout_unit_id = %s,
                scheduled_date = %s, updated_at = clock_timestamp()
            WHERE id = %s
            """,
            (unit["day_id"], unit["id"], scheduled_date, session_id),
        )
        impact.rebound += 1
        if redate is Redate.REDATED:
            impact.redated += 1
            occupied[row["scheduled_date"]] -= 1
            occupied[scheduled_date] += 1
        elif redate is Redate.SKIPPED:
            impact.redate_skipped += 1
        if row["workout_prescription_id"] is not None:
            await _rebase_prescription(
                connection,
                session_id=session_id,
                scheduled_date=scheduled_date,
                workout_prescription_id=cast(int, row["workout_prescription_id"]),
                keep_workout=bool(row["workout_prescription_comment"]),
                exercises=prescriptions.get(row["workout_prescription_id"], []),
                unit=unit,
                tree=tree,
                revision_id=revision_id,
                impact=impact,
            )
    return occurrences, occupied


async def _saved_exercise_prescriptions(connection: Any, plan_run_id: int) -> dict[int, list[Row]]:
    """The exercise prescriptions of the run's unexecuted sessions, by workout prescription.

    Each row: ``id``, ``exercise_track_id``, ``lineage_key`` (of its track),
    ``generation_source``, ``prescribed_exercise_id``, ``name`` (what was prescribed: the
    slot name or the exercise name) and ``sets`` (``id``, ``role``, ``prescribed_load_kg``
    in ordinal order).
    """
    exercises = await _fetch_all(
        connection,
        """
        SELECT exercise.id, exercise.workout_unit_prescription_id,
               exercise.exercise_unit_track_id AS exercise_track_id,
               track.plan_lineage_key AS lineage_key,
               exercise.generation_source::text AS generation_source,
               exercise.prescribed_exercise_id,
               COALESCE(exercise.slot_name_snapshot, catalog.name) AS name
        FROM exec.exercise_unit_prescriptions AS exercise
        JOIN exec.workout_unit_prescriptions AS workout
          ON workout.id = exercise.workout_unit_prescription_id
        JOIN exec.workout_sessions AS session ON session.id = workout.workout_session_id
        JOIN exec.exercise_unit_tracks AS track ON track.id = exercise.exercise_unit_track_id
        JOIN core.exercises AS catalog ON catalog.id = exercise.prescribed_exercise_id
        WHERE session.plan_run_id = %s
          AND session.status NOT IN ('in_progress', 'completed')
        ORDER BY exercise.workout_unit_prescription_id, exercise.ordinal, exercise.id
        """,
        (plan_run_id,),
    )
    sets = await _fetch_all(
        connection,
        """
        SELECT item.id, item.exercise_unit_prescription_id, item.ordinal,
               item.set_role_snapshot::text AS role, item.prescribed_load_kg
        FROM exec.set_prescriptions AS item
        JOIN exec.exercise_unit_prescriptions AS exercise
          ON exercise.id = item.exercise_unit_prescription_id
        JOIN exec.workout_unit_prescriptions AS workout
          ON workout.id = exercise.workout_unit_prescription_id
        JOIN exec.workout_sessions AS session ON session.id = workout.workout_session_id
        WHERE session.plan_run_id = %s
          AND session.status NOT IN ('in_progress', 'completed')
        ORDER BY item.exercise_unit_prescription_id, item.ordinal, item.id
        """,
        (plan_run_id,),
    )
    sets_by_exercise: dict[int, list[Row]] = {}
    for item in sets:
        sets_by_exercise.setdefault(cast(int, item["exercise_unit_prescription_id"]), []).append(
            item
        )
    by_workout: dict[int, list[Row]] = {}
    for exercise in exercises:
        by_workout.setdefault(cast(int, exercise["workout_unit_prescription_id"]), []).append(
            {**exercise, "sets": sets_by_exercise.get(cast(int, exercise["id"]), [])}
        )
    return by_workout


# Phase one of the ordinal move (``03`` §6): UNIQUE (workout prescription, ordinal) of
# exec.exercise_unit_prescriptions is not deferrable, so kept rows first move out of the way.
ORDINAL_PARKING_OFFSET = 1_000_000


async def _rebase_prescription(
    connection: Any,
    *,
    session_id: int,
    scheduled_date: date,
    workout_prescription_id: int,
    keep_workout: bool,
    exercises: Sequence[Row],
    unit: Row,
    tree: AppliedTree,
    revision_id: int,
    impact: ApplyImpact,
) -> None:
    """``03`` §6 for one rebound session: clear, discard or rebase each exercise prescription.

    - Plan-fallback rows are a copy of the old plan: deleted, so that the next "prepare"
      regenerates them from the new revision (``fallback_cleared``).
    - Analysis rows (saved by the athlete) whose slot was removed, whose exercise was
      replaced or whose set roles changed are deleted and reported with their loads
      (``analysis_discarded``, ``rebase_reason``).
    - The other analysis rows keep their loads and comments; they move to the new slot,
      variant and sets (ordinal in two phases), their plan snapshots and their sets' rep
      ranges and RIR are refreshed, and ``updated_at`` moves on, so clients holding the
      old version (desktop ``expected_version``, mobile ``prescription_version``) conflict.

    The workout prescription is deleted when nothing is left in it, unless it carries a
    workout comment the athlete wrote; otherwise it is rebound to the new revision's unit
    with fresh snapshots.
    """
    slots = {
        cast(UUID, slot["lineage_key"]): slot
        for slot in tree.slots_by_unit.get(cast(int, unit["id"]), [])
    }
    dropped: list[int] = []
    kept: list[tuple[Row, Row]] = []
    for exercise in exercises:
        if exercise["generation_source"] == "plan_fallback":
            dropped.append(cast(int, exercise["id"]))
            impact.fallback_cleared += 1
            continue
        slot = slots.get(cast(UUID, exercise["lineage_key"]))
        reason = rebase_reason(
            slot=slot,
            slot_set_roles=(
                tree.set_roles_by_variant.get(cast(int, slot["variant_id"]), [])
                if slot is not None
                else []
            ),
            prescribed_exercise_id=cast(int, exercise["prescribed_exercise_id"]),
            prescribed_set_roles=[cast(str, item["role"]) for item in exercise["sets"]],
        )
        if reason is not None:
            dropped.append(cast(int, exercise["id"]))
            impact.analysis_discarded.append(
                discarded_prescription(
                    session_id=session_id,
                    scheduled_date=scheduled_date,
                    prescription=exercise,
                    reason=reason,
                )
            )
            continue
        assert slot is not None  # rebase_reason answers slot_removed without one
        kept.append((exercise, slot))
    if dropped:
        await _execute(
            connection,
            "DELETE FROM exec.exercise_unit_prescriptions WHERE id = ANY(%s)",
            (dropped,),
        )
    if kept:
        await _execute(
            connection,
            """
            UPDATE exec.exercise_unit_prescriptions SET ordinal = ordinal + %s
            WHERE id = ANY(%s)
            """,
            (ORDINAL_PARKING_OFFSET, [cast(int, exercise["id"]) for exercise, _ in kept]),
        )
    for exercise, slot in kept:
        await _execute(
            connection,
            """
            UPDATE exec.exercise_unit_prescriptions AS exercise
            SET ordinal = slot.ordinal,
                source_plan_exercise_slot_id = slot.id,
                source_plan_exercise_variant_id = variant.id,
                source_progression_id = variant.progression_id,
                slot_name_snapshot = slot.name,
                plan_description_snapshot = slot.description,
                plan_goal_snapshot = slot.goal,
                slot_role_snapshot = slot.role,
                progression_model_slug_snapshot = variant.progression_model_slug,
                load_step_kg_snapshot = COALESCE(
                    variant.load_step_kg, defaults.default_load_step_kg
                ),
                updated_at = clock_timestamp()
            FROM plans.exercise_slots AS slot
            JOIN plans.exercise_variants AS variant
              ON variant.slot_id = slot.id AND variant.variant_type = 'DEFAULT'
            JOIN core.exercises AS catalog ON catalog.id = variant.exercise_id
            LEFT JOIN core.resistance_source_load_defaults AS defaults
              ON defaults.resistance_source = catalog.resistance_source
            WHERE exercise.id = %s AND slot.id = %s
            """,
            (exercise["id"], slot["id"]),
        )
        # Same roles in the same order (rebase_reason): pair the sets by position.
        plan_sets = await _fetch_all(
            connection,
            """
            SELECT id FROM plans.set_infra_prescriptions
            WHERE exercise_variant_id = %s
            ORDER BY ordinal
            """,
            (slot["variant_id"],),
        )
        for saved, planned in zip(exercise["sets"], plan_sets, strict=True):
            await _execute(
                connection,
                """
                UPDATE exec.set_prescriptions AS saved
                SET source_plan_set_infra_id = planned.id,
                    rep_min = planned.rep_min,
                    rep_max = planned.rep_max,
                    target_rir = planned.rir
                FROM plans.set_infra_prescriptions AS planned
                WHERE saved.id = %s AND planned.id = %s
                """,
                (saved["id"], planned["id"]),
            )
        impact.analysis_rebased += 1
    if not kept and not keep_workout:
        await _execute(
            connection,
            "DELETE FROM exec.workout_unit_prescriptions WHERE id = %s",
            (workout_prescription_id,),
        )
        return
    await _execute(
        connection,
        """
        UPDATE exec.workout_unit_prescriptions AS workout
        SET source_plan_revision_id = %s,
            source_plan_workout_unit_id = unit.id,
            name_snapshot = unit.name,
            description_snapshot = unit.description,
            warmup_notes_snapshot = unit.warmup_notes,
            stretch_notes_snapshot = unit.stretch_notes,
            updated_at = clock_timestamp()
        FROM plans.workout_unit_prescriptions AS unit
        WHERE workout.id = %s AND unit.id = %s
        """,
        (revision_id, workout_prescription_id, unit["id"]),
    )


async def _ensure_sessions(
    connection: Any,
    *,
    plan_run_id: int,
    tree: AppliedTree,
    track_by_unit: dict[int, int],
    microcycles: Sequence[Row],
    occurrences: set[tuple[int, int]],
    occupied: Counter[date],
    today: date,
    impact: ApplyImpact,
) -> None:
    """A session for every workout in every microcycle that lacks one (``03`` §5.3).

    Never in the past. In the current microcycle a date that already holds a non-cancelled
    session is not used (the workout starts with the next microcycle); a retained
    cancellation never blocks a new session.
    """
    current = current_microcycle(microcycles, today)
    for unit in tree.units:
        track_id = track_by_unit[cast(int, unit["id"])]
        for microcycle in microcycles:
            if (cast(int, microcycle["id"]), track_id) in occurrences:
                continue
            scheduled_date = cast(date, microcycle["starts_on"]) + timedelta(
                days=cast(int, unit["day_ordinal"])
            )
            if scheduled_date < today:
                continue
            if (
                current is not None
                and microcycle["id"] == current["id"]
                and occupied[scheduled_date] > 0
            ):
                impact.deferred_to_next_microcycle += 1
                continue
            await _execute(
                connection,
                """
                INSERT INTO exec.workout_sessions (
                    plan_run_id, microcycle_id, workout_unit_track_id,
                    source_plan_day_id, source_plan_workout_unit_id,
                    scheduled_date, status
                ) VALUES (%s, %s, %s, %s, %s, %s, 'scheduled')
                """,
                (
                    plan_run_id,
                    microcycle["id"],
                    track_id,
                    unit["day_id"],
                    unit["id"],
                    scheduled_date,
                ),
            )
            occurrences.add((cast(int, microcycle["id"]), track_id))
            occupied[scheduled_date] += 1
            impact.added += 1


def not_executable(code: str, issues: Sequence[ExecutabilityIssue]) -> ExecutionAPIError:
    """422 with a readable summary as the message and every issue in ``details.issues``.

    ``code`` is ``plan_not_executable`` (run creation) or ``run_plan_not_executable``
    (Apply, T3.3); both carry the same issue list (``03`` §3, ``04`` §2).
    """
    return ExecutionAPIError(
        422,
        code,
        summarize_issues(
            issues, lead=APPLY_LEAD if code == "run_plan_not_executable" else START_LEAD
        ),
        {"issues": [issue.as_dict() for issue in issues]},
    )


async def _begin_snapshot(connection: Any) -> None:
    """Make every following read of this transaction see one snapshot."""
    await _execute(connection, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")


async def _execute(connection: Any, query: str, params: tuple[Any, ...] | None = None) -> None:
    async with connection.cursor() as cursor:
        await cursor.execute(query, params)


async def _fetch_all(connection: Any, query: str, params: tuple[Any, ...]) -> list[Row]:
    async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())


async def _fetch_optional(
    connection: Any,
    query: str,
    params: tuple[Any, ...],
) -> Row | None:
    async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return cast(Row | None, await cursor.fetchone())


async def _fetch_one(connection: Any, query: str, params: tuple[Any, ...]) -> Row:
    row = await _fetch_optional(connection, query, params)
    if row is None:
        raise RuntimeError("Database query unexpectedly returned no rows")
    return row
