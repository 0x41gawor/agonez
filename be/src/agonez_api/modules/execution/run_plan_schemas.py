"""API models of the run-plan endpoints (``04`` §1.1, §1.4)."""

from datetime import datetime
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
