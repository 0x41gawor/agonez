import { ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { plansApi } from '@/api/plans'
import { usePlanDraft } from '@/composables/usePlanDraft'
import { planArtifact } from './fixtures/plans'

vi.mock('@/api/plans', () => ({
  plansApi: {
    draft: vi.fn(),
    saveDraft: vi.fn(),
  },
}))

describe('usePlanDraft save orchestration', () => {
  beforeEach(() => {
    vi.mocked(plansApi.draft).mockReset()
    vi.mocked(plansApi.saveDraft).mockReset()
    vi.mocked(plansApi.draft).mockResolvedValue(planArtifact())
  })

  it('replaces editor state with the successful server response and new lock version', async () => {
    const state = usePlanDraft(ref(11))
    await state.load()
    state.draft.value!.name = 'Edited plan'
    vi.mocked(plansApi.saveDraft).mockImplementation(async (_planId, payload) => ({
      ...payload,
      image_url: null,
      scope: 'library',
      source_plan_id: null,
      plan_run_id: null,
      lock_version: payload.lock_version + 1,
    }))

    expect(state.dirty.value).toBe(true)
    expect(await state.save()).toBe(true)
    expect(state.draft.value?.lock_version).toBe(5)
    expect(state.draft.value?.name).toBe('Edited plan')
    expect(state.dirty.value).toBe(false)
    expect(plansApi.draft).toHaveBeenCalledOnce()
  })

  it('keeps local edits and exposes a conflict instead of silently overwriting', async () => {
    const state = usePlanDraft(ref(11))
    await state.load()
    state.draft.value!.name = 'Unsaved local name'
    vi.mocked(plansApi.saveDraft).mockRejectedValue(
      new ApiError('Draft changed', 409, { current_lock_version: 5 }),
    )

    expect(await state.save()).toBe(false)
    expect(state.conflict.value).toBe(true)
    expect(state.draft.value?.name).toBe('Unsaved local name')
    expect(state.draft.value?.lock_version).toBe(4)
    expect(state.dirty.value).toBe(true)
  })
})
