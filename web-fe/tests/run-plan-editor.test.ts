// T-FE-ED-02…09: PlanCreator in run context (`05` §4, §6). T-FE-ED-01 (the library editor) is
// covered by the unchanged PlanCreator tests and by `plan-editor.test.ts`.
import { defineComponent, h, shallowRef } from 'vue'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView, type Router } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { atlasApi } from '@/api/atlas'
import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type { RunPlanIssue, RunPlanState } from '@/api/execution-types'
import type { PlanDraftArtifact, PlanDraftUpdate } from '@/api/plan-types'
import { plansApi } from '@/api/plans'
import { toPlanEditorState } from '@/features/plans/editor'
import {
  issueEditorTarget,
  mapServerIssues,
  type RunPlanApplyDialogBindings,
  type RunPlanEditorContext,
} from '@/features/plans/run-plan'
import { createAppRouter } from '@/router'
import PlanCreatorView from '@/views/PlanCreatorView.vue'
import { analysisResult } from './fixtures/analysis'
import { exercise, muscle, planArtifact } from './fixtures/plans'
import {
  alreadyAppliedResult,
  appliedRunPlanState,
  applyResult,
  dryRunApplyResult,
  endedRunPlanState,
  freshRunPlanState,
  runPlanApiError,
  runPlanDraftArtifact,
  runPlanState,
  sourceDeletedRunPlanState,
} from './fixtures/run-plan'

vi.mock('@/api/plans', () => ({
  plansApi: { draft: vi.fn(), saveDraft: vi.fn(), analyzeDraft: vi.fn(), exportDraft: vi.fn(), progressionModels: vi.fn() },
}))

vi.mock('@/api/atlas', () => ({
  atlasApi: { exerciseCatalog: vi.fn(), muscles: vi.fn() },
}))

const ApplyDialogStub = defineComponent({
  name: 'ApplyDialogStub',
  props: {
    state: { type: Object, required: true },
    refresh: { type: Function, required: true },
    draftLockVersion: { type: Number, required: true },
  },
  emits: ['applied', 'draftConflict', 'notModifiable', 'unchanged', 'showIssues', 'close'],
  template: '<div class="apply-dialog-stub" />',
})

const Root = defineComponent({ components: { RouterView }, template: '<RouterView />' })
const Blank = defineComponent({ template: '<div />' })

/** What the server answers to `PUT …/draft`: the saved draft with the next lock version. */
async function savedDraft(_planId: number, payload: PlanDraftUpdate): Promise<PlanDraftArtifact> {
  return {
    ...payload,
    image_url: null,
    scope: 'run',
    source_plan_id: null,
    plan_run_id: 14,
    lock_version: payload.lock_version + 1,
  }
}

function runList() {
  return {
    as_of: '2026-11-22',
    items: [{ plan_run_id: 14, name: 'Winter block' }, { plan_run_id: 15, name: 'Spring block' }],
  } as unknown as Awaited<ReturnType<typeof executionApi.runs>>
}

function withUnapplied(state: RunPlanState, value: boolean): RunPlanState {
  return { ...state, draft: { ...state.draft, has_unapplied_changes: value } }
}

/** PlanCreatorView in a run context of its own, with a stand-in plugged into the dialog slot. */
async function mountWithDialog(initial: RunPlanState = runPlanState()) {
  const state = shallowRef(initial)
  /** Each refresh takes the next state, if any, as the server's answer. */
  const answers: RunPlanState[] = []
  const refresh = vi.fn(async () => {
    const next = answers.shift()
    if (next) state.value = next
  })
  const context: RunPlanEditorContext = { runId: 14, runName: 'Winter block', state, refresh }
  const Host = defineComponent({
    setup: () => () => h(PlanCreatorView, { planId: '41', runContext: context }, {
      'apply-dialog': (bindings: RunPlanApplyDialogBindings) => h(ApplyDialogStub, { ...bindings }),
    }),
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/edit', component: Host },
      { path: '/runs/:runId/plan', name: 'execution-run-plan', component: Blank },
    ],
  })
  await router.push('/edit')
  const wrapper = mount(Root, {
    attachTo: document.body,
    global: { plugins: [router], stubs: { BodyViewer: true } },
  })
  await flushPromises()
  return { wrapper, router, context, state, refresh, answers }
}

/** The real route: RunPlanEditorView loading the state and rendering PlanCreatorView. */
async function mountEditorRoute(path = '/execution/runs/14/plan/edit') {
  const router: Router = createAppRouter(createMemoryHistory(), true)
  await router.push(path)
  const wrapper = mount(Root, { global: { plugins: [router], stubs: { BodyViewer: true } } })
  await flushPromises()
  return { wrapper, router }
}

const status = (wrapper: VueWrapper) => wrapper.get('.save-state').text()
const applyButton = (wrapper: VueWrapper) => wrapper.get('.apply-run-button')
const dialog = (wrapper: VueWrapper) => wrapper.findComponent(ApplyDialogStub)

/** The dialog reports an outcome, which `close` always follows. */
async function outcome(wrapper: VueWrapper, event: string, ...payload: unknown[]): Promise<void> {
  const { vm } = dialog(wrapper)
  vm.$emit(event, ...payload)
  vm.$emit('close')
  await flushPromises()
}
const rename = (wrapper: VueWrapper, name: string) => wrapper.get('.plan-name-input').setValue(name)

async function save(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('.save-button').trigger('click')
  await flushPromises()
}

async function apply(wrapper: VueWrapper): Promise<void> {
  await applyButton(wrapper).trigger('click')
  await flushPromises()
}

function pressSave(): void {
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, cancelable: true }))
}

enableAutoUnmount(afterEach)

beforeEach(() => {
  vi.mocked(plansApi.draft).mockReset().mockResolvedValue(runPlanDraftArtifact())
  vi.mocked(plansApi.saveDraft).mockReset().mockImplementation(savedDraft)
  vi.mocked(plansApi.progressionModels).mockResolvedValue({ items: [], total: 0 })
  vi.mocked(plansApi.analyzeDraft).mockResolvedValue(analysisResult())
  vi.mocked(atlasApi.exerciseCatalog).mockResolvedValue({ items: [exercise], total: 1 })
  vi.mocked(atlasApi.muscles).mockResolvedValue({
    items: [muscle], total: 1, page: 1, per_page: 100, facets: { body_part: {}, complex: {} },
  })
  vi.spyOn(executionApi, 'runPlan').mockResolvedValue(runPlanState())
  vi.spyOn(executionApi, 'runs').mockResolvedValue(runList())
  // jsdom has no scrolling and no media queries.
  vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined)
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  Element.prototype.scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
  document.body.innerHTML = ''
})

describe('run-plan editor route (T-FE-ED-02)', () => {
  it('edits the run plan, with the back link and eyebrow pointing to the run', async () => {
    const { wrapper } = await mountEditorRoute()

    expect(executionApi.runPlan).toHaveBeenCalledWith(14)
    expect(plansApi.draft).toHaveBeenCalledWith(41)
    expect(wrapper.get('.plan-back').attributes('href')).toBe('/execution/runs/14/plan')
    expect(wrapper.get('.plan-back').attributes('aria-label')).toBe('Run plan')
    expect(wrapper.get('.plan-title-cluster .eyebrow').text()).toBe('Run plan · Winter block')
    expect(wrapper.get('h1').text()).toBe('PPL upper focus')
    expect(wrapper.find('.execution-tabs').exists()).toBe(false)
    expect(wrapper.findAll('.plan-tabs button').map((tab) => tab.text())).toEqual(['PLAN', 'ANALYSIS', 'MODULATION Later'])
    expect(wrapper.get('.export-plan-button').text()).toBe('Export JSON')
  })

  it('shows a loading error and loads again on retry', async () => {
    vi.mocked(executionApi.runPlan).mockRejectedValueOnce(runPlanApiError('plan_run_not_found'))
    const { wrapper } = await mountEditorRoute()

    expect(wrapper.text()).toContain('The run plan could not be loaded')
    expect(wrapper.text()).toContain('Plan run 14 was not found')
    expect(wrapper.find('.plan-creator-page').exists()).toBe(false)
    expect(plansApi.draft).not.toHaveBeenCalled()

    await wrapper.get('.inline-state button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.plan-creator-page').exists()).toBe(true)
  })

  it('re-fetches the state after a save', async () => {
    vi.mocked(executionApi.runPlan)
      .mockResolvedValueOnce(freshRunPlanState())
      .mockResolvedValue(withUnapplied(freshRunPlanState(), true))
    const { wrapper } = await mountEditorRoute()
    expect(status(wrapper)).toBe('Up to date')

    await rename(wrapper, 'Edited')
    await save(wrapper)

    expect(executionApi.runPlan).toHaveBeenCalledTimes(2)
    expect(status(wrapper)).toBe('Saved · not applied')
  })

  it('lets an overtaken state request settle with the newest one', async () => {
    const { wrapper } = await mountEditorRoute()
    const context = wrapper.findComponent(PlanCreatorView).props('runContext')!
    const answers: Array<(state: RunPlanState) => void> = []
    vi.mocked(executionApi.runPlan).mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    const settled = vi.fn()

    void context.refresh().then(settled)
    void context.refresh()
    answers[0]!(endedRunPlanState())
    await flushPromises()
    expect(settled).not.toHaveBeenCalled()
    expect(context.state.value.run_status).toBe('active')

    answers[1]!(freshRunPlanState())
    await flushPromises()
    expect(settled).toHaveBeenCalledOnce()
    expect(context.state.value.current_revision.revision_no).toBe(1)
  })

  it('asks before another run replaces unsaved edits, and confirms leaving', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const { wrapper, router } = await mountEditorRoute()
    await rename(wrapper, 'Edited')

    await router.push('/execution/runs/15/plan/edit')
    await router.push('/plans')
    await flushPromises()
    expect(confirm).toHaveBeenCalledTimes(2)
    expect(router.currentRoute.value.fullPath).toBe('/execution/runs/14/plan/edit')
    expect(wrapper.get('.plan-name-input').element).toHaveProperty('value', 'Edited')

    confirm.mockReturnValue(true)
    await router.push('/execution/runs/15/plan/edit')
    await flushPromises()
    expect(executionApi.runPlan).toHaveBeenLastCalledWith(15)
    expect(wrapper.get('.plan-title-cluster .eyebrow').text()).toBe('Run plan · Spring block')
  })

  it('opens the Apply dialog from the editor', async () => {
    vi.spyOn(executionApi, 'applyRunPlan').mockResolvedValue(dryRunApplyResult())
    const { wrapper } = await mountEditorRoute()

    await apply(wrapper)
    expect(wrapper.findComponent({ name: 'RunPlanApplyDialog' }).exists()).toBe(true)
  })
})

describe('the Apply dialog in the editor (T4.4)', () => {
  const click = async (wrapper: VueWrapper, id: string) => {
    await wrapper.get(`[data-testid="apply-${id}"]`).trigger('click')
    await flushPromises()
  }

  it('applies the saved working copy, reloads it and reports success', async () => {
    const applyRunPlan = vi.spyOn(executionApi, 'applyRunPlan')
      .mockResolvedValueOnce(dryRunApplyResult())
      .mockResolvedValueOnce(applyResult())
    const { wrapper } = await mountEditorRoute()
    await rename(wrapper, 'Edited')

    await apply(wrapper)
    // The draft was saved first: the dialog works on the lock version that save returned.
    const versions = { draft_lock_version: 8, expected_applied_revision_id: 88 }
    expect(applyRunPlan).toHaveBeenLastCalledWith(14, { ...versions, dry_run: true }, expect.any(AbortSignal))

    await click(wrapper, 'confirm')

    expect(applyRunPlan).toHaveBeenLastCalledWith(14, { ...versions, dry_run: false })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(plansApi.draft).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.plan-inline-success span').text())
      .toBe('Applied as revision r4. 21 upcoming sessions now follow it.')
  })

  it('stays open while it reloads after another Apply, then reports the stale working copy', async () => {
    const applyRunPlan = vi.spyOn(executionApi, 'applyRunPlan')
      .mockRejectedValueOnce(runPlanApiError('run_plan_revision_conflict'))
      .mockRejectedValueOnce(runPlanApiError('draft_version_conflict'))
    const { wrapper } = await mountEditorRoute()
    await apply(wrapper)
    const opened = wrapper.get('[role="dialog"]').element

    let answer!: (state: RunPlanState) => void
    vi.mocked(executionApi.runPlan).mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }))
    await click(wrapper, 'reload')
    expect(wrapper.get('[role="dialog"]').element).toBe(opened)

    answer(appliedRunPlanState())
    await flushPromises()

    // The new revision is reviewed with the editor's own lock version, which the Apply outdated.
    expect(applyRunPlan).toHaveBeenLastCalledWith(
      14, { draft_lock_version: 7, expected_applied_revision_id: 95, dry_run: true }, expect.any(AbortSignal),
    )
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.find('.conflict-banner').exists()).toBe(true)
  })

  it('shows the server issues in the editor', async () => {
    vi.spyOn(executionApi, 'applyRunPlan').mockRejectedValue(runPlanApiError('run_plan_not_executable'))
    const { wrapper } = await mountEditorRoute()
    await apply(wrapper)

    await click(wrapper, 'show-issues')

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    // The fixture draft has no such slot, so the issue lands on the days (`mapServerIssues`).
    expect(wrapper.get('.plan-creator-content').text()).toContain('Day 2, slot 1 has no exercise.')
  })
})

describe('locked day structure (T-FE-ED-03)', () => {
  it('has no add, duplicate or remove day controls and explains why', async () => {
    const { wrapper } = await mountWithDialog()

    const buttons = wrapper.findAll('button').map((button) => button.text())
    expect(buttons).not.toContain('+ Add training day')
    expect(buttons).not.toContain('Add training day')
    expect(wrapper.findAll('.day-header .ordered-actions button').map((button) => button.text())).toEqual(['↑', '↓'])
    expect(wrapper.get('.day-count-locked').text()).toBe(
      'A running plan keeps its 1-day microcycle. You can reorder days, turn rest days into training days and back, and edit everything inside a day.',
    )
  })

  it('turns a training day into a rest day and back', async () => {
    const { wrapper } = await mountWithDialog()
    await wrapper.get('.day-toggle').trigger('click')

    await wrapper.get('.workout-header button').trigger('click')
    expect(wrapper.find('.workout-editor').exists()).toBe(false)

    await wrapper.get('.rest-day-state button').trigger('click')
    expect(wrapper.find('.workout-editor').exists()).toBe(true)
  })

  it('offers no first day on an empty plan', async () => {
    vi.mocked(plansApi.draft).mockResolvedValue({ ...runPlanDraftArtifact(), days: [] })
    const { wrapper } = await mountWithDialog()

    expect(wrapper.find('.new-plan-empty').exists()).toBe(true)
    expect(wrapper.find('.new-plan-empty button').exists()).toBe(false)
  })
})

describe('saving the draft (T-FE-ED-04)', () => {
  it('labels the button "Save draft" and saves with it', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    expect(wrapper.get('.save-button').text()).toContain('Save draft')
    expect(wrapper.get('.save-button').text()).not.toContain('Save plan')

    await rename(wrapper, 'Edited')
    await save(wrapper)

    expect(plansApi.saveDraft).toHaveBeenCalledWith(41, expect.objectContaining({ name: 'Edited', lock_version: 7 }))
    expect(refresh).toHaveBeenCalledOnce()
  })

  it('saves with Ctrl+S', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    await rename(wrapper, 'Edited')

    pressSave()
    await flushPromises()

    expect(plansApi.saveDraft).toHaveBeenCalledOnce()
    expect(refresh).toHaveBeenCalledOnce()
  })
})

describe('what is live and what waits for Apply (T-FE-ED-05)', () => {
  it('says "Saved · not applied" for a clean working copy with unapplied changes', async () => {
    const { wrapper } = await mountWithDialog()
    expect(status(wrapper)).toBe('Saved · not applied')

    await rename(wrapper, 'Edited')
    expect(status(wrapper)).toBe('Unsaved changes')
  })

  it('says plain "Saved" after an identity-only save', async () => {
    const { wrapper } = await mountWithDialog(freshRunPlanState())
    expect(status(wrapper)).toBe('Up to date')

    // The server does not count name or accent as unapplied (`04` §1.1).
    await rename(wrapper, 'New name')
    await wrapper.get('.accent-trigger').trigger('click')
    await wrapper.get('.accent-swatch[data-accent="rose"]').trigger('click')
    await save(wrapper)

    expect(status(wrapper)).toBe('Saved')
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('explains in the banner and under the identity heading what updates immediately', async () => {
    const { wrapper } = await mountWithDialog()
    const banner = wrapper.get('[data-testid="run-plan-context"]').text()

    expect(banner).toContain("You are editing this run's own plan.")
    expect(banner).toContain('reach the run only when you apply them')
    expect(banner).toContain('the name, description, colour and cover update as soon as you save')
    expect(banner).toContain('P015 · PPL upper focus in My Plans is not affected.')
    expect(banner).toContain('r3 applied · draft r4')
    expect(wrapper.find('[data-testid="run-plan-context"] button').exists()).toBe(false)
    expect(wrapper.get('.plan-overview-heading').text()).toContain('Updates immediately — no Apply needed.')
  })

  it('names no source plan once it has been deleted', async () => {
    const { wrapper } = await mountWithDialog(sourceDeletedRunPlanState())
    const banner = wrapper.get('[data-testid="run-plan-context"]').text()

    expect(banner).toContain('The plan it was copied from has been deleted.')
    expect(banner).not.toContain('P015')
  })

  it('keeps saving but hides Apply for an ended run (`05` §6)', async () => {
    const { wrapper } = await mountWithDialog(endedRunPlanState())

    expect(wrapper.get('[data-testid="run-plan-context"]').text()).toContain(
      'This run has ended. Changes here are only useful for Save as new plan.',
    )
    expect(wrapper.find('.apply-run-button').exists()).toBe(false)
    expect(wrapper.get('.save-button').classes()).toContain('primary')

    await rename(wrapper, 'Edited')
    await save(wrapper)
    expect(plansApi.saveDraft).toHaveBeenCalledOnce()
  })
})

describe('"Apply to run…" (T-FE-ED-06)', () => {
  it('is the only primary action while the run can change', async () => {
    const { wrapper } = await mountWithDialog()

    expect(applyButton(wrapper).text()).toBe('Apply to run…')
    expect(applyButton(wrapper).classes()).toContain('primary')
    expect(wrapper.get('.save-button').classes()).not.toContain('primary')
  })

  it('is disabled with nothing to apply and enabled by an edit', async () => {
    const { wrapper } = await mountWithDialog(freshRunPlanState())
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()

    await rename(wrapper, 'Edited')
    expect(applyButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('opens the dialog on a clean unapplied draft without saving', async () => {
    const { wrapper, state, refresh } = await mountWithDialog()

    await apply(wrapper)

    expect(plansApi.saveDraft).not.toHaveBeenCalled()
    expect(refresh).toHaveBeenCalledOnce()
    expect(dialog(wrapper).props('draftLockVersion')).toBe(7)
    expect(dialog(wrapper).props('state')).toStrictEqual(state.value)
  })

  it('hands the dialog every state its reload brings', async () => {
    const { wrapper, answers } = await mountWithDialog()
    await apply(wrapper)
    answers.push(applyResult().state)

    await (dialog(wrapper).props('refresh') as () => Promise<void>)()
    await flushPromises()

    expect(dialog(wrapper).props('state')).toMatchObject({ current_revision: { revision_no: 4 } })
  })

  it('lets the dialog learn that a reload failed', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    await apply(wrapper)
    refresh.mockRejectedValueOnce(new Error('Network down'))

    await expect((dialog(wrapper).props('refresh') as () => Promise<void>)()).rejects.toThrow('Network down')
  })

  it('saves a dirty draft first and opens the dialog only when saved, on the new version', async () => {
    let finishSave = (): void => undefined
    vi.mocked(plansApi.saveDraft).mockImplementation((planId, payload) => new Promise((resolve) => {
      finishSave = () => resolve(savedDraft(planId, payload))
    }))
    const { wrapper, refresh } = await mountWithDialog()
    await rename(wrapper, 'Edited')

    await apply(wrapper)
    expect(plansApi.saveDraft).toHaveBeenCalledOnce()
    expect(dialog(wrapper).exists()).toBe(false)
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()

    finishSave()
    await flushPromises()
    expect(refresh).toHaveBeenCalledOnce()
    expect(dialog(wrapper).props('draftLockVersion')).toBe(8)
  })

  it.each([
    ['a server error', new ApiError('Database unavailable', 500, {})],
    ['a conflict', new ApiError('Draft changed', 409, { detail: 'Draft changed' })],
  ])('aborts when the save fails with %s', async (_name, failure) => {
    vi.mocked(plansApi.saveDraft).mockRejectedValue(failure)
    const { wrapper } = await mountWithDialog()
    await rename(wrapper, 'Edited')

    await apply(wrapper)

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  })

  it('aborts, without a request, when the draft does not validate', async () => {
    const { wrapper } = await mountWithDialog()
    await rename(wrapper, '')

    await apply(wrapper)

    expect(plansApi.saveDraft).not.toHaveBeenCalled()
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it('does not open the dialog when the run turns out to have ended', async () => {
    const { wrapper, answers } = await mountWithDialog()
    answers.push(endedRunPlanState())
    await rename(wrapper, 'Edited')

    await apply(wrapper)

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.apply-run-button').exists()).toBe(false)
  })

  it('ignores Ctrl+S while the dialog holds the saved version', async () => {
    const { wrapper } = await mountWithDialog()
    await apply(wrapper)

    pressSave()
    await flushPromises()

    expect(plansApi.saveDraft).not.toHaveBeenCalled()
  })

  it('just closes on cancel', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    await apply(wrapper)

    dialog(wrapper).vm.$emit('close')
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(refresh).toHaveBeenCalledOnce()
  })

  it.each([
    ['notModifiable', endedRunPlanState, false],
    ['unchanged', freshRunPlanState, true],
  ])('re-fetches the state after "%s"', async (event, next, applyShown) => {
    const { wrapper, refresh, answers } = await mountWithDialog()
    await apply(wrapper)
    answers.push(next())

    await outcome(wrapper, event, 'completed')

    expect(dialog(wrapper).exists()).toBe(false)
    expect(refresh).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.apply-run-button').exists()).toBe(applyShown)
    expect(status(wrapper)).toBe(event === 'unchanged' ? 'Up to date' : 'Saved · not applied')
  })

  it('does not open the dialog on a state it could not re-fetch, and tries again', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    refresh.mockRejectedValueOnce(new Error('Network down'))

    await apply(wrapper)
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.get('.plan-inline-error').text()).toContain('Network down')

    await apply(wrapper)
    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('.plan-inline-error').exists()).toBe(false)
  })

  it('reports a state that cannot be re-fetched, keeps Apply available and retries', async () => {
    const { wrapper, refresh } = await mountWithDialog(freshRunPlanState())
    refresh.mockRejectedValueOnce(new Error('Network down'))
    await rename(wrapper, 'Edited')
    await save(wrapper)

    expect(wrapper.get('.plan-inline-error').text()).toContain("The run's plan state could not be refreshed: Network down")
    expect(status(wrapper)).toBe('Saved')
    expect(applyButton(wrapper).attributes('disabled')).toBeUndefined()

    await wrapper.get('.plan-inline-error button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.plan-inline-error').exists()).toBe(false)
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()
  })
})

describe('a stale editor (`04` §3 rule 1)', () => {
  it('offers to reload after the Plans 409 that follows an Apply elsewhere', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.mocked(plansApi.saveDraft).mockRejectedValue(new ApiError('Draft changed', 409, { detail: 'Draft changed' }))
    const { wrapper, refresh } = await mountWithDialog()
    await rename(wrapper, 'Edited')

    await save(wrapper)

    expect(wrapper.get('.conflict-banner').text()).toContain('A newer draft exists on the server.')
    expect(wrapper.get('.plan-name-input').element).toHaveProperty('value', 'Edited')
    expect(status(wrapper)).toBe('Conflict')
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()
    expect(refresh).toHaveBeenCalledOnce()

    vi.mocked(plansApi.draft).mockResolvedValue({ ...runPlanDraftArtifact(), revision_no: 5, lock_version: 8 })
    await wrapper.get('.conflict-banner button').trigger('click')
    await flushPromises()

    expect(confirm).toHaveBeenCalledOnce()
    expect(plansApi.draft).toHaveBeenCalledTimes(2)
    expect(refresh).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.conflict-banner').exists()).toBe(false)
    expect(wrapper.get('.plan-overview .revision-chip').text()).toContain('v8')
  })

  it('shows the same banner when the dialog meets a newer draft', async () => {
    const { wrapper, refresh } = await mountWithDialog()
    await apply(wrapper)

    await outcome(wrapper, 'draftConflict', 'The working copy changed in another window')

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.conflict-banner').exists()).toBe(true)
    // Once before the dialog opened, once for the conflict.
    expect(refresh).toHaveBeenCalledTimes(2)
  })
})

describe('server validation issues (T-FE-ED-07)', () => {
  /** Three days: training, rest, training with a second exercise that has no choice yet. */
  function draft() {
    const artifact = planArtifact()
    const first = artifact.days[0]!
    const slot = first.workout_unit!.exercise_slots[0]!
    artifact.days = [
      first,
      { ...first, id: 32, ordinal: 1, name: 'Rest', workout_unit: null },
      {
        ...first,
        id: 33,
        ordinal: 2,
        name: 'Push B',
        workout_unit: {
          ...first.workout_unit!,
          id: 43,
          exercise_slots: [
            { ...slot, id: 53, ordinal: 0, variants: [{ ...slot.variants[0]!, id: 63, sets: [] }] },
            { ...slot, id: 54, ordinal: 1, variants: [] },
          ],
        },
      },
    ]
    return artifact
  }

  function issue(code: RunPlanIssue['code'], path: string, message: string = code): RunPlanIssue {
    return { code, path, day_ordinal: null, slot_ordinal: null, message }
  }

  it('maps ordinal paths to the client-key paths the editor highlights', () => {
    const state = toPlanEditorState(draft())

    expect(mapServerIssues(state, [
      issue('day_count_changed', 'days'),
      issue('workout_without_exercises', 'days.2.workout_unit'),
      issue('slot_without_exercise', 'days.2.workout_unit.exercise_slots.1'),
      issue('exercise_without_sets', 'days.2.workout_unit.exercise_slots.0'),
      issue('duplicate_lineage', 'days.0.workout_unit.exercise_slots.0'),
    ])).toEqual([
      { path: 'days', message: 'day_count_changed' },
      { path: 'days.day-33.workout', message: 'workout_without_exercises' },
      { path: 'days.day-33.slots.slot-54.variants', message: 'slot_without_exercise' },
      { path: 'days.day-33.slots.slot-53.variants.variant-63', message: 'exercise_without_sets' },
      { path: 'days.day-31.slots.slot-51.variants', message: 'duplicate_lineage' },
    ])
  })

  it('follows the stored ordinals, not array positions', () => {
    const artifact = draft()
    artifact.days[2]!.ordinal = 6

    expect(mapServerIssues(toPlanEditorState(artifact), [issue('workout_without_exercises', 'days.6.workout_unit')]))
      .toEqual([{ path: 'days.day-33.workout', message: 'workout_without_exercises' }])
  })

  it('keeps an issue it cannot place visible', () => {
    const state = toPlanEditorState(draft())

    expect(mapServerIssues(state, [
      issue('slot_without_exercise', 'days.9.workout_unit.exercise_slots.0'),
      issue('workout_without_exercises', 'days.1.workout_unit'),
      issue('slot_without_exercise', 'days.0.workout_unit.exercise_slots.9'),
      issue('no_workouts', 'something.new'),
    ]).map((item) => item.path)).toEqual(['days', 'days', 'days.day-31.workout', 'days'])
  })

  it('names the day and slot to open for a mapped path', () => {
    const state = toPlanEditorState(draft())

    expect(issueEditorTarget(state, 'days')).toBeNull()
    expect(issueEditorTarget(state, 'days.day-33.workout'))
      .toEqual({ dayKey: 'day-33', dayId: 33, workoutKey: 'workout-43', workoutId: 43 })
    expect(issueEditorTarget(state, 'days.day-33.slots.slot-54.variants'))
      .toMatchObject({ dayKey: 'day-33', slotKey: 'slot-54' })
  })

  async function showIssues(issues: RunPlanIssue[]) {
    vi.mocked(plansApi.draft).mockResolvedValue({ ...draft(), id: 41, scope: 'run', plan_run_id: 14 })
    const mounted = await mountWithDialog()
    await mounted.wrapper.findAll('.plan-tabs button')[1]!.trigger('click')
    await apply(mounted.wrapper)

    await outcome(mounted.wrapper, 'showIssues', issues)
    await new Promise((resolve) => requestAnimationFrame(resolve))
    return mounted
  }

  it('closes the dialog, opens the first issue on the Plan tab and highlights the fields', async () => {
    const { wrapper } = await showIssues([
      issue('slot_without_exercise', 'days.2.workout_unit.exercise_slots.1', 'Choose the exercise to perform.'),
    ])

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.findAll('.plan-tabs button')[0]!.attributes('aria-current')).toBe('page')
    const target = wrapper.get('[data-editor-slot-key="slot-54"]')
    expect(target.get('.field-error').text()).toBe('Choose the exercise to perform.')
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
  })

  it('highlights a missing set under its exercise', async () => {
    const { wrapper } = await showIssues([
      issue('exercise_without_sets', 'days.2.workout_unit.exercise_slots.0', 'The exercise has no sets.'),
    ])

    expect(wrapper.get('[data-editor-slot-key="slot-53"] .variant-editor .field-error').text())
      .toBe('The exercise has no sets.')
  })

  it('highlights an empty workout', async () => {
    const { wrapper } = await showIssues([
      issue('workout_without_exercises', 'days.2.workout_unit', 'The workout has no exercises.'),
    ])

    expect(wrapper.get('[data-editor-day-key="day-33"] .workout-editor > .field-error').text())
      .toBe('The workout has no exercises.')
  })

  it('shows plan-wide issues above the days and scrolls there', async () => {
    const { wrapper } = await showIssues([issue('day_count_changed', 'days', 'The run needs exactly 7 days.')])

    expect(wrapper.get('.days-heading .field-error').text()).toBe('The run needs exactly 7 days.')
    expect(vi.mocked(Element.prototype.scrollIntoView).mock.contexts).toContain(wrapper.get('#plan-days').element)
  })
})

describe('after Apply (T-FE-ED-08)', () => {
  async function applied(result = applyResult()) {
    const mounted = await mountWithDialog()
    await apply(mounted.wrapper)
    vi.mocked(plansApi.draft).mockResolvedValue({ ...runPlanDraftArtifact(), revision_no: 5, lock_version: 8 })
    mounted.answers.push(result.state)

    await outcome(mounted.wrapper, 'applied', result)
    return mounted
  }

  it('reloads the renumbered draft, re-fetches the state and reports success', async () => {
    const { wrapper, refresh } = await applied()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(plansApi.draft).toHaveBeenCalledTimes(2)
    // Once before the dialog opened, once after the Apply.
    expect(refresh).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.plan-overview .revision-chip').text()).toContain('v8')
    expect(wrapper.get('[data-testid="run-plan-context"]').text()).toContain('r4 applied · draft r5')
    expect(applyButton(wrapper).attributes('disabled')).toBeDefined()
    const success = wrapper.get('.plan-inline-success')
    expect(success.text()).toContain('Applied as revision r4. 21 upcoming sessions now follow it.')
    expect(success.get('a').text()).toBe('View run plan')
    expect(success.get('a').attributes('href')).toBe('/runs/14/plan')
  })

  it.each([
    [1, 'Applied as revision r4. 1 upcoming session now follows it.'],
    [5, 'Applied as revision r4. 5 upcoming sessions now follow it.'],
  ])('counts the %i sessions that follow the new revision', async (rebound, text) => {
    const result = applyResult()
    result.impact!.sessions.rebound = rebound
    const { wrapper } = await applied(result)

    expect(wrapper.get('.plan-inline-success span').text()).toBe(text)
  })

  it('names only the revision when no session was rebound', async () => {
    const result = applyResult()
    result.impact!.sessions.rebound = 0
    const { wrapper } = await applied(result)

    expect(wrapper.get('.plan-inline-success span').text()).toBe('Applied as revision r4.')
  })

  it('treats an already applied replay as success, without a count', async () => {
    const { wrapper } = await applied(alreadyAppliedResult())

    const text = wrapper.get('.plan-inline-success').text()
    expect(text).toContain('Applied as revision r4.')
    expect(text).not.toContain('upcoming')
  })

  it('drops the success message with the next save', async () => {
    const { wrapper } = await applied()

    await rename(wrapper, 'Edited again')
    await save(wrapper)

    expect(wrapper.find('.plan-inline-success').exists()).toBe(false)
  })
})

describe('/plans/:planId for a run plan (T-FE-ED-09)', () => {
  it("replaces the library URL with the run's editor", async () => {
    const router = createAppRouter(createMemoryHistory(), true)
    await router.push('/plans')
    await router.push('/plans/41')
    const replace = vi.spyOn(router, 'replace')
    const wrapper = mount(Root, { global: { plugins: [router], stubs: { BodyViewer: true, PlanListView: true } } })
    await flushPromises()
    await flushPromises()

    expect(replace).toHaveBeenCalledOnce()
    expect(router.currentRoute.value.fullPath).toBe('/execution/runs/14/plan/edit')
    expect(wrapper.get('.plan-title-cluster .eyebrow').text()).toBe('Run plan · Winter block')
    expect(wrapper.get('.save-button').text()).toContain('Save draft')
  })

  it('keeps even a run plan in the unchanged library editor while the UI is off', async () => {
    const router = createAppRouter(createMemoryHistory(), false)
    await router.push('/plans/41')
    const wrapper = mount(Root, { global: { plugins: [router], stubs: { BodyViewer: true } } })
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/plans/41')
    expect(wrapper.get('.plan-creator-page').classes()).not.toContain('run-context')
    expect(wrapper.get('.plan-back').attributes('href')).toBe('/plans')
    expect(wrapper.get('.plan-title-cluster .eyebrow').text()).toBe('PlanCreator')
    expect(wrapper.findAll('.save-cluster button').map((button) => button.text()))
      .toEqual(['Export JSON', 'Save plan Ctrl S'])
    expect(wrapper.findAll('.day-header .ordered-actions button').map((button) => button.text()))
      .toEqual(['⧉', '↑', '↓', '×'])
    expect(wrapper.find('[data-testid="run-plan-context"]').exists()).toBe(false)
    expect(status(wrapper)).toBe('Up to date')

    await rename(wrapper, 'Edited')
    await save(wrapper)
    expect(status(wrapper)).toBe('Saved')
    expect(executionApi.runPlan).not.toHaveBeenCalled()
  })

  it('leaves a library plan in the library editor', async () => {
    vi.mocked(plansApi.draft).mockResolvedValue(planArtifact())
    const { wrapper, router } = await mountEditorRoute('/plans/11')

    expect(router.currentRoute.value.fullPath).toBe('/plans/11')
    expect(wrapper.get('.plan-back').attributes('href')).toBe('/plans')
    expect(wrapper.get('.plan-title-cluster .eyebrow').text()).toBe('PlanCreator')
    expect(wrapper.get('.save-button').text()).toContain('Save plan')
    expect(wrapper.get('.save-button').classes()).toContain('primary')
    expect(wrapper.find('.apply-run-button').exists()).toBe(false)
    expect(wrapper.find('[data-testid="run-plan-context"]').exists()).toBe(false)
    expect(wrapper.find('.day-count-locked').exists()).toBe(false)
    expect(executionApi.runPlan).not.toHaveBeenCalled()
  })

  it('does not pull the athlete back when they left before the draft arrived', async () => {
    let arrive = (): void => undefined
    vi.mocked(plansApi.draft).mockImplementation(() => new Promise((resolve) => {
      arrive = () => resolve(runPlanDraftArtifact())
    }))
    const router = createAppRouter(createMemoryHistory(), true)
    await router.push('/plans/41')
    mount(Root, { global: { plugins: [router], stubs: { BodyViewer: true, PlanListView: true } } })
    await router.push('/plans')

    arrive()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/plans')
  })
})
