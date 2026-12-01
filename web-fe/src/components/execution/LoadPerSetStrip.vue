<script setup lang="ts">
import { computed } from 'vue'

import type { ExerciseExposure, ExerciseTraceResponse } from '@/api/execution-types'
import type { PrescriptionDraft } from '@/stores/executionDrafts'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { loadValue, parseLoad } from '@/features/execution/format'
import { RUN_PLAN_UI_ENABLED } from '@/features/execution/run-plan-flag'
import { drawnExposures, nextEntrySessionId } from '@/features/execution/next-exposure'
import { exerciseSegments } from '@/features/execution/segments'

const props = defineProps<{ trace: ExerciseTraceResponse; draft: PrescriptionDraft | undefined }>()
const runPlanUi = RUN_PLAN_UI_ENABLED
const cycle = useExecutionCycleLabels()
const width = 760
const height = 138
const nextX = 722
// The upcoming exposure is plotted once, at `nextX`, from the draft — see `next-exposure`.
const exposures = computed(() => drawnExposures(props.trace, props.draft))
const nextEntry = computed(() => nextEntrySessionId(props.trace, props.draft) !== undefined)

function median(values: number[]): number | null {
  if (!values.length) return null
  const sorted = [...values].sort((left, right) => left - right)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2
    ? (sorted[middle] ?? null)
    : ((sorted[middle - 1] ?? 0) + (sorted[middle] ?? 0)) / 2
}

function prescribedMedian(exposure: ExerciseExposure): number | null {
  return median(exposure.prescription.sets.flatMap((set) => set.load_kg == null ? [] : [set.load_kg]))
}

function performedMedian(exposure: ExerciseExposure): number | null {
  if (exposure.session.status !== 'completed' || ['skipped', 'substituted'].includes(exposure.performance?.execution_mode ?? '')) return null
  return median(exposure.performance?.sets.flatMap((set) => set.status === 'performed' && set.load_kg != null ? [set.load_kg] : []) ?? [])
}
const points = computed(() => {
  const result: Array<{ mc: number; set: number; load: number; reps: number | null; kind: string; exercise: string }> = []
  exposures.value.forEach((exposure) => {
    exposure.performance?.sets.forEach((set) => {
      if (set.load_kg != null && set.status === 'performed') result.push({ mc: exposure.microcycle.ordinal, set: set.ordinal, load: set.load_kg, reps: set.repetitions, kind: set.divergence.reps ?? 'in_range', exercise: exposure.performance?.actual_exercise?.name ?? exposure.prescription.exercise.name })
    })
  })
  return result
})
const loads = computed(() => {
  const performed = points.value.map((point) => point.load)
  const prescribed = exposures.value.flatMap((exposure) => exposure.prescription.sets.map((set) => set.load_kg).filter((load): load is number => load != null))
  const draft = props.draft?.loads.map(parseLoad).filter((load): load is number => typeof load === 'number') ?? []
  return [...performed, ...prescribed, ...draft]
})
const min = computed(() => loads.value.length ? Math.max(0, Math.min(...loads.value) - 2.5) : 0)
const max = computed(() => loads.value.length ? Math.max(...loads.value) + 2.5 : 1)
const mcs = computed(() => exposures.value.map((exposure) => exposure.microcycle.ordinal))
function x(mc: number): number { const index = mcs.value.indexOf(mc); return 58 + (index / Math.max(1, mcs.value.length)) * 640 }
function y(load: number): number { return 102 - ((load - min.value) / Math.max(1, max.value - min.value)) * 82 }
function color(kind: string): string { return ['below_range'].includes(kind) ? 'var(--execNegative)' : ['top_of_range', 'above_range'].includes(kind) ? 'var(--execPositive)' : 'var(--text)' }
function exerciseId(index: number): number | undefined { return exposures.value[index]?.prescription.exercise.exercise_id }
/** The latest exercise's name, when the strip spans a replaced exercise. */
const latestExercise = computed(() => {
  if (!runPlanUi) return null
  const parts = exerciseSegments(exposures.value, (exposure) => exposure.prescription.exercise.exercise_id)
  return parts.length > 1 ? parts.at(-1)![0]!.prescription.exercise.name : null
})
function path(values: Array<number | null>): string {
  let connected = false
  return values.map((load, index) => {
    // Loads of two exercises are not one history.
    if (runPlanUi && exerciseId(index) !== exerciseId(index - 1)) connected = false
    if (load == null) {
      connected = false
      return ''
    }
    const command = connected ? 'L' : 'M'
    connected = true
    return `${command} ${x(exposures.value[index]!.microcycle.ordinal)} ${y(load)}`
  }).filter(Boolean).join(' ')
}
function lastValueIndex(values: Array<number | null>): number {
  for (let index = values.length - 1; index >= 0; index -= 1) {
    if (values[index] != null) return index
  }
  return -1
}
const prescribedPath = computed(() => path(exposures.value.map(prescribedMedian)))
const performedMedians = computed(() => exposures.value.map(performedMedian))
const performedPath = computed(() => path(performedMedians.value))
const nextPath = computed(() => {
  const nextLoad = median(props.draft?.loads.flatMap((load) => parseLoad(load) ?? []) ?? [])
  if (nextLoad == null) return ''
  const latestIndex = lastValueIndex(performedMedians.value)
  const latestLoad = performedMedians.value[latestIndex]
  if (latestIndex < 0 || latestLoad == null) return ''
  if (runPlanUi && exerciseId(latestIndex) !== props.trace.trace.current_plan.exercise.exercise_id) return ''
  return `M ${x(exposures.value[latestIndex]!.microcycle.ordinal)} ${y(latestLoad)} L ${nextX} ${y(nextLoad)}`
})
</script>

<template>
  <section class="load-strip" :aria-label="$t('execution.analysis.loadStrip')">
    <header><b class="mono">{{ $t('execution.analysis.loadStrip') }}<template v-if="latestExercise"> · {{ latestExercise }}</template></b><span><i class="prescribed" />{{ $t('execution.analysis.prescribedLegend') }} <i class="performed" />{{ $t('execution.analysis.performedLegend') }} <i class="next" />{{ $t('execution.analysis.nextLegend') }}</span></header>
    <svg :viewBox="`0 0 ${width} ${height}`" role="img">
      <line x1="48" y1="20" x2="48" y2="106" class="chart-axis" />
      <text x="2" y="25">{{ loadValue(max) }} kg</text><text x="2" y="105">{{ loadValue(min) }} kg</text>
      <path v-if="prescribedPath" :d="prescribedPath" class="prescribed-continuity" />
      <path v-if="performedPath" :d="performedPath" class="performed-continuity" />
      <path v-if="nextPath" :d="nextPath" class="next-continuity" />
      <g v-for="exposure in exposures" :key="exposure.session.session_id">
        <line v-for="set in exposure.prescription.sets.filter((item) => item.load_kg != null)" :key="set.ordinal" :x1="x(exposure.microcycle.ordinal) - 10" :x2="x(exposure.microcycle.ordinal) + 10" :y1="y(set.load_kg!)" :y2="y(set.load_kg!)" class="prescribed-tick" />
        <text :x="x(exposure.microcycle.ordinal) - 14" y="129">{{ cycle.shortLabel(exposure.microcycle.ordinal) }}</text>
      </g>
      <circle v-for="point in points" :key="`${point.mc}-${point.set}`" :cx="x(point.mc) + (point.set - 1) * 7" :cy="y(point.load)" r="4" :fill="color(point.kind)" tabindex="0"><title><template v-if="runPlanUi">{{ point.exercise }} · </template>{{ cycle.shortLabel(point.mc) }} · {{ $t('execution.analysis.set', { set: point.set + 1 }) }} · {{ loadValue(point.load) }} kg × {{ point.reps }}</title></circle>
      <template v-if="draft && nextEntry && trace.next?.target">
        <line v-for="(load, index) in draft.loads" :key="index" :x1="nextX - 12" :x2="nextX + 12" :y1="y(parseLoad(load) ?? 0)" :y2="y(parseLoad(load) ?? 0)" class="next-tick" />
        <text x="700" y="129">{{ cycle.shortLabel(trace.next.target.microcycle.ordinal) }}</text>
      </template>
    </svg>
  </section>
</template>
