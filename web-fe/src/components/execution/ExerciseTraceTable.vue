<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ExerciseExposure, ExerciseTraceResponse, SetPerformance, SetPrescription } from '@/api/execution-types'
import type { PrescriptionDraft } from '@/stores/executionDrafts'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { executionDate, executionDateTime, loadValue, parseLoad } from '@/features/execution/format'
import { drawnExposures } from '@/features/execution/next-exposure'
import { RUN_PLAN_UI_ENABLED } from '@/features/execution/run-plan-flag'
import ClassificationTag from './ClassificationTag.vue'

/** `commentSaving` is the session whose note is in flight; it clears on success, or with `commentError` set. */
const props = defineProps<{ trace: ExerciseTraceResponse; draft: PrescriptionDraft | undefined; commentSaving?: number | null; commentError?: string | null }>()
const emit = defineEmits<{ comment: [payload: { sessionId: number; version: string; text: string | null }] }>()
const runPlanUi = RUN_PLAN_UI_ENABLED
const { t } = useI18n()
const cycle = useExecutionCycleLabels()
const expanded = ref<Set<number>>(new Set())
const root = ref<HTMLElement | null>(null)
const editing = ref<number | null>(null)
const editorText = ref('')
const exposures = computed(() => drawnExposures(props.trace, props.draft))
const columns = computed(() => Math.max(props.trace.trace.current_plan.sets.length, ...props.trace.exposures.map((item) => Math.max(item.prescription.sets.length, item.performance?.sets.length ?? 0))))
const gridStyle = computed(() => ({ gridTemplateColumns: `160px 64px repeat(${columns.value}, minmax(142px, 156px)) minmax(320px, 1fr)` }))

function toggle(id: number): void { const next = new Set(expanded.value); if (next.has(id)) next.delete(id); else next.add(id); expanded.value = next }
function performedFor(exposure: ExerciseExposure, ordinal: number): SetPerformance | undefined { return exposure.performance?.sets.find((set) => (set.prescribed_set_ordinal ?? set.ordinal) === ordinal) }
function divergence(set: SetPerformance | undefined): string { if (!set) return ''; return [set.divergence.load === 'below' || set.divergence.reps === 'below_range' || set.divergence.rir === 'deeper' ? 'negative' : '', set.divergence.load === 'above' || set.divergence.reps === 'top_of_range' || set.divergence.reps === 'above_range' ? 'positive' : ''].filter(Boolean).join(' ') }
// Only what the row does not already say. A completed session that followed the prescription is
// the unremarkable case; scheduled, missed and cancelled ones spell their status across the set
// columns just above. That leaves the fallback, and a session still running.
function sessionLabel(exposure: ExerciseExposure): string { if (exposure.session.status === 'in_progress') return t('execution.status.in_progress'); return exposure.session.completion_mode === 'fallback' ? t('execution.completion.fallback') : '' }

/** One row per prescribed set, then whatever the athlete added on top. */
interface DetailRow { key: string; ordinal: number; prescribed: SetPrescription | undefined; performed: SetPerformance | undefined }
function detailRows(exposure: ExerciseExposure): DetailRow[] {
  const performed = exposure.performance?.sets ?? []
  const matched = new Set<SetPerformance>()
  const rows = exposure.prescription.sets.map((set) => {
    const hit = performed.find((item) => !matched.has(item) && (item.prescribed_set_ordinal ?? item.ordinal) === set.ordinal)
    if (hit) matched.add(hit)
    return { key: `p${set.ordinal}`, ordinal: set.ordinal, prescribed: set, performed: hit }
  })
  return [...rows, ...performed.filter((item) => !matched.has(item)).map((item) => ({ key: `a${item.ordinal}`, ordinal: item.ordinal, prescribed: undefined, performed: item }))]
}
// The coach's note is the one prescription field a historical exposure still accepts: the
// loads an athlete trained against are frozen, what you thought of them is not.
async function startEditing(exposure: ExerciseExposure): Promise<void> {
  if (props.commentSaving != null) return
  editing.value = exposure.session.session_id
  editorText.value = exposure.prescription.prescription_comment ?? ''
  await nextTick()
  root.value?.querySelector<HTMLTextAreaElement>('[data-comment-editor]')?.focus()
}
function cancelEditing(): void { editing.value = null; editorText.value = '' }
function commitEditing(exposure: ExerciseExposure): void {
  if (props.commentSaving != null) return
  const text = editorText.value.trim()
  if (text === (exposure.prescription.prescription_comment ?? '')) { cancelEditing(); return }
  emit('comment', { sessionId: exposure.session.session_id, version: exposure.prescription.version, text: text || null })
}
// A refused write keeps the editor open over the text the coach typed, so it is not lost.
watch(() => props.commentSaving, (now, before) => { if (before != null && now == null && !props.commentError) cancelEditing() })

function onEditorKeydown(event: KeyboardEvent, exposure: ExerciseExposure): void {
  // Ctrl/Cmd+S belongs to the note being written, not to the prescription behind it.
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); commitEditing(exposure); return }
  if (event.key === 'Escape') { event.preventDefault(); cancelEditing(); return }
  // A bare Enter commits; Shift+Enter is left alone, so a note can still have two lines.
  if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault(); commitEditing(exposure) }
}
</script>

<template>
  <section ref="root" class="trace-table-scroll">
    <div class="exercise-trace-table" role="table" :style="gridStyle">
      <div class="trace-table-head" role="row" :style="gridStyle"><span>{{ $t('execution.analysis.exposure') }}<em v-if="runPlanUi && trace.trace.retired" class="retired-chip">{{ $t('execution.runPlan.retired') }}</em></span><span /><span v-for="index in columns" :key="index">{{ $t('execution.analysis.set', { set: index }) }}</span><span>{{ $t('execution.analysis.comments') }}</span></div>
      <template v-for="exposure in exposures" :key="exposure.session.session_id">
        <div v-if="trace.revision_transitions.some((transition) => transition.before_microcycle_ordinal === exposure.microcycle.ordinal)" class="trace-revision-row" :style="{ gridColumn: `1 / span ${columns + 3}` }">
          <template v-for="transition in trace.revision_transitions.filter((item) => item.before_microcycle_ordinal === exposure.microcycle.ordinal)" :key="transition.to_revision_no"><b class="mono">{{ $t('execution.analysis.revision', { from: transition.from_revision_no, to: transition.to_revision_no }) }}</b><span>{{ cycle.text('execution.analysis.revisionBody', transition.before_microcycle_ordinal, { date: executionDate(transition.effective_on), changes: transition.slot_changes.join(', ') || '—' }) }}</span></template>
        </div>
        <div class="trace-exposure-label" role="rowheader">
          <button type="button" :aria-label="cycle.text(expanded.has(exposure.session.session_id) ? 'execution.analysis.collapse' : 'execution.analysis.expand', exposure.microcycle.ordinal)" @click="toggle(exposure.session.session_id)">{{ expanded.has(exposure.session.session_id) ? '▾' : '▸' }}</button>
          <span><b class="mono">{{ cycle.shortLabel(exposure.microcycle.ordinal) }}</b><small class="mono">{{ executionDate(exposure.session.scheduled_date, { weekday: 'short', day: '2-digit', month: 'short' }) }}</small><ClassificationTag :classification="exposure.microcycle.classification" /></span>
        </div>
        <span class="trace-row-label prescribed mono">{{ $t('execution.analysis.prescription') }}</span>
        <span v-for="index in columns" :key="`p-${index}`" class="trace-set-cell prescribed mono">{{ exposure.prescription.sets[index - 1] ? `${loadValue(exposure.prescription.sets[index - 1]?.load_kg ?? null)} × ${exposure.prescription.sets[index - 1]?.rep_min}–${exposure.prescription.sets[index - 1]?.rep_max} @${exposure.prescription.sets[index - 1]?.target_rir ?? '—'}` : '—' }}<i v-if="exposure.prescription.sets[index - 1]?.comment" class="set-comment-dot" :title="exposure.prescription.sets[index - 1]?.comment ?? undefined" :aria-label="$t('execution.analysis.hasSetComment')" /></span>
        <span class="trace-comment-cell prescribed">
          <template v-if="editing === exposure.session.session_id">
            <textarea v-model="editorText" data-comment-editor class="exec-input comment-editor" rows="2" :disabled="commentSaving != null" :placeholder="$t('execution.analysis.commentPlaceholder')" :aria-label="$t('execution.analysis.commentLabel')" @keydown="onEditorKeydown($event, exposure)" />
            <span class="comment-editor-actions"><button type="button" :disabled="commentSaving != null" :title="$t('execution.analysis.commentAccept')" @click="commitEditing(exposure)">✓</button><button type="button" :disabled="commentSaving != null" :title="$t('execution.analysis.commentRevert')" @click="cancelEditing()">↺</button><em v-if="commentSaving === exposure.session.session_id">{{ $t('execution.analysis.commentSaving') }}</em><em v-else-if="commentError" class="comment-editor-error">{{ commentError }}</em></span>
          </template>
          <template v-else>
            <small v-if="exposure.prescription.prescription_comment">{{ $t('execution.analysis.prescription') }}</small>
            <button type="button" class="comment-open" :title="$t('execution.analysis.commentEdit')" @dblclick="startEditing(exposure)" @keydown.enter.prevent="startEditing(exposure)">{{ exposure.prescription.prescription_comment ?? $t('execution.analysis.noComment') }}</button>
          </template>
        </span>

        <span class="trace-row-label actual mono">{{ exposure.performance?.status === 'draft' ? $t('execution.analysis.draft') : $t('execution.analysis.actual') }}</span>
        <template v-if="exposure.performance?.execution_mode === 'skipped'"><span class="trace-span-state skipped" :style="{ gridColumn: `3 / span ${columns}` }">{{ $t('execution.analysis.exerciseSkipped') }}</span></template>
        <template v-else-if="['missed', 'cancelled', 'scheduled'].includes(exposure.session.status)"><span class="trace-span-state" :class="exposure.session.status" :style="{ gridColumn: `3 / span ${columns}` }">{{ $t(`execution.analysis.${exposure.session.status}`) }} · {{ executionDate(exposure.session.scheduled_date) }}</span></template>
        <template v-else>
          <span v-for="index in columns" :key="`a-${index}`" class="trace-set-cell actual mono" :class="[divergence(performedFor(exposure, index - 1)), { draft: exposure.performance?.status === 'draft' }]">
            <template v-if="performedFor(exposure, index - 1)?.status === 'skipped'">{{ $t('execution.analysis.setSkipped') }}</template>
            <template v-else-if="performedFor(exposure, index - 1)">{{ loadValue(performedFor(exposure, index - 1)?.load_kg ?? null) }} × <b>{{ performedFor(exposure, index - 1)?.repetitions }}</b> @{{ performedFor(exposure, index - 1)?.rir }}<i v-if="performedFor(exposure, index - 1)?.is_additional">{{ $t('execution.analysis.additional') }}</i></template>
            <template v-else-if="exposure.performance?.status === 'draft'">{{ $t('execution.analysis.notSynced') }}</template><template v-else>—</template>
            <i v-if="performedFor(exposure, index - 1)?.comment" class="set-comment-dot" :title="performedFor(exposure, index - 1)?.comment ?? undefined" :aria-label="$t('execution.analysis.hasSetComment')" />
          </span>
        </template>
        <span class="trace-comment-cell actual"><small v-if="sessionLabel(exposure)">{{ sessionLabel(exposure) }}</small><template v-if="exposure.performance?.execution_mode === 'substituted'">{{ $t('execution.analysis.substituted', { exercise: exposure.performance.actual_exercise?.name ?? '—' }) }} · </template>{{ exposure.performance?.comment ?? $t('execution.analysis.noComment') }}</span>
        <div v-if="expanded.has(exposure.session.session_id)" class="trace-exposure-detail" :style="{ gridColumn: `1 / span ${columns + 3}` }">
          <p><b>{{ $t('execution.analysis.session') }}</b> {{ executionDate(exposure.session.scheduled_date) }} · {{ $t(`execution.status.${exposure.session.status}`) }} · r{{ exposure.microcycle.plan_revision_no }}</p>
          <table><thead><tr><th>{{ $t('execution.analysis.set', { set: '' }) }}</th><th>{{ $t('execution.overview.prescribed') }}</th><th>{{ $t('execution.overview.performed') }}</th><th>{{ $t('execution.analysis.recorded') }}</th><th>{{ $t('execution.analysis.prescrComment') }}</th><th>{{ $t('execution.analysis.athleteComment') }}</th></tr></thead><tbody><tr v-for="row in detailRows(exposure)" :key="row.key"><td>{{ row.ordinal + 1 }}<i v-if="!row.prescribed">{{ $t('execution.analysis.additional') }}</i></td><td>{{ row.prescribed ? loadValue(row.prescribed.load_kg) : '—' }}</td><td>{{ row.performed ? `${loadValue(row.performed.load_kg)} × ${row.performed.repetitions} @${row.performed.rir}` : '—' }}</td><td>{{ row.performed ? executionDateTime(row.performed.recorded_at) : '—' }}</td><td>{{ row.prescribed?.comment ?? '—' }}</td><td>{{ row.performed?.comment ?? '—' }}</td></tr></tbody></table>
        </div>
      </template>

      <template v-if="trace.next?.target">
        <div class="trace-exposure-label next-row"><span><b class="mono">{{ cycle.shortLabel(trace.next.target.microcycle.ordinal) }} · NEXT</b><small class="mono">{{ executionDate(trace.next.target.scheduled_date) }}</small></span></div>
        <span class="trace-row-label next-row mono">{{ $t('execution.analysis.prescription') }}</span>
        <template v-if="trace.next.state === 'editable' && draft"><span v-for="index in columns" :key="`n-${index}`" class="trace-set-cell next-row mono">{{ index <= draft.loads.length ? `${loadValue(parseLoad(draft.loads[index - 1] ?? '') ?? null)} kg` : '—' }}</span><span class="trace-comment-cell next-row">{{ draft.prescriptionComment || $t('execution.analysis.noComment') }}</span></template>
        <template v-else><span class="trace-span-state locked" :style="{ gridColumn: `3 / span ${columns + 1}` }">{{ $t(`execution.blocked.${trace.next.blocked_reason ?? 'unknown'}`) }}</span></template>
        <span class="trace-row-label actual mono">{{ $t('execution.analysis.actual') }}</span><span class="trace-span-state" :style="{ gridColumn: `3 / span ${columns + 1}` }">{{ $t('execution.analysis.performanceAfterSync') }}</span>
      </template>
    </div>
  </section>
</template>
