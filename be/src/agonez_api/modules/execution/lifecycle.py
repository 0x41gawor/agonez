"""Date-owned lifecycle transitions of plan runs and their sessions (``02`` §5, ``03`` §2).

One definition, used by every writer that applies them: ``ExecutionRepository.reconcile`` and
``MobileExecutionRepository.reconcile`` (before their reads) and Apply (step 0, under its
locks). This module imports nothing from the repositories, so all three can import it.

Lock order: every transaction that locks several sessions of a run locks them in id order
(Apply: ``ORDER BY id FOR UPDATE``; here: the ``due`` CTEs). Without it, a reconcile marking
sessions missed in scan order and an Apply locking them in id order could deadlock
(handoff/T3.3.md "Known gaps"). The run rows are locked the same way, before the sessions,
as Apply does (run row -> sessions).
"""

from datetime import date
from typing import Any


async def reconcile_run_dates(connection: Any, plan_run_id: int | None, as_of: date) -> None:
    """Date-owned lifecycle transitions, in the caller's transaction (all runs for ``None``).

    A scheduled run whose start date has come becomes active; a scheduled session whose date
    has passed without a performance becomes missed. Rows are locked in id order first; a row
    that no longer qualifies once its lock is granted (changed by the transaction that held
    it) is skipped by the re-check in the ``UPDATE``.
    """
    async with connection.cursor() as cursor:
        await cursor.execute(
            """
            WITH due AS (
                SELECT run.id FROM exec.plan_runs AS run
                WHERE (%s::integer IS NULL OR run.id = %s)
                  AND run.status = 'scheduled' AND run.starts_on <= %s
                ORDER BY run.id
                FOR UPDATE
            )
            UPDATE exec.plan_runs AS run
            SET status = 'active', updated_at = clock_timestamp()
            FROM due
            WHERE run.id = due.id AND run.status = 'scheduled' AND run.starts_on <= %s
            """,
            (plan_run_id, plan_run_id, as_of, as_of),
        )
        await cursor.execute(
            """
            WITH due AS (
                SELECT session.id FROM exec.workout_sessions AS session
                WHERE (%s::integer IS NULL OR session.plan_run_id = %s)
                  AND session.status = 'scheduled'
                  AND session.scheduled_date < %s
                ORDER BY session.id
                FOR UPDATE
            )
            UPDATE exec.workout_sessions AS session
            SET status = 'missed', updated_at = clock_timestamp()
            FROM due
            WHERE session.id = due.id
              AND session.status = 'scheduled'
              AND session.scheduled_date < %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM exec.workout_unit_prescriptions AS prescription
                  JOIN exec.workout_unit_performances AS performance
                    ON performance.workout_unit_prescription_id = prescription.id
                  WHERE prescription.workout_session_id = session.id
              )
            """,
            (plan_run_id, plan_run_id, as_of, as_of),
        )
