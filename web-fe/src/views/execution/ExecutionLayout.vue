<script setup lang="ts">
import { computed, onMounted, provide, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'

import { executionApi } from '@/api/execution'
import type { PlanRunListItem, PlanRunOverview } from '@/api/execution-types'
import ErrorState from '@/components/common/ErrorState.vue'
import ExecutionSkeleton from '@/components/execution/ExecutionSkeleton.vue'
import RunManagerDialog from '@/components/execution/RunManagerDialog.vue'
import { executionContextKey } from '@/features/execution/context'
import { useExecutionCycleLabels } from '@/features/execution/cycle-labels'
import { executionDate } from '@/features/execution/format'
import { RUN_PLAN_UI_ENABLED } from '@/features/execution/run-plan-flag'
import { runPlanLine } from '@/features/execution/run-plan-line'

const props = withDefaults(defineProps<{ runId: string; runPlanUi?: boolean }>(), {
  runPlanUi: RUN_PLAN_UI_ENABLED,
})
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const numericRunId = computed(() => Number(props.runId))
const runIdRef = ref(numericRunId.value)
const overview = ref<PlanRunOverview | null>(null)
const cycle = useExecutionCycleLabels(() => overview.value?.run.microcycle_duration_days)
const runs = ref<PlanRunListItem[]>([])
const loading = ref(true)
const error = ref<string | null>(null)
const managerOpen = ref(false)

const activeTab = computed(() => {
  if (route.name === 'execution-overview') return 'overview'
  if (route.name === 'execution-timeline') return 'timeline'
  if (route.name === 'execution-loads') return 'loads'
  if (route.name === 'execution-run-plan') return 'run-plan'
  return 'analysis'
})

/** Which plan the run executes: its own copy, and where that was copied from (`05` §2.2). */
const planLine = computed(() => {
  if (!overview.value) return ''
  const { run } = overview.value
  return props.runPlanUi
    ? runPlanLine(run, t)
    : t('execution.run.from', { plan: `${run.plan.code} · ${run.plan.name}` })
})

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const [runOverview, runList] = await Promise.all([
      executionApi.overview(numericRunId.value),
      executionApi.runs(),
    ])
    overview.value = runOverview
    runs.value = runList.items
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : null
  } finally {
    loading.value = false
  }
}

async function refresh(): Promise<void> {
  const id = numericRunId.value
  try {
    const [runOverview, runList] = await Promise.all([executionApi.overview(id), executionApi.runs()])
    if (id !== numericRunId.value) return
    overview.value = runOverview
    runs.value = runList.items
  } catch {
    // The run bar keeps what it shows; the tab that asked reports its own failures.
  }
}

function selectRun(event: Event): void {
  const id = Number((event.target as HTMLSelectElement).value)
  if (id && id !== numericRunId.value) void router.push({ name: 'execution-overview', params: { runId: id } })
}

async function runDeleted(deletedId: number): Promise<void> {
  runs.value = runs.value.filter((run) => run.plan_run_id !== deletedId)
  if (deletedId !== numericRunId.value) {
    await load()
    return
  }
  managerOpen.value = false
  const fallback = runs.value.find((run) => run.status === 'active')
    ?? runs.value.find((run) => run.status === 'scheduled')
    ?? runs.value[0]
  await router.replace(fallback
    ? { name: 'execution-overview', params: { runId: fallback.plan_run_id } }
    : { name: 'execution' })
}

provide(executionContextKey, { runId: runIdRef, overview, runs, loading, error, reload: load, refresh })
onMounted(() => void load())
watch(numericRunId, (value) => { runIdRef.value = value; void load() })
</script>

<template>
  <div class="execution-module">
    <header class="execution-runbar">
      <div class="execution-runbar-inner">
        <div class="execution-run-summary">
          <span class="eyebrow">{{ $t('execution.run.eyebrow') }} · <b v-if="overview" :class="`run-${overview.run.status}`">● {{ $t(`execution.run.status.${overview.run.status}`) }}</b></span>
          <h1>{{ overview?.run.name ?? $t('execution.common.loading') }}</h1>
          <p v-if="overview">
            <span class="execution-run-plan-line">{{ planLine }}</span> ·
            {{ $t(cycle.routeCopy('execution.run.meta'), { start: executionDate(overview.run.starts_on), end: executionDate(overview.run.ends_on, { day: '2-digit', month: 'short', year: 'numeric' }), count: overview.run.microcycle_count, days: overview.run.microcycle_duration_days }) }}
          </p>
        </div>
        <div class="execution-run-actions">
          <label class="sr-only" for="execution-run-select">{{ $t('execution.run.all', { count: runs.length }) }}</label>
          <select id="execution-run-select" class="exec-select" :value="numericRunId" @change="selectRun">
            <option v-for="run in runs" :key="run.plan_run_id" :value="run.plan_run_id">{{ run.name }} · {{ $t(`execution.run.status.${run.status}`) }}</option>
          </select>
          <button class="button" type="button" :disabled="loading || !runs.length" @click="managerOpen = true">{{ $t('execution.run.manage.action') }}</button>
          <RouterLink class="button primary" :to="{ name: 'execution-new-run' }">+ {{ $t('execution.run.new') }}</RouterLink>
        </div>
      </div>
      <nav class="execution-tabs" :aria-label="$t('execution.nav')">
        <RouterLink :to="{ name: 'execution-overview', params: { runId: numericRunId } }" :aria-current="activeTab === 'overview' ? 'page' : undefined">{{ $t('execution.tabs.overview') }}</RouterLink>
        <RouterLink :to="{ name: 'execution-analysis', params: { runId: numericRunId } }" :aria-current="activeTab === 'analysis' ? 'page' : undefined">{{ $t('execution.tabs.analysis') }}<span v-if="overview" class="tab-count"> · {{ overview.analysis_readiness.workouts.reduce((sum, item) => sum + Math.max(0, item.exercises_total - item.exercises_prescribed), 0) }}</span></RouterLink>
        <RouterLink :to="{ name: 'execution-timeline', params: { runId: numericRunId } }" :aria-current="activeTab === 'timeline' ? 'page' : undefined">{{ $t('execution.tabs.timeline') }}</RouterLink>
        <RouterLink :to="{ name: 'execution-loads', params: { runId: numericRunId } }" :aria-current="activeTab === 'loads' ? 'page' : undefined">{{ $t('execution.tabs.loads') }}</RouterLink>
        <RouterLink v-if="runPlanUi" :to="{ name: 'execution-run-plan', params: { runId: numericRunId } }" :aria-current="activeTab === 'run-plan' ? 'page' : undefined">{{ $t('execution.tabs.runPlan') }}<span v-if="overview?.run.has_unapplied_changes" class="tab-dot" role="img" :aria-label="$t('execution.runPlan.unappliedDot')" /></RouterLink>
      </nav>
    </header>
    <ExecutionSkeleton v-if="loading" class="page-wrap" />
    <ErrorState v-else-if="error || !overview" class="page-wrap" :title="$t('execution.run.loadError')" :message="error || $t('execution.run.listError')" @retry="load" />
    <RouterView v-else />
    <RunManagerDialog
      v-if="managerOpen"
      :runs="runs"
      :current-run-id="numericRunId"
      @close="managerOpen = false"
      @deleted="runDeleted"
      @cancelled="load"
    />
  </div>
</template>
