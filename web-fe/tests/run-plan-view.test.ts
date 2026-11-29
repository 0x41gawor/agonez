// T-FE-RP-01…07: the Run plan tab (`05` §2.1, §3, §6) inside the Execution layout, against the
// `04` fixtures.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { createMemoryHistory, RouterView } from 'vue-router'

import { atlasApi } from '@/api/atlas'
import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type { PlanRunOverview, RunPlanApplyResult, RunPlanState } from '@/api/execution-types'
import type { PlanRevisionArtifact } from '@/api/plan-types'
import PlanGlance from '@/components/plans/glance/PlanGlance.vue'
import { createAppRouter } from '@/router'
import { exercise, muscle } from './fixtures/plans'
import {
  alreadyAppliedResult,
  appliedRunPlanState,
  applyResult,
  convertedRunPlanState,
  discardedRunPlanState,
  dryRunApplyResult,
  endedRunPlanState,
  freshRunPlanState,
  planRevisionArtifact,
  runPlanApiError,
  runPlanState,
  sourceDeletedRunPlanState,
} from './fixtures/run-plan'

vi.mock('@/api/atlas', () => ({
  atlasApi: { exerciseCatalog: vi.fn(), muscles: vi.fn() },
}))

// The tab exists only with the UI flag on; the flag-off app is covered by run-plan-flag.test.ts.
vi.mock('@/features/execution/run-plan-flag', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/execution/run-plan-flag')>()),
  RUN_PLAN_UI_ENABLED: true,
}))

enableAutoUnmount(afterEach)

function overview(state: RunPlanState): PlanRunOverview {
  return {
    as_of: '2026-11-22',
    run: {
      plan_run_id: 14, name: 'Winter block', status: state.run_status,
      plan: { plan_id: 41, code: 'P041', name: 'PPL upper focus' },
      source_plan: state.source_plan,
      current_revision: { plan_revision_id: state.current_revision.plan_revision_id, revision_no: state.current_revision.revision_no },
      has_unapplied_changes: state.draft.has_unapplied_changes,
      starts_on: '2026-10-26', ends_on: '2026-12-20', microcycle_count: 8, microcycle_duration_days: 7,
    },
    analysis_readiness: { target_microcycle_ordinal: 5, workouts: [] },
  } as unknown as PlanRunOverview
}

/** The backend the tab talks to: each test sets `server.state` and may change it later. */
const server = { state: runPlanState(), revision: planRevisionArtifact() }

function stubReads() {
  return {
    overview: vi.spyOn(executionApi, 'overview').mockImplementation(async () => overview(server.state)),
    runs: vi.spyOn(executionApi, 'runs').mockResolvedValue({ as_of: '2026-11-22', items: [] }),
    state: vi.spyOn(executionApi, 'runPlan').mockImplementation(async () => structuredClone(server.state)),
    revision: vi.spyOn(executionApi, 'runPlanRevision').mockImplementation(async () => structuredClone(server.revision)),
  }
}

const Root = defineComponent({ render: () => h(RouterView) })

async function openTab(): Promise<VueWrapper> {
  const router = createAppRouter(createMemoryHistory(), true)
  await router.push('/execution/runs/14/plan')
  const wrapper = mount(Root, {
    global: { plugins: [router], stubs: { RunManagerDialog: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

/** A ramp-up set, two equal working sets, one without an effort target, then a rest day. */
function definitionWithRestDay(): PlanRevisionArtifact {
  const revision = planRevisionArtifact()
  const sets = revision.days[0]!.workout_unit!.exercise_slots[0]!.variants[0]!.sets
  const working = sets[0]!
  sets.splice(0, 1,
    { ...working, id: 81, ordinal: 0, role: 'rampup', reps: { min: 8, max: 10, semantics: 'undefined' } },
    { ...working, id: 82, ordinal: 1 },
    { ...working, id: 83, ordinal: 2 },
    { ...working, id: 84, ordinal: 3, rir: 'UNDEFINED', reps: { min: 8, max: 10, semantics: 'undefined' } },
  )
  revision.days.push({
    id: 32, ordinal: 1, weekday: 2, name: 'Recovery', description: null, icon: 'rest', workout_unit: null,
  })
  return revision
}

const find = (wrapper: VueWrapper, id: string) => wrapper.find(`[data-testid="${id}"]`)

describe('Run plan tab', () => {
  let reads: ReturnType<typeof stubReads>

  beforeEach(() => {
    // The router restores the scroll position after each navigation; jsdom has no scrolling.
    vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined)
    vi.mocked(atlasApi.exerciseCatalog).mockResolvedValue({ items: [exercise], total: 1 })
    vi.mocked(atlasApi.muscles).mockResolvedValue({
      items: [muscle], total: 1, page: 1, per_page: 100, facets: { body_part: {}, complex: {} },
    })
    server.state = runPlanState()
    server.revision = planRevisionArtifact()
    reads = stubReads()
  })
  afterEach(() => vi.restoreAllMocks())

  it('reads the state, then the definition of the current revision', async () => {
    await openTab()
    expect(reads.state).toHaveBeenCalledWith(14)
    expect(reads.revision).toHaveBeenCalledWith(14, 88)
  })

  it('shows a fresh run without the unapplied banner and names the source plan (T-FE-RP-01)', async () => {
    server.state = freshRunPlanState()
    const wrapper = await openTab()
    expect(wrapper.find('.run-plan-head h2').text()).toBe('PPL upper focus')
    expect(wrapper.find('.run-plan-head p').text()).toBe(
      'This run has its own copy of the plan. Changing it never affects "P015 · PPL upper focus" in My Plans, and other runs are not affected.',
    )
    expect(wrapper.find('.run-plan-applied').text()).toMatch(/^r1 · applied .*2026/)
    expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
    expect(wrapper.find('.run-plan-ended').exists()).toBe(false)
    expect(wrapper.find('a[href="/execution/runs/14/plan/edit"]').text()).toBe('Edit run plan')
  })

  it('shows unapplied changes with Review & apply and Discard (T-FE-RP-02)', async () => {
    const wrapper = await openTab()
    const banner = find(wrapper, 'run-plan-unapplied')
    expect(banner.text()).toContain('You have saved changes that are not applied to this run yet.')
    expect(find(wrapper, 'run-plan-review').text()).toBe('Review & apply…')
    expect(find(wrapper, 'run-plan-discard').text()).toBe('Discard')
    expect(find(wrapper, 'run-plan-discard').attributes('disabled')).toBeUndefined()
    expect(find(wrapper, 'run-plan-review').attributes('disabled')).toBeUndefined()
    // The promotion dialog is not built yet (T5.2).
    expect(find(wrapper, 'run-plan-promote').attributes('disabled')).toBeDefined()
  })

  it('says when the source plan has been deleted (T-FE-RP-03)', async () => {
    server.state = sourceDeletedRunPlanState()
    const wrapper = await openTab()
    expect(wrapper.find('.run-plan-head p').text()).toBe(
      'This run has its own copy of the plan. The plan it was copied from has been deleted.',
    )
    expect(wrapper.find('.run-plan-history').text())
      .toContain('Copied from a plan that has since been deleted, when the run was created')
  })

  it('hides Apply and Discard for an ended run and explains why (T-FE-RP-04)', async () => {
    server.state = endedRunPlanState()
    expect(server.state.draft.has_unapplied_changes).toBe(true)
    const wrapper = await openTab()
    expect(wrapper.find('.run-plan-ended').text()).toContain('This run has ended.')
    expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
    expect(find(wrapper, 'run-plan-review').exists()).toBe(false)
    expect(find(wrapper, 'run-plan-discard').exists()).toBe(false)
    expect(find(wrapper, 'run-plan-promote').exists()).toBe(true)
    expect(wrapper.find('a[href="/execution/runs/14/plan/edit"]').exists()).toBe(true)
  })

  it('renders days, rest days and set summaries of the current revision (T-FE-RP-05)', async () => {
    server.revision = definitionWithRestDay()
    const wrapper = await openTab()
    expect(wrapper.find('.run-plan-current > h3').text())
      .toBe('Current definition · 7 days · 5 workouts · 36 exercises · 112 sets')

    const days = wrapper.findAll('.glance-day')
    expect(days).toHaveLength(2)
    expect(days[0]!.text()).toContain('D1 · MON')
    expect(days[0]!.text()).toContain('Push A workout')
    expect(days[0]!.text()).toContain('Primary chest press')
    expect(days[0]!.text()).toContain('Barbell Bench Press')
    expect(days[0]!.find('.glance-rep-line').text()).toBe('+1 ramp · 2 × 5–7 @RIR2 / 1 × 8–10')
    expect(days[0]!.find('.glance-role-dot').attributes('aria-label')).toBe('Primary progressive')
    expect(days[1]!.classes()).toContain('rest')
    expect(days[1]!.text()).toContain('Rest day')
  })

  it('offers nothing that would edit the definition', async () => {
    server.revision = definitionWithRestDay()
    const wrapper = await openTab()
    const glance = wrapper.findComponent(PlanGlance)
    expect(glance.find('.glance-heading').exists()).toBe(false)
    // The one slot action left traces the slot name across days.
    expect(glance.findAll('.glance-slot-actions button').map((button) => button.classes()))
      .toEqual([['glance-trace']])
    expect(glance.find('button.glance-day-open').exists()).toBe(false)
    expect(glance.find('button.glance-slot-open').exists()).toBe(false)
    await glance.find('.glance-day-open').trigger('click')
    await glance.find('.glance-slot-open').trigger('click')
    // Second layout option: the recurrence matrix.
    await glance.findAll('.glance-segmented button')[1]!.trigger('click')
    expect(glance.find('button.matrix-occurrence').exists()).toBe(false)
    await glance.find('.matrix-occurrence').trigger('click')
    await glance.find('.glance-matrix-day').trigger('click')
    expect(glance.emitted('openEditor')).toBeUndefined()
  })

  it('lists the history newest first with notes and impact', async () => {
    const wrapper = await openTab()
    const entries = wrapper.findAll('.run-plan-history li')
    expect(entries).toHaveLength(2)
    expect(entries[0]!.text()).toContain('r3')
    expect(entries[0]!.text()).toContain('Pec deck removed from the gym')
    expect(entries[0]!.find('small').text()).toBe('21 sessions updated · 1 prescription discarded')
    expect(entries[1]!.text()).toContain('Copied from P015 · PPL upper focus when the run was created')
    expect(entries[1]!.find('small').exists()).toBe(false)
  })

  it('shows an applied change without a stored impact or note', async () => {
    server.state = convertedRunPlanState()
    const wrapper = await openTab()
    const newest = wrapper.findAll('.run-plan-history li')[0]!
    expect(newest.find('.run-plan-history-note').text()).toBe('—')
    expect(newest.find('small').exists()).toBe(false)
  })

  it('opens a historical revision in a drawer and closes it', async () => {
    const wrapper = await openTab()
    reads.revision.mockResolvedValueOnce({ ...definitionWithRestDay(), revision_id: 70, revision_no: 1 })
    const view = wrapper.find('button[aria-label="View revision r1"]')
    ;(view.element as HTMLButtonElement).focus()
    await view.trigger('click')
    await flushPromises()

    expect(reads.revision).toHaveBeenLastCalledWith(14, 70)
    const drawer = wrapper.find('[role="dialog"]')
    expect(drawer.find('h2').text()).toBe('Revision r1')
    expect(drawer.findAll('.glance-day')).toHaveLength(2)
    expect(document.activeElement).toBe(drawer.find('.exec-modal-close').element)
    // Two read-only glances may show one revision: their ids stay unique.
    const ids = wrapper.findAll('[id]').map((element) => element.attributes('id'))
    expect(new Set(ids).size).toBe(ids.length)

    await new DOMWrapper(document.body).trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(document.activeElement).toBe(view.element)
  })

  it('lets a failed revision read be retried in the drawer', async () => {
    const wrapper = await openTab()
    reads.revision.mockRejectedValueOnce(runPlanApiError('plan_revision_not_found'))
    await wrapper.find('button[aria-label="View revision r1"]').trigger('click')
    await flushPromises()
    const drawer = wrapper.find('[role="dialog"]')
    expect(drawer.find('[role="alert"]').text()).toContain('Plan revision 99 was not found')
    await drawer.find('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"] .glance-day').exists()).toBe(true)
    await wrapper.find('[role="dialog"] .exec-modal-close').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('shows a load error and retries', async () => {
    reads.state.mockRejectedValueOnce(runPlanApiError('plan_run_not_found'))
    const wrapper = await openTab()
    const alert = wrapper.find('.run-plan-page [role="alert"]')
    expect(alert.text()).toContain('The run plan could not be loaded')
    expect(alert.text()).toContain('Plan run 14 was not found')
    await alert.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.run-plan-head').exists()).toBe(true)
  })

  describe('discard (T-FE-RP-06)', () => {
    async function clickDiscard(wrapper: VueWrapper): Promise<void> {
      await find(wrapper, 'run-plan-discard').trigger('click')
      await flushPromises()
    }

    it('does nothing when the confirmation is declined', async () => {
      const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
      const discard = vi.spyOn(executionApi, 'discardRunPlan')
      const wrapper = await openTab()
      await clickDiscard(wrapper)
      expect(confirm).toHaveBeenCalledWith(expect.stringContaining('return the working copy to r3?'))
      expect(discard).not.toHaveBeenCalled()
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(true)
    })

    it('sends the lock version and reloads the tab and the run bar without remounting', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      const discard = vi.spyOn(executionApi, 'discardRunPlan').mockImplementation(async () => {
        server.state = discardedRunPlanState()
        return discardedRunPlanState()
      })
      const wrapper = await openTab()
      const tab = find(wrapper, 'run-plan-tab').element
      expect(wrapper.find('.tab-dot').exists()).toBe(true)
      await clickDiscard(wrapper)

      expect(discard).toHaveBeenCalledWith(14, { draft_lock_version: 7 })
      expect(reads.state).toHaveBeenCalledTimes(2)
      expect(reads.revision).toHaveBeenCalledTimes(2)
      expect(reads.overview).toHaveBeenCalledTimes(2)
      expect(find(wrapper, 'run-plan-tab').element).toBe(tab)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
      expect(wrapper.find('.tab-dot').exists()).toBe(false)
      expect(wrapper.find('.plan-inline-error').exists()).toBe(false)
    })

    it('on a version conflict reloads, says so and then sends the new lock version', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      const discard = vi.spyOn(executionApi, 'discardRunPlan').mockImplementation(async () => {
        server.state.draft.lock_version = 9
        throw runPlanApiError('draft_version_conflict')
      })
      const wrapper = await openTab()
      await clickDiscard(wrapper)
      expect(wrapper.find('.plan-inline-error').text()).toContain('changed in another window, so nothing was discarded')
      expect(reads.state).toHaveBeenCalledTimes(2)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(true)

      await clickDiscard(wrapper)
      expect(discard).toHaveBeenLastCalledWith(14, { draft_lock_version: 9 })
    })

    it.each([
      ['run_plan_unchanged', 'There were no unapplied changes left to discard.', freshRunPlanState],
      ['run_plan_not_modifiable', 'The run has ended, so nothing was discarded.', endedRunPlanState],
    ] as const)('on %s reloads and explains', async (code, message, after) => {
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      vi.spyOn(executionApi, 'discardRunPlan').mockImplementation(async () => {
        server.state = after()
        throw runPlanApiError(code)
      })
      const wrapper = await openTab()
      await clickDiscard(wrapper)
      expect(wrapper.find('.plan-inline-error').text()).toContain(message)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
      await wrapper.find('.plan-inline-error button').trigger('click')
      expect(wrapper.find('.plan-inline-error').exists()).toBe(false)
    })

    it('keeps the tab as it was on any other failure', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      vi.spyOn(executionApi, 'discardRunPlan').mockRejectedValue(new ApiError('Server unavailable', 500, null))
      const wrapper = await openTab()
      await clickDiscard(wrapper)
      expect(wrapper.find('.plan-inline-error').text()).toContain('Server unavailable')
      expect(reads.state).toHaveBeenCalledTimes(1)
      expect(find(wrapper, 'run-plan-discard').attributes('disabled')).toBeUndefined()
    })

    it('keeps the shown plan when the reload fails', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      vi.spyOn(executionApi, 'discardRunPlan').mockResolvedValue(discardedRunPlanState())
      const wrapper = await openTab()
      reads.state.mockRejectedValueOnce(new ApiError('Server unavailable', 500, null))
      await clickDiscard(wrapper)
      expect(wrapper.find('.plan-inline-error').text()).toContain('The latest run plan could not be loaded.')
      expect(wrapper.find('.run-plan-head').exists()).toBe(true)
    })
  })

  describe('Review & apply (T4.4 dialog)', () => {
    async function click(wrapper: VueWrapper, id: string): Promise<void> {
      await find(wrapper, id).trigger('click')
      await flushPromises()
    }

    /** The tab with the dialog open on the dry run, whatever `after` answers next. */
    async function openDialog(...after: Array<RunPlanApplyResult | Error>) {
      const apply = vi.spyOn(executionApi, 'applyRunPlan').mockResolvedValueOnce(dryRunApplyResult())
      for (const answer of after) {
        if (answer instanceof Error) apply.mockRejectedValueOnce(answer)
        else apply.mockResolvedValueOnce(answer)
      }
      const wrapper = await openTab()
      await click(wrapper, 'run-plan-review')
      return { wrapper, apply }
    }

    const dialog = (wrapper: VueWrapper) => wrapper.find('[role="dialog"]')

    it('dry runs with the shown versions, and cancelling changes nothing', async () => {
      const { wrapper, apply } = await openDialog()

      expect(apply).toHaveBeenCalledWith(
        14, { draft_lock_version: 7, expected_applied_revision_id: 88, dry_run: true }, expect.any(AbortSignal),
      )
      expect(dialog(wrapper).find('h2').text()).toBe('Apply changes to this run?')
      await click(wrapper, 'apply-cancel')

      expect(dialog(wrapper).exists()).toBe(false)
      expect(apply).toHaveBeenCalledTimes(1)
      expect(reads.state).toHaveBeenCalledTimes(1)
    })

    it('applies, reloads the tab and the run bar without remounting, and reports success', async () => {
      const { wrapper } = await openDialog(applyResult())
      const tab = find(wrapper, 'run-plan-tab').element
      server.state = appliedRunPlanState()

      await click(wrapper, 'apply-confirm')

      expect(dialog(wrapper).exists()).toBe(false)
      expect(find(wrapper, 'run-plan-tab').element).toBe(tab)
      expect(reads.revision).toHaveBeenLastCalledWith(14, 95)
      expect(reads.overview).toHaveBeenCalledTimes(2)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
      expect(wrapper.find('.tab-dot').exists()).toBe(false)
      const success = wrapper.find('.plan-inline-success')
      expect(success.find('span').text()).toBe('Applied as revision r4. 21 upcoming sessions now follow it.')
      await success.find('button').trigger('click')
      expect(wrapper.find('.plan-inline-success').exists()).toBe(false)
    })

    it('reports a replay without a session count', async () => {
      const { wrapper } = await openDialog(alreadyAppliedResult())
      server.state = appliedRunPlanState()
      await click(wrapper, 'apply-confirm')

      expect(wrapper.find('.plan-inline-success span').text()).toBe('Applied as revision r4.')
    })

    it('stays open through a reload, even one that leaves nothing unapplied', async () => {
      const { wrapper, apply } = await openDialog(runPlanApiError('run_plan_revision_conflict'))
      await click(wrapper, 'apply-confirm')
      const opened = dialog(wrapper).element
      const tab = find(wrapper, 'run-plan-tab').element
      server.state = appliedRunPlanState()
      apply.mockRejectedValueOnce(runPlanApiError('run_plan_unchanged'))

      await click(wrapper, 'apply-reload')

      expect(dialog(wrapper).element).toBe(opened)
      expect(find(wrapper, 'run-plan-tab').element).toBe(tab)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
      expect(apply).toHaveBeenLastCalledWith(
        14, { draft_lock_version: 8, expected_applied_revision_id: 95, dry_run: true }, expect.any(AbortSignal),
      )
      expect(dialog(wrapper).text()).toContain('Nothing to apply.')
      expect(reads.overview).toHaveBeenCalledTimes(2)
    })

    it('keeps the dialog and the shown plan when that reload fails', async () => {
      const { wrapper } = await openDialog(runPlanApiError('run_plan_revision_conflict'))
      await click(wrapper, 'apply-confirm')
      reads.state.mockRejectedValueOnce(new ApiError('Server unavailable', 500, null))

      await click(wrapper, 'apply-reload')

      expect(dialog(wrapper).text()).toContain('The changes could not be checked. Server unavailable')
      expect(find(wrapper, 'apply-reload').exists()).toBe(true)
      expect(wrapper.find('.run-plan-head').exists()).toBe(true)
    })

    it('shows a draft conflict and reloads', async () => {
      const { wrapper } = await openDialog(runPlanApiError('draft_version_conflict'))
      await click(wrapper, 'apply-confirm')

      expect(dialog(wrapper).exists()).toBe(false)
      expect(wrapper.find('.plan-inline-error').text()).toContain('The working copy changed in another window')
      expect(reads.state).toHaveBeenCalledTimes(2)
    })

    it.each([
      ['run_plan_unchanged', freshRunPlanState],
      ['run_plan_not_modifiable', endedRunPlanState],
    ] as const)('reloads once the %s message is closed', async (code, after) => {
      const { wrapper } = await openDialog(runPlanApiError(code))
      await click(wrapper, 'apply-confirm')
      expect(reads.state).toHaveBeenCalledTimes(1)
      server.state = after()

      await click(wrapper, 'apply-close')

      expect(dialog(wrapper).exists()).toBe(false)
      expect(reads.state).toHaveBeenCalledTimes(2)
      expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(false)
    })

    it('opens the editor for "Show in editor"', async () => {
      const { wrapper } = await openDialog(runPlanApiError('run_plan_not_executable'))
      await click(wrapper, 'apply-confirm')
      const router = wrapper.vm.$router
      const push = vi.spyOn(router, 'push').mockResolvedValue(undefined)

      await click(wrapper, 'apply-show-issues')

      expect(push).toHaveBeenCalledWith({ name: 'execution-run-plan-editor', params: { runId: 14 } })
      expect(dialog(wrapper).exists()).toBe(false)
    })
  })

  describe('tab dot (T-FE-RP-07)', () => {
    it('marks the Run plan tab while changes are unapplied', async () => {
      const wrapper = await openTab()
      const tab = wrapper.find('.execution-tabs a[href="/execution/runs/14/plan"]')
      expect(tab.attributes('aria-current')).toBe('page')
      expect(tab.find('.tab-dot').attributes('aria-label')).toBe('Unapplied changes')
      expect(wrapper.findAll('.execution-tabs a[aria-current="page"]')).toHaveLength(1)
    })

    it('shows no dot without unapplied changes', async () => {
      server.state = freshRunPlanState()
      const wrapper = await openTab()
      expect(wrapper.find('.execution-tabs a[href="/execution/runs/14/plan"]').exists()).toBe(true)
      expect(wrapper.find('.tab-dot').exists()).toBe(false)
    })
  })
})
