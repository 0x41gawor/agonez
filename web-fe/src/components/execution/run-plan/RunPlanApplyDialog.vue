<script setup lang="ts">
// Apply a run plan's saved changes to its run (`05` §5, `04` §1.3): dry run, impact, confirm.
// `close` is always the last event of an outcome, so a parent only unmounts the dialog on it and
// reacts to the other events as it needs.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { executionApi, runPlanError } from '@/api/execution'
import type {
  PlanRunStatus,
  RunPlanApplyRequest,
  RunPlanApplyResult,
  RunPlanDiscardedPrescription,
  RunPlanImpact,
  RunPlanIssue,
  RunPlanState,
} from '@/api/execution-types'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { executionDate, loadValue } from '@/features/execution/format'

const props = defineProps<{
  state: RunPlanState
  /** Re-fetches `state`; used by "Reload and review" after another Apply won. */
  refresh: () => Promise<void>
  /** The lock version of the working copy the caller shows; default: `state.draft.lock_version`. */
  draftLockVersion?: number
}>()
const emit = defineEmits<{
  /** Applied now, or found already applied (`result.already_applied`, `impact: null`). */
  applied: [result: RunPlanApplyResult]
  /** The working copy was saved elsewhere: the caller reloads it. */
  draftConflict: [message: string]
  /** The run has ended: the caller switches to ended-run mode. */
  notModifiable: [runStatus: PlanRunStatus]
  /** There was nothing to apply: the caller's state is stale. */
  unchanged: []
  /** "Show in editor" on `run_plan_not_executable`. */
  showIssues: [issues: RunPlanIssue[]]
  close: []
}>()

type Phase =
  | 'checking' | 'preview-failed' | 'review' | 'applying'
  | 'conflict' | 'reloading' | 'unchanged' | 'not-modifiable' | 'not-executable'

/** A dry run on screen. Confirming sends exactly the versions it was made with. */
interface Preview {
  runId: number
  versions: Pick<RunPlanApplyRequest, 'draft_lock_version' | 'expected_applied_revision_id'>
  currentRevisionNo: number
  nextRevisionNo: number
  effectiveOn: string
  impact: RunPlanImpact
}

interface ImpactLine { kind: 'follow' | 'add' | 'remove' | 'running'; id: string; text: string }

const { t } = useI18n()
const cycle = useExecutionCycleLabels(() => props.state.current_revision.summary.days)

const phase = ref<Phase>('checking')
const preview = ref<Preview | null>(null)
const note = ref('')
const error = ref<string | null>(null)
const issues = ref<RunPlanIssue[]>([])
const endedStatus = ref<PlanRunStatus | null>(null)

let dryRun: AbortController | null = null
let disposed = false

/** A line with a count; nothing when the count is zero. */
function counted(key: string, count: number): string | null {
  return count > 0 ? t(`execution.runPlan.apply.${key}`, { count }, count) : null
}

const lines = computed<ImpactLine[]>(() => {
  const impact = preview.value?.impact
  if (!impact) return []
  const { sessions, workouts, exercises, prescriptions, in_progress_session: running } = impact
  const result: ImpactLine[] = []
  const add = (kind: ImpactLine['kind'], id: string, text: string | null): void => {
    if (text) result.push({ kind, id, text })
  }

  add('follow', 'rebound', counted('rebound', sessions.rebound))
  add('follow', 'redated', counted(cycle.routeCopy('redated'), sessions.redated))
  add('follow', 'redate-skipped', counted('redateSkipped', sessions.redate_skipped))
  add('add', 'sessions-added', counted('sessionsAdded', sessions.added))
  add('follow', 'deferred', counted(cycle.routeCopy('deferred'), sessions.deferred_to_next_microcycle))
  add('follow', 'rebased', counted('rebased', prescriptions.analysis_rebased))
  workouts.added.forEach((workout, index) => {
    add('add', `workout-added-${index}`, t('execution.runPlan.apply.addedWorkout', { workout: workout.name }))
  })
  exercises.added.forEach((exercise, index) => {
    add('add', `exercise-added-${index}`, t('execution.runPlan.apply.added', { name: exercise.name, workout: exercise.workout_name }))
  })
  exercises.retired.forEach((exercise, index) => {
    add('remove', `exercise-removed-${index}`, t('execution.runPlan.apply.removed', { name: exercise.name, workout: exercise.workout_name }))
  })
  workouts.retired.forEach((workout, index) => {
    const details = [
      counted('removedSessions', workout.sessions_removed),
      counted('retainedSessions', workout.sessions_retained),
    ].filter(Boolean).join('; ')
    add('remove', `workout-removed-${index}`, details
      ? t('execution.runPlan.apply.removedWorkoutDetails', { workout: workout.name, details })
      : t('execution.runPlan.apply.removedWorkout', { workout: workout.name }))
  })
  if (running) {
    add('running', 'in-progress', t('execution.runPlan.apply.inProgress', { workout: running.workout_name, revision: running.keeps_revision_no }))
  }
  return result
})

const markers: Record<ImpactLine['kind'], string> = { follow: '✓', add: '+', remove: '−', running: '⏵' }

/**
 * Removed workouts that lose upcoming sessions. A workout comment on such a session is deleted
 * with it and the impact does not report it (`04` §1.3 has no field), so the dialog warns.
 */
const commentRisk = computed(() =>
  (preview.value?.impact.workouts.retired ?? [])
    .filter((workout) => workout.sessions_removed > 0)
    .map((workout) => workout.name),
)

const discarded = computed(() => preview.value?.impact.prescriptions.analysis_discarded ?? [])

function discardedLine(item: RunPlanDiscardedPrescription): string {
  const date = executionDate(item.scheduled_date, { weekday: 'short', day: '2-digit', month: 'short' })
  const loads = item.loads_kg.map(loadValue).join(' / ')
  const reason = t(`execution.runPlan.apply.reasons.${item.reason}`)
  return `${item.name} · ${date} · ${loads} ${t('execution.common.kg')} — ${reason}`
}

function failure(caught: unknown, fallbackKey: string): string {
  const fallback = t(`execution.runPlan.apply.${fallbackKey}`)
  return caught instanceof Error && caught.message ? `${fallback} ${caught.message}` : fallback
}

/** The `04` §1.3 refusals with their own behaviour (`05` §5); `false` for any other failure. */
function handleRefusal(caught: unknown): boolean {
  if (runPlanError(caught, 'draft_version_conflict')) {
    emit('draftConflict', (caught as Error).message)
    emit('close')
    return true
  }
  if (runPlanError(caught, 'run_plan_revision_conflict')) {
    phase.value = 'conflict'
    return true
  }
  const ended = runPlanError(caught, 'run_plan_not_modifiable')
  if (ended) {
    endedStatus.value = ended.run_status
    phase.value = 'not-modifiable'
    return true
  }
  if (runPlanError(caught, 'run_plan_unchanged')) {
    phase.value = 'unchanged'
    return true
  }
  const refused = runPlanError(caught, 'run_plan_not_executable')
  if (refused) {
    issues.value = refused.issues
    phase.value = 'not-executable'
    return true
  }
  return false
}

function succeed(result: RunPlanApplyResult): void {
  emit('applied', result)
  emit('close')
}

async function check(): Promise<void> {
  dryRun?.abort()
  const request = new AbortController()
  dryRun = request
  phase.value = 'checking'
  preview.value = null
  error.value = null
  const runId = props.state.plan_run_id
  const versions = {
    draft_lock_version: props.draftLockVersion ?? props.state.draft.lock_version,
    expected_applied_revision_id: props.state.current_revision.plan_revision_id,
  }
  try {
    const result = await executionApi.applyRunPlan(runId, { ...versions, dry_run: true }, request.signal)
    if (request.signal.aborted) return
    if (result.already_applied) {
      succeed(result)
      return
    }
    // Without an impact there is nothing to confirm.
    if (!result.impact || !result.applied_revision) {
      error.value = t('execution.runPlan.apply.previewError')
      phase.value = 'preview-failed'
      return
    }
    preview.value = {
      runId,
      versions,
      currentRevisionNo: result.previous_revision.revision_no,
      nextRevisionNo: result.applied_revision.revision_no,
      effectiveOn: result.effective_on,
      impact: result.impact,
    }
    phase.value = 'review'
  } catch (caught) {
    if (request.signal.aborted || handleRefusal(caught)) return
    error.value = failure(caught, 'previewError')
    phase.value = 'preview-failed'
  }
}

async function confirm(): Promise<void> {
  const reviewed = preview.value
  if (phase.value !== 'review' || !reviewed) return
  phase.value = 'applying'
  error.value = null
  const text = note.value.trim()
  try {
    succeed(await executionApi.applyRunPlan(reviewed.runId, {
      ...reviewed.versions,
      dry_run: false,
      ...(text ? { note: text } : {}),
    }))
  } catch (caught) {
    if (handleRefusal(caught)) return
    // The Apply may have happened: the same request is then answered with `already_applied`.
    error.value = failure(caught, 'applyError')
    phase.value = 'review'
  }
}

async function reloadAndReview(): Promise<void> {
  if (phase.value !== 'conflict') return
  phase.value = 'reloading'
  error.value = null
  try {
    await props.refresh()
    // Let the parent hand down the new state before it is read.
    await nextTick()
  } catch (caught) {
    if (disposed) return
    error.value = failure(caught, 'previewError')
    phase.value = 'conflict'
    return
  }
  if (!disposed) await check()
}

function showInEditor(): void {
  emit('showIssues', issues.value)
  emit('close')
}

/** Cancel, ×, Escape or the backdrop. Not while the Apply runs: it cannot be called back. */
function dismiss(): void {
  if (phase.value === 'applying') return
  dryRun?.abort()
  if (phase.value === 'unchanged') emit('unchanged')
  if (phase.value === 'not-modifiable' && endedStatus.value) emit('notModifiable', endedStatus.value)
  emit('close')
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') dismiss()
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  void check()
})
onBeforeUnmount(() => {
  disposed = true
  dryRun?.abort()
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <div class="exec-modal-backdrop" @click.self="dismiss">
    <section class="exec-modal panel apply-dialog" role="dialog" aria-modal="true" aria-labelledby="run-plan-apply-title">
      <header class="exec-modal-head">
        <div>
          <span class="eyebrow">{{ $t('execution.runPlan.apply.eyebrow') }}</span>
          <h2 id="run-plan-apply-title">{{ $t('execution.runPlan.apply.title') }}</h2>
          <p v-if="preview" data-testid="apply-lead">
            {{ $t('execution.runPlan.apply.lead', {
              next: preview.nextRevisionNo,
              current: preview.currentRevisionNo,
              date: executionDate(preview.effectiveOn, { weekday: 'short', day: '2-digit', month: 'short' }),
            }) }}
          </p>
        </div>
        <button class="exec-modal-close" type="button" :aria-label="$t('execution.common.close')" :disabled="phase === 'applying'" @click="dismiss">×</button>
      </header>

      <div class="apply-body">
        <p v-if="phase === 'checking' || phase === 'reloading'" class="apply-status" role="status">
          {{ $t('execution.runPlan.apply.checking') }}
        </p>

        <template v-if="preview && (phase === 'review' || phase === 'applying')">
          <ul v-if="lines.length" class="apply-impact">
            <li v-for="line in lines" :key="line.id" :class="line.kind" :data-testid="`apply-${line.id}`">
              <span aria-hidden="true">{{ markers[line.kind] }}</span>{{ line.text }}
            </li>
          </ul>
          <p v-else class="apply-status" data-testid="apply-no-impact">{{ $t('execution.runPlan.apply.noImpact') }}</p>
          <p class="apply-status">{{ $t('execution.runPlan.apply.cancellationsKept') }}</p>

          <div v-if="discarded.length" class="apply-warning" data-testid="apply-discarded">
            <strong><span aria-hidden="true">⚠ </span>{{ $t('execution.runPlan.apply.discarded') }}</strong>
            <ul>
              <li v-for="item in discarded" :key="`${item.session_id}-${item.exercise_trace_id}`">{{ discardedLine(item) }}</li>
            </ul>
          </div>
          <p v-if="commentRisk.length" class="apply-warning" data-testid="apply-comment-warning">
            <span aria-hidden="true">⚠ </span>{{ $t('execution.runPlan.apply.commentWarning', { workouts: commentRisk.join(', ') }) }}
          </p>

          <label class="apply-note">
            <span>{{ $t('execution.runPlan.apply.note') }}</span>
            <input v-model="note" class="exec-input" type="text" maxlength="500" autocomplete="off" :disabled="phase === 'applying'" />
          </label>
        </template>

        <p v-if="phase === 'conflict'" class="apply-message" role="alert">{{ $t('execution.runPlan.apply.conflict') }}</p>
        <p v-if="phase === 'unchanged'" class="apply-message" role="alert">{{ $t('execution.runPlan.apply.unchanged') }}</p>
        <p v-if="phase === 'not-modifiable'" class="apply-message" role="alert">{{ $t('execution.runPlan.apply.notModifiable') }}</p>
        <div v-if="phase === 'not-executable'" class="apply-message" role="alert">
          <p>{{ $t('execution.runPlan.apply.notExecutable') }}</p>
          <ul class="apply-issues">
            <li v-for="(issue, index) in issues" :key="index">{{ issue.message }}</li>
          </ul>
        </div>
        <p v-if="error" class="exec-run-error" role="alert">{{ error }}</p>
      </div>

      <footer class="apply-actions">
        <button
          v-if="phase === 'unchanged' || phase === 'not-modifiable' || phase === 'not-executable'"
          class="button ghost" type="button" data-testid="apply-close" @click="dismiss"
        >{{ $t('execution.common.close') }}</button>
        <button
          v-else
          class="button ghost" type="button" data-testid="apply-cancel" :disabled="phase === 'applying'" @click="dismiss"
        >{{ $t('execution.common.cancel') }}</button>

        <button v-if="phase === 'preview-failed'" class="button primary" type="button" data-testid="apply-retry" @click="check">
          {{ $t('execution.runPlan.apply.retry') }}
        </button>
        <button v-if="phase === 'conflict'" class="button primary" type="button" data-testid="apply-reload" @click="reloadAndReview">
          {{ $t('execution.runPlan.apply.reload') }}
        </button>
        <button v-if="phase === 'not-executable'" class="button primary" type="button" data-testid="apply-show-issues" @click="showInEditor">
          {{ $t('execution.runPlan.apply.showInEditor') }}
        </button>
        <button
          v-if="preview && (phase === 'review' || phase === 'applying')"
          class="button primary" type="button" data-testid="apply-confirm" :disabled="phase === 'applying'" @click="confirm"
        >
          {{ phase === 'applying'
            ? $t('execution.runPlan.apply.applying')
            : $t('execution.runPlan.apply.confirm', { next: preview.nextRevisionNo }) }}
        </button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.apply-dialog { width: min(620px, 100%); }
.apply-body { min-height: 0; padding: 12px 16px; overflow-y: auto; font-size: 12.5px; }
.apply-body p { margin: 0 0 8px; }
.apply-status { color: var(--text2); }
.apply-impact { display: grid; gap: 5px; margin: 0 0 10px; padding: 0; list-style: none; }
.apply-impact li { display: grid; grid-template-columns: 18px minmax(0, 1fr); overflow-wrap: anywhere; }
.apply-impact li > span { color: var(--text3); }
.apply-impact li.add > span { color: var(--etu); }
.apply-impact li.remove > span { color: var(--rec); }
.apply-impact li.running > span { color: var(--accent2); }
.apply-warning { margin: 10px 0; padding: 9px 11px; border: 1px solid color-mix(in srgb, var(--joint) 45%, var(--border)); border-radius: 6px; overflow-wrap: anywhere; }
.apply-warning strong { font-weight: 550; }
.apply-warning ul { margin: 5px 0 0; padding-left: 18px; color: var(--text2); }
.apply-note { display: grid; gap: 4px; margin-top: 12px; color: var(--text3); font-size: 11px; }
.apply-message { color: var(--text); }
.apply-issues { margin: 0 0 8px; padding-left: 18px; color: var(--rec); }
.apply-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 7px; padding: 11px 16px; border-top: 1px solid var(--border); }
</style>
