// T-FE-FLAG-01: the flag ships on since #12. With RUN_PLAN_UI_ENABLED = false (the kill switch,
// passed explicitly here) the app behaves exactly as before the run-plan feature (no run-plan
// routes, no Run plan tab, no `/plans/:id` redirect); with `true` the routes are registered and
// reachable. T4.2 (tab) and T4.3 (redirect) extend the `true` half.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { createMemoryHistory, RouterView } from 'vue-router'

import { atlasApi } from '@/api/atlas'
import { executionApi } from '@/api/execution'
import type { PlanRunOverview } from '@/api/execution-types'
import { plansApi } from '@/api/plans'
import { RUN_PLAN_UI_ENABLED, runPlanEditorRedirect } from '@/features/execution/run-plan-flag'
import router, { appRoutes, createAppRouter } from '@/router'
import ExecutionLayout from '@/views/execution/ExecutionLayout.vue'
import PlanCreatorView from '@/views/PlanCreatorView.vue'
import { exercise, muscle } from './fixtures/plans'
import { runPlanDraftArtifact, runPlanState } from './fixtures/run-plan'

vi.mock('@/api/plans', () => ({
  plansApi: { draft: vi.fn(), saveDraft: vi.fn(), analyzeDraft: vi.fn(), exportDraft: vi.fn(), progressionModels: vi.fn() },
}))

vi.mock('@/api/atlas', () => ({
  atlasApi: { exerciseCatalog: vi.fn(), muscles: vi.fn() },
}))

const runPlanRouteNames = ['execution-run-plan', 'execution-run-plan-editor']
const executionRouteNames = [
  'execution', 'execution-new-run', 'execution-overview', 'execution-analysis',
  'execution-workout-trace', 'execution-timeline', 'execution-loads',
]

function routeNames(routes = router.getRoutes()): Set<unknown> {
  return new Set(routes.map((route) => route.name))
}

function overview(): PlanRunOverview {
  return {
    as_of: '2026-11-22',
    run: {
      plan_run_id: 14, name: 'Winter block', status: 'active',
      plan: { plan_id: 41, code: 'P041', name: 'PPL upper focus' },
      source_plan: { plan_id: 15, code: 'P015', name: 'PPL upper focus' },
      current_revision: { plan_revision_id: 88, revision_no: 3 },
      has_unapplied_changes: true,
      starts_on: '2026-10-26', ends_on: '2026-12-20', microcycle_count: 8, microcycle_duration_days: 7,
    },
    analysis_readiness: { target_microcycle_ordinal: 5, workouts: [] },
  } as unknown as PlanRunOverview
}

function stubExecutionReads(): void {
  vi.spyOn(executionApi, 'overview').mockResolvedValue(overview())
  vi.spyOn(executionApi, 'runs').mockResolvedValue({ as_of: '2026-11-22', items: [] })
}

const Root = defineComponent({ components: { RouterView }, template: '<RouterView />' })

describe('RUN_PLAN_UI_ENABLED (T-FE-FLAG-01)', () => {
  // The router restores the scroll position after each navigation; jsdom has no scrolling.
  beforeEach(() => { vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined) })
  afterEach(() => vi.restoreAllMocks())

  it('ships switched on (#12): the app router has the run-plan routes', () => {
    expect(RUN_PLAN_UI_ENABLED).toBe(true)
    for (const name of runPlanRouteNames) expect(routeNames().has(name)).toBe(true)
    expect(appRoutes().map((route) => route.path)).toEqual(appRoutes(true).map((route) => route.path))
  })

  describe('off: the app as before', () => {
    it('registers no run-plan route and keeps every Execution route', () => {
      const names = routeNames(createAppRouter(createMemoryHistory(), false).getRoutes())
      for (const name of runPlanRouteNames) expect(names.has(name)).toBe(false)
      for (const name of executionRouteNames) expect(names.has(name)).toBe(true)
      const withoutRunPlan = [...routeNames()].filter((name) => !runPlanRouteNames.includes(name as string))
      expect(new Set(withoutRunPlan)).toEqual(names)
    })

    it('resolves the run-plan URLs to Not found and leaves the other run URLs alone', () => {
      const offRouter = createAppRouter(createMemoryHistory(), false)
      expect(offRouter.resolve('/execution/runs/14/plan').name).toBe('not-found')
      expect(offRouter.resolve('/execution/runs/14/plan/edit').name).toBe('not-found')
      expect(offRouter.resolve('/execution/runs/14').name).toBe('execution-overview')
      expect(offRouter.resolve('/execution/runs/14/loads').name).toBe('execution-loads')
      expect(offRouter.resolve('/plans/41').name).toBe('plan-editor')
    })

    it('renders the four Execution tabs and no Run plan tab', async () => {
      stubExecutionReads()
      const offRouter = createAppRouter(createMemoryHistory(), false)
      await offRouter.push('/execution/runs/14')
      const wrapper = mount(ExecutionLayout, {
        props: { runId: '14', runPlanUi: false },
        global: { plugins: [offRouter], stubs: { RouterView: true } },
      })
      await flushPromises()
      const tabs = wrapper.findAll('.execution-tabs a')
      expect(tabs.map((tab) => tab.attributes('href'))).toEqual([
        '/execution/runs/14',
        '/execution/runs/14/analysis',
        '/execution/runs/14/timeline',
        '/execution/runs/14/loads',
      ])
      expect(wrapper.find('a[href$="/plan"]').exists()).toBe(false)
    })

    it('opens a run plan in the library editor at /plans/:id without redirecting', async () => {
      vi.mocked(plansApi.draft).mockResolvedValue(runPlanDraftArtifact())
      vi.mocked(plansApi.progressionModels).mockResolvedValue({ items: [], total: 0 })
      vi.mocked(atlasApi.exerciseCatalog).mockResolvedValue({ items: [exercise], total: 1 })
      vi.mocked(atlasApi.muscles).mockResolvedValue({
        items: [muscle], total: 1, page: 1, per_page: 100, facets: { body_part: {}, complex: {} },
      })
      const offRouter = createAppRouter(createMemoryHistory(), false)
      await offRouter.push('/plans/41')
      const wrapper = mount(Root, { global: { plugins: [offRouter], stubs: { BodyViewer: true } } })
      await flushPromises()
      expect(wrapper.findComponent(PlanCreatorView).exists()).toBe(true)
      expect(plansApi.draft).toHaveBeenCalledWith(41)
      expect(offRouter.currentRoute.value.fullPath).toBe('/plans/41')
      expect(wrapper.find('h1').text()).toBe('PPL upper focus')
    })

    it('sends no plan to the run-plan editor', () => {
      expect(runPlanEditorRedirect({ scope: 'run', plan_run_id: 14 }, false)).toBeNull()
      expect(runPlanEditorRedirect({ scope: 'library', plan_run_id: null }, false)).toBeNull()
    })
  })

  describe('on: the run-plan routes', () => {
    let onRouter: ReturnType<typeof createAppRouter>

    beforeEach(() => {
      onRouter = createAppRouter(createMemoryHistory(), true)
    })

    it('registers both run-plan routes next to every existing route', () => {
      const names = routeNames(onRouter.getRoutes())
      for (const name of [...runPlanRouteNames, ...executionRouteNames, 'plan-editor', 'not-found']) {
        expect(names.has(name)).toBe(true)
      }
      const offNames = routeNames(createAppRouter(createMemoryHistory(), false).getRoutes())
      expect(names.size).toBe(offNames.size + runPlanRouteNames.length)
    })

    it('ranks the editor above the run layout and the tab inside it', () => {
      const editor = onRouter.resolve('/execution/runs/14/plan/edit')
      expect(editor.name).toBe('execution-run-plan-editor')
      expect(editor.params.runId).toBe('14')
      expect(editor.matched).toHaveLength(1)

      const tab = onRouter.resolve('/execution/runs/14/plan')
      expect(tab.name).toBe('execution-run-plan')
      expect(tab.matched.map((record) => record.path)).toEqual(['/execution/runs/:runId(\\d+)', '/execution/runs/:runId(\\d+)/plan'])

      expect(onRouter.resolve({ name: 'execution-run-plan', params: { runId: 14 } }).fullPath).toBe('/execution/runs/14/plan')
      expect(onRouter.resolve({ name: 'execution-run-plan-editor', params: { runId: 14 } }).fullPath).toBe('/execution/runs/14/plan/edit')
      expect(onRouter.resolve('/execution/runs/14').name).toBe('execution-overview')
      expect(onRouter.resolve('/execution/runs/14/analysis/workouts/5').name).toBe('execution-workout-trace')
      expect(onRouter.resolve('/execution/runs/new').name).toBe('execution-new-run')
      expect(onRouter.resolve('/execution/runs/14/plan/other').name).toBe('not-found')
    })

    it('navigates to the Run plan tab inside the Execution layout', async () => {
      stubExecutionReads()
      // The tab's own reads never settle here; run-plan-view.test.ts covers what it shows.
      vi.spyOn(executionApi, 'runPlan').mockReturnValue(new Promise(() => undefined))
      await onRouter.push('/execution/runs/14/plan')
      const wrapper = mount(Root, { global: { plugins: [onRouter], stubs: { RunManagerDialog: true } } })
      await flushPromises()
      expect(wrapper.find('.execution-tabs').exists()).toBe(true)
      expect(wrapper.find('[data-testid="run-plan-tab"]').exists()).toBe(true)
    })

    it('adds Run plan as the fifth Execution tab, current on its route', async () => {
      stubExecutionReads()
      await onRouter.push('/execution/runs/14/plan')
      const wrapper = mount(ExecutionLayout, {
        props: { runId: '14', runPlanUi: true },
        global: { plugins: [onRouter], stubs: { RouterView: true } },
      })
      await flushPromises()
      const tabs = wrapper.findAll('.execution-tabs a')
      expect(tabs.map((tab) => tab.attributes('href'))).toEqual([
        '/execution/runs/14',
        '/execution/runs/14/analysis',
        '/execution/runs/14/timeline',
        '/execution/runs/14/loads',
        '/execution/runs/14/plan',
      ])
      expect(tabs.filter((tab) => tab.attributes('aria-current') === 'page').map((tab) => tab.text()))
        .toEqual(['Run plan'])
    })

    it('sends run plans, and only run plans, to the run-plan editor', () => {
      expect(runPlanEditorRedirect({ scope: 'run', plan_run_id: 14 }, true))
        .toEqual({ name: 'execution-run-plan-editor', params: { runId: '14' } })
      expect(runPlanEditorRedirect({ scope: 'run', plan_run_id: 14 }))
        .toEqual({ name: 'execution-run-plan-editor', params: { runId: '14' } })
      expect(runPlanEditorRedirect({ scope: 'library', plan_run_id: null }, true)).toBeNull()
      expect(runPlanEditorRedirect({ scope: 'run', plan_run_id: null }, true)).toBeNull()
    })
  })

  describe('on: the run-plan editor (T4.3)', () => {
    beforeEach(() => {
      stubExecutionReads()
      vi.spyOn(executionApi, 'runPlan').mockResolvedValue(runPlanState())
      vi.mocked(plansApi.draft).mockResolvedValue(runPlanDraftArtifact())
      vi.mocked(plansApi.progressionModels).mockResolvedValue({ items: [], total: 0 })
      vi.mocked(atlasApi.exerciseCatalog).mockResolvedValue({ items: [exercise], total: 1 })
      vi.mocked(atlasApi.muscles).mockResolvedValue({
        items: [muscle], total: 1, page: 1, per_page: 100, facets: { body_part: {}, complex: {} },
      })
    })

    it.each([
      ['/execution/runs/14/plan/edit'],
      ['/plans/41'],
    ])('opens %s in PlanCreator in run context, without the Execution layout', async (path) => {
      const onRouter = createAppRouter(createMemoryHistory(), true)
      await onRouter.push(path)
      const wrapper = mount(Root, { global: { plugins: [onRouter], stubs: { BodyViewer: true } } })
      await flushPromises()
      await flushPromises()
      expect(onRouter.currentRoute.value.fullPath).toBe('/execution/runs/14/plan/edit')
      expect(wrapper.findComponent(PlanCreatorView).props('runContext')?.runId).toBe(14)
      expect(wrapper.find('[data-testid="run-plan-context"]').exists()).toBe(true)
      expect(wrapper.find('.execution-tabs').exists()).toBe(false)
      wrapper.unmount()
    })
  })
})
