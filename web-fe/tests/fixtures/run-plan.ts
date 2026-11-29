// Run-plan fixtures (`04` §1, §4): every example of the contract, the state variants the Run plan
// tab renders, and the error bodies of both API conventions. Each export is a function returning a
// fresh object, so tests may mutate what they get.
import { ApiError } from '@/api/client'
import type {
  RunPlanApplyRequest,
  RunPlanApplyResult,
  RunPlanErrorCode,
  RunPlanErrorDetails,
  RunPlanImpact,
  RunPlanState,
} from '@/api/execution-types'
import type { PlanDraftArtifact, PlanRevisionArtifact } from '@/api/plan-types'
import { planArtifact } from './plans'

// ---------------------------------------------------------------- state (`GET …/run-plan`)

/** `04` §1.1 verbatim: an active run with one applied change and unapplied edits in the draft. */
export function runPlanState(): RunPlanState {
  return {
    plan_run_id: 14,
    run_status: 'active',
    modifiable: true,
    run_plan: {
      plan_id: 41,
      code: 'P041',
      name: 'PPL upper focus',
      accent: 'teal',
      image_url: '/api/plans/41/image?v=3f2a',
    },
    source_plan: { plan_id: 15, code: 'P015', name: 'PPL upper focus' },
    current_revision: {
      plan_revision_id: 88,
      revision_no: 3,
      released_at: '2026-11-18T19:02:11Z',
      summary: { days: 7, workouts: 5, exercises: 36, sets: 112 },
    },
    draft: {
      plan_revision_id: 89,
      revision_no: 4,
      lock_version: 7,
      updated_at: '2026-11-21T08:40:00Z',
      has_unapplied_changes: true,
    },
    history: [
      {
        plan_revision_id: 88,
        revision_no: 3,
        released_at: '2026-11-18T19:02:11Z',
        origin: 'applied',
        note: 'Pec deck removed from the gym',
        event_id: 512,
        impact: {
          sessions_rebound: 21, sessions_added: 0, sessions_removed: 0, sessions_retained: 0,
          exercises_added: 1, exercises_retired: 1,
          analysis_rebased: 3, analysis_discarded: 1,
        },
      },
      {
        plan_revision_id: 70,
        revision_no: 1,
        released_at: '2026-10-26T07:00:00Z',
        origin: 'copied_from_library',
        note: null,
        event_id: null,
        impact: null,
      },
    ],
  }
}

/** A run that was never modified: revision 1 applied, draft r2 equal to it. */
export function freshRunPlanState(): RunPlanState {
  const state = runPlanState()
  return {
    ...state,
    current_revision: {
      plan_revision_id: 70,
      revision_no: 1,
      released_at: '2026-10-26T07:00:00Z',
      summary: { days: 7, workouts: 5, exercises: 36, sets: 112 },
    },
    draft: {
      plan_revision_id: 71,
      revision_no: 2,
      lock_version: 1,
      updated_at: '2026-10-26T07:00:00Z',
      has_unapplied_changes: false,
    },
    history: state.history.slice(-1),
  }
}

/** `run_status: completed`: not modifiable, still promotable. */
export function endedRunPlanState(): RunPlanState {
  return {
    ...runPlanState(),
    run_status: 'completed',
    modifiable: false,
  }
}

/** The library plan the run was copied from has been deleted. */
export function sourceDeletedRunPlanState(): RunPlanState {
  return { ...runPlanState(), source_plan: null }
}

/** A converted legacy run: an `applied` history entry without impact (handoff/T3.2.md). */
export function convertedRunPlanState(): RunPlanState {
  const state = runPlanState()
  state.history[0] = { ...state.history[0]!, note: null, event_id: 300, impact: null }
  return state
}

/** `POST …/run-plan/discard` answer: draft equal to r3 again, new id and lock version. */
export function discardedRunPlanState(): RunPlanState {
  const state = runPlanState()
  state.draft = {
    plan_revision_id: 96,
    revision_no: 4,
    lock_version: 8,
    updated_at: '2026-11-22T09:00:00Z',
    has_unapplied_changes: false,
  }
  return state
}

// ---------------------------------------------------------------- definitions

/** The run plan's working copy as `GET /api/plans/41/draft` returns it. */
export function runPlanDraftArtifact(): PlanDraftArtifact {
  return {
    ...planArtifact(7),
    id: 41,
    revision_id: 89,
    revision_no: 4,
    name: 'PPL upper focus',
    accent: 'teal',
    image_url: '/api/plans/41/image?v=3f2a',
    scope: 'run',
    source_plan_id: null,
    plan_run_id: 14,
  }
}

/** `GET …/run-plan/revisions/88` (`04` §1.2): an applied revision, read-only. */
export function planRevisionArtifact(): PlanRevisionArtifact {
  return {
    ...runPlanDraftArtifact(),
    revision_id: 88,
    revision_no: 3,
    status: 'RELEASED',
    released_at: '2026-11-18T19:02:11Z',
  }
}

// ---------------------------------------------------------------- Apply (`04` §1.3)

/** `04` §1.3 request verbatim. */
export function applyRequest(): RunPlanApplyRequest {
  return {
    draft_lock_version: 7,
    expected_applied_revision_id: 88,
    note: 'Pec deck removed from the gym',
    dry_run: false,
  }
}

function exampleImpact(): RunPlanImpact {
  return {
    sessions: {
      rebound: 21, redated: 4, added: 0, removed: 0, retained: 0,
      redate_skipped: 0, deferred_to_next_microcycle: 0, untouched_executed: 9,
    },
    workouts: { added: [], retired: [] },
    exercises: {
      added: [{ exercise_trace_id: 301, workout_trace_id: 44, workout_name: 'Push B', name: 'Cable fly' }],
      retired: [{ exercise_trace_id: 233, workout_trace_id: 44, workout_name: 'Push B', name: 'Pec deck' }],
    },
    prescriptions: {
      fallback_cleared: 1,
      analysis_rebased: 3,
      analysis_discarded: [
        {
          session_id: 1201,
          scheduled_date: '2026-11-20',
          exercise_trace_id: 233,
          name: 'Pec deck',
          reason: 'exercise_changed',
          loads_kg: [40.0, 40.0, 35.0],
        },
      ],
    },
    in_progress_session: null,
  }
}

/** The state after the `04` §1.3 Apply: r4 current, draft renumbered to r5. */
export function appliedRunPlanState(): RunPlanState {
  const before = runPlanState()
  return {
    ...before,
    current_revision: {
      plan_revision_id: 95,
      revision_no: 4,
      released_at: '2026-11-22T10:15:03Z',
      summary: { days: 7, workouts: 5, exercises: 36, sets: 112 },
    },
    draft: {
      plan_revision_id: 89,
      revision_no: 5,
      lock_version: 8,
      updated_at: '2026-11-22T10:15:03Z',
      has_unapplied_changes: false,
    },
    history: [
      {
        plan_revision_id: 95,
        revision_no: 4,
        released_at: '2026-11-22T10:15:03Z',
        origin: 'applied',
        note: 'Pec deck removed from the gym',
        event_id: 530,
        impact: {
          sessions_rebound: 21, sessions_added: 0, sessions_removed: 0, sessions_retained: 0,
          exercises_added: 1, exercises_retired: 1,
          analysis_rebased: 3, analysis_discarded: 1,
        },
      },
      ...before.history,
    ],
  }
}

/** `04` §1.3 response verbatim (`state` filled in). */
export function applyResult(): RunPlanApplyResult {
  return {
    dry_run: false,
    already_applied: false,
    previous_revision: { plan_revision_id: 88, revision_no: 3 },
    applied_revision: { plan_revision_id: 95, revision_no: 4, released_at: '2026-11-22T10:15:03Z' },
    effective_on: '2026-11-22',
    impact: exampleImpact(),
    state: appliedRunPlanState(),
  }
}

/** The same Apply as a dry run: rolled-back ids are `null`, `state` is the pre-apply state. */
export function dryRunApplyResult(): RunPlanApplyResult {
  const impact = exampleImpact()
  impact.exercises.added = impact.exercises.added.map((item) => ({ ...item, exercise_trace_id: null }))
  return {
    ...applyResult(),
    dry_run: true,
    applied_revision: { plan_revision_id: null, revision_no: 4, released_at: null },
    impact,
    state: runPlanState(),
  }
}

/** Idempotent replay (`04` §3 rule 2): the client expected r3, r4 is already current. */
export function alreadyAppliedResult(): RunPlanApplyResult {
  return {
    dry_run: false,
    already_applied: true,
    previous_revision: { plan_revision_id: 88, revision_no: 3 },
    applied_revision: { plan_revision_id: 95, revision_no: 4, released_at: '2026-11-22T10:15:03Z' },
    effective_on: '2026-11-22',
    impact: null,
    state: appliedRunPlanState(),
  }
}

/** A removed and an added workout, and a workout in progress during the Apply. */
export function workoutChangesApplyResult(): RunPlanApplyResult {
  const result = applyResult()
  result.impact = {
    ...exampleImpact(),
    sessions: {
      rebound: 14, redated: 0, added: 4, removed: 3, retained: 2,
      redate_skipped: 1, deferred_to_next_microcycle: 1, untouched_executed: 9,
    },
    workouts: {
      added: [{ workout_trace_id: 47, name: 'Arms' }],
      retired: [{ workout_trace_id: 45, name: 'Legs B', sessions_removed: 3, sessions_retained: 2 }],
    },
    exercises: { added: [], retired: [] },
    prescriptions: {
      fallback_cleared: 0,
      analysis_rebased: 0,
      analysis_discarded: [
        {
          session_id: 1210,
          scheduled_date: '2026-11-24',
          exercise_trace_id: 250,
          name: 'Hack squat',
          reason: 'workout_removed',
          loads_kg: [120.0, null, 110.0],
        },
      ],
    },
    in_progress_session: { session_id: 1199, workout_name: 'Pull A', keeps_revision_no: 3 },
  }
  return result
}

// ---------------------------------------------------------------- errors

const errorStatus: Record<RunPlanErrorCode, number> = {
  plan_run_not_found: 404,
  plan_revision_not_found: 404,
  run_plan_not_modifiable: 409,
  draft_version_conflict: 409,
  run_plan_revision_conflict: 409,
  run_plan_unchanged: 422,
  run_plan_not_executable: 422,
  request_validation: 422,
}

const errorMessage: Record<RunPlanErrorCode, string> = {
  plan_run_not_found: 'Plan run 14 was not found',
  plan_revision_not_found: 'Plan revision 99 was not found',
  run_plan_not_modifiable: 'The run has ended; its plan can no longer change what it executes',
  draft_version_conflict: 'The working copy changed in another window',
  run_plan_revision_conflict: "This run's plan changed in another window",
  run_plan_unchanged: 'The working copy has no changes to apply',
  run_plan_not_executable:
    'These changes cannot be applied to the run yet. Day 2, slot 1 has no exercise.',
  request_validation: 'Request validation failed',
}

const errorDetails: { [C in RunPlanErrorCode]: RunPlanErrorDetails[C] } = {
  plan_run_not_found: {},
  plan_revision_not_found: {},
  run_plan_not_modifiable: { run_status: 'completed' },
  draft_version_conflict: { current_lock_version: 9 },
  run_plan_revision_conflict: { current_applied_revision_id: 95, current_revision_no: 4 },
  run_plan_unchanged: {},
  run_plan_not_executable: {
    issues: [
      {
        code: 'slot_without_exercise',
        path: 'days.2.workout_unit.exercise_slots.1',
        day_ordinal: 2,
        slot_ordinal: 1,
        message: 'Day 2, slot 1 has no exercise.',
      },
    ],
  },
  request_validation: {
    issues: [{ loc: ['body', 'draft_lock_version'], msg: 'Input should be greater than or equal to 1', type: 'greater_than_equal' }],
  },
}

export const runPlanErrorCodes = Object.keys(errorStatus) as RunPlanErrorCode[]

/** The HTTP status and Execution envelope the backend answers for `code` (`04` §1.3 table). */
export function runPlanErrorResponse<C extends RunPlanErrorCode>(code: C): {
  status: number
  body: { error: { code: C; message: string; details: RunPlanErrorDetails[C] } }
} {
  return {
    status: errorStatus[code],
    body: { error: { code, message: errorMessage[code], details: structuredClone(errorDetails[code]) } },
  }
}

/** Apply refused because the day count changed (`details` carries the two counts beside `issues`). */
export function dayCountChangedResponse() {
  return {
    status: 422,
    body: {
      error: {
        code: 'run_plan_not_executable' as const,
        message: 'These changes cannot be applied to the run yet. The run plan must keep 7 days.',
        details: {
          issues: [
            { code: 'day_count_changed' as const, path: 'days', day_ordinal: null, slot_ordinal: null, message: 'The run plan must keep 7 days.' },
          ],
          expected_days: 7,
          actual_days: 6,
        },
      },
    },
  }
}

/** An `ApiError` as the client throws it for a run-plan error code. */
export function runPlanApiError(code: RunPlanErrorCode): ApiError {
  const { status, body } = runPlanErrorResponse(code)
  return new ApiError(body.error.message, status, body)
}

/** Plans API errors of `POST /api/plans/{id}/duplicate` (`04` §4): FastAPI `detail`. */
export function duplicateNotFoundResponse() {
  return { status: 404, body: { detail: 'Plan 41 was not found' } }
}

export function duplicateWrongRevisionResponse() {
  return { status: 422, body: { detail: 'source_revision_id 99 does not belong to plan 41' } }
}

export function duplicateBodyValidationResponse() {
  return {
    status: 422,
    body: {
      detail: [
        { type: 'string_too_short', loc: ['body', 'name'], msg: 'String should have at least 1 character', input: '', ctx: { min_length: 1 } },
      ],
    },
  }
}
