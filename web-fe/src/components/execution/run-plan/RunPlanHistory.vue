<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { PlanRef, RunPlanHistoryEntry } from '@/api/execution-types'
import { formatDateTime } from '@/utils/format'

const props = defineProps<{ history: RunPlanHistoryEntry[]; source: PlanRef | null }>()
const emit = defineEmits<{ view: [entry: RunPlanHistoryEntry] }>()
const { t } = useI18n()

function description(entry: RunPlanHistoryEntry): string {
  if (entry.origin !== 'copied_from_library') return entry.note ?? '—'
  return props.source
    ? t('execution.runPlan.copied', { source: `${props.source.code} · ${props.source.name}` })
    : t('execution.runPlan.copiedNoSource')
}

/** Empty for revision 1 and for changes recorded before Apply stored an impact. */
function impact(entry: RunPlanHistoryEntry): string {
  if (!entry.impact) return ''
  const { sessions_rebound: sessions, analysis_discarded: discarded } = entry.impact
  const parts = [t('execution.runPlan.historyImpact', { count: sessions }, sessions)]
  if (discarded > 0) parts.push(t('execution.runPlan.historyDiscarded', { count: discarded }, discarded))
  return parts.join(' · ')
}
</script>

<template>
  <section class="run-plan-history panel" aria-labelledby="run-plan-history-title">
    <h3 id="run-plan-history-title" class="eyebrow">{{ $t('execution.runPlan.history') }}</h3>
    <ol>
      <li v-for="entry in history" :key="entry.plan_revision_id">
        <b class="mono">r{{ entry.revision_no }}</b>
        <time class="mono" :datetime="entry.released_at">{{ entry.released_at ? formatDateTime(entry.released_at) : '—' }}</time>
        <div>
          <span class="run-plan-history-note">{{ description(entry) }}</span>
          <small v-if="impact(entry)">{{ impact(entry) }}</small>
        </div>
        <button
          class="button"
          type="button"
          :aria-label="$t('execution.runPlan.viewRevision', { revision: entry.revision_no })"
          @click="emit('view', entry)"
        >{{ $t('execution.runPlan.view') }}</button>
      </li>
    </ol>
  </section>
</template>
