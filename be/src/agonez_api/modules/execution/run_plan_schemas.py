"""API models of the run-plan endpoints (``04`` §1.1, §1.3, §1.4)."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from agonez_api.modules.execution.schemas import (
    APIModel,
    CurrentRevisionRef,
    PlanRef,
    PlanRunStatus,
)
from agonez_api.modules.plans.schemas import PlanAccent


class RunPlanInfo(APIModel):
    """The run plan's current identity. These fields are not revision-scoped (``01`` D14)."""

    plan_id: int
    code: str
    name: str
    accent: PlanAccent | None
    image_url: str | None


class RunPlanDefinitionSummary(APIModel):
    """Size of a revision: all days (rest days too) and the sets of the DEFAULT variants."""

    days: int
    workouts: int
    exercises: int
    sets: int


class RunPlanCurrentRevision(CurrentRevisionRef):
    released_at: datetime
    summary: RunPlanDefinitionSummary


class RunPlanDraftState(APIModel):
    plan_revision_id: int
    revision_no: int
    lock_version: int
    updated_at: datetime
    has_unapplied_changes: bool


class RunPlanImpactSummary(APIModel):
    """``metadata.impact`` of a ``plan_revision_changed`` event written by Apply."""

    sessions_rebound: int
    sessions_added: int
    sessions_removed: int
    sessions_retained: int
    exercises_added: int
    exercises_retired: int
    analysis_rebased: int
    analysis_discarded: int


class RunPlanHistoryEntry(APIModel):
    plan_revision_id: int
    revision_no: int
    released_at: datetime
    origin: Literal["copied_from_library", "applied"]
    note: str | None
    event_id: int | None
    impact: RunPlanImpactSummary | None


class RunPlanState(APIModel):
    plan_run_id: int
    run_status: PlanRunStatus
    modifiable: bool
    run_plan: RunPlanInfo
    source_plan: PlanRef | None
    current_revision: RunPlanCurrentRevision
    draft: RunPlanDraftState
    history: list[RunPlanHistoryEntry]  # newest first


class RunPlanDiscard(APIModel):
    draft_lock_version: int = Field(ge=1)


class RunPlanApply(APIModel):
    """``04`` §1.3. There is no effective date: an Apply takes effect today (``01`` §10)."""

    draft_lock_version: int = Field(ge=1)
    expected_applied_revision_id: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=500)
    dry_run: bool = False


class RunPlanRevisionRef(APIModel):
    plan_revision_id: int
    revision_no: int


class RunPlanAppliedRevision(APIModel):
    plan_revision_id: int | None  # null for a dry run: the revision was rolled back
    revision_no: int
    released_at: datetime | None


class RunPlanSessionImpact(APIModel):
    rebound: int
    redated: int
    added: int
    removed: int
    retained: int
    redate_skipped: int
    deferred_to_next_microcycle: int
    untouched_executed: int


class RunPlanWorkoutChange(APIModel):
    workout_trace_id: int | None  # null for a workout added by a dry run
    name: str


class RunPlanRetiredWorkout(RunPlanWorkoutChange):
    sessions_removed: int
    sessions_retained: int


class RunPlanExerciseChange(APIModel):
    exercise_trace_id: int | None  # null for an exercise added by a dry run
    workout_trace_id: int
    workout_name: str
    name: str


class RunPlanWorkoutImpact(APIModel):
    added: list[RunPlanWorkoutChange]
    retired: list[RunPlanRetiredWorkout]


class RunPlanExerciseImpact(APIModel):
    """Exercises added to or removed from workouts that the run keeps (not whole workouts)."""

    added: list[RunPlanExerciseChange]
    retired: list[RunPlanExerciseChange]


class RunPlanDiscardedPrescription(APIModel):
    session_id: int
    scheduled_date: date
    exercise_trace_id: int
    name: str
    reason: Literal["slot_removed", "exercise_changed", "set_structure_changed", "workout_removed"]
    loads_kg: list[float | None]


class RunPlanPrescriptionImpact(APIModel):
    fallback_cleared: int
    analysis_rebased: int
    analysis_discarded: list[RunPlanDiscardedPrescription]


class RunPlanInProgressSession(APIModel):
    session_id: int
    workout_name: str
    keeps_revision_no: int


class RunPlanApplyImpact(APIModel):
    sessions: RunPlanSessionImpact
    workouts: RunPlanWorkoutImpact
    exercises: RunPlanExerciseImpact
    prescriptions: RunPlanPrescriptionImpact
    in_progress_session: RunPlanInProgressSession | None


class RunPlanApplyResult(APIModel):
    dry_run: bool
    already_applied: bool
    previous_revision: RunPlanRevisionRef
    applied_revision: RunPlanAppliedRevision
    effective_on: date
    impact: RunPlanApplyImpact | None  # null for an idempotent replay
    state: RunPlanState  # after the Apply; the unchanged state for a dry run
