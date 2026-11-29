<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { useI18n } from 'vue-i18n'

import { executionApi } from '@/api/execution'
import type { RunPlanHistoryEntry } from '@/api/execution-types'
import type { PlanRevisionArtifact } from '@/api/plan-types'
import type { ExerciseCatalogItem } from '@/api/types'
import ErrorState from '@/components/common/ErrorState.vue'
import ExecutionSkeleton from '@/components/execution/ExecutionSkeleton.vue'
import RunPlanDefinition from '@/components/execution/run-plan/RunPlanDefinition.vue'
import { formatDateTime } from '@/utils/format'

const props = defineProps<{ runId: number; entry: RunPlanHistoryEntry; exercises: ExerciseCatalogItem[] }>()
const emit = defineEmits<{ close: [] }>()
const { t } = useI18n()
const titleId = useId()
const closeButton = ref<HTMLButtonElement | null>(null)
const revision = ref<PlanRevisionArtifact | null>(null)
const loading = ref(true)
const error = ref<string | null>(null)
let opener: Element | null = null

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    revision.value = await executionApi.runPlanRevision(props.runId, props.entry.plan_revision_id)
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : t('execution.runPlan.revisionLoadError')
  } finally {
    loading.value = false
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  opener = document.activeElement
  closeButton.value?.focus()
  window.addEventListener('keydown', handleKeydown)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  if (opener instanceof HTMLElement) opener.focus()
})
</script>

<template>
  <div class="exec-modal-backdrop run-plan-drawer-backdrop" @click.self="emit('close')">
    <section class="exec-modal run-plan-drawer panel" role="dialog" aria-modal="true" :aria-labelledby="titleId">
      <header class="exec-modal-head">
        <div>
          <span class="eyebrow">{{ $t('execution.runPlan.eyebrow') }}</span>
          <h2 :id="titleId">{{ $t('execution.runPlan.revisionTitle', { revision: entry.revision_no }) }}</h2>
          <p>
            <span v-if="entry.released_at" class="mono">{{ formatDateTime(entry.released_at) }}</span>
            <template v-if="entry.note"> · {{ entry.note }}</template>
          </p>
        </div>
        <button ref="closeButton" class="exec-modal-close" type="button" :aria-label="$t('execution.common.close')" @click="emit('close')">×</button>
      </header>
      <div class="run-plan-drawer-body">
        <ExecutionSkeleton v-if="loading" />
        <ErrorState
          v-else-if="error !== null || !revision"
          :title="$t('execution.runPlan.revisionLoadError')"
          :message="error ?? $t('execution.runPlan.revisionLoadError')"
          @retry="load"
        />
        <RunPlanDefinition v-else :revision="revision" :exercises="exercises" />
      </div>
    </section>
  </div>
</template>
