import { afterEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'

import { ApiError } from '@/api/client'
import { executionApi } from '@/api/execution'
import type { RunPlanApplyResult, RunPlanErrorCode, RunPlanState } from '@/api/execution-types'
import RunPlanApplyDialog from '@/components/execution/run-plan/RunPlanApplyDialog.vue'
import {
  alreadyAppliedResult,
  appliedRunPlanState,
  applyResult,
  dayCountChangedResponse,
  dryRunApplyResult,
  runPlanApiError,
  runPlanErrorResponse,
  runPlanState,
  workoutChangesApplyResult,
} from './fixtures/run-plan'

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

/** The `04` §1.3 request versions of `runPlanState()`. */
const versions = { draft_lock_version: 7, expected_applied_revision_id: 88 }

function applySpy() {
  return vi.spyOn(executionApi, 'applyRunPlan')
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((onResolve, onReject) => { resolve = onResolve; reject = onReject })
  return { promise, resolve, reject }
}

/** The dry run of an Apply with workout changes (`workoutChangesApplyResult`). */
function workoutChangesDryRun(): RunPlanApplyResult {
  return { ...dryRunApplyResult(), impact: workoutChangesApplyResult().impact }
}

/** Mounts the dialog; `events` lists the emitted events in order. */
async function open(options: { state?: RunPlanState; refresh?: () => Promise<void>; draftLockVersion?: number } = {}) {
  const events: Array<[string, ...unknown[]]> = []
  const record = (name: string) => (...args: unknown[]) => { events.push([name, ...args]) }
  const wrapper = mount(RunPlanApplyDialog, {
    props: {
      state: options.state ?? runPlanState(),
      refresh: options.refresh ?? (async () => {}),
      ...(options.draftLockVersion ? { draftLockVersion: options.draftLockVersion } : {}),
      onApplied: record('applied'),
      onDraftConflict: record('draftConflict'),
      onNotModifiable: record('notModifiable'),
      onUnchanged: record('unchanged'),
      onShowIssues: record('showIssues'),
      onClose: record('close'),
    },
  })
  await flushPromises()
  const find = (id: string) => wrapper.find(`[data-testid="apply-${id}"]`)
  const click = async (id: string) => {
    await find(id).trigger('click')
    await flushPromises()
  }
  const names = () => events.map(([name]) => name)
  return { wrapper, events, names, find, click }
}

function pressEscape() {
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
}

describe('RunPlanApplyDialog: dry run and impact', () => {
  it('T-FE-AP-01: dry runs on open and renders the `04` §1.3 impact', async () => {
    const pending = deferred<RunPlanApplyResult>()
    const apply = applySpy().mockReturnValue(pending.promise)
    const { wrapper, find, events } = await open()

    expect(apply).toHaveBeenCalledTimes(1)
    expect(apply.mock.calls[0]?.[0]).toBe(14)
    expect(apply.mock.calls[0]?.[1]).toEqual({ ...versions, dry_run: true })
    expect(wrapper.get('[role="status"]').text()).toBe('Checking what will change…')
    expect(find('confirm').exists()).toBe(false)

    pending.resolve(dryRunApplyResult())
    await flushPromises()

    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(find('lead').text()).toBe(
      'Revision r4 replaces r3 from today (Sun, Nov 22). Completed workouts keep exactly what you did.',
    )
    expect(find('rebound').text()).toContain('21 upcoming sessions follow the new plan')
    expect(find('redated').text()).toContain('4 sessions move to their new day from next week')
    expect(find('rebased').text()).toContain('3 saved prescriptions keep their loads')
    expect(find('exercise-added-0').text()).toContain('Added: Cable fly (Push B)')
    expect(find('exercise-removed-0').text()).toContain('Removed: Pec deck (Push B) — its history stays in Analysis')
    expect(find('discarded').text()).toContain('These saved prescriptions will be discarded:')
    expect(find('discarded').get('li').text()).toBe('Pec deck · Fri, Nov 20 · 40 / 40 / 35 kg — exercise replaced')
    expect(wrapper.text()).toContain('Your cancellations are kept.')
    // Zero counts say nothing, fallback rows are regenerated silently, no workout is removed.
    for (const id of ['sessions-added', 'redate-skipped', 'deferred', 'in-progress', 'comment-warning', 'no-impact']) {
      expect(find(id).exists(), id).toBe(false)
    }
    expect(find('confirm').text()).toBe('Apply r4')
    expect(events).toEqual([])
  })

  it('T-FE-AP-02: shows added and removed workouts, the running one and missing loads', async () => {
    applySpy().mockResolvedValue(workoutChangesDryRun())
    const { find } = await open()

    expect(find('rebound').text()).toContain('14 upcoming sessions follow the new plan')
    expect(find('sessions-added').text()).toContain('4 new sessions are added to the calendar')
    expect(find('redate-skipped').text()).toContain('1 session keeps its date')
    expect(find('deferred').text()).toContain('1 new session waits for next week')
    expect(find('workout-added-0').text()).toContain('Added workout: Arms')
    expect(find('workout-removed-0').text()).toContain(
      'Removed workout: Legs B — 3 upcoming sessions removed; 2 cancelled or missed sessions stay in history',
    )
    expect(find('in-progress').text()).toContain('Pull A, in progress, finishes on r3')
    expect(find('discarded').get('li').text()).toBe('Hack squat · Tue, Nov 24 · 120 / — / 110 kg — workout removed')
    expect(find('comment-warning').text()).toContain('deleted with them and are not listed here. Affected: Legs B.')
  })

  it('T-FE-AP-02: warns about workout comments only when upcoming sessions are removed', async () => {
    const result = workoutChangesDryRun()
    result.impact!.workouts.retired = [
      { workout_trace_id: 45, name: 'Legs B', sessions_removed: 0, sessions_retained: 1 },
      { workout_trace_id: 46, name: 'Legs C', sessions_removed: 0, sessions_retained: 0 },
    ]
    applySpy().mockResolvedValue(result)
    const { find } = await open()

    expect(find('workout-removed-0').text()).toContain('Removed workout: Legs B — 1 cancelled or missed session stays in history')
    expect(find('workout-removed-0').text()).not.toContain('upcoming')
    expect(find('workout-removed-1').text()).toBe('−Removed workout: Legs C')
    expect(find('comment-warning').exists()).toBe(false)
  })

  it('T-FE-AP-02: names every removed workout in the comment warning', async () => {
    const result = workoutChangesDryRun()
    result.impact!.workouts.retired.push({ workout_trace_id: 46, name: 'Arms B', sessions_removed: 1, sessions_retained: 0 })
    applySpy().mockResolvedValue(result)
    const { find } = await open()

    expect(find('workout-removed-1').text()).toContain('Removed workout: Arms B — 1 upcoming session removed')
    expect(find('comment-warning').text()).toContain('Affected: Legs B, Arms B.')
  })

  it('T-FE-AP-01: says microcycle for a run whose cycle is not a week, and when nothing changes', async () => {
    const state = runPlanState()
    state.current_revision.summary.days = 6
    applySpy().mockResolvedValue(dryRunApplyResult())
    const six = await open({ state })
    expect(six.find('redated').text()).toContain('from the next microcycle')

    const empty = dryRunApplyResult()
    empty.impact = {
      ...empty.impact!,
      sessions: { rebound: 0, redated: 0, added: 0, removed: 0, retained: 0, redate_skipped: 0, deferred_to_next_microcycle: 0, untouched_executed: 3 },
      exercises: { added: [], retired: [] },
      prescriptions: { fallback_cleared: 0, analysis_rebased: 0, analysis_discarded: [] },
    }
    applySpy().mockResolvedValue(empty)
    const none = await open()
    expect(none.find('no-impact').text()).toBe('No upcoming sessions change.')
    expect(none.find('discarded').exists()).toBe(false)
    expect(none.find('confirm').exists()).toBe(true)
  })
})

describe('RunPlanApplyDialog: confirm', () => {
  it('T-FE-AP-03: confirms with the reviewed versions and the note, then reports success', async () => {
    const apply = applySpy().mockResolvedValueOnce(dryRunApplyResult()).mockResolvedValueOnce(applyResult())
    const { wrapper, find, click, events } = await open()

    // A newer state arriving after the review does not change what is confirmed.
    await wrapper.setProps({ state: appliedRunPlanState() })
    await wrapper.get('input').setValue('  Pec deck removed from the gym  ')
    await click('confirm')

    expect(apply).toHaveBeenCalledTimes(2)
    expect(apply.mock.calls[1]).toEqual([14, { ...versions, dry_run: false, note: 'Pec deck removed from the gym' }])
    expect(events).toEqual([['applied', applyResult()], ['close']])
    expect(find('confirm').exists()).toBe(true)
    expect(wrapper.get('input').attributes('maxlength')).toBe('500')
  })

  it('T-FE-AP-03: leaves a blank note out and uses the caller\'s lock version for both calls', async () => {
    const apply = applySpy().mockResolvedValueOnce(dryRunApplyResult()).mockResolvedValueOnce(applyResult())
    const { wrapper, click } = await open({ draftLockVersion: 12 })
    await wrapper.get('input').setValue('   ')
    await click('confirm')

    expect(apply.mock.calls.map((call) => call[1])).toEqual([
      { draft_lock_version: 12, expected_applied_revision_id: 88, dry_run: true },
      { draft_lock_version: 12, expected_applied_revision_id: 88, dry_run: false },
    ])
  })

  it('T-FE-AP-03: sends one Apply and cannot be dismissed while it runs', async () => {
    const pending = deferred<RunPlanApplyResult>()
    const apply = applySpy().mockResolvedValueOnce(dryRunApplyResult()).mockReturnValueOnce(pending.promise)
    const { wrapper, find, events, names } = await open()

    // Both clicks land before the button can be re-rendered as disabled.
    const button = find('confirm').element as HTMLButtonElement
    button.click()
    button.click()
    await flushPromises()

    expect(apply).toHaveBeenCalledTimes(2)
    expect(find('confirm').text()).toBe('Applying…')
    expect(find('confirm').attributes('disabled')).toBeDefined()
    expect(find('cancel').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.exec-modal-close').attributes('disabled')).toBeDefined()
    expect(wrapper.get('input').attributes('disabled')).toBeDefined()
    pressEscape()
    await new DOMWrapper(wrapper.element as Element).trigger('click')
    expect(events).toEqual([])

    pending.resolve(applyResult())
    await flushPromises()
    expect(names()).toEqual(['applied', 'close'])
  })

  it('T-FE-AP-04: treats `already_applied` on confirm as success', async () => {
    applySpy().mockResolvedValueOnce(dryRunApplyResult()).mockResolvedValueOnce(alreadyAppliedResult())
    const { click, events } = await open()
    await click('confirm')

    expect(events).toEqual([['applied', alreadyAppliedResult()], ['close']])
  })

  it('T-FE-AP-04: treats `already_applied` on the dry run as success, with nothing to confirm', async () => {
    const replay = { ...alreadyAppliedResult(), dry_run: true }
    const apply = applySpy().mockResolvedValue(replay)
    const { find, events } = await open()

    expect(apply).toHaveBeenCalledTimes(1)
    expect(find('confirm').exists()).toBe(false)
    expect(events).toEqual([['applied', replay], ['close']])
  })
})

describe('RunPlanApplyDialog: refusals', () => {
  /** Opens the dialog where the dry run, or the confirmed Apply, is refused with `code`. */
  async function refusedAt(step: 'dry run' | 'confirm', code: RunPlanErrorCode, error = runPlanApiError(code)) {
    const apply = applySpy()
    if (step === 'confirm') apply.mockResolvedValueOnce(dryRunApplyResult())
    apply.mockRejectedValueOnce(error)
    const dialog = await open()
    if (step === 'confirm') await dialog.click('confirm')
    return { ...dialog, apply }
  }

  describe.each(['dry run', 'confirm'] as const)('at the %s', (step) => {
    it('T-FE-AP-05: closes and hands a draft conflict to the caller', async () => {
      const { events } = await refusedAt(step, 'draft_version_conflict')

      expect(events).toEqual([['draftConflict', 'The working copy changed in another window'], ['close']])
    })

    it('T-FE-AP-06: offers to reload after another Apply', async () => {
      const { wrapper, find, events } = await refusedAt(step, 'run_plan_revision_conflict')

      expect(wrapper.get('[role="alert"]').text()).toBe("This run's plan changed in another window.")
      expect(find('reload').text()).toBe('Reload and review')
      expect(find('confirm').exists()).toBe(false)
      expect(events).toEqual([])
    })

    it.each([
      ['run_plan_not_modifiable', 'This run has ended. Its plan can no longer change what the run executes.', ['notModifiable', 'completed']],
      ['run_plan_unchanged', 'Nothing to apply.', ['unchanged']],
    ] as const)('T-FE-AP-07: explains %s and reports it when closed', async (code, message, event) => {
      const { wrapper, find, click, events } = await refusedAt(step, code)

      expect(wrapper.get('[role="alert"]').text()).toBe(message)
      expect(find('confirm').exists()).toBe(false)
      expect(find('retry').exists()).toBe(false)
      expect(events).toEqual([])

      await click('close')
      expect(events).toEqual([event, ['close']])
    })

    it('T-FE-AP-08: lists what makes the plan not executable and offers the editor', async () => {
      const { wrapper, find, click, events } = await refusedAt(step, 'run_plan_not_executable')

      expect(wrapper.get('[role="alert"] p').text()).toBe('These changes cannot be applied to the run yet.')
      expect(wrapper.findAll('[role="alert"] li').map((item) => item.text())).toEqual(['Day 2, slot 1 has no exercise.'])
      expect(find('confirm').exists()).toBe(false)

      await click('show-issues')
      expect(events).toEqual([
        ['showIssues', runPlanErrorResponse('run_plan_not_executable').body.error.details.issues],
        ['close'],
      ])
    })
  })

  it('T-FE-AP-08: shows a changed day count, and closing does not open the editor', async () => {
    const { status, body } = dayCountChangedResponse()
    const { wrapper, click, names } = await refusedAt(
      'dry run', 'run_plan_not_executable', new ApiError(body.error.message, status, body),
    )

    expect(wrapper.findAll('[role="alert"] li').map((item) => item.text())).toEqual(['The run plan must keep 7 days.'])
    await click('close')
    expect(names()).toEqual(['close'])
  })

  it('T-FE-AP-06: reloads, then reviews the new versions and keeps the note', async () => {
    const apply = applySpy()
      .mockResolvedValueOnce(dryRunApplyResult())
      .mockRejectedValueOnce(runPlanApiError('run_plan_revision_conflict'))
    const second = dryRunApplyResult()
    second.previous_revision = { plan_revision_id: 95, revision_no: 4 }
    second.applied_revision = { plan_revision_id: null, revision_no: 5, released_at: null }
    apply.mockResolvedValueOnce(second).mockResolvedValueOnce(applyResult())

    // A parent as the editor will be: `refresh` replaces the state it passes down.
    const state = ref(runPlanState())
    const refresh = vi.fn(async () => { state.value = appliedRunPlanState() })
    const wrapper = mount(defineComponent({
      setup: () => () => h(RunPlanApplyDialog, { state: state.value, refresh }),
    }))
    await flushPromises()
    await wrapper.get('input').setValue('New cable station')
    await wrapper.get('[data-testid="apply-confirm"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="apply-reload"]').trigger('click')
    await flushPromises()

    expect(refresh).toHaveBeenCalledTimes(1)
    expect(apply.mock.calls[2]?.[1]).toEqual({ draft_lock_version: 8, expected_applied_revision_id: 95, dry_run: true })
    expect(wrapper.get('[data-testid="apply-confirm"]').text()).toBe('Apply r5')
    expect((wrapper.get('input').element as HTMLInputElement).value).toBe('New cable station')

    await wrapper.get('[data-testid="apply-confirm"]').trigger('click')
    await flushPromises()
    expect(apply.mock.calls[3]?.[1]).toEqual({
      draft_lock_version: 8, expected_applied_revision_id: 95, dry_run: false, note: 'New cable station',
    })
  })

  it('T-FE-AP-06: stays on the conflict when the reload fails', async () => {
    const apply = applySpy().mockRejectedValueOnce(runPlanApiError('run_plan_revision_conflict'))
    const refresh = vi.fn().mockRejectedValue(new Error('Failed to fetch'))
    const { wrapper, find, click, events } = await open({ refresh })
    await click('reload')

    expect(apply).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('The changes could not be checked. Failed to fetch')
    expect(find('reload').exists()).toBe(true)
    expect(events).toEqual([])
  })

  it('T-FE-AP-06: does not dry run again when closed during the reload', async () => {
    const apply = applySpy().mockRejectedValueOnce(runPlanApiError('run_plan_revision_conflict'))
    const reload = deferred<void>()
    const { wrapper, click, names } = await open({ refresh: () => reload.promise })
    await click('reload')
    await click('cancel')
    wrapper.unmount()
    reload.resolve()
    await flushPromises()

    expect(names()).toEqual(['close'])
    expect(apply).toHaveBeenCalledTimes(1)
  })
})

describe('RunPlanApplyDialog: failures and dismissal', () => {
  const unavailable = () => new ApiError('Bad Gateway', 502, '<html>Bad Gateway</html>')

  it('T-FE-AP-08: keeps the dialog open when the dry run fails, and retries it', async () => {
    const apply = applySpy().mockRejectedValueOnce(unavailable()).mockResolvedValueOnce(dryRunApplyResult())
    const { wrapper, find, click, events } = await open()

    expect(wrapper.get('[role="alert"]').text()).toBe('The changes could not be checked. Bad Gateway')
    expect(find('confirm').exists()).toBe(false)

    await click('retry')
    expect(apply.mock.calls[1]?.[1]).toEqual({ ...versions, dry_run: true })
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(find('confirm').exists()).toBe(true)
    expect(events).toEqual([])
  })

  it.each([
    ['a server error', unavailable()],
    ['a network error', new TypeError('Failed to fetch')],
  ])('T-FE-AP-08: keeps the review after %s and replays the same Apply', async (_name, error) => {
    const apply = applySpy()
      .mockResolvedValueOnce(dryRunApplyResult())
      .mockRejectedValueOnce(error)
      .mockResolvedValueOnce(alreadyAppliedResult())
    const { wrapper, find, click, events, names } = await open()
    await wrapper.get('input').setValue('Swap')
    await click('confirm')

    expect(wrapper.get('[role="alert"]').text()).toBe(`The changes could not be applied. Trying again is safe. ${error.message}`)
    expect(find('rebound').exists()).toBe(true)
    expect(find('confirm').attributes('disabled')).toBeUndefined()
    expect(events).toEqual([])

    await click('confirm')
    expect(apply.mock.calls[2]).toEqual(apply.mock.calls[1])
    expect(names()).toEqual(['applied', 'close'])
  })

  it.each(['cancel button', 'close button', 'Escape', 'backdrop'])('closes on the %s without applying', async (way) => {
    const apply = applySpy().mockResolvedValue(dryRunApplyResult())
    const { wrapper, click, names } = await open()

    if (way === 'cancel button') await click('cancel')
    else if (way === 'close button') await wrapper.get('.exec-modal-close').trigger('click')
    else if (way === 'Escape') pressEscape()
    else await new DOMWrapper(wrapper.element as Element).trigger('click')

    expect(names()).toEqual(['close'])
    expect(apply).toHaveBeenCalledTimes(1)
  })

  it('aborts a dry run that is closed and ignores its late answer', async () => {
    const pending = deferred<RunPlanApplyResult>()
    const apply = applySpy().mockReturnValue(pending.promise)
    const { find, click, names } = await open()
    await click('cancel')

    expect(apply.mock.calls[0]?.[2]?.aborted).toBe(true)
    pending.resolve({ ...alreadyAppliedResult(), dry_run: true })
    await flushPromises()
    expect(names()).toEqual(['close'])
    expect(find('confirm').exists()).toBe(false)
  })

  it('stops listening for Escape once unmounted', async () => {
    applySpy().mockResolvedValue(dryRunApplyResult())
    const { wrapper, names } = await open()
    wrapper.unmount()
    pressEscape()

    expect(names()).toEqual([])
  })
})
