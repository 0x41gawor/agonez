<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'

import type { AnalysisQueue } from '@/api/execution-types'
import type { PrescriptionDraft } from '@/stores/executionDrafts'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { executionDate, loadValue } from '@/features/execution/format'

const props = defineProps<{ queue: AnalysisQueue; selectedTraceId: number | null; drafts: Record<number, PrescriptionDraft> }>()
const emit = defineEmits<{ select: [traceId: number]; workout: [workoutTraceId: number] }>()
const cycle = useExecutionCycleLabels()
const open = ref<Set<number>>(new Set(props.queue.workouts.filter((workout) => workout.state === 'editable').map((workout) => workout.workout_trace_id)))
const totals = computed(() => props.queue.workouts.reduce((result, workout) => ({ total: result.total + workout.exercises.length, saved: result.saved + workout.exercises.filter((item) => item.prescription_saved).length, locked: result.locked + (workout.state === 'editable' ? 0 : workout.exercises.length) }), { total: 0, saved: 0, locked: 0 }))

const root = ref<HTMLElement | null>(null)

/** The group holding a trace, so a selection made with the keyboard is not hidden behind a collapsed one. */
function groupOf(traceId: number): number | undefined {
  return props.queue.workouts.find((workout) => workout.exercises.some((item) => item.exercise_trace_id === traceId))?.workout_trace_id
}

/** Rows of the queue left above the selection, so it reads as the top of what is still to do. */
const LEAD_ROWS = 3

// Keep the list under the selection: `Save & next exercise` and the arrow keys walk the whole queue,
// which would otherwise run off the bottom of a sidebar that scrolls on its own.
async function reveal(traceId: number | null, instant = false): Promise<void> {
  if (traceId == null) return
  const group = groupOf(traceId)
  if (group !== undefined && !open.value.has(group)) open.value = new Set(open.value).add(group)
  await nextTick()
  const container = root.value
  const element = container?.querySelector<HTMLElement>(`[data-trace-id="${traceId}"]`)
  if (!container || !element) return
  const view = container.getBoundingClientRect()
  const row = element.getBoundingClientRect()
  // A row already in full view stays where it is: clicking one should not shift the list under the pointer.
  if (row.top >= view.top && row.bottom <= view.bottom) return
  const reduceMotion = instant || (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false)
  // The browser clamps the ends for us — the first exercises and the last workout simply sit as high as they can.
  container.scrollTo?.({ top: container.scrollTop + (row.top - view.top) - row.height * LEAD_ROWS, behavior: reduceMotion ? 'auto' : 'smooth' })
}

// A deep link, or the drawer opening, lands on a selection that may already be far down the list.
onMounted(() => void reveal(props.selectedTraceId, true))
watch(() => props.selectedTraceId, (traceId) => void reveal(traceId))

function toggle(id: number): void {
  const next = new Set(open.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  open.value = next
}
</script>

<template>
  <aside ref="root" class="analysis-queue">
    <header>
      <span class="eyebrow">{{ cycle.text('execution.analysis.queue', queue.target_microcycle?.ordinal ?? '—') }}</span>
      <p>{{ $t('execution.analysis.progress', totals) }} <kbd class="mono">{{ $t('execution.analysis.keyboard') }}</kbd></p>
      <span class="exec-progress"><i :style="{ width: `${totals.total ? (totals.saved / totals.total) * 100 : 0}%` }" /></span>
    </header>
    <section v-for="workout in queue.workouts" :key="workout.workout_trace_id" class="queue-group">
      <button type="button" class="queue-group-button" :aria-expanded="open.has(workout.workout_trace_id)" @click="toggle(workout.workout_trace_id)">
        <span><i>{{ open.has(workout.workout_trace_id) ? '▾' : '▸' }}</i><b>{{ workout.workout_name }}</b></span>
        <em class="mono" :class="workout.state">{{ workout.state === 'editable' ? $t('execution.analysis.ready') : $t('execution.common.locked') }}</em>
      </button>
      <div class="queue-group-meta">
        <span v-if="workout.basis_session">{{ cycle.text('execution.analysis.basedOn', workout.basis_session.microcycle_ordinal, { date: executionDate(workout.basis_session.scheduled_date) }) }}</span>
        <span v-else>{{ $t(`execution.blocked.${workout.blocked_reason ?? 'unknown'}`) }}</span>
        <button type="button" @click="emit('workout', workout.workout_trace_id)">{{ $t('execution.analysis.workoutTrace') }} →</button>
      </div>
      <div v-if="open.has(workout.workout_trace_id)">
        <button v-for="exercise in workout.exercises" :key="exercise.exercise_trace_id" type="button" class="queue-item" :data-trace-id="exercise.exercise_trace_id" :aria-current="selectedTraceId === exercise.exercise_trace_id ? 'true' : undefined" @click="emit('select', exercise.exercise_trace_id)">
          <span class="queue-state" :class="{ dirty: drafts[exercise.exercise_trace_id]?.dirty, saved: exercise.prescription_saved, locked: workout.state !== 'editable' }">
            {{ workout.state !== 'editable' ? '–' : drafts[exercise.exercise_trace_id]?.dirty ? '●' : exercise.prescription_saved ? '✓' : '○' }}
          </span>
          <span><b>{{ exercise.slot_ordinal + 1 }} · {{ exercise.name }}</b><small class="mono" v-if="exercise.last_summary">{{ cycle.shortLabel(exercise.last_summary.microcycle_ordinal) }} · {{ loadValue(exercise.last_summary.top_load_kg) }} kg · {{ exercise.last_summary.reps.join('/') }}</small><small v-else>{{ $t('execution.analysis.noSummary') }}</small></span>
        </button>
      </div>
    </section>
  </aside>
</template>
