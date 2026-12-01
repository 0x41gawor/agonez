<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { onBeforeRouteLeave, onBeforeRouteUpdate, routerKey } from 'vue-router'

import type { RunPlanApplyResult, RunPlanIssue } from '@/api/execution-types'
import type { PlanAIExportResult } from '@/api/plan-export-types'
import { plansApi } from '@/api/plans'
import ErrorState from '@/components/common/ErrorState.vue'
import RunPlanPromoteDialog from '@/components/execution/run-plan/RunPlanPromoteDialog.vue'
import PlanExportDialog from '@/components/plans/PlanExportDialog.vue'
import PlanEditor from '@/components/plans/PlanEditor.vue'
import PlanGuidanceCoach from '@/components/plans/PlanGuidanceCoach.vue'
import RunPlanContextBanner from '@/components/plans/RunPlanContextBanner.vue'
import PlanAnalysis from '@/components/plans/analysis/PlanAnalysis.vue'
import { usePlanAnalysis } from '@/composables/usePlanAnalysis'
import { usePlanDraft } from '@/composables/usePlanDraft'
import { runPlanEditorRedirect } from '@/features/execution/run-plan-flag'
import { DEFAULT_PLAN_EXPORT_REQUEST } from '@/features/plans/export'
import { evaluatePlanGuidance, type PlanGuidanceTarget } from '@/features/plans/guidance'
import type { GlanceEditorTarget } from '@/features/plans/glance'
import {
  appliedSummary,
  issueEditorTarget,
  mapServerIssues,
  type AppliedSummary,
  type RunPlanApplyDialogBindings,
  type RunPlanEditorContext,
} from '@/features/plans/run-plan'
import { useAtlasCatalogStore } from '@/stores/atlasCatalog'
import { useLocaleStore } from '@/stores/locale'
import { useProgressionModelStore } from '@/stores/progressionModels'

/** `runContext` turns the library editor into the editor of a run's own plan (`05` §4). */
const props = defineProps<{ planId: string; runContext?: RunPlanEditorContext }>()
defineSlots<{ 'apply-dialog'?: (props: RunPlanApplyDialogBindings) => unknown }>()
const { t } = useI18n()
const numericPlanId = computed(() => Number(props.planId))
const editor = usePlanDraft(numericPlanId)
const catalog = useAtlasCatalogStore()
const locale = useLocaleStore()
const progressionModels = useProgressionModelStore()
const activeTab = ref<'PLAN' | 'ANALYSIS'>('PLAN')
const planView = ref<'editor' | 'glance'>(
  new URLSearchParams(window.location.search).get('view') === 'glance' ? 'glance' : 'editor',
)
const planEditor = ref<{ focusEditorTarget: (target: GlanceEditorTarget) => Promise<void> } | null>(null)
const analysisVisited = ref(false)
const persistedLockVersion = computed(() => editor.draft.value?.lock_version ?? null)
const analysis = usePlanAnalysis(numericPlanId, persistedLockVersion, editor.dirty)
const exporting = ref(false)
const exportError = ref<string | null>(null)
const exportDocument = ref<PlanAIExportResult | null>(null)
const exportOpen = ref(false)
const guidanceItems = computed(() =>
  editor.draft.value ? evaluatePlanGuidance(editor.draft.value) : [],
)
// A run plan opened at `/plans/:planId` belongs in its run's editor, whose route exists only
// while the run-plan UI is on.
const router = inject(routerKey, null)
const redirect = computed(() => {
  if (props.runContext || !router || !editor.ownership.value) return null
  return runPlanEditorRedirect(editor.ownership.value, router.hasRoute('execution-run-plan-editor'))
})
const initialLoading = computed(() =>
  redirect.value !== null
  || editor.loading.value
  || (catalog.loading && catalog.loadedLocale === null),
)
const initialLoadError = computed(() => editor.loadError.value ?? (
  catalog.loadedLocale === null ? catalog.error?.message ?? null : null
))

const runState = computed(() => props.runContext?.state.value ?? null)
/** Set while the run-plan state could not be re-fetched, so it may be out of date. */
const runStateError = ref<string | null>(null)
const applyOpen = ref(false)
const preparingApply = ref(false)
const promoteOpen = ref(false)
const preparingPromote = ref(false)
/** "Save as new plan…" was asked for with unsaved edits. */
const saveFirst = ref(false)
const applied = ref<AppliedSummary | null>(null)
const notApplied = computed(() =>
  !editor.dirty.value
  && !runStateError.value
  && Boolean(runState.value?.draft.has_unapplied_changes),
)
const canApply = computed(() =>
  Boolean(editor.draft.value)
  && Boolean(runState.value?.modifiable)
  && !editor.saving.value
  && !editor.conflict.value
  && !preparingApply.value
  && !preparingPromote.value
  && !promoteOpen.value
  // With an outdated state the server decides whether there is anything to apply.
  && (editor.dirty.value
    || Boolean(runState.value?.draft.has_unapplied_changes)
    || runStateError.value !== null),
)
const canPromote = computed(() =>
  Boolean(editor.draft.value)
  && !editor.saving.value
  && !editor.conflict.value
  && !preparingApply.value
  && !preparingPromote.value
  // One run dialog at a time.
  && !applyOpen.value,
)
const applyDialog = computed<RunPlanApplyDialogBindings | null>(() => {
  const context = props.runContext
  const draft = editor.draft.value
  if (!applyOpen.value || !context || !draft) return null
  return {
    state: context.state.value,
    refresh: fetchRunState,
    draftLockVersion: draft.lock_version,
    onApplied: (result) => void finishApply(result),
    onDraftConflict: showDraftConflict,
    // The dialog closed on news about the run, which the editor has to learn too.
    onNotModifiable: () => void refreshRunState(),
    onUnchanged: () => void refreshRunState(),
    onShowIssues: (issues) => void showServerIssues(issues),
    onClose: () => { applyOpen.value = false },
  }
})

const saveStatus = computed(() => {
  if (editor.saving.value) return t('plans.creatorView.statuses.saving')
  if (editor.conflict.value) return t('plans.creatorView.statuses.conflict')
  if (editor.saveError.value) return t('plans.creatorView.statuses.failed')
  if (editor.dirty.value) return t('plans.creatorView.statuses.unsaved')
  if (notApplied.value) return t('plans.runContext.notApplied')
  if (editor.savedAt.value) return t('plans.creatorView.statuses.saved')
  return t('plans.creatorView.statuses.current')
})

function handleShortcut(event: KeyboardEvent): void {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault()
    // An open run dialog works on the saved version; saving again would change it underneath.
    if (!applyOpen.value && !promoteOpen.value) void savePlan()
  }
}

function discardDerivedResults(): void {
  analysis.markStale()
  exportDocument.value = null
  exportOpen.value = false
}

/** Re-fetches the run-plan state; rejects when that fails. Does nothing in the library editor. */
async function fetchRunState(): Promise<void> {
  await props.runContext?.refresh()
  runStateError.value = null
}

async function refreshRunState(): Promise<void> {
  try {
    await fetchRunState()
  } catch (caught) {
    runStateError.value = caught instanceof Error ? caught.message : String(caught)
  }
}

async function savePlan(): Promise<boolean> {
  const saved = await editor.save()
  if (saved) {
    discardDerivedResults()
    applied.value = null
    saveFirst.value = false
    await refreshRunState()
  }
  return saved
}

/** "Apply to run…": the dialog works on a saved working copy and a current state (`05` §4.2). */
async function startApply(): Promise<void> {
  if (!canApply.value) return
  preparingApply.value = true
  applied.value = null
  try {
    if (!editor.dirty.value) await refreshRunState()
    else if (!(await savePlan())) return
    applyOpen.value = !editor.dirty.value
      && runStateError.value === null
      && Boolean(runState.value?.modifiable)
  } finally {
    preparingApply.value = false
  }
}

/**
 * "Save as new plan…" (`05` §7). The working copy it can save is the stored one, so unsaved edits
 * are saved first, by the athlete; the dialog opens on a current state that matches the editor.
 */
async function startPromote(): Promise<void> {
  if (!canPromote.value) return
  saveFirst.value = editor.dirty.value
  if (saveFirst.value) return
  preparingPromote.value = true
  try {
    await refreshRunState()
    const state = runState.value
    const draft = editor.draft.value
    if (runStateError.value !== null || !state || !draft) return
    if (editor.dirty.value) {
      saveFirst.value = true
    } else if (state.draft.lock_version !== draft.lock_version) {
      // Saved elsewhere: "the working copy" is no longer what the editor shows.
      editor.conflict.value = true
    } else {
      promoteOpen.value = true
    }
  } finally {
    preparingPromote.value = false
  }
}

async function finishApply(result: RunPlanApplyResult): Promise<void> {
  applied.value = appliedSummary(result)
  discardDerivedResults()
  // Apply renumbered the working copy and bumped its lock version.
  await editor.reloadLatest()
  await refreshRunState()
}

function showDraftConflict(): void {
  editor.conflict.value = true
}

async function showServerIssues(issues: RunPlanIssue[]): Promise<void> {
  const draft = editor.draft.value
  if (!draft) return
  const mapped = mapServerIssues(draft, issues)
  editor.validationIssues.value = mapped
  const first = mapped[0]
  if (!first) return
  const target = issueEditorTarget(draft, first.path)
  showPlan()
  if (target) {
    await openEditorTarget(target)
  } else {
    replacePlanView('editor')
    reviewGuidance('days')
  }
}

async function exportPlan(): Promise<void> {
  if (exporting.value || !editor.draft.value) return
  exporting.value = true
  exportError.value = null
  try {
    exportDocument.value = await plansApi.exportDraft(
      numericPlanId.value,
      DEFAULT_PLAN_EXPORT_REQUEST,
    )
    exportOpen.value = true
  } catch (caught) {
    exportError.value =
      caught instanceof Error ? caught.message : t('plans.creatorView.exportFallbackError')
  } finally {
    exporting.value = false
  }
}

function showPlan(): void {
  activeTab.value = 'PLAN'
}

function showAnalysis(): void {
  activeTab.value = 'ANALYSIS'
  analysisVisited.value = true
  void analysis.activate()
}

function replacePlanView(view: 'editor' | 'glance'): void {
  planView.value = view
  const url = new URL(window.location.href)
  if (view === 'glance') url.searchParams.set('view', 'glance')
  else url.searchParams.delete('view')
  window.history.replaceState(window.history.state, '', url)
}

function syncPlanViewFromLocation(): void {
  planView.value = new URLSearchParams(window.location.search).get('view') === 'glance' ? 'glance' : 'editor'
}

async function openEditorTarget(target: GlanceEditorTarget): Promise<void> {
  replacePlanView('editor')
  await nextTick()
  await planEditor.value?.focusEditorTarget(target)
}

function reloadAfterConflict(): void {
  if (!window.confirm(t('plans.creatorView.confirmReload'))) return
  applied.value = null
  saveFirst.value = false
  void editor.reloadLatest()
  void refreshRunState()
}

function reviewGuidance(target: PlanGuidanceTarget): void {
  showPlan()
  requestAnimationFrame(() => {
    const element = document.getElementById(`plan-${target}`)
    if (!element) return
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    element.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' })
    element.focus({ preventScroll: true })
  })
}

function loadPage(): void {
  void Promise.all([editor.load(), catalog.load(), progressionModels.load()])
}

function confirmLeave(): boolean {
  if (!editor.dirty.value) return true
  return window.confirm(t('plans.creatorView.confirmLeave'))
}

onBeforeRouteLeave(confirmLeave)
if (props.runContext) {
  // Another run's editor is the same route, so leaving this plan is a route update.
  onBeforeRouteUpdate((to, from) => to.params.runId === from.params.runId || confirmLeave())
}

onMounted(() => {
  window.addEventListener('keydown', handleShortcut)
  window.addEventListener('popstate', syncPlanViewFromLocation)
  loadPage()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleShortcut)
  window.removeEventListener('popstate', syncPlanViewFromLocation)
})

watch(redirect, (target) => {
  if (target) void router?.replace(target)
})
// A save or Apply refused as stale usually means the plan was applied elsewhere.
watch(() => editor.conflict.value, (conflict) => {
  if (conflict) void refreshRunState()
})
watch(() => locale.current, () => {
  void catalog.load(true)
  void progressionModels.load(true)
})
</script>

<template>
  <div class="plan-creator-page" :class="{ 'run-context': runContext }">
    <div class="plan-creator-sticky">
      <div class="plan-creator-toolbar page-wrap">
        <div class="plan-title-cluster">
          <RouterLink
            class="plan-back"
            :to="runContext ? { name: 'execution-run-plan', params: { runId: runContext.runId } } : '/plans'"
            :aria-label="runContext ? $t('plans.runContext.back') : $t('plans.creatorView.back')"
          >←</RouterLink>
          <div>
            <span class="eyebrow">{{ runContext ? $t('plans.runContext.eyebrow', { run: runContext.runName }) : $t('plans.creator') }}</span>
            <h1>{{ editor.draft.value?.name || $t('plans.creatorView.fallbackTitle') }}</h1>
          </div>
        </div>
        <div class="save-cluster">
          <span class="save-state" :class="{ dirty: editor.dirty.value, conflict: editor.conflict.value, unapplied: notApplied }">
            <span class="status-dot" />{{ saveStatus }}
          </span>
          <button
            class="button export-plan-button"
            type="button"
            :disabled="!editor.draft.value || exporting"
            :title="$t('plans.creatorView.exportTitle')"
            @click="exportPlan"
          >
            {{ exporting ? $t('plans.creatorView.preparing') : $t('plans.creatorView.exportJson') }}
          </button>
          <button
            v-if="runState"
            class="button promote-run-button"
            type="button"
            :disabled="!canPromote"
            @click="startPromote"
          >
            {{ $t('execution.runPlan.promote') }}
          </button>
          <button
            class="button save-button"
            :class="{ primary: !runState?.modifiable }"
            type="button"
            :disabled="!editor.draft.value || editor.saving.value || !editor.dirty.value"
            @click="savePlan"
          >
            {{ editor.saving.value ? $t('plans.creatorView.statuses.saving') : $t(runContext ? 'plans.runContext.saveDraft' : 'plans.creatorView.savePlan') }}
            <span class="save-shortcut mono">Ctrl S</span>
          </button>
          <button
            v-if="runState?.modifiable"
            class="button primary apply-run-button"
            type="button"
            :disabled="!canApply"
            @click="startApply"
          >
            {{ $t('plans.runContext.apply') }}
          </button>
        </div>
      </div>
      <nav class="plan-tabs" :aria-label="$t('plans.creatorView.navigation')">
        <button
          type="button"
          :class="{ active: activeTab === 'PLAN' }"
          :aria-current="activeTab === 'PLAN' ? 'page' : undefined"
          @click="showPlan"
        >
          {{ $t('plans.creatorView.planTab') }}
        </button>
        <button
          type="button"
          :class="{ active: activeTab === 'ANALYSIS' }"
          :aria-current="activeTab === 'ANALYSIS' ? 'page' : undefined"
          @click="showAnalysis"
        >
          {{ $t('plans.creatorView.analysisTab') }}
          <small v-if="analysis.stale.value">{{ $t('plans.creatorView.stale') }}</small>
        </button>
        <button type="button" disabled :title="$t('plans.creatorView.modulationPlanned')">
          {{ $t('plans.creatorView.modulationTab') }} <small>{{ $t('plans.creatorView.later') }}</small>
        </button>
      </nav>
    </div>

    <main
      class="page-wrap plan-creator-content"
      :class="{ 'glance-workspace-active': activeTab === 'PLAN' && planView === 'glance' }"
    >
      <RunPlanContextBanner v-if="runState" :state="runState" />
      <div v-if="runContext && applied" class="plan-inline-success" role="status">
        <span>
          {{ applied.sessions === null
            ? $t('execution.runPlan.apply.successPlain', { revision: applied.revision })
            : $t('execution.runPlan.apply.success', { revision: applied.revision, count: applied.sessions }, applied.sessions) }}
        </span>
        <RouterLink :to="{ name: 'execution-run-plan', params: { runId: runContext.runId } }">
          {{ $t('plans.runContext.viewRunPlan') }}
        </RouterLink>
      </div>
      <div v-if="saveFirst && editor.dirty.value" class="plan-inline-error save-first" role="alert">
        <span>{{ $t('plans.runContext.saveFirst') }}</span>
        <button type="button" @click="saveFirst = false">{{ $t('common.dismiss') }}</button>
      </div>
      <div v-if="runStateError !== null" class="plan-inline-error" role="alert">
        <span>{{ $t('plans.runContext.refreshFailed', { message: runStateError }) }}</span>
        <button type="button" @click="refreshRunState">{{ $t('common.retry') }}</button>
      </div>
      <div v-if="editor.conflict.value" class="conflict-banner" role="alert">
        <div>
          <strong>{{ $t('plans.creatorView.conflictTitle') }}</strong>
          <p>{{ $t('plans.creatorView.conflictBody') }}</p>
        </div>
        <button class="button" type="button" @click="reloadAfterConflict">{{ $t('plans.creatorView.reloadLatest') }}</button>
      </div>
      <div v-else-if="editor.saveError.value" class="plan-inline-error" role="alert">
        <span>{{ editor.saveError.value }}</span>
        <button type="button" @click="editor.saveError.value = null">{{ $t('common.dismiss') }}</button>
      </div>
      <div v-else-if="exportError" class="plan-inline-error" role="alert">
        <span>{{ $t('plans.creatorView.exportFailed', { message: exportError }) }}</span>
        <button type="button" @click="exportError = null">{{ $t('common.dismiss') }}</button>
      </div>

      <div v-if="initialLoading" class="plan-editor-loading" :aria-label="$t('plans.creatorView.loading')">
        <div class="skeleton" />
        <div class="skeleton tall" />
      </div>
      <ErrorState
        v-else-if="initialLoadError"
        :title="$t('plans.creatorView.loadError')"
        :message="initialLoadError"
        @retry="loadPage"
      />
      <template v-else-if="editor.draft.value">
        <PlanEditor
          ref="planEditor"
          v-show="activeTab === 'PLAN'"
          v-model="editor.draft.value"
          :plan-view="planView"
          :exercises="catalog.exercises"
          :muscles="catalog.muscles"
          :progression-models="progressionModels.items"
          :issues="editor.validationIssues.value"
          :lock-day-structure="Boolean(runContext)"
          @update:plan-view="replacePlanView"
          @open-editor="openEditorTarget"
        />
        <PlanAnalysis
          v-if="analysisVisited"
          v-show="activeTab === 'ANALYSIS'"
          v-model:phase="analysis.selectedPhase.value"
          v-model:etu-mode="analysis.etuMode.value"
          v-model:etu-time-basis="analysis.etuTimeBasis.value"
          :result="analysis.result.value"
          :loading="analysis.loading.value"
          :error="analysis.error.value"
          :stale="analysis.stale.value"
          :dirty="editor.dirty.value"
          :lock-mismatch="analysis.lockVersionMismatch.value"
          :selected-day="analysis.selectedDay.value"
          :selected-day-id="analysis.selectedDayId.value"
          :muscle-contributions-by-slug="analysis.muscleContributionsBySlug.value"
          :joint-contributions-by-slug="analysis.jointContributionsBySlug.value"
          :muscles="catalog.muscles"
          :exercises="catalog.exercises"
          @refresh="analysis.refresh"
          @save="savePlan"
          @show-plan="showPlan"
          @select-day="analysis.selectDay"
        />
      </template>
    </main>
    <PlanExportDialog
      v-if="exportOpen && exportDocument"
      :document="exportDocument"
      :editor-dirty="editor.dirty.value"
      @close="exportOpen = false"
    />
    <PlanGuidanceCoach
      :active="activeTab === 'PLAN' && planView === 'editor'"
      :items="guidanceItems"
      @review="reviewGuidance"
    />
    <slot v-if="applyDialog" name="apply-dialog" v-bind="applyDialog" />
    <RunPlanPromoteDialog
      v-if="promoteOpen && runContext && runState"
      :state="runState"
      :run-name="runContext.runName"
      @close="promoteOpen = false"
    />
  </div>
</template>
