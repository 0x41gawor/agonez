import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type { AnalysisQueue as AnalysisQueueDTO, ExerciseExposure, ExerciseTraceResponse, LoadSeriesResponse, PlanRunListItem, PlanRunOverview, SessionStatus } from '@/api/execution-types'
import AnalysisQueue from '@/components/execution/AnalysisQueue.vue'
import ExerciseTraceTable from '@/components/execution/ExerciseTraceTable.vue'
import LoadPerSetStrip from '@/components/execution/LoadPerSetStrip.vue'
import LoadsChart from '@/components/execution/LoadsChart.vue'
import PrescriptionEditor from '@/components/execution/PrescriptionEditor.vue'
import RunManagerDialog from '@/components/execution/RunManagerDialog.vue'
import SessionStatusMark from '@/components/execution/SessionStatusMark.vue'
import SetupNotesEditor from '@/components/execution/SetupNotesEditor.vue'
import AppShell from '@/components/shell/AppShell.vue'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { executionLocalDate, sessionDuration } from '@/features/execution/format'
import { analysisShortcut } from '@/features/execution/shortcuts'
import { i18n, setActiveLocale } from '@/i18n'
import router from '@/router'
import { useExecutionDraftsStore } from '@/stores/executionDrafts'

const next: NonNullable<ExerciseTraceResponse['next']> = {
  state: 'editable', blocked_reason: null,
  target: { session_id: 7, workout_trace_id: 2, scheduled_date: '2026-10-13', microcycle: { ordinal: 7, starts_on: '2026-10-13', ends_on: '2026-10-19', classification: 'normal', plan_revision_no: 2 }, session_status: 'scheduled' },
  basis: { exercise_performance_id: 11, microcycle_ordinal: 6, scheduled_date: '2026-10-06', status: 'finalized', execution_mode: 'as_prescribed' },
  plan_sets: [0, 1, 2].map((ordinal) => ({ ordinal, role: 'working', rep_min: 5, rep_max: 7, target_rir: 1 })),
  plan_comment: null,
  defaults: { from_previous_prescription: [67.5, 67.5, 67.5], from_previous_performance: [67.5, 67.5, 65], from_seed_run: null },
  prescription: null, suggestion: null,
}

const trace: ExerciseTraceResponse = {
  as_of: '2026-10-08',
  trace: {
    exercise_trace_id: 41,
    workout_trace: { workout_trace_id: 2, workout_name: 'Push A' },
    slot_ordinal: 0, display_name: 'Bench Press', retired: false,
    current_plan: { plan_revision_no: 2, slot_role: 'Primary progressive', exercise: { exercise_id: 1, slug: 'bench_press', name: 'Bench Press', variant_label: 'Flat Bench', image_url: '/media/exercises/bench_press.png' }, sets: next.plan_sets, plan_comment: null, progression_model: null, load_step_kg: null },
    setup_notes: [
      { exercise_id: 1, exercise: { slug: 'bench_press', name: 'Bench Press' }, text: 'Rack 3 · safeties 8', rev: 2, updated_at: '2026-10-08T12:00:00Z' },
      { exercise_id: 2, exercise: { slug: 'dumbbell_press', name: 'Dumbbell Press' }, text: null, rev: 0, updated_at: null },
    ],
    continuity: { first_microcycle_ordinal: 1, revisions_spanned: [1, 2], continues_from: null, continued_by: null },
  },
  revision_transitions: [], exposures: [], next,
}

function exposure(ordinal: number, status: SessionStatus, prescribedLoad: number, performedLoads: number[] | null): ExerciseExposure {
  const date = `2026-10-${String(ordinal).padStart(2, '0')}`
  return {
    microcycle: { ordinal, starts_on: date, ends_on: date, classification: 'normal', plan_revision_no: 1 },
    session: { session_id: ordinal, scheduled_date: date, status, completion_mode: status === 'completed' ? 'as_prescribed' : null },
    prescription: {
      exercise_prescription_id: ordinal,
      version: `2026-10-0${ordinal}T09:00:00+00:00`,
      exercise: trace.trace.current_plan.exercise,
      plan_comment: null,
      prescription_comment: null,
      based_on_performance_microcycle_ordinal: ordinal > 1 ? ordinal - 1 : null,
      sets: next.plan_sets.map((set) => ({ ...set, load_kg: prescribedLoad, comment: null })),
    },
    performance: performedLoads == null ? null : {
      status: 'finalized',
      execution_mode: 'as_prescribed',
      actual_exercise: null,
      comment: null,
      sets: performedLoads.map((load, index) => ({ ordinal: index, prescribed_set_ordinal: index, status: 'performed', load_kg: load, repetitions: 6, rir: 1, comment: null, recorded_at: `${date}T12:00:00Z`, is_additional: false, divergence: { load: 'equal', reps: 'in_range', rir: 'on_target' } })),
      summary: { total_reps: performedLoads.length * 6, volume_load_kg: performedLoads.reduce((total, load) => total + load * 6, 0), top_load_kg: Math.max(...performedLoads) },
    },
  }
}

const queue: AnalysisQueueDTO = {
  as_of: '2026-10-08',
  target_microcycle: next.target!.microcycle,
  workouts: [{ workout_trace_id: 2, workout_name: 'Push A', day_ordinal: 0, target_session: { session_id: 7, scheduled_date: '2026-10-13', status: 'scheduled' }, basis_session: { session_id: 6, scheduled_date: '2026-10-06', microcycle_ordinal: 6 }, state: 'editable', blocked_reason: null, blocked_detail: null, prescription_completeness: 'partial', exercises: [{ exercise_trace_id: 41, slot_ordinal: 0, name: 'Bench Press', prescription_saved: false, last_summary: { microcycle_ordinal: 6, execution_mode: 'as_prescribed', top_load_kg: 67.5, reps: [7, 6, 5] } }] }],
}

const runList: PlanRunListItem[] = [
  { plan_run_id: 3, name: 'Test a', status: 'active', plan: { plan_id: 6, code: 'P006', name: 'PPL' }, source_plan: { plan_id: 2, code: 'P002', name: 'PPL' }, current_revision: { plan_revision_id: 25, revision_no: 1 }, has_unapplied_changes: false, starts_on: '2026-10-25', ends_on: '2026-12-19', microcycle_count: 8, microcycle_duration_days: 7, current_microcycle_ordinal: 1 },
  { plan_run_id: 4, name: 'Logged run', status: 'active', plan: { plan_id: 6, code: 'P006', name: 'PPL' }, source_plan: { plan_id: 2, code: 'P002', name: 'PPL' }, current_revision: { plan_revision_id: 25, revision_no: 1 }, has_unapplied_changes: false, starts_on: '2026-09-01', ends_on: '2026-10-26', microcycle_count: 8, microcycle_duration_days: 7, current_microcycle_ordinal: 8 },
]

function overviewWithSessions(runId: number, statuses: SessionStatus[]): PlanRunOverview {
  return {
    run: { plan_run_id: runId, version: 'v1' },
    microcycles: [{ sessions: statuses.map((status, index) => ({ session_id: index + 1, status })) }],
  } as unknown as PlanRunOverview
}

describe('Execution critical workflows', () => {
  afterEach(() => vi.restoreAllMocks())

  it('uses localized week labels only for seven-day plan runs', async () => {
    const CycleProbe = defineComponent({
      props: { duration: { type: Number, required: true } },
      setup(props) { return { cycle: useExecutionCycleLabels(() => props.duration) } },
      template: '<div :data-copy="cycle.routeCopy(\'execution.timeline.title\')">{{ cycle.label(6) }}|{{ cycle.shortLabel(6) }}|{{ cycle.text(\'execution.editor.title\', 6, { exercise: \'Bench Press\' }) }}</div>',
    })

    const weekly = mount(CycleProbe, { props: { duration: 7 } })
    expect(weekly.text()).toBe('Week 6|W6|Bench Press · W6')
    expect(weekly.attributes('data-copy')).toBe('execution.timeline.titleWeek')

    const nonWeekly = mount(CycleProbe, { props: { duration: 6 } })
    expect(nonWeekly.text()).toBe('Microcycle 6|MC6|Bench Press · MC6')
    expect(nonWeekly.attributes('data-copy')).toBe('execution.timeline.title')

    await setActiveLocale('pl', { persist: false })
    const localized = mount(CycleProbe, { props: { duration: 7 } })
    expect(localized.text()).toBe('Tydzień 6|T6|Bench Press · T6')
  })

  it('compiles the Analysis plan summary containing the literal @RIR notation', () => {
    expect(i18n.global.t('execution.analysis.plan', { sets: 3, min: 5, max: 7, rir: 1 }))
      .toBe('plan: 3 × 5–7 @RIR 1')
  })

  it('registers every bookmarkable Execution route', () => {
    const names = new Set(router.getRoutes().map((route) => route.name))
    for (const name of ['execution', 'execution-new-run', 'execution-overview', 'execution-analysis', 'execution-workout-trace', 'execution-timeline', 'execution-loads']) {
      expect(names.has(name)).toBe(true)
    }
  })

  it('shows Execution as a first-class active shell navigation item', async () => {
    const shellRouter = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/home', component: { template: '<div />' } },
        { path: '/atlas/exercises', component: { template: '<div />' } },
        { path: '/execution', component: { template: '<div />' } },
        { path: '/mobile-demo', component: { template: '<div />' } },
        { path: '/plans', component: { template: '<div />' } },
      ],
    })
    await shellRouter.push('/execution')
    await shellRouter.isReady()
    const wrapper = mount(AppShell, { slots: { default: '<div />' }, global: { plugins: [shellRouter] } })
    const link = wrapper.get('.main-nav a[href="/execution"]')
    expect(link.text()).toBe('Execution')
    expect(link.classes()).toContain('active')
  })

  it('keeps unsaved prescription drafts keyed by exercise trace', () => {
    const store = useExecutionDraftsStore()
    const draft = store.initialize(41, next)
    expect(draft.loads).toEqual(['67.5', '67.5', '65'])
    draft.loads[2] = '65'
    store.markDirty(41)
    expect(store.hasDirty).toBe(true)
    expect(store.initialize(41, next).loads[2]).toBe('65')
  })

  it('puts save-and-advance on the reflex key, and keeps both reachable while typing a load', () => {
    const press = (key: string, inField = false) => {
      const field = document.createElement('input')
      const event = new KeyboardEvent('keydown', { key, ctrlKey: true })
      Object.defineProperty(event, 'target', { value: inField ? field : document.body })
      return analysisShortcut(event)
    }

    expect(press('s')).toBe('saveNext')
    expect(press('Enter')).toBe('save')
    // The hands are in a load input when the save happens, so the modifier keys must survive it.
    expect(press('s', true)).toBe('saveNext')
    expect(press('Enter', true)).toBe('save')

    const plain = (key: string, inField = false) => {
      const field = document.createElement('textarea')
      const event = new KeyboardEvent('keydown', { key })
      Object.defineProperty(event, 'target', { value: inField ? field : document.body })
      return analysisShortcut(event)
    }

    expect([plain('j'), plain('k'), plain('Escape')]).toEqual(['next', 'previous', 'closeQueue'])
    // A letter typed into a comment is a letter, not a jump.
    expect([plain('j', true), plain('k', true)]).toEqual([null, null])

    // An editor with its own save button claims the key by preventing the default.
    const claimed = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, cancelable: true })
    Object.defineProperty(claimed, 'target', { value: document.body })
    claimed.preventDefault()
    expect(analysisShortcut(claimed)).toBeNull()
  })

  it('defaults each unsaved set to the latest performance with a prescription fallback', () => {
    const store = useExecutionDraftsStore()
    const mixedDefaults = structuredClone(next)
    mixedDefaults.defaults.from_previous_performance = [54, null, 68]
    mixedDefaults.defaults.from_previous_prescription = [32, 32, 32]

    expect(store.initialize(42, mixedDefaults).loads).toEqual(['54', '32', '68'])
  })

  it('renders queue dirty state and changes the selected trace', async () => {
    const store = useExecutionDraftsStore()
    store.initialize(41, next).dirty = true
    const wrapper = mount(AnalysisQueue, { props: { queue, selectedTraceId: 41, drafts: store.drafts } })
    expect(wrapper.get('.queue-item').attributes('aria-current')).toBe('true')
    expect(wrapper.get('.queue-state').text()).toBe('●')
    await wrapper.get('.queue-item').trigger('click')
    expect(wrapper.emitted('select')).toEqual([[41]])
  })

  it('follows the selection into a collapsed group and parks it three rows from the top', async () => {
    const scrollTo = vi.fn()
    Object.defineProperty(Element.prototype, 'scrollTo', { value: scrollTo, writable: true, configurable: true })
    // jsdom lays nothing out, so the queue viewport and the off-screen row are measured for it.
    const rect = (top: number, height: number) => ({ top, height, bottom: top + height }) as DOMRect
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      if (this.classList.contains('analysis-queue')) return rect(0, 600)
      return (this as HTMLElement).dataset?.traceId === '42' ? rect(900, 56) : rect(0, 56)
    })
    const store = useExecutionDraftsStore()
    const twoWorkouts = structuredClone(queue)
    twoWorkouts.workouts.push({
      ...structuredClone(queue.workouts[0]!), workout_trace_id: 3, workout_name: 'Pull A', day_ordinal: 1,
      state: 'blocked', blocked_reason: 'no_future_session', basis_session: null,
      exercises: [{ exercise_trace_id: 42, slot_ordinal: 0, name: 'Barbell Row', prescription_saved: false, last_summary: null }],
    })
    const wrapper = mount(AnalysisQueue, { props: { queue: twoWorkouts, selectedTraceId: 41, drafts: store.drafts } })

    // A blocked group starts collapsed, so the row the keyboard just moved to is not rendered yet.
    expect(wrapper.find('[data-trace-id="42"]').exists()).toBe(false)

    await wrapper.setProps({ selectedTraceId: 42 })
    await nextTick()

    expect(wrapper.find('[data-trace-id="42"]').attributes('aria-current')).toBe('true')
    // 900 down the list, less three 56px rows of context above it.
    expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 732 }))

    scrollTo.mockClear()
    await wrapper.setProps({ selectedTraceId: 41 })
    await nextTick()
    expect(scrollTo).not.toHaveBeenCalled()
  })

  it('shows the backend-null load step as disabled while keeping direct inputs editable', () => {
    const store = useExecutionDraftsStore()
    const wrapper = mount(PrescriptionEditor, { props: { trace, draft: store.initialize(41, next), saving: false, errorCode: null } })
    expect(wrapper.findAll('.editor-action-row button').slice(-2).every((button) => button.attributes('disabled') !== undefined)).toBe(true)
    expect(wrapper.findAll('.load-input')).toHaveLength(3)
    expect(wrapper.get('.load-input').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('.editor-step-help').text()).toBe('The plan does not define a load step; use direct entry.')
  })

  it('offers a mixed-state select-all control for bulk load entry', async () => {
    const store = useExecutionDraftsStore()
    const draft = store.initialize(41, next)
    draft.selected[0] = true
    const wrapper = mount(PrescriptionEditor, { props: { trace, draft, saving: false, errorCode: null } })
    const selectAll = wrapper.get<HTMLInputElement>('.editor-select-all input')

    expect(selectAll.element.indeterminate).toBe(true)
    expect(wrapper.get('.editor-select-all').text()).toBe('Select all')
    await selectAll.setValue(true)
    expect(wrapper.emitted('selectedAll')).toEqual([[true]])
  })

  it('starts the bulk load from set one and adjusts it with the provisioned load step', async () => {
    const store = useExecutionDraftsStore()
    store.initialize(41, next)
    const draft = store.drafts[41]!
    draft.selected.fill(true)
    const steppedTrace = structuredClone(trace)
    steppedTrace.trace.current_plan.load_step_kg = 2.5
    const wrapper = mount(PrescriptionEditor, {
      props: { trace: steppedTrace, draft, saving: false, errorCode: null },
    })
    const bulk = wrapper.get<HTMLInputElement>('.bulk-load-input')
    const [minus, plus] = wrapper.findAll('.bulk-step-button')

    expect(bulk.element.value).toBe('67.5')
    draft.loads[0] = '70'
    await wrapper.vm.$nextTick()
    expect(bulk.element.value).toBe('70')

    await plus!.trigger('click')
    expect(bulk.element.value).toBe('72.5')
    await minus!.trigger('click')
    expect(bulk.element.value).toBe('70')
    await wrapper.get('.editor-bulk .button').trigger('click')
    expect(wrapper.emitted('apply')).toEqual([['70']])
  })

  it('enables exact per-set adjustments when the plan provisions a load step', async () => {
    const store = useExecutionDraftsStore()
    const steppedTrace = structuredClone(trace)
    steppedTrace.trace.current_plan.load_step_kg = 2.5
    const wrapper = mount(PrescriptionEditor, {
      props: { trace: steppedTrace, draft: store.initialize(41, next), saving: false, errorCode: null },
    })
    const plus = wrapper.get('.editor-set-line button:last-child')

    expect(plus.attributes('disabled')).toBeUndefined()
    await plus.trigger('click')
    expect(wrapper.emitted('load')?.[0]).toEqual([0, '70'])
  })

  it('distinguishes missed and cancelled sessions by text and visual class', () => {
    const missed = mount(SessionStatusMark, { props: { status: 'missed' } })
    const cancelled = mount(SessionStatusMark, { props: { status: 'cancelled' } })
    expect(missed.text()).toBe('×')
    expect(cancelled.text()).toBe('—')
    expect(missed.classes()).toContain('is-missed')
    expect(cancelled.classes()).toContain('is-cancelled')
  })

  it('keeps analysis set columns compact instead of stretching each set across the workspace', () => {
    const store = useExecutionDraftsStore()
    const wrapper = mount(ExerciseTraceTable, { props: { trace, draft: store.initialize(41, next) } })
    expect(wrapper.get('.exercise-trace-table').attributes('style')).toContain('repeat(3, minmax(142px, 156px))')
    expect(wrapper.get('.exercise-trace-table').attributes('style')).toContain('minmax(320px, 1fr)')
  })

  it('draws a saved upcoming exposure once, as the NEXT entry the editor feeds', () => {
    const store = useExecutionDraftsStore()
    const saved = structuredClone(trace)
    // Saving the prescription gives session 7 — still `next.target` — an exposure of its own.
    saved.exposures = [exposure(1, 'completed', 65, [65, 65, 65]), exposure(7, 'scheduled', 70, null)]
    const draft = store.initialize(41, next)

    const table = mount(ExerciseTraceTable, { props: { trace: saved, draft } })
    expect(table.findAll('.trace-exposure-label:not(.next-row)')).toHaveLength(1)
    expect(table.findAll('.trace-exposure-label.next-row')).toHaveLength(1)
    expect(mount(LoadPerSetStrip, { props: { trace: saved, draft } }).findAll('svg > g')).toHaveLength(1)

    // A target the editor cannot write to keeps its exposure: the NEXT row only says why.
    const locked = { ...saved, next: { ...next, state: 'locked' as const } }
    expect(mount(ExerciseTraceTable, { props: { trace: locked, draft } }).findAll('.trace-exposure-label:not(.next-row)')).toHaveLength(2)
  })

  it('opens the exposure note on a double click and writes it with the version it was read at', async () => {
    const annotated = structuredClone(trace)
    annotated.exposures = [exposure(1, 'completed', 65, [65, 65, 65])]
    annotated.exposures[0]!.prescription.prescription_comment = 'Keep the bar slow'
    const wrapper = mount(ExerciseTraceTable, { props: { trace: annotated, draft: undefined, commentSaving: null, commentError: null } })
    const cell = wrapper.get('.trace-comment-cell.prescribed')

    // One click does nothing: the cell is read until it is asked twice.
    await cell.get('.comment-open').trigger('click')
    expect(wrapper.find('textarea').exists()).toBe(false)

    await cell.get('.comment-open').trigger('dblclick')
    const editor = wrapper.get<HTMLTextAreaElement>('textarea')
    expect(editor.element.value).toBe('Keep the bar slow')

    await editor.setValue('He was short on sleep')
    await wrapper.get('.comment-editor-actions button').trigger('click')
    expect(wrapper.emitted('comment')).toEqual([[{ sessionId: 1, version: '2026-10-01T09:00:00+00:00', text: 'He was short on sleep' }]])

    // A refused write keeps the editor open over what was typed; a clean one closes it.
    await wrapper.setProps({ commentSaving: 1 })
    await wrapper.setProps({ commentSaving: null, commentError: 'Nope' })
    expect(wrapper.get<HTMLTextAreaElement>('textarea').element.value).toBe('He was short on sleep')
    await wrapper.setProps({ commentSaving: 1 })
    await wrapper.setProps({ commentSaving: null, commentError: null })
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  it('marks the sets that carry a comment and shows both sides of it once expanded', async () => {
    const annotated = structuredClone(trace)
    annotated.exposures = [exposure(1, 'completed', 65, [65, 65, 65])]
    const only = annotated.exposures[0]!
    only.prescription.sets[1]!.comment = 'Pause on the chest'
    only.performance!.sets[2]!.comment = 'Grinder'
    // An unperformed week still lists its prescribed sets, which the old detail table could not.
    annotated.exposures.push(exposure(2, 'missed', 70, null))

    const wrapper = mount(ExerciseTraceTable, { props: { trace: annotated, draft: undefined } })
    // The dots sit in the row itself; the expander stays a plain triangle.
    expect(wrapper.findAll('.set-comment-dot')).toHaveLength(2)
    expect(wrapper.findAll('.trace-exposure-label > button')[0]!.text()).toBe('▸')

    await wrapper.findAll('.trace-exposure-label > button')[0]!.trigger('click')
    const rows = wrapper.findAll('.trace-exposure-detail tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[1]!.text()).toContain('Pause on the chest')
    expect(rows[2]!.text()).toContain('Grinder')

    await wrapper.findAll('.trace-exposure-label > button')[1]!.trigger('click')
    expect(wrapper.findAll('.trace-exposure-detail')[1]!.findAll('tbody tr')).toHaveLength(3)
  })

  it('saves the setup note on Ctrl+S instead of letting the page advance', async () => {
    const wrapper = mount(SetupNotesEditor, {
      props: { notes: trace.trace.setup_notes, currentExerciseId: 1, savingExerciseId: null, errorCode: null },
    })
    await wrapper.get('textarea').setValue('Rack 4 · safeties 9')

    const event = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true })
    wrapper.get('textarea').element.dispatchEvent(event)
    await nextTick()

    expect(wrapper.emitted('save')).toEqual([[{ exerciseId: 1, text: 'Rack 4 · safeties 9', expectedRev: 2 }]])
    // Claimed, so the page handler stands down and the note is not traded for the next exercise.
    expect(event.defaultPrevented).toBe(true)

    // Nothing to save is still a claim: the page must not take the key either way.
    const clean = new KeyboardEvent('keydown', { key: 's', metaKey: true, bubbles: true, cancelable: true })
    await wrapper.get('.button.ghost:not(.setup-note-clear)').trigger('click')
    wrapper.get('textarea').element.dispatchEvent(clean)
    expect([wrapper.emitted('save')?.length, clean.defaultPrevented]).toEqual([1, true])
  })

  it('saves an exposure note on Ctrl+S, and keeps Shift+Enter for a second line', async () => {
    const annotated = structuredClone(trace)
    annotated.exposures = [exposure(1, 'completed', 65, [65, 65, 65])]
    const wrapper = mount(ExerciseTraceTable, { props: { trace: annotated, draft: undefined, commentSaving: null, commentError: null } })
    await wrapper.get('.comment-open').trigger('dblclick')
    await wrapper.get('textarea').setValue('Short on sleep')

    const shifted = new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true })
    wrapper.get('textarea').element.dispatchEvent(shifted)
    expect([wrapper.emitted('comment'), shifted.defaultPrevented]).toEqual([undefined, false])

    const event = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true })
    wrapper.get('textarea').element.dispatchEvent(event)
    await nextTick()

    expect(wrapper.emitted('comment')?.[0]).toEqual([{ sessionId: 1, version: '2026-10-01T09:00:00+00:00', text: 'Short on sleep' }])
    expect(event.defaultPrevented).toBe(true)

    // A write already in flight is not sent twice by an impatient second Ctrl+S.
    await wrapper.setProps({ commentSaving: 1 })
    wrapper.get('textarea').element.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }))
    expect(wrapper.emitted('comment')).toHaveLength(1)
  })

  it('edits the current standing setup note with its revision', async () => {
    const wrapper = mount(SetupNotesEditor, {
      props: { notes: trace.trace.setup_notes, currentExerciseId: 1, savingExerciseId: null, errorCode: null },
    })
    const textarea = wrapper.get<HTMLTextAreaElement>('textarea')

    expect(textarea.element.value).toBe('Rack 3 · safeties 8')
    expect(wrapper.get('.setup-note-identity b').text()).toBe('Bench Press')
    await textarea.setValue('Rack 4 · safeties 9')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('dirty')?.at(-1)).toEqual([true])
    expect(wrapper.emitted('save')).toEqual([[{ exerciseId: 1, text: 'Rack 4 · safeties 9', expectedRev: 2 }]])
  })

  it('draws load continuity while breaking performed history at missed exposures', () => {
    const store = useExecutionDraftsStore()
    const chartTrace = structuredClone(trace)
    chartTrace.exposures = [
      exposure(1, 'completed', 65, [65, 65, 65]),
      exposure(2, 'completed', 67.5, [67.5, 67.5, 65]),
      exposure(3, 'missed', 67.5, null),
      exposure(4, 'completed', 60, [60, 60, 60]),
      exposure(5, 'completed', 65, [65, 65, 65]),
    ]
    const wrapper = mount(LoadPerSetStrip, { props: { trace: chartTrace, draft: store.initialize(99, next) } })
    const prescribed = wrapper.get('.prescribed-continuity').attributes('d') ?? ''
    const performed = wrapper.get('.performed-continuity').attributes('d') ?? ''
    const upcoming = wrapper.get('.next-continuity').attributes('d') ?? ''

    expect(prescribed.match(/\bM\b/g)).toHaveLength(1)
    expect(prescribed.match(/\bL\b/g)).toHaveLength(4)
    expect(performed.match(/\bM\b/g)).toHaveLength(2)
    expect(performed.match(/\bL\b/g)).toHaveLength(2)
    expect(upcoming).toMatch(/^M .+ L .+$/)
    expect(wrapper.findAll('circle')).toHaveLength(12)
  })

  it('breaks load chart paths across null substitution points', () => {
    const data: LoadSeriesResponse = {
      as_of: '2026-10-08', metric: 'top_set_load',
      x_domain: [1, 2, 3].map((ordinal) => ({ microcycle_ordinal: ordinal, starts_on: `2026-09-${String(ordinal).padStart(2, '0')}`, classification: 'normal', plan_revision_no: 1 })),
      series: [{ exercise_trace_id: 41, display_name: 'Bench Press', workout_trace_id: 2, workout_name: 'Push A', points: [
        { exercise_id: 1, exercise_name: 'Bench Press', microcycle_ordinal: 1, date: '2026-09-01', value: 65, set_count: 3, reps: [7, 6, 5], status: 'finalized', execution_mode: 'as_prescribed' },
        { exercise_id: 1, exercise_name: 'Bench Press', microcycle_ordinal: 2, date: '2026-09-08', value: null, set_count: 3, reps: [8, 8, 8], status: 'finalized', execution_mode: 'substituted' },
        { exercise_id: 1, exercise_name: 'Bench Press', microcycle_ordinal: 3, date: '2026-09-15', value: 67.5, set_count: 3, reps: [7, 5, 5], status: 'finalized', execution_mode: 'as_prescribed' },
      ], first_value: 65, latest_value: 67.5, delta_pct: 3.8 }], workout_summaries: [],
    }
    const wrapper = mount(LoadsChart, { props: { data, selected: [41], scale: 'kg', focused: null } })
    expect(wrapper.findAll('path.series-line')).toHaveLength(2)
    expect(wrapper.findAll('circle.gap-point')).toHaveLength(1)
  })

  it('sends the exact save path/body and exposes stable error codes', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'stale_basis', message: 'Newer performance', details: {} } }), { status: 409, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const payload = { based_on_exercise_performance_id: 11, sets: [{ ordinal: 0, load_kg: 67.5, comment: null }], prescription_comment: null, expected_version: null }
    await expect(executionApi.savePrescription(3, 7, 41, payload)).rejects.toMatchObject({ status: 409, code: 'stale_basis' })
    expect(fetchMock.mock.calls[0]?.[0]).toContain('/api/v1/exec/plan-runs/3/sessions/7/exercise-prescriptions/41')
    expect(JSON.parse(String((fetchMock.mock.calls[0]?.[1] as RequestInit).body))).toEqual(payload)
    vi.unstubAllGlobals()
  })

  it('sends a revision-checked standing setup note to its exercise trace', async () => {
    const response = { exercise_id: 1, text: 'Rack 4', rev: 3, updated_at: '2026-10-09T12:00:00Z' }
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(response), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(executionApi.saveSetupNote(14, 482, { exercise_id: 1, text: 'Rack 4', expected_rev: 2 })).resolves.toEqual(response)
    expect(fetchMock.mock.calls[0]?.[0]).toContain('/api/v1/exec/plan-runs/14/exercise-traces/482/setup-note')
    expect(JSON.parse(String((fetchMock.mock.calls[0]?.[1] as RequestInit).body))).toEqual({ exercise_id: 1, text: 'Rack 4', expected_rev: 2 })
    vi.unstubAllGlobals()
  })
it('deletes a plan run without recorded results after a single confirmation', async () => {
    const overviewSpy = vi.spyOn(executionApi, 'overview').mockResolvedValue(overviewWithSessions(3, ['scheduled', 'missed']))
    const deleteSpy = vi.spyOn(executionApi, 'deleteRun').mockResolvedValue(undefined)
    const wrapper = mount(RunManagerDialog, { props: { runs: runList, currentRunId: 3 } })

    await wrapper.findAll('.exec-run-delete')[0]?.trigger('click')
    await flushPromises()

    expect(overviewSpy).toHaveBeenCalledWith(3)
    expect(wrapper.get('.exec-run-impact').text()).toBe('2 sessions · 0 with recorded results')
    expect(wrapper.find('.exec-run-typed').exists()).toBe(false)
    await wrapper.get('.exec-danger').trigger('click')
    await flushPromises()

    expect(deleteSpy).toHaveBeenCalledWith(3)
    expect(wrapper.emitted('deleted')).toEqual([[3]])
  })

  it('requires the typed run name before deleting a run that holds recorded results', async () => {
    vi.spyOn(executionApi, 'overview').mockResolvedValue(overviewWithSessions(4, ['completed', 'completed', 'scheduled']))
    const deleteSpy = vi.spyOn(executionApi, 'deleteRun').mockResolvedValue(undefined)
    const wrapper = mount(RunManagerDialog, { props: { runs: runList, currentRunId: 3 } })

    await wrapper.findAll('.exec-run-delete')[1]?.trigger('click')
    await flushPromises()

    expect(wrapper.get('.exec-run-impact').text()).toContain('3 sessions · 2 with recorded results')
    const confirm = wrapper.get('.exec-danger')
    expect(confirm.attributes('disabled')).toBeDefined()

    await wrapper.get('.exec-run-typed input').setValue('Logged run but wrong')
    expect(wrapper.get('.exec-danger').attributes('disabled')).toBeDefined()

    await wrapper.get('.exec-run-typed input').setValue('Logged run')
    await wrapper.get('.exec-danger').trigger('click')
    await flushPromises()

    expect(deleteSpy).toHaveBeenCalledWith(4)
  })

  it('explains a refused delete when a workout of the run is still in progress', async () => {
    vi.spyOn(executionApi, 'overview').mockResolvedValue(overviewWithSessions(3, ['scheduled']))
    vi.spyOn(executionApi, 'deleteRun').mockRejectedValue(
      new ApiError('conflict', 409, { error: { code: 'plan_run_session_in_progress', message: 'conflict', details: {} } }),
    )
    const wrapper = mount(RunManagerDialog, { props: { runs: runList, currentRunId: 3 } })

    await wrapper.findAll('.exec-run-delete')[0]?.trigger('click')
    await flushPromises()
    await wrapper.get('.exec-danger').trigger('click')
    await flushPromises()

    expect(wrapper.get('.exec-run-error').text()).toBe('A workout of this run is still in progress. Finish or cancel it first.')
    expect(wrapper.emitted('deleted')).toBeUndefined()
  })

  it('offers cancelling the run as the non-destructive alternative', async () => {
    vi.spyOn(executionApi, 'overview').mockResolvedValue(overviewWithSessions(3, ['completed']))
    const patchSpy = vi.spyOn(executionApi, 'updateRun').mockResolvedValue({} as PlanRunOverview)
    const wrapper = mount(RunManagerDialog, { props: { runs: runList, currentRunId: 3 } })

    await wrapper.findAll('.exec-run-delete')[0]?.trigger('click')
    await flushPromises()
    await wrapper.findAll('.exec-run-confirm-actions .button')[1]?.trigger('click')
    await flushPromises()

    expect(patchSpy).toHaveBeenCalledWith(3, { status: 'cancelled', expected_version: 'v1' })
    expect(wrapper.emitted('cancelled')).toEqual([[3]])
  })

  it('sends the delete to the run path and only forces when asked', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetchMock)
    await executionApi.deleteRun(9)
    await executionApi.deleteRun(9, true)
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/exec/plan-runs/9')
    expect(String(fetchMock.mock.calls[0]?.[0])).not.toContain('force')
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain('/api/v1/exec/plan-runs/9?force=true')
    expect((fetchMock.mock.calls[0]?.[1] as RequestInit).method).toBe('DELETE')
    vi.unstubAllGlobals()
  })
})

describe('session duration formatting (T-FE-EX-08)', () => {
  it('reads as hours and minutes once past the hour, minutes alone below it', () => {
    expect(sessionDuration('2026-11-24T16:47:00Z', '2026-11-24T18:10:00Z')).toBe('1h23min')
    expect(sessionDuration('2026-11-24T16:47:00Z', '2026-11-24T17:33:00Z')).toBe('46min')
    // Padded, so a column of these stays the same width.
    expect(sessionDuration('2026-11-24T16:00:00Z', '2026-11-24T17:05:00Z')).toBe('1h05min')
    expect(sessionDuration('2026-11-24T16:00:00Z', '2026-11-24T17:00:00Z')).toBe('1h00min')
  })

  it('gives nothing rather than a figure it cannot stand behind', () => {
    // An open session would otherwise show a number that grows while you look at it.
    expect(sessionDuration('2026-11-24T16:47:00Z', null)).toBeNull()
    expect(sessionDuration(null, '2026-11-24T18:10:00Z')).toBeNull()
    expect(sessionDuration('2026-11-24T18:10:00Z', '2026-11-24T16:47:00Z')).toBeNull()
  })

  it('takes the trained day from the reader’s clock, not from UTC', () => {
    // The panel prints a local time, so the day it compares has to be the local one.
    const instant = '2026-11-24T23:30:00Z'
    const local = new Date(instant)
    const expected = `${local.getFullYear()}-${String(local.getMonth() + 1).padStart(2, '0')}-${String(local.getDate()).padStart(2, '0')}`
    expect(executionLocalDate(instant)).toBe(expected)
  })
})
