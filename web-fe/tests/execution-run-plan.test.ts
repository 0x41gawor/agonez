// T-FE-EX-01…06 and the prescription editor's plan note: what the existing Execution screens show about a run's own plan (`05` §2.2, §8).
// Every change is behind RUN_PLAN_UI_ENABLED; each block also checks the screen with the flag off.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'
import { createMemoryHistory } from 'vue-router'

import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type {
  CalendarSession,
  EventDTO,
  ExerciseExposure,
  ExerciseTraceResponse,
  LoadPoint,
  LoadSeries,
  LoadSeriesResponse,
  PlanRunOverview,
  PlanRunPreview,
  SessionStatus,
  WorkoutTraceResponse,
} from '@/api/execution-types'
import type { PlanDetail, PlanSummary, RevisionSummary } from '@/api/plan-types'
import { plansApi } from '@/api/plans'
import ExerciseTraceTable from '@/components/execution/ExerciseTraceTable.vue'
import LoadPerSetStrip from '@/components/execution/LoadPerSetStrip.vue'
import LoadsChart from '@/components/execution/LoadsChart.vue'
import PrescriptionEditor from '@/components/execution/PrescriptionEditor.vue'
import RunManagerDialog from '@/components/execution/RunManagerDialog.vue'
import { executionContextKey, type ExecutionContext } from '@/features/execution/context'
import { exerciseSegments } from '@/features/execution/segments'
import { createAppRouter } from '@/router'
import { useExecutionDraftsStore } from '@/stores/executionDrafts'
import ExecutionLayout from '@/views/execution/ExecutionLayout.vue'
import ExecutionLoadsView from '@/views/execution/ExecutionLoadsView.vue'
import ExecutionOverviewView from '@/views/execution/ExecutionOverviewView.vue'
import ExecutionTimelineView from '@/views/execution/ExecutionTimelineView.vue'
import NewPlanRunView from '@/views/execution/NewPlanRunView.vue'
import WorkoutTraceView from '@/views/execution/WorkoutTraceView.vue'

const flag = vi.hoisted(() => ({ on: true }))

vi.mock('@/features/execution/run-plan-flag', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/execution/run-plan-flag')>()),
  get RUN_PLAN_UI_ENABLED() { return flag.on },
}))

vi.mock('@/api/plans', () => ({ plansApi: { list: vi.fn(), detail: vi.fn() } }))

enableAutoUnmount(afterEach)

beforeEach(() => {
  flag.on = true
  // The router restores the scroll position after each navigation; jsdom has no scrolling.
  vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

async function routerAt(path: string) {
  const router = createAppRouter(createMemoryHistory(), flag.on)
  await router.push(path)
  return router
}

function runOverview(overrides: Partial<PlanRunOverview['run']> = {}): PlanRunOverview {
  return {
    as_of: '2026-11-22',
    run: {
      plan_run_id: 14, name: 'Winter block', status: 'active',
      plan: { plan_id: 41, code: 'P041', name: 'Winter PPL' },
      source_plan: { plan_id: 15, code: 'P015', name: 'PPL upper focus' },
      current_revision: { plan_revision_id: 88, revision_no: 3 },
      has_unapplied_changes: false,
      starts_on: '2026-10-26', ends_on: '2026-12-20', microcycle_count: 8, microcycle_duration_days: 7,
      ...overrides,
    },
    position: { microcycle_ordinal: 4, day_in_microcycle: 7, run_day: 28, run_days_total: 56, days_left: 28 },
    microcycles: [],
    current_microcycle_sessions: [],
    analysis_readiness: { target_microcycle_ordinal: 5, workouts: [] },
    latest_exposure: null,
    attendance: [],
    latest_events: [],
  } as unknown as PlanRunOverview
}

function context(overview: PlanRunOverview = runOverview()): ExecutionContext {
  return { runId: ref(14), overview: ref(overview), runs: ref([]), loading: ref(false), error: ref(null), reload: async () => undefined }
}

function event(overrides: Partial<EventDTO>): EventDTO {
  return {
    event_id: 1, event_type: 'plan_revision_changed', title: 'Server title', occurred_at: '2026-11-18T10:00:00Z',
    date: '2026-11-18', microcycle_ordinal: 4, day_in_microcycle: 3, session: null, exercise_trace: null,
    from_revision_no: 2, to_revision_no: 3, body: 'Swapped the press', source: 'system', metadata: {},
    ...overrides,
  }
}

const bench = { exercise_id: 1, slug: 'bench_press', name: 'Bench Press', variant_label: 'Flat Bench', image_url: null }
const dumbbell = { exercise_id: 2, slug: 'dumbbell_press', name: 'Dumbbell Press', variant_label: 'Flat', image_url: null }

/** Microcycles 1-2 are Bench Press, 3-4 Dumbbell Press. */
const replacedLoads = [100, 110, 30, 33]

function point(ordinal: number, value: number | null): LoadPoint {
  const exercise = ordinal < 3 ? bench : dumbbell
  return {
    exercise_id: exercise.exercise_id, exercise_name: exercise.name, microcycle_ordinal: ordinal,
    date: `2026-11-0${ordinal}`, value, set_count: 3, reps: [6, 6, 6], status: 'finalized', execution_mode: 'as_prescribed',
  }
}

function loadSeries(values: Array<number | null> = replacedLoads): LoadSeriesResponse {
  const series: LoadSeries = {
    exercise_trace_id: 41, display_name: 'Dumbbell Press', workout_trace_id: 2, workout_name: 'Push A',
    points: values.map((value, index) => point(index + 1, value)), first_value: 30, latest_value: 33, delta_pct: 10,
  }
  return {
    as_of: '2026-11-22', metric: 'top_set_load',
    x_domain: values.map((_, index) => ({ microcycle_ordinal: index + 1, starts_on: `2026-11-0${index + 1}`, classification: 'normal', plan_revision_no: 1 })),
    series: [series], workout_summaries: [],
  }
}

describe('run bar (T-FE-EX-01)', () => {
  async function runbar(overview: PlanRunOverview) {
    vi.spyOn(executionApi, 'overview').mockResolvedValue(overview)
    vi.spyOn(executionApi, 'runs').mockResolvedValue({ as_of: '2026-11-22', items: [] })
    const wrapper = mount(ExecutionLayout, {
      props: { runId: '14', runPlanUi: flag.on },
      global: { plugins: [await routerAt('/execution/runs/14')], stubs: { RouterView: true } },
    })
    await flushPromises()
    return wrapper.get('.execution-run-plan-line').text()
  }

  it('names the run plan and the plan it was copied from', async () => {
    expect(await runbar(runOverview())).toBe('Run plan: Winter PPL · copied from P015 · PPL upper focus')
  })

  it('says when the source plan has been deleted', async () => {
    expect(await runbar(runOverview({ source_plan: null }))).toBe('Run plan: Winter PPL · source plan deleted')
  })

  it('keeps the earlier line with the flag off', async () => {
    flag.on = false
    expect(await runbar(runOverview())).toBe('From P041 · Winter PPL')
  })

  it('names the plans the same way in the run manager', () => {
    const lines = () => mount(RunManagerDialog, {
      props: { runs: [runOverview().run, runOverview({ plan_run_id: 15, source_plan: null }).run].map((run) => ({ ...run, current_microcycle_ordinal: 1 })), currentRunId: 14 },
    }).findAll('.exec-run-plan').map((line) => line.text())
    expect(lines()).toEqual([
      'Run plan: Winter PPL · copied from P015 · PPL upper focus',
      'Run plan: Winter PPL · source plan deleted',
    ])
    flag.on = false
    expect(lines()).toEqual(['P041 · Winter PPL', 'P041 · Winter PPL'])
  })
})

describe('new plan run (T-FE-EX-02)', () => {
  function revision(id: number, revisionNo: number, status: RevisionSummary['status'] = 'DRAFT'): RevisionSummary {
    return { id, revision_no: revisionNo, status } as RevisionSummary
  }

  const notExecutable = () => new ApiError('This plan cannot be started yet. Day 1 "Push": the workout has no exercises.', 422, {
    error: {
      code: 'plan_not_executable',
      message: 'This plan cannot be started yet. Day 1 "Push": the workout has no exercises.',
      details: {
        issues: [
          { code: 'workout_without_exercises', path: 'days.0.workout_unit', day_ordinal: 0, slot_ordinal: null, message: 'Day 1 "Push": the workout has no exercises.' },
          { code: 'exercise_without_sets', path: 'days.2.workout_unit.exercise_slots.1', day_ordinal: 2, slot_ordinal: 1, message: 'Day 3 "Pull", exercise 2 "Row": the exercise has no sets.' },
        ],
      },
    },
  })

  async function openForm(revisions: RevisionSummary[] = [revision(501, 1)]) {
    vi.useFakeTimers()
    const plans = [{ id: 15, name: 'PPL upper focus' }, { id: 16, name: 'Full body' }] as PlanSummary[]
    vi.mocked(plansApi.list).mockResolvedValue({ items: plans } as Awaited<ReturnType<typeof plansApi.list>>)
    vi.mocked(plansApi.detail).mockImplementation(async (id) => ({
      id, revisions: id === 15 ? revisions : [revision(601, 1)],
    }) as PlanDetail)
    vi.spyOn(executionApi, 'preview').mockResolvedValue({
      ends_on: '2026-12-20', microcycle_duration_days: 7, session_count: 8, workout_track_count: 1,
      exercise_track_count: 1, first_microcycle: [], overlapping_runs: [],
    } as unknown as PlanRunPreview)
    const wrapper = mount(NewPlanRunView, { global: { plugins: [await routerAt('/execution/runs/new')] } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(300)
    return wrapper
  }

  async function submit(wrapper: Awaited<ReturnType<typeof openForm>>) {
    await wrapper.get('form').trigger('submit')
    await flushPromises()
  }

  it('says the run gets its own copy and hides the choice of a single revision', async () => {
    const wrapper = await openForm()
    expect(wrapper.get('.new-run-copy-notice').text()).toBe("The run gets its own copy of this plan. Later edits in My Plans won't change it; adjust the run from Execution → Run plan.")
    expect(wrapper.find('.new-run-revision').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Draft revisions can still change.')
  })

  it('keeps the revision choice when the plan has several revisions', async () => {
    const wrapper = await openForm([revision(502, 2), revision(501, 1, 'RELEASED')])
    expect(wrapper.findAll('.new-run-revision option')).toHaveLength(2)
  })

  it('lists why a plan cannot be started, links to it, and forgets that for another plan', async () => {
    const wrapper = await openForm()
    vi.spyOn(executionApi, 'createRun').mockRejectedValue(notExecutable())
    await submit(wrapper)

    expect(wrapper.findAll('.new-run-issues li').map((item) => item.text())).toEqual([
      'Day 1 "Push": the workout has no exercises.',
      'Day 3 "Pull", exercise 2 "Row": the exercise has no sets.',
    ])
    expect(wrapper.get('.new-run-issues a').attributes('href')).toBe('/plans/15')
    expect(wrapper.findAll('[role="alert"]')).toHaveLength(1)

    await wrapper.get('.new-run-form select').setValue(16)
    await flushPromises()
    expect(wrapper.find('.new-run-issues').exists()).toBe(false)
  })

  it('shows the message of any other refusal', async () => {
    const wrapper = await openForm()
    vi.spyOn(executionApi, 'createRun').mockRejectedValue(new ApiError('Plan revision was not found', 404, null))
    await submit(wrapper)
    expect(wrapper.get('.new-run-form [role="alert"]').text()).toBe('Plan revision was not found')
    expect(wrapper.find('.new-run-issues').exists()).toBe(false)
  })

  it('keeps the earlier form with the flag off', async () => {
    flag.on = false
    const wrapper = await openForm()
    expect(wrapper.find('.new-run-revision').exists()).toBe(true)
    expect(wrapper.get('.exec-warning').text()).toBe('Draft revisions can still change.')
    expect(wrapper.find('.new-run-copy-notice').exists()).toBe(false)

    vi.spyOn(executionApi, 'createRun').mockRejectedValue(notExecutable())
    await submit(wrapper)
    expect(wrapper.find('.new-run-issues').exists()).toBe(false)
    expect(wrapper.get('.new-run-form [role="alert"]').text()).toContain('This plan cannot be started yet.')
  })
})

describe('retired tracks (T-FE-EX-03)', () => {
  function exerciseTrace(retired: boolean): ExerciseTraceResponse {
    return {
      trace: { retired, current_plan: { sets: [], exercise: bench } }, revision_transitions: [], exposures: [], next: null,
    } as unknown as ExerciseTraceResponse
  }

  it('marks a removed exercise in its trace table', () => {
    const table = (retired: boolean) => mount(ExerciseTraceTable, { props: { trace: exerciseTrace(retired), draft: undefined } })
    expect(table(true).get('.trace-table-head .retired-chip').text()).toBe('Removed from plan')
    expect(table(false).find('.retired-chip').exists()).toBe(false)
    flag.on = false
    expect(table(true).find('.retired-chip').exists()).toBe(false)
  })

  it('marks a removed workout, its tab and removed exercises in the workout trace', async () => {
    const wrapper = await openWorkoutTrace({ retired: true })
    expect(wrapper.get('h1 .retired-chip').text()).toBe('Removed from plan')
    const tabs = wrapper.findAll('.workout-unit-tabs a')
    expect(tabs.map((tab) => tab.find('.retired-chip').exists())).toEqual([false, true])
    const headers = wrapper.findAll('.workout-matrix thead button')
    expect(headers.map((header) => header.find('.retired-chip').exists())).toEqual([false, true])
    // The server's order is kept: removed exercises come last.
    expect(headers.map((header) => header.get('b').text())).toEqual(['Dumbbell Press', 'Fly'])
  })

  it('shows no chip in the workout trace with the flag off', async () => {
    flag.on = false
    const wrapper = await openWorkoutTrace({ retired: true })
    expect(wrapper.find('.retired-chip').exists()).toBe(false)
  })
})

async function openWorkoutTrace({ retired = false, series = loadSeries() as LoadSeriesResponse | Error } = {}) {
  const column = (id: number, name: string, columnRetired: boolean, loads: Array<number | null>) => ({
    exercise_trace_id: id, display_name: name, retired: columnRetired,
    scheme: { set_count: 3, rep_min: 5, rep_max: 7, target_rir: 1 },
    top_load_series: loads, delta_pct_first_to_latest: loads[0] == null ? null : -67,
  })
  vi.spyOn(executionApi, 'workoutTraces').mockResolvedValue({ items: [
    { workout_trace_id: 3, workout_name: 'Pull', day_ordinal: 1, retired: false, exercise_trace_count: 1 },
    { workout_trace_id: 2, workout_name: 'Push A', day_ordinal: 0, retired, exercise_trace_count: 2 },
  ] })
  vi.spyOn(executionApi, 'workoutTrace').mockResolvedValue({
    as_of: '2026-11-22',
    workout: { workout_trace_id: 2, workout_name: 'Push A', day_ordinal: 0, retired },
    columns: [column(41, 'Dumbbell Press', false, replacedLoads), column(42, 'Fly', retired, [null, null, null, null])],
    revision_transitions: [], rows: [],
  } as unknown as WorkoutTraceResponse)
  const read = vi.spyOn(executionApi, 'loadSeries')
  if (series instanceof Error) read.mockRejectedValue(series)
  else read.mockResolvedValue(series)
  const wrapper = mount(WorkoutTraceView, {
    props: { workoutTraceId: '2' },
    global: { plugins: [await routerAt('/execution/runs/14/analysis')], provide: { [executionContextKey as symbol]: context() } },
  })
  await flushPromises()
  return wrapper
}

describe('replaced exercises in load histories (T-FE-EX-04)', () => {
  it('splits only consecutive items of one exercise', () => {
    expect(exerciseSegments([1, 1, 2, 1], (id) => id)).toEqual([[1, 1], [2], [1]])
    expect(exerciseSegments([], (id: number) => id)).toEqual([])
  })

  function chart(scale: 'relative' | 'kg' = 'relative') {
    return mount(LoadsChart, { props: { data: loadSeries(), selected: [41], scale, focused: null } })
  }
  const titles = (wrapper: ReturnType<typeof chart>) => wrapper.findAll('circle title').map((title) => title.text())

  it('breaks the line, scales each exercise to its own first load and names it', () => {
    const wrapper = chart()
    expect(wrapper.findAll('path.series-line')).toHaveLength(2)
    expect(titles(wrapper)[0]).toMatch(/^Bench Press · MC1 .* 100 kg · 100% /)
    expect(titles(wrapper)[1]).toMatch(/^Bench Press .* 110 kg · 110% /)
    expect(titles(wrapper)[2]).toMatch(/^Dumbbell Press .* 30 kg · 100% /)
    expect(titles(wrapper)[3]).toMatch(/^Dumbbell Press .* 33 kg · 110% /)
    // Both exercises start at 100 %, so their first points sit at the same height.
    const heights = wrapper.findAll('circle').map((circle) => circle.attributes('cy'))
    expect(heights[0]).toBe(heights[2])
  })

  it('breaks the line on the kg scale too', () => {
    expect(chart('kg').findAll('path.series-line')).toHaveLength(2)
  })

  it('draws one line against the series first value with the flag off', () => {
    flag.on = false
    const wrapper = chart()
    expect(wrapper.findAll('path.series-line')).toHaveLength(1)
    expect(titles(wrapper)[0]).toMatch(/^Dumbbell Press · MC1 .* 100 kg · 333\.33% /)
  })

  it('names the latest exercise in the Loads legend', async () => {
    async function legend() {
      const data = loadSeries()
      data.series[0]!.display_name = 'Cable Press'
      vi.spyOn(executionApi, 'loadSeries').mockResolvedValue(data)
      const wrapper = mount(ExecutionLoadsView, {
        global: { plugins: [await routerAt('/execution/runs/14/loads')], provide: { [executionContextKey as symbol]: context() }, stubs: { LoadsChart: true } },
      })
      await flushPromises()
      return wrapper.get('.loads-series span').text()
    }
    expect(await legend()).toBe('Dumbbell Press')
    flag.on = false
    expect(await legend()).toBe('Cable Press')
  })

  function exposure(ordinal: number): ExerciseExposure {
    const exercise = ordinal < 3 ? bench : dumbbell
    const load = replacedLoads[ordinal - 1]!
    return {
      microcycle: { ordinal },
      session: { session_id: ordinal, status: 'completed' },
      prescription: { exercise, sets: [{ ordinal: 0, load_kg: load }] },
      performance: { execution_mode: 'as_prescribed', actual_exercise: null, sets: [{ ordinal: 0, status: 'performed', load_kg: load, repetitions: 6, divergence: {} }] },
    } as unknown as ExerciseExposure
  }

  function strip(currentExercise = dumbbell) {
    const trace = {
      trace: { current_plan: { exercise: currentExercise } },
      exposures: [1, 2, 3, 4].map(exposure),
      next: { target: { microcycle: { ordinal: 5 } } },
    } as unknown as ExerciseTraceResponse
    const draft = { loads: ['35'] } as unknown as InstanceType<typeof LoadPerSetStrip>['$props']['draft']
    return mount(LoadPerSetStrip, { props: { trace, draft } })
  }
  const moves = (wrapper: ReturnType<typeof strip>, path: string) => wrapper.get(path).attributes('d')?.match(/\bM\b/g)?.length

  it('breaks the per-set strip at the replacement and names the exercises', () => {
    const wrapper = strip()
    expect(moves(wrapper, '.prescribed-continuity')).toBe(2)
    expect(moves(wrapper, '.performed-continuity')).toBe(2)
    expect(wrapper.find('.next-continuity').exists()).toBe(true)
    expect(wrapper.get('header b').text()).toBe('Load per set · kg · Dumbbell Press')
    expect(wrapper.findAll('circle title')[0]!.text()).toMatch(/^Bench Press · MC1/)
    expect(wrapper.findAll('circle title')[3]!.text()).toMatch(/^Dumbbell Press · MC4/)
  })

  it('does not join the next load to a performance of the replaced exercise', () => {
    expect(strip({ ...bench, exercise_id: 9 }).find('.next-continuity').exists()).toBe(false)
  })

  it('leaves the per-set strip as before with the flag off', () => {
    flag.on = false
    const wrapper = strip({ ...bench, exercise_id: 9 })
    expect(moves(wrapper, '.performed-continuity')).toBe(1)
    expect(wrapper.find('.next-continuity').exists()).toBe(true)
    expect(wrapper.get('header b').text()).toBe('Load per set · kg')
    expect(wrapper.findAll('circle title')[0]!.text()).toMatch(/^MC1/)
  })

  const heights = (wrapper: Awaited<ReturnType<typeof openWorkoutTrace>>) =>
    wrapper.findAll('.sparkbars')[0]!.findAll('i').map((bar) => (bar.element as HTMLElement).style.height)

  it('summarises a workout-trace column by its latest exercise', async () => {
    const wrapper = await openWorkoutTrace()
    expect(executionApi.loadSeries).toHaveBeenCalledWith(14, 'top_set_load', undefined, { workout_trace_id: 2, include_draft: true })
    expect(wrapper.findAll('.column-delta').map((delta) => delta.text())).toEqual(['+10%'])
    // Each exercise's bars use their own scale (the column without a performance has no change).
    expect(heights(wrapper)).toEqual(['4px', '20px', '4px', '20px'])
    const bars = wrapper.findAll('.sparkbars')[0]!.findAll('i')
    expect(bars.map((bar) => bar.classes('segment-start'))).toEqual([false, false, true, false])
    expect(bars.map((bar) => bar.attributes('title'))).toEqual(['Bench Press', 'Bench Press', 'Dumbbell Press', 'Dumbbell Press'])
  })

  it('shows no change while the latest exercise has no load', async () => {
    const series = loadSeries([100, 110, null, null])
    series.series[0]!.delta_pct = null
    const wrapper = await openWorkoutTrace({ series })
    expect(wrapper.find('.column-delta').exists()).toBe(false)
  })

  it('keeps the matrix but drops the trends when the exercises cannot be read', async () => {
    const wrapper = await openWorkoutTrace({ series: new ApiError('boom', 500, null) })
    expect(wrapper.find('.workout-matrix').exists()).toBe(true)
    expect(wrapper.find('.sparkbars i').exists()).toBe(false)
    expect(wrapper.find('.column-delta').exists()).toBe(false)
  })

  it('shows the server summary, without a second read, with the flag off', async () => {
    flag.on = false
    const wrapper = await openWorkoutTrace()
    expect(executionApi.loadSeries).not.toHaveBeenCalled()
    expect(wrapper.get('.column-delta').text()).toBe('-67%')
    expect(wrapper.find('.segment-start').exists()).toBe(false)
    expect(heights(wrapper)[2]).toBe('4px')
    expect(heights(wrapper)[1]).toBe('20px')
  })

  it('asks the load series for one workout, drafts included', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await executionApi.loadSeries(14, 'top_set_load', undefined, { workout_trace_id: 2, include_draft: true })
    await executionApi.loadSeries(14, 'volume_load')
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/plan-runs/14/load-series?metric=top_set_load&workout_trace_id=2&include_draft=true')
    expect(String(fetchMock.mock.calls[1]?.[0])).toMatch(/\/load-series\?metric=volume_load$/)
    vi.unstubAllGlobals()
  })
})

const events = [event({}), event({ event_id: 2, event_type: 'observation', title: 'Observation', source: 'user', body: 'Felt good' })]

describe('run plan modified events (T-FE-EX-05)', () => {
  async function overviewView() {
    const overview = runOverview()
    overview.latest_events = events
    const wrapper = mount(ExecutionOverviewView, {
      global: { plugins: [await routerAt('/execution/runs/14')], provide: { [executionContextKey as symbol]: context(overview) } },
    })
    return wrapper.findAll('.exec-event-row')
  }

  it('labels the change and links it to the Run plan tab on the overview', async () => {
    const [change, note] = await overviewView()
    const link = change!.get('a')
    expect(link.text()).toBe('Run plan modified →')
    expect(link.attributes('href')).toBe('/execution/runs/14/plan')
    expect(note!.get('b').text()).toBe('Observation')
    expect(note!.find('a').exists()).toBe(false)
  })

  it('labels the change and links it to the Run plan tab in the timeline journal', async () => {
    const [change, note] = (await openTimeline()).findAll('.journal-event')
    expect(change!.get('b').text()).toBe('Run plan modified')
    expect(change!.get('.journal-event-link').text()).toBe('View run plan →')
    expect(change!.get('.journal-event-link').attributes('href')).toBe('/execution/runs/14/plan')
    expect(note!.find('a').exists()).toBe(false)
  })

  it('shows the server title and no link with the flag off', async () => {
    flag.on = false
    const [change] = await overviewView()
    expect(change!.get('b').text()).toBe('Server title')
    expect(change!.find('a').exists()).toBe(false)
    const [journal] = (await openTimeline()).findAll('.journal-event')
    expect(journal!.get('b').text()).toBe('Server title')
    expect(journal!.find('a').exists()).toBe(false)
  })
})

async function openTimeline(sessionStatus: SessionStatus = 'cancelled') {
  vi.spyOn(executionApi, 'timeline').mockResolvedValue({ as_of: '2026-11-22', day_columns: [], microcycles: [] })
  vi.spyOn(executionApi, 'calendar').mockResolvedValue({
    as_of: '2026-11-22', microcycle_bounds: [],
    sessions: [{ session_id: 7, scheduled_date: '2026-11-24', microcycle_ordinal: 5, day_ordinal: 1, workout_trace_id: 2, workout_name: 'Push A', status: sessionStatus, completion_mode: null } as CalendarSession],
  })
  vi.spyOn(executionApi, 'events').mockResolvedValue({ items: events, next_cursor: null })
  const wrapper = mount(ExecutionTimelineView, {
    global: { plugins: [await routerAt('/execution/runs/14/timeline?session=7')], provide: { [executionContextKey as symbol]: context() } },
  })
  await flushPromises()
  return wrapper
}

describe('un-cancelling a session of a removed workout (T-FE-EX-06)', () => {
  const serverMessage = 'This workout is no longer in the run plan, so its cancellation cannot be undone'

  async function restore(error: ApiError) {
    const wrapper = await openTimeline()
    const update = vi.spyOn(executionApi, 'updateSession').mockRejectedValue(error)
    await wrapper.findAll('.session-actions button').find((button) => button.text() === 'Restore to scheduled')!.trigger('click')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(14, 7, { status: 'scheduled', reason: null, log_event: false })
    return wrapper.get('.exec-inline-error').text()
  }

  const removed = () => new ApiError(serverMessage, 409, { error: { code: 'session_workout_removed', message: serverMessage, details: { session_id: 7 } } })

  it('explains the refusal inline', async () => {
    expect(await restore(removed())).toBe("This workout is no longer in the run plan, so its cancellation can't be undone.")
  })

  it('shows the message of any other refusal', async () => {
    expect(await restore(new ApiError('Session is locked', 409, { error: { code: 'session_locked', message: 'Session is locked' } }))).toBe('Session is locked')
  })

  it('shows the server message with the flag off', async () => {
    flag.on = false
    expect(await restore(removed())).toBe(serverMessage)
  })
})

describe('where the prescribed sets come from (prescription editor)', () => {
  const source = 'Set count, rep range and RIR come from plan revision r3.'

  function planNote(durationDays: number) {
    const next: NonNullable<ExerciseTraceResponse['next']> = {
      state: 'editable', blocked_reason: null,
      target: { session_id: 7, workout_trace_id: 2, scheduled_date: '2026-11-24', microcycle: { ordinal: 5, starts_on: '2026-11-23', ends_on: '2026-11-29', classification: 'normal', plan_revision_no: 3 }, session_status: 'scheduled' },
      basis: null, plan_sets: [{ ordinal: 0, role: 'working', rep_min: 5, rep_max: 7, target_rir: 1 }], plan_comment: null,
      defaults: { from_previous_prescription: [null], from_previous_performance: [null], from_seed_run: null },
      prescription: null, suggestion: null,
    }
    const trace = {
      trace: { exercise_trace_id: 41, display_name: 'Bench Press', workout_trace: { workout_trace_id: 2, workout_name: 'Push A' }, current_plan: { plan_revision_no: 3, load_step_kg: null } },
      exposures: [], next,
    } as unknown as ExerciseTraceResponse
    const wrapper = mount(PrescriptionEditor, {
      props: { trace, draft: useExecutionDraftsStore().initialize(41, next), saving: false, errorCode: null },
      global: { provide: { [executionContextKey as symbol]: context(runOverview({ microcycle_duration_days: durationDays })) } },
    })
    return wrapper.get('.editor-plan-owned').text()
  }

  beforeEach(() => setActivePinia(createPinia()))

  it('points to the run plan for future microcycles', () => {
    expect(planNote(8)).toBe(`${source} To change them for future microcycles, edit the run plan and apply the changes.`)
  })

  it('says weeks for a seven-day run', () => {
    expect(planNote(7)).toBe(`${source} To change them for future weeks, edit the run plan and apply the changes.`)
  })

  it.each([7, 8])('shows only the first sentence with the flag off (%i days)', (durationDays) => {
    flag.on = false
    expect(planNote(durationDays)).toBe(source)
  })
})

// --- Session clock on the timeline (T-FE-EX-07) ---------------------------------

const timedSession = {
  session_id: 7, scheduled_date: '2026-11-24', microcycle_ordinal: 5, day_ordinal: 1,
  workout_trace_id: 2, workout_name: 'Push A', status: 'completed', completion_mode: null,
  started_at: '2026-11-24T16:47:00Z', completed_at: '2026-11-24T18:10:00Z', start_mode: 'on_schedule',
} as CalendarSession

async function openTimedTimeline(session: CalendarSession = timedSession) {
  vi.spyOn(executionApi, 'timeline').mockResolvedValue({
    as_of: '2026-11-22',
    day_columns: [{ day_ordinal: 0, workout_trace_id: 2, workout_name: 'Push A' }],
    microcycles: [{
      ordinal: 5, starts_on: '2026-11-23', ends_on: '2026-11-29', classification: 'normal', plan_revision_no: 1,
      revision_changed_here: false, is_current: true, notes: null, version: '2026-11-22T10:00:00+00:00',
      days: [{ day_ordinal: 0, date: session.scheduled_date, session: { session_id: session.session_id, workout_name: session.workout_name, status: session.status, completion_mode: null } }],
      attendance: { microcycle_ordinal: 5, due: 1, completed: 1, missed: 0, cancelled: 0, in_progress: 0, ratio: 1 }, volume_load_kg: 1000, progress_marker: null, events: [],
    }],
  })
  vi.spyOn(executionApi, 'calendar').mockResolvedValue({ as_of: '2026-11-22', microcycle_bounds: [], sessions: [session] })
  vi.spyOn(executionApi, 'events').mockResolvedValue({ items: [], next_cursor: null })
  const wrapper = mount(ExecutionTimelineView, {
    global: { plugins: [await routerAt('/execution/runs/14/timeline?session=7')], provide: { [executionContextKey as symbol]: context() } },
  })
  await flushPromises()
  return wrapper
}

describe('session clock on the timeline (T-FE-EX-07)', () => {
  it('reports start, duration and end in the details panel', async () => {
    const clock = (await openTimedTimeline()).get('.session-clock')

    expect(clock.findAll('small').map((node) => node.text())).toEqual(['Started', 'Duration', 'Ended'])
    expect(clock.findAll('b')[1]!.text()).toBe('1h23min')
  })

  it('puts the duration on the grid card in place of the date', async () => {
    const card = (await openTimedTimeline()).get('.timeline-session-cell')

    expect(card.get('small').text()).toBe('1h23min')
  })

  it('keeps the date on a session that has no clock yet', async () => {
    const scheduled = { ...timedSession, status: 'scheduled', started_at: null, completed_at: null, start_mode: null } as CalendarSession
    const wrapper = await openTimedTimeline(scheduled)

    // A planned session has nothing to time, so the card keeps the only fact it has.
    expect(wrapper.get('.timeline-session-cell').get('small').text()).toContain('24')
    expect(wrapper.find('.session-clock').exists()).toBe(false)
  })

  it('says a session is still open when it has started but not finished', async () => {
    const open = { ...timedSession, status: 'in_progress', completed_at: null } as CalendarSession
    const clock = (await openTimedTimeline(open)).get('.session-clock')

    expect(clock.findAll('small').map((node) => node.text())).toEqual(['Started', 'Duration'])
    expect(clock.findAll('b')[1]!.text()).toBe('still open')
  })
})
