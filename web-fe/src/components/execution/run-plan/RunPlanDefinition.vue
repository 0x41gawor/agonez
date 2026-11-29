<script setup lang="ts">
import { computed } from 'vue'

import type { PlanRevisionArtifact } from '@/api/plan-types'
import type { ExerciseCatalogItem } from '@/api/types'
import PlanGlance from '@/components/plans/glance/PlanGlance.vue'
import { toPlanEditorState } from '@/features/plans/editor'

const props = defineProps<{ revision: PlanRevisionArtifact; exercises: ExerciseCatalogItem[] }>()

const plan = computed(() => toPlanEditorState(props.revision))
</script>

<template>
  <div class="run-plan-definition" :data-accent="revision.accent ?? undefined">
    <PlanGlance :key="revision.revision_id" readonly active :plan="plan" :exercises="exercises" />
  </div>
</template>
