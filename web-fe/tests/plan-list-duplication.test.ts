import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { plansApi } from '@/api/plans'
import type { PlanSummary } from '@/api/plan-types'
import PlanListView from '@/views/PlanListView.vue'
import { planArtifact } from './fixtures/plans'

vi.mock('@/api/plans', () => ({
  plansApi: {
    list: vi.fn(),
    create: vi.fn(),
    duplicate: vi.fn(),
    delete: vi.fn(),
  },
}))

const source: PlanSummary = {
  id: 11,
  name: 'PPLPP',
  description: 'Five-day microcycle',
  accent: null,
  image_url: null,
  scope: 'library',
  source_plan_id: null,
  created_at: '2026-08-20T10:00:00Z',
  updated_at: '2026-08-21T10:00:00Z',
  draft_revision_id: 21,
  draft_lock_version: 4,
}

const duplicate: PlanSummary = {
  ...source,
  id: 12,
  name: 'PPLPP copy',
  draft_revision_id: 22,
  draft_lock_version: 1,
}

function testRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/plans', name: 'plans', component: PlanListView },
      { path: '/plans/:planId', name: 'plan-editor', component: { template: '<div />' } },
    ],
  })
}

describe('My Plans deep-copy interaction', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('duplicates from a card, refreshes the list, and offers the independent copy', async () => {
    vi.mocked(plansApi.list)
      .mockResolvedValueOnce({ items: [source] })
      .mockResolvedValueOnce({ items: [duplicate, source] })
    vi.mocked(plansApi.duplicate).mockResolvedValue({
      ...planArtifact(),
      id: duplicate.id,
      revision_id: duplicate.draft_revision_id!,
      lock_version: 1,
      name: duplicate.name,
    })
    const router = testRouter()
    await router.push('/plans')
    const wrapper = mount(PlanListView, { global: { plugins: [router] } })
    await flushPromises()

    const action = wrapper.get('button[aria-label="Duplicate PPLPP"]')
    expect(action.element.closest('a')).toBeNull()
    await action.trigger('click')
    await flushPromises()

    expect(plansApi.duplicate).toHaveBeenCalledWith(11)
    expect(plansApi.list).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('PPLPP copy')
    expect(wrapper.get('[role="status"]').text()).toContain('independent deep copy')
    expect(wrapper.get('[role="status"] a').attributes('href')).toBe('/plans/12')
  })

  it('still sends an empty body, so the server copies the draft and names it', async () => {
    const real = await vi.importActual<typeof import('@/api/plans')>('@/api/plans')
    vi.mocked(plansApi.duplicate).mockImplementation(real.plansApi.duplicate)
    vi.mocked(plansApi.list).mockResolvedValue({ items: [source] })
    const fetch = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ ...planArtifact(), id: duplicate.id, name: duplicate.name }),
      { status: 201, headers: { 'Content-Type': 'application/json' } },
    ))
    vi.stubGlobal('fetch', fetch)
    const router = testRouter()
    await router.push('/plans')
    const wrapper = mount(PlanListView, { global: { plugins: [router] } })
    await flushPromises()

    await wrapper.get('button[aria-label="Duplicate PPLPP"]').trigger('click')
    await flushPromises()

    expect(fetch).toHaveBeenCalledOnce()
    const [url, request] = fetch.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/api\/plans\/11\/duplicate$/)
    expect(request.method).toBe('POST')
    expect(request.body).toBe('{}')
    expect(wrapper.get('[role="status"] a').attributes('href')).toBe('/plans/12')
    vi.unstubAllGlobals()
  })
})
