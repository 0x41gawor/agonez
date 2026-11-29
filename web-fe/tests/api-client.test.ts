import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, buildQuery, isApiErrorCode } from '@/api/client'
import { executionApi, runPlanError } from '@/api/execution'
import { plansApi } from '@/api/plans'
import { apiUrl, mediaUrl } from '@/api/url'
import { planArtifact } from './fixtures/plans'
import {
  applyRequest,
  applyResult,
  dayCountChangedResponse,
  discardedRunPlanState,
  dryRunApplyResult,
  duplicateBodyValidationResponse,
  duplicateNotFoundResponse,
  duplicateWrongRevisionResponse,
  planRevisionArtifact,
  runPlanApiError,
  runPlanErrorCodes,
  runPlanErrorResponse,
  runPlanState,
} from './fixtures/run-plan'

describe('Atlas query and URL helpers', () => {
  it('serializes repeatable filters as repeated keys', () => {
    expect(buildQuery({ body_part: ['Upper', 'Core'], page: 2, q: 'press' })).toBe(
      '?body_part=Upper&body_part=Core&page=2&q=press',
    )
  })

  it('omits empty values while retaining zero and false', () => {
    expect(buildQuery({ q: '', unused: undefined, page: 0, enabled: false })).toBe('?page=0&enabled=false')
  })

  it('keeps relative API and media paths same-origin by default', () => {
    expect(apiUrl('/api/atlas/meta')).toBe('/api/atlas/meta')
    expect(mediaUrl('/media/muscles/soleus.png')).toBe('/media/muscles/soleus.png')
    expect(mediaUrl(null)).toBeNull()
  })
})

// ---------------------------------------------------------------------------------- run plan

type FetchCall = [string, RequestInit]

function fakeResponse(status: number, body: unknown, statusText = ''): Response {
  const text = typeof body === 'string' ? body : JSON.stringify(body)
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text: async () => text,
    json: async () => JSON.parse(text) as unknown,
  } as Response
}

function stubFetch(status: number, body: unknown, statusText = '') {
  const fetchMock = vi.fn(async () => fakeResponse(status, body, statusText))
  vi.stubGlobal('fetch', fetchMock)
  return {
    call: (index = 0): FetchCall => fetchMock.mock.calls[index] as unknown as FetchCall,
    body: (index = 0): unknown => JSON.parse(String((fetchMock.mock.calls[index] as unknown as FetchCall)[1].body)),
  }
}

async function caught(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof ApiError) return error
    throw error
  }
  throw new Error('expected the request to fail')
}

describe('run-plan API client (T-FE-API-01: URLs and methods)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reads the run-plan state', async () => {
    const fetchMock = stubFetch(200, runPlanState())
    const state = await executionApi.runPlan(14)
    expect(fetchMock.call()[0]).toBe('/api/v1/exec/plan-runs/14/run-plan')
    expect(fetchMock.call()[1].method).toBeUndefined()
    expect(state.draft.lock_version).toBe(7)
    expect(state.history.map((entry) => entry.origin)).toEqual(['applied', 'copied_from_library'])
  })

  it('reads one revision of the run plan', async () => {
    const fetchMock = stubFetch(200, planRevisionArtifact())
    const revision = await executionApi.runPlanRevision(14, 88)
    expect(fetchMock.call()[0]).toBe('/api/v1/exec/plan-runs/14/run-plan/revisions/88')
    expect(revision).toMatchObject({ status: 'RELEASED', scope: 'run', plan_run_id: 14 })
  })

  it('posts Apply and Discard to their run-plan routes', async () => {
    let fetchMock = stubFetch(200, applyResult())
    await executionApi.applyRunPlan(14, applyRequest())
    expect(fetchMock.call()[0]).toBe('/api/v1/exec/plan-runs/14/run-plan/apply')
    expect(fetchMock.call()[1].method).toBe('POST')
    expect(new Headers(fetchMock.call()[1].headers).get('Content-Type')).toBe('application/json')

    fetchMock = stubFetch(200, discardedRunPlanState())
    const state = await executionApi.discardRunPlan(14, { draft_lock_version: 7 })
    expect(fetchMock.call()[0]).toBe('/api/v1/exec/plan-runs/14/run-plan/discard')
    expect(fetchMock.call()[1].method).toBe('POST')
    expect(state.draft).toMatchObject({ lock_version: 8, has_unapplied_changes: false })
  })

  it('duplicates a plan with an empty body by default and with the promotion body when given', async () => {
    let fetchMock = stubFetch(201, planArtifact())
    await plansApi.duplicate(41)
    expect(fetchMock.call()[0]).toBe('/api/plans/41/duplicate')
    expect(fetchMock.call()[1].method).toBe('POST')
    expect(fetchMock.body()).toEqual({})

    fetchMock = stubFetch(201, planArtifact())
    await plansApi.duplicate(41, { name: 'PPL upper focus — after cycle 1', source_revision_id: 88 })
    expect(fetchMock.body()).toEqual({ name: 'PPL upper focus — after cycle 1', source_revision_id: 88 })
  })
})

describe('run-plan API client (T-FE-API-02: request bodies)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends the versions, the note and dry_run exactly as given', async () => {
    let fetchMock = stubFetch(200, dryRunApplyResult())
    const preview = await executionApi.applyRunPlan(14, { ...applyRequest(), dry_run: true })
    expect(fetchMock.body()).toEqual({
      draft_lock_version: 7,
      expected_applied_revision_id: 88,
      note: 'Pec deck removed from the gym',
      dry_run: true,
    })
    expect(preview.applied_revision?.plan_revision_id).toBeNull()

    fetchMock = stubFetch(200, applyResult())
    await executionApi.applyRunPlan(14, applyRequest())
    expect(fetchMock.body()).toEqual(applyRequest())
  })

  it('leaves optional Apply fields out when the caller omits them', async () => {
    const fetchMock = stubFetch(200, applyResult())
    await executionApi.applyRunPlan(14, { draft_lock_version: 7, expected_applied_revision_id: 88 })
    expect(fetchMock.body()).toEqual({ draft_lock_version: 7, expected_applied_revision_id: 88 })
  })

  it('sends only the lock version to Discard', async () => {
    const fetchMock = stubFetch(200, discardedRunPlanState())
    await executionApi.discardRunPlan(14, { draft_lock_version: 7 })
    expect(fetchMock.body()).toEqual({ draft_lock_version: 7 })
  })
})

describe('API errors (T-FE-API-03: both conventions)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it.each(runPlanErrorCodes)('parses the Execution envelope of %s', async (code) => {
    const { status, body } = runPlanErrorResponse(code)
    stubFetch(status, body)
    const error = await caught(executionApi.applyRunPlan(14, applyRequest()))
    expect(error.status).toBe(status)
    expect(error.code).toBe(code)
    expect(error.message).toBe(body.error.message)
    expect(error.envelope).toEqual(body.error)
    expect(error.errorDetails).toEqual(body.error.details)
    expect(error.detail).toBeNull()
    expect(isApiErrorCode(error, code)).toBe(true)
    expect(runPlanError(error, code)).toEqual(body.error.details)
  })

  it('types the details of the conflict and validation codes', async () => {
    stubFetch(409, runPlanErrorResponse('draft_version_conflict').body)
    const conflict = await caught(executionApi.discardRunPlan(14, { draft_lock_version: 7 }))
    expect(runPlanError(conflict, 'draft_version_conflict')?.current_lock_version).toBe(9)
    expect(runPlanError(conflict, 'run_plan_revision_conflict')).toBeNull()

    stubFetch(409, runPlanErrorResponse('run_plan_revision_conflict').body)
    const stale = await caught(executionApi.applyRunPlan(14, applyRequest()))
    expect(runPlanError(stale, 'run_plan_revision_conflict')).toEqual({ current_applied_revision_id: 95, current_revision_no: 4 })

    stubFetch(409, runPlanErrorResponse('run_plan_not_modifiable').body)
    const ended = await caught(executionApi.applyRunPlan(14, applyRequest()))
    expect(runPlanError(ended, 'run_plan_not_modifiable')?.run_status).toBe('completed')

    const dayCount = dayCountChangedResponse()
    stubFetch(dayCount.status, dayCount.body)
    const notExecutable = await caught(executionApi.applyRunPlan(14, applyRequest()))
    const details = runPlanError(notExecutable, 'run_plan_not_executable')
    expect(details?.issues[0]).toMatchObject({ code: 'day_count_changed', path: 'days' })
    expect([details?.expected_days, details?.actual_days]).toEqual([7, 6])
    expect(notExecutable.message.startsWith('These changes cannot be applied to the run yet.')).toBe(true)
  })

  it('exposes the request-validation issues of the Execution envelope', async () => {
    const { status, body } = runPlanErrorResponse('request_validation')
    stubFetch(status, body)
    const error = await caught(executionApi.applyRunPlan(14, { ...applyRequest(), draft_lock_version: 0 }))
    expect(error.validationIssues).toEqual(body.error.details.issues)
  })

  it('treats an envelope without details as empty details', async () => {
    stubFetch(404, { error: { code: 'plan_run_not_found', message: 'Plan run 14 was not found' } })
    const error = await caught(executionApi.runPlan(14))
    expect(error.errorDetails).toEqual({})
    expect(runPlanError(error, 'plan_run_not_found')).toEqual({})
  })

  it('parses the Plans API string detail without an envelope', async () => {
    for (const response of [duplicateNotFoundResponse(), duplicateWrongRevisionResponse()]) {
      stubFetch(response.status, response.body)
      const error = await caught(plansApi.duplicate(41, { source_revision_id: 99 }))
      expect(error.status).toBe(response.status)
      expect(error.message).toBe(response.body.detail)
      expect(error.detail).toBe(response.body.detail)
      expect(error.code).toBeNull()
      expect(error.envelope).toBeNull()
      expect(error.errorDetails).toBeNull()
      expect(error.validationIssues).toEqual([])
      expect(runPlanError(error, 'plan_run_not_found')).toBeNull()
    }
  })

  it("turns FastAPI's 422 issue list into a readable message and keeps the issues", async () => {
    const response = duplicateBodyValidationResponse()
    stubFetch(response.status, response.body)
    const error = await caught(plansApi.duplicate(41, { name: '' }))
    expect(error.message).toBe('String should have at least 1 character')
    expect(error.detail).toEqual(response.body.detail)
    expect(error.validationIssues[0]?.loc).toEqual(['body', 'name'])
  })

  it('keeps a non-JSON proxy error as text', async () => {
    stubFetch(502, '<html>Bad gateway</html>', 'Bad Gateway')
    const error = await caught(executionApi.runPlan(14))
    expect(error.message).toBe('Bad Gateway')
    expect(error.details).toBe('<html>Bad gateway</html>')
    expect(error.code).toBeNull()
    expect(error.detail).toBeNull()
  })

  it('reads the error code of a fixture-built error like a received one', () => {
    const error = runPlanApiError('run_plan_unchanged')
    expect(error.status).toBe(422)
    expect(isApiErrorCode(error, 'run_plan_unchanged')).toBe(true)
    expect(isApiErrorCode(new Error('x'), 'run_plan_unchanged')).toBe(false)
  })
})
