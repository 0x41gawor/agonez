<script setup lang="ts">
// The run plan's editor (`05` §4.1): loads the run-plan state and hands PlanCreator its run
// context. Registered only while RUN_PLAN_UI_ENABLED is on.
import { onMounted, ref, shallowRef, watch } from 'vue'

import { executionApi } from '@/api/execution'
import type { RunPlanState } from '@/api/execution-types'
import ErrorState from '@/components/common/ErrorState.vue'
import ExecutionSkeleton from '@/components/execution/ExecutionSkeleton.vue'
import RunPlanApplyDialog from '@/components/execution/run-plan/RunPlanApplyDialog.vue'
import type { RunPlanEditorContext } from '@/features/plans/run-plan'
import PlanCreatorView from '@/views/PlanCreatorView.vue'

const props = defineProps<{ runId: string }>()
const context = shallowRef<RunPlanEditorContext | null>(null)
const error = ref<string | null>(null)
let latestLoad = 0

function createContext(runId: number, runName: string, initial: RunPlanState): RunPlanEditorContext {
  const state = shallowRef(initial)
  let newest = Promise.resolve()
  // Only the newest request changes the state; an overtaken one settles as the newest does.
  function refresh(): Promise<void> {
    const request: Promise<void> = executionApi.runPlan(runId).then(
      (next) => {
        if (request !== newest) return newest
        state.value = next
      },
      (caught: unknown) => {
        if (request !== newest) return newest
        throw caught
      },
    )
    newest = request
    return request
  }
  return { runId, runName, state, refresh }
}

async function load(): Promise<void> {
  const request = ++latestLoad
  const runId = Number(props.runId)
  context.value = null
  error.value = null
  try {
    // The run's name is not part of the run-plan state (`04` §1.1).
    const [state, runs] = await Promise.all([executionApi.runPlan(runId), executionApi.runs()])
    if (request !== latestLoad) return
    const run = runs.items.find((item) => item.plan_run_id === runId)
    context.value = createContext(runId, run?.name ?? state.run_plan.name, state)
  } catch (caught) {
    if (request !== latestLoad) return
    error.value = caught instanceof Error ? caught.message : String(caught)
  }
}

onMounted(() => void load())
watch(() => props.runId, () => void load())
</script>

<template>
  <PlanCreatorView
    v-if="context"
    :key="context.runId"
    :plan-id="String(context.state.value.run_plan.plan_id)"
    :run-context="context"
  >
    <template #apply-dialog="dialog"><RunPlanApplyDialog v-bind="dialog" /></template>
  </PlanCreatorView>
  <ErrorState
    v-else-if="error !== null"
    class="page-wrap"
    :title="$t('plans.runContext.loadError')"
    :message="error"
    @retry="load"
  />
  <ExecutionSkeleton v-else class="page-wrap" />
</template>
