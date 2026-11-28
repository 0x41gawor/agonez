"""Run plans: the private copy of a plan that a plan run executes (``02`` §3.2, §3.3; D1-D4).

Functions that take a ``connection`` work inside the caller's transaction; ``get_state``,
``get_revision`` and ``discard`` open their own. Run creation
(``ExecutionRepository.create_plan_run``) first locks and checks its source with
``lock_library_source``, then copies it with ``create_run_plan``; the run itself is inserted
afterwards and points at the copy (``plan_runs.run_plan_id``).

Operations that change a run plan's revisions lock in one order (``02`` §5): the run's
advisory lock (shared with mobile workout start) -> the ``plan_runs`` row -> the run plan row
(shared with draft saves) -> the DRAFT revision row.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from agonez_api.core.database import DatabasePool
from agonez_api.modules.execution.errors import (
    ExecutionAPIError,
    conflict,
    invalid,
    not_found,
)
from agonez_api.modules.execution.run_plan_schemas import RunPlanDiscard
from agonez_api.modules.plans.executability import (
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
                # Checked before locking: the advisory lock only accepts 32-bit ids.
                if (
                    await _fetch_optional(
                        connection,
                        "SELECT id FROM exec.plan_runs WHERE id = %s",
                        (plan_run_id,),
                    )
                    is None
                ):
                    raise _run_not_found()
                await _execute(
                    connection,
                    "SELECT pg_advisory_xact_lock(%s, %s)",
                    (RUN_ADVISORY_LOCK, plan_run_id),
                )
                run = await _fetch_optional(
                    connection,
                    """
                    SELECT status::text AS status, run_plan_id
                    FROM exec.plan_runs WHERE id = %s
                    FOR UPDATE
                    """,
                    (plan_run_id,),
                )
                if run is None:  # deleted while this request waited
                    raise _run_not_found()
                run_plan_id = cast(int, run["run_plan_id"])
                await _fetch_one(
                    connection,
                    "SELECT id FROM plans.workout_plans WHERE id = %s FOR UPDATE",
                    (run_plan_id,),
                )
                draft = await _fetch_one(
                    connection,
                    """
                    SELECT id, lock_version FROM plans.plan_revisions
                    WHERE plan_id = %s AND status = 'DRAFT'
                    FOR UPDATE
                    """,
                    (run_plan_id,),
                )
                if run["status"] not in MODIFIABLE_RUN_STATUSES:
                    raise conflict(
                        "run_plan_not_modifiable",
                        f"The plan of a {run['status']} run cannot be changed",
                        {"run_status": run["status"]},
                    )
                if payload.draft_lock_version != draft["lock_version"]:
                    raise conflict(
                        "draft_version_conflict",
                        "The working copy changed after it was loaded",
                        {"current_lock_version": draft["lock_version"]},
                    )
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


def not_executable(code: str, issues: Sequence[ExecutabilityIssue]) -> ExecutionAPIError:
    """422 with a readable summary as the message and every issue in ``details.issues``.

    ``code`` is ``plan_not_executable`` (run creation) or ``run_plan_not_executable``
    (Apply, T3.3); both carry the same issue list (``03`` §3, ``04`` §2).
    """
    return ExecutionAPIError(
        422,
        code,
        summarize_issues(issues),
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
