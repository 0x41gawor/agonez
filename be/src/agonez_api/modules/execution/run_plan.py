"""Run-plan lifecycle operations of one plan run (``02`` §3.2; ``04`` §1).

Reading the state and a revision, discarding the working copy's changes and applying them
to the run. Editing the working copy itself goes through the Plans API. The Apply route is
registered with T3.4 (prescription rebase); until then only tests call ``apply``.
"""

from collections.abc import Callable
from datetime import date

from agonez_api.modules.execution.repository import ExecutionRepository
from agonez_api.modules.execution.run_plan_repository import (
    MODIFIABLE_RUN_STATUSES,
    RunPlanRepository,
    RunPlanStateRows,
)
from agonez_api.modules.execution.run_plan_schemas import (
    RunPlanApply,
    RunPlanApplyResult,
    RunPlanDiscard,
    RunPlanState,
)
from agonez_api.modules.plans.images import image_url
from agonez_api.modules.plans.schemas import PlanRevisionArtifact
from agonez_api.modules.plans.service import PlanService


class RunPlanService:
    def __init__(
        self,
        repository: RunPlanRepository,
        execution_repository: ExecutionRepository,
        *,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._repository = repository
        self._execution_repository = execution_repository
        self._today = today

    async def get_state(self, plan_run_id: int) -> RunPlanState:
        await self._reconcile(plan_run_id)
        return self._state(await self._repository.get_state(plan_run_id))

    async def get_revision(self, plan_run_id: int, revision_id: int) -> PlanRevisionArtifact:
        rows, revision = await self._repository.get_revision(plan_run_id, revision_id)
        return PlanRevisionArtifact.model_validate(
            {
                **dict(PlanService.assemble_draft(rows)),
                "status": rows.header["revision_status"],
                "released_at": revision["released_at"],
            }
        )

    async def discard(self, plan_run_id: int, payload: RunPlanDiscard) -> RunPlanState:
        await self._reconcile(plan_run_id)
        return self._state(await self._repository.discard(plan_run_id, payload))

    async def apply(self, plan_run_id: int, payload: RunPlanApply) -> RunPlanApplyResult:
        """``04`` §1.3. "Now" is this service's clock, the one ``reconcile`` uses (``03`` §1)."""
        outcome = await self._repository.apply(plan_run_id, payload, as_of=self._today())
        return RunPlanApplyResult.model_validate(
            {
                "dry_run": payload.dry_run,
                "already_applied": outcome.already_applied,
                "previous_revision": outcome.previous_revision,
                "applied_revision": outcome.applied_revision,
                "effective_on": outcome.effective_on,
                "impact": (
                    outcome.impact.report(rolled_back=payload.dry_run)
                    if outcome.impact is not None
                    else None
                ),
                "state": self._state(outcome.state),
            }
        )

    async def _reconcile(self, plan_run_id: int) -> None:
        """Date-owned transitions first, so ``run_status`` agrees with the run's other reads."""
        await self._execution_repository.reconcile(plan_run_id, self._today())

    @staticmethod
    def _state(rows: RunPlanStateRows) -> RunPlanState:
        run = rows.run
        # Revision numbers are unique per plan, so the newest history entry is the current one.
        current = rows.history[0]
        return RunPlanState.model_validate(
            {
                "plan_run_id": run["plan_run_id"],
                "run_status": run["run_status"],
                "modifiable": run["run_status"] in MODIFIABLE_RUN_STATUSES,
                "run_plan": {
                    "plan_id": run["plan_id"],
                    "code": run["plan_code"],
                    "name": run["plan_name"],
                    "accent": run["plan_accent"],
                    "image_url": image_url(run["plan_id"], run["image_checksum"]),
                },
                "source_plan": (
                    {
                        "plan_id": run["source_plan_id"],
                        "code": run["source_plan_code"],
                        "name": run["source_plan_name"],
                    }
                    if run["source_plan_id"] is not None
                    else None
                ),
                "current_revision": {
                    "plan_revision_id": current["plan_revision_id"],
                    "revision_no": current["revision_no"],
                    "released_at": current["released_at"],
                    "summary": rows.summary,
                },
                "draft": {
                    "plan_revision_id": rows.draft["id"],
                    "revision_no": rows.draft["revision_no"],
                    "lock_version": rows.draft["lock_version"],
                    "updated_at": rows.draft["updated_at"],
                    "has_unapplied_changes": rows.has_unapplied_changes,
                },
                "history": [
                    {
                        **entry,
                        "origin": (
                            "copied_from_library" if entry["revision_no"] == 1 else "applied"
                        ),
                    }
                    for entry in rows.history
                ],
            }
        )
