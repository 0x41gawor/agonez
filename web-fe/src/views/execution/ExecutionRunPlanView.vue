<script setup lang="ts">
import { computed, inject, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import { executionApi, runPlanError } from '@/api/execution'
import type { RunPlanApplyResult, RunPlanHistoryEntry, RunPlanState } from '@/api/execution-types'
import type { PlanRevisionArtifact } from '@/api/plan-types'
import ErrorState from '@/components/common/ErrorState.vue'
import ExecutionSkeleton from '@/components/execution/ExecutionSkeleton.vue'
import RunPlanApplyDialog from '@/components/execution/run-plan/RunPlanApplyDialog.vue'
import RunPlanDefinition from '@/components/execution/run-plan/RunPlanDefinition.vue'
import RunPlanHistory from '@/components/execution/run-plan/RunPlanHistory.vue'
import RunPlanPromoteDialog from '@/components/execution/run-plan/RunPlanPromoteDialog.vue'
import RunPlanRevisionDrawer from '@/components/execution/run-plan/RunPlanRevisionDrawer.vue'
import { executionContextKey } from '@/features/execution/context'
import { appliedSummary, type AppliedSummary } from '@/features/plans/run-plan'
import { useAtlasCatalogStore } from '@/stores/atlasCatalog'
import { useLocaleStore } from '@/stores/locale'
import { formatDateTime } from '@/utils/format'

const context = inject(executionContextKey)!
const catalog = useAtlasCatalogStore()
const locale = useLocaleStore()
const router = useRouter()
const { t } = useI18n()
const state = ref<RunPlanState | null>(null)
const definition = ref<PlanRevisionArtifact | null>(null)
const loading = ref(true)
const loadError = ref<string | null>(null)
const actionError = ref<string | null>(null)
const discarding = ref(false)
const applyOpen = ref(false)
const applied = ref<AppliedSummary | null>(null)
const promoteOpen = ref(false)
const preparingPromote = ref(false)
const viewing = ref<RunPlanHistoryEntry | null>(null)
let latestRequest = 0

const source = computed(() => {
  const plan = state.value?.source_plan
  return plan ? `${plan.code} · ${plan.name}` : null
})
const showUnapplied = computed(() => Boolean(state.value?.modifiable && state.value.draft.has_unapplied_changes))

/** State and the definition of the revision it names, replaced together. */
async function fetchRunPlan(): Promise<void> {
  const request = ++latestRequest
  const runId = context.runId.value
  const next = await executionApi.runPlan(runId)
  const revision = await executionApi.runPlanRevision(runId, next.current_revision.plan_revision_id)
  if (request !== latestRequest) return
  state.value = next
  definition.value = revision
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    await fetchRunPlan()
  } catch (caught) {
    loadError.value = caught instanceof Error ? caught.message : t('execution.runPlan.loadError')
  } finally {
    loading.value = false
  }
}

/** After a change: re-reads the tab and the run bar (tab dot) while both stay on screen. */
async function reload(): Promise<void> {
  await Promise.all([
    fetchRunPlan().catch(() => { actionError.value = t('execution.runPlan.refreshFailed') }),
    context.refresh?.(),
  ])
}

function reviewAndApply(): void {
  actionError.value = null
  applied.value = null
  applyOpen.value = true
}

/**
 * Reads what `reload` reads, but rejects when the plan cannot be read: for the Apply dialog's
 * "Reload and review" and before the promote dialog opens. Nothing here shows the loading state,
 * so an open dialog stays mounted.
 */
async function refreshInPlace(): Promise<void> {
  await Promise.all([fetchRunPlan(), context.refresh?.()])
}

/** "Save as new plan…": the dialog names revisions, so they are read again first (`05` §7). */
async function startPromote(): Promise<void> {
  if (preparingPromote.value || discarding.value) return
  preparingPromote.value = true
  actionError.value = null
  try {
    await refreshInPlace()
    promoteOpen.value = true
  } catch {
    actionError.value = t('execution.runPlan.refreshFailed')
  } finally {
    preparingPromote.value = false
  }
}

async function finishApply(result: RunPlanApplyResult): Promise<void> {
  applied.value = appliedSummary(result)
  await reload()
}

function showDraftConflict(message: string): void {
  actionError.value = message
  void reload()
}

/** The issues are fixed in the editor, where "Apply to run…" highlights them. */
function openEditor(): void {
  void router.push({ name: 'execution-run-plan-editor', params: { runId: context.runId.value } })
}

/** The message for a refusal that means the shown state is out of date, or `null`. */
function staleDiscardMessage(caught: unknown): string | null {
  if (runPlanError(caught, 'draft_version_conflict')) return t('execution.runPlan.discardConflict')
  if (runPlanError(caught, 'run_plan_unchanged')) return t('execution.runPlan.nothingToDiscard')
  if (runPlanError(caught, 'run_plan_not_modifiable')) return t('execution.runPlan.discardEnded')
  return null
}

async function discard(): Promise<void> {
  const current = state.value
  if (!current || discarding.value || preparingPromote.value) return
  if (!window.confirm(t('execution.runPlan.discardConfirm', { revision: current.current_revision.revision_no }))) return
  discarding.value = true
  actionError.value = null
  applied.value = null
  try {
    await executionApi.discardRunPlan(context.runId.value, { draft_lock_version: current.draft.lock_version })
    await reload()
  } catch (caught) {
    const stale = staleDiscardMessage(caught)
    if (stale) {
      actionError.value = stale
      await reload()
    } else {
      actionError.value = caught instanceof Error ? caught.message : t('execution.runPlan.discardFailed')
    }
  } finally {
    discarding.value = false
  }
}

onMounted(() => {
  // Exercise names; without the catalog the definition falls back to slugs.
  void catalog.load()
  void load()
})
watch(() => locale.current, () => void catalog.load(true))
</script>

<template>
  <section class="page-wrap run-plan-page" data-testid="run-plan-tab">
    <ExecutionSkeleton v-if="loading" />
    <ErrorState
      v-else-if="loadError !== null || !state || !definition"
      :title="$t('execution.runPlan.loadError')"
      :message="loadError ?? $t('execution.runPlan.loadError')"
      @retry="load"
    />
    <template v-else>
      <p v-if="!state.modifiable" class="run-plan-ended panel" role="status">{{ $t('execution.runPlan.ended') }}</p>

      <header class="run-plan-head panel" :data-accent="state.run_plan.accent ?? undefined">
        <div class="run-plan-head-line">
          <span class="eyebrow">{{ $t('execution.runPlan.eyebrow') }}</span>
          <span class="run-plan-applied mono">{{ $t('execution.runPlan.applied', {
            revision: state.current_revision.revision_no,
            date: state.current_revision.released_at ? formatDateTime(state.current_revision.released_at) : '—',
          }) }}</span>
        </div>
        <h2>{{ state.run_plan.name }}</h2>
        <p>{{ source ? $t('execution.runPlan.ownership', { source }) : $t('execution.runPlan.ownershipNoSource') }}</p>
        <div class="run-plan-actions">
          <RouterLink
            class="button primary"
            :to="{ name: 'execution-run-plan-editor', params: { runId: state.plan_run_id } }"
          >{{ $t('execution.runPlan.edit') }}</RouterLink>
          <button
            class="button" type="button" data-testid="run-plan-promote"
            :disabled="discarding || preparingPromote" @click="startPromote"
          >{{ $t('execution.runPlan.promote') }}</button>
        </div>
      </header>

      <div v-if="applied" class="plan-inline-success" role="status">
        <span>
          {{ applied.sessions === null
            ? $t('execution.runPlan.apply.successPlain', { revision: applied.revision })
            : $t('execution.runPlan.apply.success', { revision: applied.revision, count: applied.sessions }, applied.sessions) }}
        </span>
        <button type="button" @click="applied = null">{{ $t('common.dismiss') }}</button>
      </div>

      <div v-if="actionError" class="plan-inline-error" role="alert">
        <span>{{ actionError }}</span>
        <button type="button" @click="actionError = null">{{ $t('common.dismiss') }}</button>
      </div>

      <div v-if="showUnapplied" class="run-plan-unapplied" data-testid="run-plan-unapplied" role="status">
        <span><i aria-hidden="true">●</i> {{ $t('execution.runPlan.unapplied') }}</span>
        <div class="run-plan-actions">
          <button class="button primary" type="button" data-testid="run-plan-review" :disabled="discarding || preparingPromote" @click="reviewAndApply">{{ $t('execution.runPlan.review') }}</button>
          <button class="button" type="button" data-testid="run-plan-discard" :disabled="discarding || preparingPromote" @click="discard">
            {{ discarding ? $t('execution.runPlan.discarding') : $t('execution.runPlan.discard') }}
          </button>
        </div>
      </div>

      <section class="run-plan-current panel" aria-labelledby="run-plan-definition-title">
        <h3 id="run-plan-definition-title" class="eyebrow">
          {{ $t('execution.runPlan.definition') }} · {{ $t('execution.runPlan.summary', { ...state.current_revision.summary }) }}
        </h3>
        <RunPlanDefinition :revision="definition" :exercises="catalog.exercises" />
      </section>

      <RunPlanHistory :history="state.history" :source="state.source_plan" @view="viewing = $event" />

      <RunPlanRevisionDrawer
        v-if="viewing"
        :key="viewing.plan_revision_id"
        :run-id="state.plan_run_id"
        :entry="viewing"
        :exercises="catalog.exercises"
        @close="viewing = null"
      />

      <!-- Outside the unapplied banner: a refresh that clears it must not unmount the dialog. -->
      <RunPlanApplyDialog
        v-if="applyOpen"
        :state="state"
        :refresh="refreshInPlace"
        @applied="finishApply"
        @draft-conflict="showDraftConflict"
        @not-modifiable="reload"
        @unchanged="reload"
        @show-issues="openEditor"
        @close="applyOpen = false"
      />

      <RunPlanPromoteDialog
        v-if="promoteOpen"
        :state="state"
        :run-name="context.overview.value?.run.name ?? state.run_plan.name"
        @close="promoteOpen = false"
      />
    </template>
  </section>
</template>
