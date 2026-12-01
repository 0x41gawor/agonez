import type { RouteLocationRaw } from 'vue-router'

import type { PlanDraftArtifact } from '@/api/plan-types'

/**
 * Shows the run-plan UI ("Plan modifications during a plan run", docs `05` §1).
 *
 * While `false` the app behaves exactly as before the feature: the run-plan routes are not
 * registered, the Execution layout renders no Run plan tab and `/plans/:id` does not redirect run
 * plans. Switched on in `06` step #12 (2026-11-29); setting it back to `false` and redeploying the
 * frontend is the kill switch (the backend needs no change).
 */
export const RUN_PLAN_UI_ENABLED = true

/**
 * Where `/plans/:planId` sends a run plan's draft artifact, or `null` to stay in the library
 * editor (library plans, or any plan while the run-plan UI is hidden).
 */
export function runPlanEditorRedirect(
  artifact: Pick<PlanDraftArtifact, 'scope' | 'plan_run_id'>,
  enabled: boolean = RUN_PLAN_UI_ENABLED,
): RouteLocationRaw | null {
  if (!enabled || artifact.scope !== 'run' || artifact.plan_run_id == null) return null
  return { name: 'execution-run-plan-editor', params: { runId: String(artifact.plan_run_id) } }
}
