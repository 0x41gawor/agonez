<script setup lang="ts">
import { computed } from 'vue'

import type { RunPlanState } from '@/api/execution-types'

const props = defineProps<{ state: RunPlanState }>()
const source = computed(() => {
  const plan = props.state.source_plan
  return plan ? `${plan.code} · ${plan.name}` : null
})
</script>

<template>
  <aside class="run-plan-context panel" data-testid="run-plan-context">
    <p v-if="!state.modifiable">{{ $t('plans.runContext.endedOwnership') }}</p>
    <p v-else-if="source">{{ $t('plans.runContext.ownership', { source }) }}</p>
    <p v-else>{{ $t('plans.runContext.ownershipNoSource') }}</p>
    <span class="mono revision-chip">
      {{ $t('plans.runContext.revisions', { current: state.current_revision.revision_no, draft: state.draft.revision_no }) }}
    </span>
  </aside>
</template>

<style scoped>
.run-plan-context {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
  padding: 12px 15px;
}
.run-plan-context p { max-width: 920px; margin: 0; color: var(--text2); }
.run-plan-context .revision-chip { flex: none; }

@media (max-width: 760px) {
  .run-plan-context { align-items: flex-start; flex-direction: column; gap: 8px; }
}
</style>
