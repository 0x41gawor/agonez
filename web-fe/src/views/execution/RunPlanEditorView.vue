<script setup lang="ts">
// Stub of the run plan's editor (T4.1); T4.3 replaces it with PlanCreatorView in run context
// (`05` §4). Registered only while RUN_PLAN_UI_ENABLED is on.
defineProps<{ runId: string }>()
</script>

<template>
  <section class="page-wrap" data-testid="run-plan-editor-stub" :data-run-id="runId" />
</template>
