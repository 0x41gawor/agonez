// T-FE-PR-01…04: "Save as new plan…" (`05` §7, `04` §4): the promote dialog and its two entry
// points, the Run plan tab and the run-plan editor.
import { defineComponent, h } from 'vue'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, RouterView, type Router } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { atlasApi } from '@/api/atlas'
import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type { PlanRunOverview, RunPlanState } from '@/api/execution-types'
import type { PlanDraftArtifact, PlanDraftUpdate } from '@/api/plan-types'
import { plansApi } from '@/api/plans'
import RunPlanPromoteDialog from '@/components/execution/run-plan/RunPlanPromoteDialog.vue'
import { defaultPromotionName } from '@/features/plans/run-plan'
import { createAppRouter } from '@/router'
import { exercise, muscle, planArtifact } from './fixtures/plans'
import {
  duplicateBodyValidationResponse,
  duplicateNotFoundResponse,
  dryRunApplyResult,
  duplicateWrongRevisionResponse,
  endedRunPlanState,
  freshRunPlanState,
  planRevisionArtifact,
  runPlanDraftArtifact,
  runPlanState,
} from './fixtures/run-plan'

vi.mock('@/api/plans', () => ({
  plansApi: {
    duplicate: vi.fn(), draft: vi.fn(), saveDraft: vi.fn(), progressionModels: vi.fn(),
    analyzeDraft: vi.fn(), exportDraft: vi.fn(),
  },
}))

vi.mock('@/api/atlas', () => ({
  atlasApi: { exerciseCatalog: vi.fn(), muscles: vi.fn() },
}))

// The entry points exist only with the UI flag on; the flag-off app is in run-plan-flag.test.ts.
vi.mock('@/features/execution/run-plan-flag', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/execution/run-plan-flag')>()),
  RUN_PLAN_UI_ENABLED: true,
}))

/** The new library plan, as the duplicate endpoint answers (`04` §4). */
function promotedPlan(name = 'PPL upper focus — Winter block'): PlanDraftArtifact {
  return {
    ...planArtifact(7),
    id: 57,
    revision_id: 120,
    revision_no: 1,
    lock_version: 1,
    name,
    scope: 'library',
    source_plan_id: 41,
    plan_run_id: null,
  }
}

function apiError({ status, body }: { status: number; body: { detail: unknown } }): ApiError {
  const detail = Array.isArray(body.detail)
    ? (body.detail as Array<{ msg: string }>).map((issue) => issue.msg).join('; ')
    : String(body.detail)
  return new ApiError(detail, status, body)
}

const Root = defineComponent({ render: () => h(RouterView) })

/** The server's state: each test sets it and may change it later. */
const server = { state: runPlanState() }

function runList() {
  return {
    as_of: '2026-11-22',
    items: [{ plan_run_id: 14, name: 'Winter block', status: 'active' }],
  } as unknown as Awaited<ReturnType<typeof executionApi.runs>>
}

function overview(): PlanRunOverview {
  const { state } = server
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

async function mountAt(path: string): Promise<{ wrapper: VueWrapper; router: Router }> {
  const router = createAppRouter(createMemoryHistory(), true)
  await router.push(path)
  const wrapper = mount(Root, {
    attachTo: document.body,
    global: { plugins: [router], stubs: { BodyViewer: true, RunManagerDialog: true } },
  })
  await flushPromises()
  return { wrapper, router }
}

const openTab = () => mountAt('/execution/runs/14/plan')
const openEditor = () => mountAt('/execution/runs/14/plan/edit')

const find = (wrapper: VueWrapper, id: string) => wrapper.find(`[data-testid="${id}"]`)
const dialog = (wrapper: VueWrapper) => wrapper.find('.promote-dialog')
const nameField = (wrapper: VueWrapper) => wrapper.get<HTMLInputElement>('.promote-name input')
const radios = (wrapper: VueWrapper) => wrapper.findAll<HTMLInputElement>('.promote-source input[type="radio"]')

async function openFromTab() {
  const mounted = await openTab()
  await find(mounted.wrapper, 'run-plan-promote').trigger('click')
  await flushPromises()
  return mounted
}

async function submit(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('.promote-form').trigger('submit')
  await flushPromises()
}

function pressEscape(): void {
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
}

enableAutoUnmount(afterEach)

beforeEach(() => {
  server.state = runPlanState()
  vi.mocked(plansApi.duplicate).mockReset().mockResolvedValue(promotedPlan())
  vi.mocked(plansApi.draft).mockReset().mockResolvedValue(runPlanDraftArtifact())
  vi.mocked(plansApi.saveDraft).mockReset().mockImplementation(async (_id: number, payload: PlanDraftUpdate) => ({
    ...payload, image_url: null, scope: 'run' as const, source_plan_id: null, plan_run_id: 14,
    lock_version: payload.lock_version + 1,
  }))
  vi.mocked(plansApi.progressionModels).mockResolvedValue({ items: [], total: 0 })
  vi.mocked(atlasApi.exerciseCatalog).mockResolvedValue({ items: [exercise], total: 1 })
  vi.mocked(atlasApi.muscles).mockResolvedValue({
    items: [muscle], total: 1, page: 1, per_page: 100, facets: { body_part: {}, complex: {} },
  })
  vi.spyOn(executionApi, 'overview').mockImplementation(async () => overview())
  vi.spyOn(executionApi, 'runs').mockResolvedValue(runList())
  vi.spyOn(executionApi, 'runPlan').mockImplementation(async () => structuredClone(server.state))
  vi.spyOn(executionApi, 'runPlanRevision').mockImplementation(async () => planRevisionArtifact())
  // jsdom has no scrolling.
  vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('default name (T-FE-PR-01)', () => {
  it('is the run plan name and the run name', async () => {
    const { wrapper } = await openFromTab()

    expect(dialog(wrapper).get('h2').text()).toBe('Save as a new plan in My Plans')
    expect(nameField(wrapper).element.value).toBe('PPL upper focus — Winter block')
    expect(nameField(wrapper).attributes('maxlength')).toBe('200')
    expect(document.activeElement).toBe(nameField(wrapper).element)
    expect(dialog(wrapper).text()).toContain('The new plan is independent: editing it never affects this run.')
  })

  it('is cut to 200 characters, counted as the API counts them, without a trailing space', () => {
    expect(defaultPromotionName('Plan', 'Run')).toBe('Plan — Run')
    expect(defaultPromotionName('a'.repeat(200), 'Run')).toBe('a'.repeat(200))
    expect(defaultPromotionName('a'.repeat(197), 'Run')).toBe(`${'a'.repeat(197)} —`)
    const emoji = defaultPromotionName('💪'.repeat(250), 'Run')
    expect(Array.from(emoji)).toHaveLength(200)
    expect(emoji).toBe('💪'.repeat(200))
  })

  it('sends the name on screen, trimmed, even when another plan already has it', async () => {
    const { wrapper } = await openFromTab()
    await nameField(wrapper).setValue('  PPL upper focus  ')
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledWith(41, { name: 'PPL upper focus', source_revision_id: 88 })
  })

  it.each(['', '   '])('leaves the naming to the server for a blank name (%j)', async (blank) => {
    const { wrapper } = await openFromTab()
    await nameField(wrapper).setValue(blank)
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledWith(41, { source_revision_id: 88 })
  })
})

describe('source choice (T-FE-PR-02)', () => {
  it('offers the current definition, preselected, and the working copy with unapplied changes', async () => {
    const { wrapper } = await openFromTab()

    expect(wrapper.get('.promote-source legend').text()).toBe('Source')
    expect(wrapper.findAll('.promote-source label').map((label) => label.text())).toEqual([
      'Current run definition (r3, what the run executes)',
      'Working copy with unapplied changes',
    ])
    expect(radios(wrapper).map((radio) => radio.element.checked)).toEqual([true, false])
  })

  it('shows no choice without unapplied changes', async () => {
    server.state = freshRunPlanState()
    const { wrapper } = await openFromTab()

    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('.promote-source').exists()).toBe(false)
  })

  it('offers both for an ended run with unapplied changes', async () => {
    server.state = endedRunPlanState()
    const { wrapper } = await openFromTab()

    expect(radios(wrapper)).toHaveLength(2)
  })
})

describe('source_revision_id (T-FE-PR-03)', () => {
  it('is the current revision for the current run definition', async () => {
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledExactlyOnceWith(
      41, { name: 'PPL upper focus — Winter block', source_revision_id: 88 },
    )
  })

  it('is left out for the working copy', async () => {
    const { wrapper } = await openFromTab()
    await radios(wrapper)[1]!.setValue()
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledExactlyOnceWith(41, { name: 'PPL upper focus — Winter block' })
  })

  it('is the current revision when there is nothing to choose', async () => {
    server.state = freshRunPlanState()
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledWith(
      41, { name: 'PPL upper focus — Winter block', source_revision_id: 70 },
    )
  })

  it('is the current revision again when the offered working copy goes away', async () => {
    const wrapper = mount(RunPlanPromoteDialog, {
      props: { state: runPlanState(), runName: 'Winter block' },
      global: { stubs: { RouterLink: true } },
    })
    await radios(wrapper)[1]!.setValue()
    await wrapper.setProps({ state: freshRunPlanState() })
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledWith(
      41, { name: 'PPL upper focus — Winter block', source_revision_id: 70 },
    )
  })
})

describe('success (T-FE-PR-04)', () => {
  it('names the new plan and links to it and to a new run', async () => {
    vi.mocked(plansApi.duplicate).mockResolvedValue(promotedPlan('Autumn block'))
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(find(wrapper, 'promote-created').text()).toBe('"Autumn block" was added to My Plans.')
    expect(find(wrapper, 'promote-created').attributes('role')).toBe('status')
    expect(find(wrapper, 'promote-open').text()).toBe('Open in My Plans')
    expect(find(wrapper, 'promote-open').attributes('href')).toBe('/plans/57')
    expect(find(wrapper, 'promote-start-run').text()).toBe('Start a run from it')
    expect(find(wrapper, 'promote-start-run').attributes('href')).toBe('/execution/runs/new')
    expect(wrapper.find('.promote-form').exists()).toBe(false)

    await find(wrapper, 'promote-close').trigger('click')
    expect(dialog(wrapper).exists()).toBe(false)
    expect(plansApi.duplicate).toHaveBeenCalledOnce()
  })

  it.each([
    ['promote-open', '/plans/57'],
    ['promote-start-run', '/execution/runs/new'],
  ])('leaves for the page behind "%s"', async (id, path) => {
    const { wrapper, router } = await openFromTab()
    await submit(wrapper)
    const push = vi.spyOn(router, 'push').mockResolvedValue(undefined)

    await find(wrapper, id).trigger('click', { button: 0 })

    expect(push).toHaveBeenCalledOnce()
    expect(router.resolve(push.mock.calls[0]![0]).path).toBe(path)
  })
})

describe('creating', () => {
  it('sends one request and cannot be dismissed until it is answered', async () => {
    let answer!: (plan: PlanDraftArtifact) => void
    vi.mocked(plansApi.duplicate).mockImplementation(() => new Promise((resolve) => { answer = resolve }))
    const { wrapper } = await openFromTab()
    await submit(wrapper)
    await submit(wrapper)

    expect(plansApi.duplicate).toHaveBeenCalledOnce()
    expect(find(wrapper, 'promote-create').text()).toBe('Creating…')
    expect(find(wrapper, 'promote-create').attributes('disabled')).toBeDefined()
    expect(nameField(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.get('.promote-source').attributes('disabled')).toBeDefined()
    expect(find(wrapper, 'promote-cancel').attributes('disabled')).toBeDefined()
    pressEscape()
    await wrapper.get('.exec-modal-backdrop').trigger('click')
    expect(dialog(wrapper).exists()).toBe(true)

    answer(promotedPlan())
    await flushPromises()
    expect(find(wrapper, 'promote-created').exists()).toBe(true)
  })

  it.each([
    ['Cancel', (wrapper: VueWrapper) => find(wrapper, 'promote-cancel').trigger('click')],
    ['×', (wrapper: VueWrapper) => wrapper.get('.exec-modal-close').trigger('click')],
    ['the backdrop', (wrapper: VueWrapper) => wrapper.get('.exec-modal-backdrop').trigger('click')],
    ['Escape', async () => pressEscape()],
  ])('closes on %s without creating anything', async (_name, dismiss) => {
    const { wrapper } = await openFromTab()
    await dismiss(wrapper)
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(plansApi.duplicate).not.toHaveBeenCalled()
  })
})

describe('errors', () => {
  it('says on 404 that the run plan is gone, and offers only to close', async () => {
    vi.mocked(plansApi.duplicate).mockRejectedValue(apiError(duplicateNotFoundResponse()))
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(wrapper.get('.promote-dialog [role="alert"]').text()).toBe(
      'This run plan no longer exists, so nothing was saved. The run may have been deleted.',
    )
    expect(find(wrapper, 'promote-create').exists()).toBe(false)
    expect(find(wrapper, 'promote-created').exists()).toBe(false)
    await submit(wrapper)
    expect(plansApi.duplicate).toHaveBeenCalledOnce()
    expect(find(wrapper, 'promote-cancel').text()).toBe('Close')
    await find(wrapper, 'promote-cancel').trigger('click')
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it("shows the server's reason for a 422 about the revision", async () => {
    vi.mocked(plansApi.duplicate).mockRejectedValue(apiError(duplicateWrongRevisionResponse()))
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(wrapper.get('.promote-dialog [role="alert"]').text()).toBe(
      'The plan was not created. source_revision_id 99 does not belong to plan 41',
    )
    expect(nameField(wrapper).attributes('aria-invalid')).toBeUndefined()
    expect(find(wrapper, 'promote-create').attributes('disabled')).toBeUndefined()
  })

  it('marks the name for a 422 validation issue about it, keeps the input and retries', async () => {
    vi.mocked(plansApi.duplicate).mockRejectedValueOnce(apiError(duplicateBodyValidationResponse()))
    const { wrapper } = await openFromTab()
    await nameField(wrapper).setValue('My block')
    await radios(wrapper)[1]!.setValue()
    await submit(wrapper)

    expect(wrapper.get('.promote-dialog [role="alert"]').text()).toBe(
      'The plan was not created. String should have at least 1 character',
    )
    expect(nameField(wrapper).attributes('aria-invalid')).toBe('true')
    expect(nameField(wrapper).element.value).toBe('My block')

    await submit(wrapper)
    expect(plansApi.duplicate).toHaveBeenLastCalledWith(41, { name: 'My block' })
    expect(find(wrapper, 'promote-created').exists()).toBe(true)
  })

  it.each([
    ['a server error', new ApiError('Database unavailable', 500, null)],
    ['a network failure', new TypeError('Failed to fetch')],
  ])('warns to check My Plans after %s', async (_name, failure) => {
    vi.mocked(plansApi.duplicate).mockRejectedValue(failure)
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(wrapper.get('.promote-dialog [role="alert"]').text()).toBe(
      `The plan could not be confirmed as created. Check My Plans before trying again. ${failure.message}`,
    )
    expect(find(wrapper, 'promote-create').attributes('disabled')).toBeUndefined()
  })
})

describe('entry point: the Run plan tab', () => {
  it('reads the run plan again before opening, so the dialog names the current revision', async () => {
    const { wrapper } = await openTab()
    const tab = find(wrapper, 'run-plan-tab').element
    server.state.current_revision = { ...server.state.current_revision, plan_revision_id: 95, revision_no: 4 }

    await find(wrapper, 'run-plan-promote').trigger('click')
    await flushPromises()

    expect(executionApi.runPlan).toHaveBeenCalledTimes(2)
    expect(find(wrapper, 'run-plan-tab').element).toBe(tab)
    expect(dialog(wrapper).text()).toContain('Current run definition (r4, what the run executes)')
    await submit(wrapper)
    expect(plansApi.duplicate).toHaveBeenCalledWith(41, expect.objectContaining({ source_revision_id: 95 }))
  })

  it('does not open on a run plan it could not read', async () => {
    const { wrapper } = await openTab()
    vi.mocked(executionApi.runPlan).mockRejectedValueOnce(new ApiError('Server unavailable', 500, null))

    await find(wrapper, 'run-plan-promote').trigger('click')
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.get('.plan-inline-error').text()).toContain('The latest run plan could not be loaded.')
    expect(find(wrapper, 'run-plan-promote').attributes('disabled')).toBeUndefined()
  })

  it('holds back the other actions while it reads', async () => {
    const { wrapper } = await openTab()
    vi.mocked(executionApi.runPlan).mockImplementationOnce(() => new Promise(() => undefined))

    await find(wrapper, 'run-plan-promote').trigger('click')

    for (const id of ['run-plan-promote', 'run-plan-review', 'run-plan-discard']) {
      expect(find(wrapper, id).attributes('disabled'), id).toBeDefined()
    }
  })

  it('is available for an ended run', async () => {
    server.state = endedRunPlanState()
    const { wrapper } = await openFromTab()
    await submit(wrapper)

    expect(find(wrapper, 'promote-created').exists()).toBe(true)
  })

  it('leaves the run plan as it is', async () => {
    const discard = vi.spyOn(executionApi, 'discardRunPlan')
    const apply = vi.spyOn(executionApi, 'applyRunPlan')
    const { wrapper } = await openFromTab()
    await submit(wrapper)
    await find(wrapper, 'promote-close').trigger('click')

    expect(find(wrapper, 'run-plan-unapplied').exists()).toBe(true)
    expect(plansApi.saveDraft).not.toHaveBeenCalled()
    expect(discard).not.toHaveBeenCalled()
    expect(apply).not.toHaveBeenCalled()
  })
})

describe('entry point: the run-plan editor', () => {
  const button = (wrapper: VueWrapper) => wrapper.get('.promote-run-button')
  const rename = (wrapper: VueWrapper, name: string) => wrapper.get('.plan-name-input').setValue(name)

  async function click(wrapper: VueWrapper): Promise<void> {
    await button(wrapper).trigger('click')
    await flushPromises()
  }

  async function save(wrapper: VueWrapper): Promise<void> {
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
  }

  it('is a secondary action that reads the state, then opens the dialog', async () => {
    const { wrapper } = await openEditor()
    expect(button(wrapper).text()).toBe('Save as new plan…')
    expect(button(wrapper).classes()).not.toContain('primary')

    await click(wrapper)

    expect(executionApi.runPlan).toHaveBeenCalledTimes(2)
    expect(plansApi.saveDraft).not.toHaveBeenCalled()
    expect(nameField(wrapper).element.value).toBe('PPL upper focus — Winter block')
    await submit(wrapper)
    expect(plansApi.duplicate).toHaveBeenCalledWith(
      41, { name: 'PPL upper focus — Winter block', source_revision_id: 88 },
    )
    expect(find(wrapper, 'promote-open').attributes('href')).toBe('/plans/57')
  })

  it('asks for unsaved edits to be saved first, then saves the stored working copy', async () => {
    server.state = freshRunPlanState()
    server.state.draft.lock_version = 7
    const { wrapper } = await openEditor()
    await rename(wrapper, 'Edited')

    await click(wrapper)

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.get('.save-first span').text()).toBe('Save your changes first.')
    // Asked at once: only the editor's own load has read the state.
    expect(executionApi.runPlan).toHaveBeenCalledOnce()
    expect(plansApi.saveDraft).not.toHaveBeenCalled()
    expect(plansApi.duplicate).not.toHaveBeenCalled()

    server.state.draft = { ...server.state.draft, lock_version: 8, has_unapplied_changes: true }
    await save(wrapper)
    expect(wrapper.find('.save-first').exists()).toBe(false)
    await rename(wrapper, 'Edited again')
    // The notice belongs to the click, not to every later edit.
    expect(wrapper.find('.save-first').exists()).toBe(false)
    server.state.draft.lock_version = 9
    await save(wrapper)

    await click(wrapper)
    await radios(wrapper)[1]!.setValue()
    await submit(wrapper)
    expect(plansApi.duplicate).toHaveBeenCalledWith(41, { name: 'PPL upper focus — Winter block' })
  })

  it('dismisses the save-first notice', async () => {
    const { wrapper } = await openEditor()
    await rename(wrapper, 'Edited')
    await click(wrapper)

    await wrapper.get('.save-first button').trigger('click')

    expect(wrapper.find('.save-first').exists()).toBe(false)
  })

  it('asks again when an edit is made while the state is read', async () => {
    const { wrapper } = await openEditor()
    let answer!: (state: RunPlanState) => void
    vi.mocked(executionApi.runPlan).mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }))
    await click(wrapper)
    expect(button(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.get('.apply-run-button').attributes('disabled')).toBeDefined()

    await rename(wrapper, 'Edited')
    answer(runPlanState())
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.save-first').exists()).toBe(true)
  })

  it('reports a working copy that was saved elsewhere instead of copying it unseen', async () => {
    server.state.draft.lock_version = 9
    const { wrapper } = await openEditor()

    await click(wrapper)

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.conflict-banner').exists()).toBe(true)
    expect(button(wrapper).attributes('disabled')).toBeDefined()
  })

  it('does not open on a state it could not read, and tries again', async () => {
    const { wrapper } = await openEditor()
    vi.mocked(executionApi.runPlan).mockRejectedValueOnce(new Error('Network down'))

    await click(wrapper)
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.get('.plan-inline-error').text()).toContain('Network down')

    await click(wrapper)
    expect(dialog(wrapper).exists()).toBe(true)
  })

  it('keeps to one run dialog at a time', async () => {
    vi.spyOn(executionApi, 'applyRunPlan').mockResolvedValue(dryRunApplyResult())
    const { wrapper } = await openEditor()
    await click(wrapper)
    expect(wrapper.get('.apply-run-button').attributes('disabled')).toBeDefined()
    await find(wrapper, 'promote-cancel').trigger('click')

    await wrapper.get('.apply-run-button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.apply-dialog').exists()).toBe(true)
    expect(button(wrapper).attributes('disabled')).toBeDefined()
  })

  it('ignores Ctrl+S while the dialog is open', async () => {
    const { wrapper } = await openEditor()
    await click(wrapper)
    await rename(wrapper, 'Edited')

    const event = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, cancelable: true })
    window.dispatchEvent(event)
    await flushPromises()

    expect(event.defaultPrevented).toBe(true)
    expect(plansApi.saveDraft).not.toHaveBeenCalled()
  })

  it('is available for an ended run, and closes', async () => {
    server.state = endedRunPlanState()
    const { wrapper } = await openEditor()
    await click(wrapper)
    expect(dialog(wrapper).exists()).toBe(true)

    await find(wrapper, 'promote-cancel').trigger('click')
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it('opens the new library plan in the library editor', async () => {
    const { wrapper, router } = await openEditor()
    await click(wrapper)
    await submit(wrapper)
    vi.mocked(plansApi.draft).mockResolvedValue(promotedPlan())

    await find(wrapper, 'promote-open').trigger('click', { button: 0 })
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/plans/57')
    expect(plansApi.draft).toHaveBeenLastCalledWith(57)
    expect(wrapper.find('.promote-run-button').exists()).toBe(false)
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it('is not part of the library editor', async () => {
    vi.mocked(plansApi.draft).mockResolvedValue(planArtifact())
    const { wrapper } = await mountAt('/plans/11')

    expect(wrapper.find('.plan-creator-page').exists()).toBe(true)
    expect(wrapper.find('.promote-run-button').exists()).toBe(false)
  })
})
