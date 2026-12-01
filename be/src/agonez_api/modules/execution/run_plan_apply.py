"""Pure decisions of a run-plan Apply (``03`` §1, §2, §5): which sessions it may touch,
where a rebound session goes, and what it reports.

The SQL lives in ``run_plan_repository.py``; these functions only look at rows that the
repository read inside the Apply's transaction, under its locks.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Any, cast

from agonez_api.modules.mobile_execution.repository import startable_session_ids

Row = dict[str, Any]

EXECUTED_STATUSES = frozenset({"in_progress", "completed"})


class SessionClass(str, Enum):
    """``03`` §1: only pending sessions are ever touched by an Apply."""

    EXECUTED = "executed"  # in progress or completed: never rebound, re-dated or re-prescribed
    PENDING = "pending"  # can still be executed
    SETTLED = "settled"  # unexecuted but terminal


def classify_sessions(
    sessions: Sequence[Row],
    *,
    today: date,
    current_revision_id: int,
) -> dict[int, SessionClass]:
    """Classify every session of a run against its current revision *before* the Apply.

    Each row needs ``session_id``, ``workout_track_id``, ``microcycle_ordinal``, ``status``,
    ``scheduled_date`` and ``bound_revision_id`` (the revision of its ``source_plan_day_id``).
    Date-owned transitions must already be applied (no ``scheduled`` session in the past).

    - ``scheduled``: pending (a projection of the plan).
    - ``cancelled``: pending while it can be un-cancelled, i.e. dated today or later and bound
      to the current revision; an athlete cancellation retained by an earlier Apply (bound to
      an older revision) is settled, as un-cancelling it is refused (``02`` §3.4).
    - ``missed``: pending when recoverable, exactly the missed occurrences mobile start
      accepts (``startable_session_ids``: after the track's latest executed occurrence,
      bound to the current revision, and not yet superseded by a due occurrence of the same
      track); otherwise settled.
    """
    startable = startable_session_ids(
        [
            {**row, "bound_to_current_revision": row["bound_revision_id"] == current_revision_id}
            for row in sessions
        ],
        as_of=today,
    )
    classes: dict[int, SessionClass] = {}
    for row in sessions:
        session_id = cast(int, row["session_id"])
        status = row["status"]
        if status in EXECUTED_STATUSES:
            classes[session_id] = SessionClass.EXECUTED
        elif status == "scheduled":
            classes[session_id] = SessionClass.PENDING
        elif status == "cancelled":
            can_be_uncancelled = (
                row["scheduled_date"] >= today and row["bound_revision_id"] == current_revision_id
            )
            classes[session_id] = (
                SessionClass.PENDING if can_be_uncancelled else SessionClass.SETTLED
            )
        elif status == "missed" and session_id in startable:
            classes[session_id] = SessionClass.PENDING
        else:
            classes[session_id] = SessionClass.SETTLED
    return classes


class Redate(str, Enum):
    KEPT = "kept"
    REDATED = "redated"
    SKIPPED = "redate_skipped"  # the new day already holds an executed session


def rebound_date(
    *,
    status: str,
    scheduled_date: date,
    microcycle_starts_on: date,
    day_ordinal: int,
    today: date,
    executed_dates: Iterable[date],
) -> tuple[date, Redate]:
    """The date of a pending session rebound to a workout on day ``day_ordinal`` (``03`` §5.1).

    An athlete cancellation never moves. Sessions of the current (or a past) microcycle keep
    their date: day changes take effect from the next microcycle (v1 limitation). A session
    of a future microcycle moves to its workout's new day, unless an executed session of that
    microcycle already holds that date (``executed_dates``).
    """
    if status == "cancelled" or microcycle_starts_on <= today:
        return scheduled_date, Redate.KEPT
    new_date = microcycle_starts_on + timedelta(days=day_ordinal)
    if new_date == scheduled_date:
        return scheduled_date, Redate.KEPT
    if new_date in set(executed_dates):
        return scheduled_date, Redate.SKIPPED
    return new_date, Redate.REDATED


# ``04`` §1.3 ``analysis_discarded[].reason``.
SLOT_REMOVED = "slot_removed"
EXERCISE_CHANGED = "exercise_changed"
SET_STRUCTURE_CHANGED = "set_structure_changed"
WORKOUT_REMOVED = "workout_removed"


def rebase_reason(
    *,
    slot: Row | None,
    slot_set_roles: Sequence[str],
    prescribed_exercise_id: int,
    prescribed_set_roles: Sequence[str],
) -> str | None:
    """Why a saved analysis prescription cannot follow its slot into the new revision
    (``03`` §6, T-UNIT-PRX-01), or ``None`` when it can be rebased with its loads.

    ``slot`` is the new revision's slot with the prescription track's lineage in the
    session's workout (``None``: the exercise was removed); its ``exercise_id`` is the DEFAULT
    variant's. Set roles are compared in ordinal order, so equal lists mean equal counts; rep
    ranges, RIR, progression model and load step may differ (they are refreshed). Q4 default:
    a changed set structure is discarded and reported, loads are not carried over by role.
    """
    if slot is None:
        return SLOT_REMOVED
    if slot["exercise_id"] != prescribed_exercise_id:
        return EXERCISE_CHANGED
    if list(slot_set_roles) != list(prescribed_set_roles):
        return SET_STRUCTURE_CHANGED
    return None


def discarded_prescription(
    *, session_id: int, scheduled_date: date, prescription: Row, reason: str
) -> Row:
    """One ``analysis_discarded`` item; ``loads_kg`` are the saved loads in set order."""
    return {
        "session_id": session_id,
        "scheduled_date": scheduled_date,
        "exercise_trace_id": prescription["exercise_track_id"],
        "name": prescription["name"],
        "reason": reason,
        "loads_kg": [
            None if item["prescribed_load_kg"] is None else float(item["prescribed_load_kg"])
            for item in prescription["sets"]
        ],
    }


def current_microcycle(microcycles: Sequence[Row], today: date) -> Row | None:
    return next(
        (item for item in microcycles if item["starts_on"] <= today <= item["ends_on"]),
        None,
    )


def event_microcycle(microcycles: Sequence[Row], today: date) -> Row:
    """Where the change event goes (``03`` §2): the current microcycle; the first before the
    run starts, the last after it ends."""
    ordered = sorted(microcycles, key=lambda item: item["ordinal"])
    current = current_microcycle(ordered, today)
    if current is not None:
        return current
    return ordered[0] if today < ordered[0]["starts_on"] else ordered[-1]


@dataclass
class ApplyImpact:
    """What an Apply changed (``04`` §1.3), collected while it reconciles."""

    rebound: int = 0
    redated: int = 0
    added: int = 0
    removed: int = 0
    retained: int = 0
    redate_skipped: int = 0
    deferred_to_next_microcycle: int = 0
    untouched_executed: int = 0
    # {workout_trace_id, name}
    workouts_added: list[Row] = field(default_factory=list)
    # {workout_trace_id, name, sessions_removed, sessions_retained}
    workouts_retired: list[Row] = field(default_factory=list)
    # {exercise_trace_id, workout_trace_id, workout_name, name}; workouts the run keeps only
    exercises_added: list[Row] = field(default_factory=list)
    exercises_retired: list[Row] = field(default_factory=list)
    fallback_cleared: int = 0
    analysis_rebased: int = 0
    analysis_discarded: list[Row] = field(default_factory=list)
    in_progress_session: Row | None = None

    def summary(self) -> dict[str, int]:
        """``metadata.impact`` of the change event: exactly the keys of
        ``RunPlanImpactSummary`` (``04`` §1.1; the run-plan state refuses any other key)."""
        return {
            "sessions_rebound": self.rebound,
            "sessions_added": self.added,
            "sessions_removed": self.removed,
            "sessions_retained": self.retained,
            "exercises_added": len(self.exercises_added),
            "exercises_retired": len(self.exercises_retired),
            "analysis_rebased": self.analysis_rebased,
            "analysis_discarded": len(self.analysis_discarded),
        }

    def report(self, *, rolled_back: bool) -> dict[str, Any]:
        """The ``impact`` of the Apply result (``RunPlanApplyImpact``).

        A dry run rolls its rows back, so the ids of the tracks it created are ``null``.
        """

        def created(rows: list[Row], key: str) -> list[Row]:
            return [{**row, key: None} if rolled_back else dict(row) for row in rows]

        return {
            "sessions": {
                "rebound": self.rebound,
                "redated": self.redated,
                "added": self.added,
                "removed": self.removed,
                "retained": self.retained,
                "redate_skipped": self.redate_skipped,
                "deferred_to_next_microcycle": self.deferred_to_next_microcycle,
                "untouched_executed": self.untouched_executed,
            },
            "workouts": {
                "added": created(self.workouts_added, "workout_trace_id"),
                "retired": [dict(row) for row in self.workouts_retired],
            },
            "exercises": {
                "added": created(self.exercises_added, "exercise_trace_id"),
                "retired": [dict(row) for row in self.exercises_retired],
            },
            "prescriptions": {
                "fallback_cleared": self.fallback_cleared,
                "analysis_rebased": self.analysis_rebased,
                "analysis_discarded": [dict(row) for row in self.analysis_discarded],
            },
            "in_progress_session": (
                dict(self.in_progress_session) if self.in_progress_session else None
            ),
        }
