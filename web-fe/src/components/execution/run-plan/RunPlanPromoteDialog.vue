<script setup lang="ts">
// Save a run's plan as a new, independent library plan (`05` §7, `04` §4). The run itself does
// not change. Mount it with a current state: nothing on the server rejects an outdated one.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError } from '@/api/client'
import type { RunPlanState } from '@/api/execution-types'
import type { PlanDraftArtifact } from '@/api/plan-types'
import { plansApi } from '@/api/plans'
import { defaultPromotionName } from '@/features/plans/run-plan'

const props = defineProps<{ state: RunPlanState; runName: string }>()
const emit = defineEmits<{ close: [] }>()

const { t } = useI18n()
const nameInput = ref<HTMLInputElement | null>(null)
const name = ref(defaultPromotionName(props.state.run_plan.name, props.runName))
const source = ref<'current' | 'draft'>('current')
const creating = ref(false)
const created = ref<PlanDraftArtifact | null>(null)
const error = ref<string | null>(null)
const nameRejected = ref(false)
/** The run plan is gone (404): there is nothing left to retry. */
const gone = ref(false)

/** Without unapplied changes the working copy is the current definition: nothing to choose. */
const choosesSource = computed(() => props.state.draft.has_unapplied_changes)

function showFailure(caught: unknown): void {
  const status = caught instanceof ApiError ? caught.status : null
  if (status === 404) {
    gone.value = true
    error.value = t('execution.runPlan.promoteDialog.notFound')
    return
  }
  // A 422 saved nothing; after any other failure the plan may exist all the same.
  const lead = t(status === 422
    ? 'execution.runPlan.promoteDialog.rejected'
    : 'execution.runPlan.promoteDialog.createError')
  error.value = caught instanceof Error && caught.message ? `${lead} ${caught.message}` : lead
  nameRejected.value = caught instanceof ApiError
    && caught.validationIssues.some((issue) => issue.loc.includes('name'))
}

async function create(): Promise<void> {
  if (creating.value || created.value || gone.value) return
  creating.value = true
  error.value = null
  nameRejected.value = false
  const typed = name.value.trim()
  const useDraft = choosesSource.value && source.value === 'draft'
  try {
    created.value = await plansApi.duplicate(props.state.run_plan.plan_id, {
      // A blank name leaves the naming to the server.
      ...(typed ? { name: typed } : {}),
      // Without a revision the server copies the working copy.
      ...(useDraft ? {} : { source_revision_id: props.state.current_revision.plan_revision_id }),
    })
  } catch (caught) {
    showFailure(caught)
  } finally {
    creating.value = false
  }
}

/** Cancel, ×, Escape or the backdrop. Not while the plan is created: that cannot be called back. */
function dismiss(): void {
  if (!creating.value) emit('close')
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') dismiss()
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  nameInput.value?.focus()
})
onBeforeUnmount(() => window.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="exec-modal-backdrop" @click.self="dismiss">
    <section class="exec-modal panel promote-dialog" role="dialog" aria-modal="true" aria-labelledby="run-plan-promote-title">
      <header class="exec-modal-head">
        <div>
          <span class="eyebrow">{{ $t('execution.runPlan.eyebrow') }}</span>
          <h2 id="run-plan-promote-title">{{ $t('execution.runPlan.promoteDialog.title') }}</h2>
        </div>
        <button class="exec-modal-close" type="button" :aria-label="$t('execution.common.close')" :disabled="creating" @click="dismiss">×</button>
      </header>

      <template v-if="created">
        <div class="promote-body">
          <p class="promote-created" role="status" data-testid="promote-created">
            {{ $t('execution.runPlan.promoteDialog.created', { name: created.name }) }}
          </p>
        </div>
        <footer class="promote-actions">
          <button class="button ghost" type="button" data-testid="promote-close" @click="dismiss">{{ $t('execution.common.close') }}</button>
          <RouterLink class="button" data-testid="promote-start-run" :to="{ name: 'execution-new-run' }">
            {{ $t('execution.runPlan.promoteDialog.startRun') }}
          </RouterLink>
          <RouterLink class="button primary" data-testid="promote-open" :to="{ name: 'plan-editor', params: { planId: created.id } }">
            {{ $t('execution.runPlan.promoteDialog.open') }}
          </RouterLink>
        </footer>
      </template>

      <form v-else class="promote-form" @submit.prevent="create">
        <div class="promote-body">
          <label class="promote-name">
            <span>{{ $t('execution.runPlan.promoteDialog.name') }}</span>
            <input
              ref="nameInput" v-model="name" class="exec-input" :class="{ invalid: nameRejected }"
              type="text" maxlength="200" autocomplete="off"
              :aria-invalid="nameRejected || undefined" :disabled="creating || gone"
            />
          </label>
          <fieldset v-if="choosesSource" class="promote-source" :disabled="creating || gone">
            <legend>{{ $t('execution.runPlan.promoteDialog.source') }}</legend>
            <label>
              <input v-model="source" type="radio" name="promote-source" value="current" />
              <span>{{ $t('execution.runPlan.promoteDialog.current', { revision: state.current_revision.revision_no }) }}</span>
            </label>
            <label>
              <input v-model="source" type="radio" name="promote-source" value="draft" />
              <span>{{ $t('execution.runPlan.promoteDialog.draft') }}</span>
            </label>
          </fieldset>
          <p class="promote-independent">{{ $t('execution.runPlan.promoteDialog.independent') }}</p>
          <p v-if="error" class="exec-run-error" role="alert">{{ error }}</p>
        </div>
        <footer class="promote-actions">
          <button class="button ghost" type="button" data-testid="promote-cancel" :disabled="creating" @click="dismiss">
            {{ gone ? $t('execution.common.close') : $t('execution.common.cancel') }}
          </button>
          <button v-if="!gone" class="button primary" type="submit" data-testid="promote-create" :disabled="creating">
            {{ creating ? $t('execution.runPlan.promoteDialog.creating') : $t('execution.runPlan.promoteDialog.create') }}
          </button>
        </footer>
      </form>
    </section>
  </div>
</template>

<style scoped>
.promote-dialog { width: min(540px, 100%); }
.promote-form { display: flex; flex-direction: column; min-height: 0; }
.promote-body { min-height: 0; padding: 12px 16px; overflow-y: auto; font-size: 12.5px; }
.promote-body p { margin: 0 0 8px; }
.promote-name { display: grid; gap: 4px; color: var(--text3); font-size: 11px; }
.promote-source { display: grid; gap: 6px; margin: 12px 0 0; padding: 0; border: 0; }
.promote-source legend { margin-bottom: 6px; padding: 0; color: var(--text3); font-size: 11px; }
.promote-source label { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: baseline; gap: 7px; }
.promote-body .promote-independent { margin-top: 12px; color: var(--text2); }
.promote-created { overflow-wrap: anywhere; }
.promote-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 7px; padding: 11px 16px; border-top: 1px solid var(--border); }
</style>
