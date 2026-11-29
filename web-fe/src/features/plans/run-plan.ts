// PlanCreator in run context (`05` §4): what the run-plan editor hands to PlanCreatorView, the
// interface of the Apply dialog it opens, and the mapping of Apply's server issues onto the editor.
// The Run plan tab shares the Apply success summary; the promote dialog takes its default name here.
import type { Ref } from 'vue'

import type {
  PlanRunStatus,
  RunPlanApplyResult,
  RunPlanIssue,
  RunPlanState,
} from '@/api/execution-types'
import type { PlanEditorState, PlanValidationIssue } from '@/features/plans/editor'
import type { GlanceEditorTarget } from '@/features/plans/glance'

/** Present only while PlanCreator edits the own plan of a run. */
export interface RunPlanEditorContext {
  runId: number
  runName: string
  state: Ref<RunPlanState>
  /** Re-fetches `RunPlanState`; rejects when the request fails (the old state stays). */
  refresh: () => Promise<void>
}

/**
 * The interface of the Apply dialog (`05` §5, T4.4's `RunPlanApplyDialog`), and the scope of
 * PlanCreatorView's `apply-dialog` slot: bind all of it to the dialog with `v-bind`.
 * `onClose` follows every outcome, after the event that reports it.
 */
export interface RunPlanApplyDialogBindings {
  state: RunPlanState
  /** Re-fetches `state`; rejects when that fails. */
  refresh: () => Promise<void>
  /** The lock version of the saved working copy the editor shows. */
  draftLockVersion: number
  /** Applied, including the `already_applied` replay. */
  onApplied: (result: RunPlanApplyResult) => void
  /** 409 `draft_version_conflict`. */
  onDraftConflict: (message: string) => void
  /** 409 `run_plan_not_modifiable`: the run has ended. */
  onNotModifiable: (runStatus: PlanRunStatus) => void
  /** 422 `run_plan_unchanged`: there was nothing to apply. */
  onUnchanged: () => void
  /** "Show in editor" of 422 `run_plan_not_executable` (`05` §4.4). */
  onShowIssues: (issues: RunPlanIssue[]) => void
  /** Unmounts the dialog. */
  onClose: () => void
}

/** What the success message of an Apply names (`05` §4.2). */
export interface AppliedSummary {
  revision: number
  /** `null` when there is no count worth naming: a replay (no impact), or no rebound session. */
  sessions: number | null
}

export function appliedSummary(result: RunPlanApplyResult): AppliedSummary {
  return {
    revision: result.applied_revision?.revision_no ?? result.state.current_revision.revision_no,
    sessions: result.impact?.sessions.rebound || null,
  }
}

/**
 * The name "Save as new plan…" proposes (`05` §7), cut to the API's 200 characters (code points,
 * as the server counts them).
 */
export function defaultPromotionName(planName: string, runName: string): string {
  return Array.from(`${planName} — ${runName}`).slice(0, 200).join('').trimEnd()
}

const DAY_PATH = /^days\.(\d+)\.workout_unit(?:\.exercise_slots\.(\d+))?$/

/**
 * The editor path that shows a server issue. `issue.path` addresses the saved draft by its
 * zero-based ordinals; the editor addresses fields by client key.
 */
function editorPath(draft: PlanEditorState, issue: RunPlanIssue): string {
  const match = DAY_PATH.exec(issue.path)
  if (!match) return 'days'
  const day = draft.days.find((item) => item.ordinal === Number(match[1]))
  if (!day?.workout_unit) return 'days'
  const dayPath = `days.${day.clientKey}`
  if (match[2] === undefined) return `${dayPath}.workout`
  const slot = day.workout_unit.exercise_slots.find((item) => item.ordinal === Number(match[2]))
  if (!slot) return `${dayPath}.workout`
  const slotPath = `${dayPath}.slots.${slot.clientKey}`
  // Missing sets belong to the exercise that is there; every other slot problem to the choice of it.
  const performed = slot.variants.find((variant) => variant.variant_type === 'DEFAULT')
  return issue.code === 'exercise_without_sets' && performed
    ? `${slotPath}.variants.${performed.clientKey}`
    : `${slotPath}.variants`
}

/**
 * Apply's `run_plan_not_executable` issues as editor validation issues, in the server's order.
 * Plan-wide issues, and any whose ordinals the draft does not hold, are shown on `days`.
 */
export function mapServerIssues(
  draft: PlanEditorState,
  issues: RunPlanIssue[],
): PlanValidationIssue[] {
  return issues.map((issue) => ({ path: editorPath(draft, issue), message: issue.message }))
}

/** The day, and exercise slot, to open for a mapped issue path; `null` for plan-wide issues. */
export function issueEditorTarget(draft: PlanEditorState, path: string): GlanceEditorTarget | null {
  const [, dayKey, scope, slotKey] = path.split('.')
  const day = draft.days.find((item) => item.clientKey === dayKey)
  if (!day) return null
  return {
    dayKey: day.clientKey,
    dayId: day.id,
    workoutKey: day.workout_unit?.clientKey ?? null,
    workoutId: day.workout_unit?.id ?? null,
    ...(scope === 'slots' ? { slotKey } : {}),
  }
}
