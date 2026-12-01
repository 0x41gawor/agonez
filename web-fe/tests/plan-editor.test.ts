import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import ExerciseSlotEditor from '@/components/plans/ExerciseSlotEditor.vue'
import ExerciseUnitMetadataEditor from '@/components/plans/ExerciseUnitMetadataEditor.vue'
import ExerciseVariantEditor from '@/components/plans/ExerciseVariantEditor.vue'
import PlanEditor from '@/components/plans/PlanEditor.vue'
import {
  createSet,
  createSlot,
  createVariant,
  duplicateDay,
  duplicateSetPrescription,
  duplicateSlot,
  moveOrdered,
  moveSetPrescription,
  recommendedRepRange,
  removeOrdered,
  removeSetPrescription,
  toPlanDraftUpdate,
  toPlanEditorState,
  validatePlanEditor,
} from '@/features/plans/editor'
import { exercise, fallbackExercise, muscle, planArtifact } from './fixtures/plans'

const progressionModel = {
  slug: 'double_progression',
  display_order: 10,
  name: 'Double progression',
  name_full: 'Double progression by repetitions and load',
  when_to_use: 'Use when the repetition range is stable.',
  how_to_apply: 'Add repetitions, then increase load.',
}

describe('PlanEditor', () => {
  it('treats null profile ranges as unsupported and safely seeds an editable set', () => {
    const profile = {
      high_load: null,
      moderate_load: { min: 8, max: 12 },
      low_load: null,
    }

    expect(recommendedRepRange(profile, 'high_load')).toBeNull()
    expect(recommendedRepRange(profile, 'moderate_load')).toEqual({ min: 8, max: 12 })
    expect(createSet(0, undefined, 'high_load', profile).reps).toEqual({
      min: 5,
      max: 8,
      semantics: 'undefined',
    })
  })

  it('starts with all loaded days collapsed, then renders the slot-first hierarchy', async () => {
    const editor = toPlanEditorState(planArtifact())
    const wrapper = mount(PlanEditor, {
      props: {
        modelValue: editor,
        exercises: [exercise, fallbackExercise],
        muscles: [muscle],
        issues: [],
      },
    })

    expect(wrapper.get('.plan-name-input').element).toHaveProperty('value', 'PPLPP')
    expect(wrapper.text()).toContain('Push A')
    expect(wrapper.find('.day-body').exists()).toBe(false)

    await wrapper.get('.day-toggle').trigger('click')
    expect(wrapper.text()).toContain('Primary chest press')
    expect(wrapper.text()).toContain('Barbell Bench Press')
    expect(wrapper.get('.slot-editor').classes()).toContain('role-primary-progressive')
    expect(wrapper.get('.slot-role-badge').text()).toContain('Primary progressive')
    expect(wrapper.get('.slot-exercise-thumb img').attributes('src')).toBe(
      '/media/exercises/barbell_bench_press.png',
    )
    expect(
      wrapper
        .findAll('.set-editor input')
        .map((input) => (input.element as HTMLInputElement).value),
    ).toEqual(['5', '7'])
    expect(wrapper.text()).toContain('RIR')
  })

  it('adds and removes a day while restoring deterministic ordinals', async () => {
    const editor = toPlanEditorState(planArtifact())
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    await wrapper.findAll('button').find((button) => button.text().includes('Add training day'))?.trigger('click')
    expect(editor.days).toHaveLength(2)
    expect(editor.days.map((day) => day.ordinal)).toEqual([0, 1])

    await wrapper.findAll('.day-header .danger-action')[0]?.trigger('click')
    expect(editor.days).toHaveLength(1)
    expect(editor.days[0]?.ordinal).toBe(0)
  })

  it('keeps every day control in the library, where the day structure is not locked', () => {
    const editor = toPlanEditorState(planArtifact())
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    expect(wrapper.findAll('button').map((button) => button.text())).toContain('+ Add training day')
    expect(wrapper.findAll('.day-header .ordered-actions button').map((button) => button.text()))
      .toEqual(['⧉', '↑', '↓', '×'])
    expect(wrapper.find('.day-count-locked').exists()).toBe(false)
    expect(wrapper.find('.identity-immediate').exists()).toBe(false)
  })

  it('deep-copies a day with fresh nested identities and an independent name', async () => {
    const editor = toPlanEditorState(planArtifact())
    const source = editor.days[0]!
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    await wrapper.get('button[title="Duplicate day"]').trigger('click')
    expect(editor.days).toHaveLength(2)
    const duplicate = editor.days[1]!
    expect(duplicate.name).toBe('Push A copy')
    expect(duplicate.ordinal).toBe(1)
    expect(duplicate.id).toBeNull()
    expect(duplicate.clientKey).not.toBe(source.clientKey)
    expect(duplicate.workout_unit?.id).toBeNull()
    expect(duplicate.workout_unit?.name).toBe('Push A workout')
    expect(duplicate.workout_unit?.exercise_slots[0]?.id).toBeNull()
    expect(duplicate.workout_unit?.exercise_slots[0]?.variants[0]?.id).toBeNull()
    expect(duplicate.workout_unit?.exercise_slots[0]?.variants[0]?.sets[0]?.id).toBeNull()

    duplicate.workout_unit!.exercise_slots[0]!.target_muscle_slugs.push('another_muscle')
    duplicate.workout_unit!.exercise_slots[0]!.variants[0]!.sets[0]!.reps.min = 99
    expect(source.workout_unit?.exercise_slots[0]?.target_muscle_slugs).toEqual([muscle.slug])
    expect(source.workout_unit?.exercise_slots[0]?.variants[0]?.sets[0]?.reps.min).toBe(5)

    const payload = toPlanDraftUpdate(editor)
    expect(payload.days[1]?.workout_unit?.exercise_slots[0]?.variants[0]?.sets[0]?.id).toBeNull()
  })

  it('gives repeated copies deterministic unique names', () => {
    const editor = toPlanEditorState(planArtifact())
    duplicateDay(editor.days, 0)
    duplicateDay(editor.days, 0)

    expect(editor.days.map((day) => day.name)).toEqual(['Push A', 'Push A copy 2', 'Push A copy'])
    expect(editor.days.map((day) => day.ordinal)).toEqual([0, 1, 2])
  })

  it('remaps copied progression loops while preserving sharing inside the copied day', () => {
    const editor = toPlanEditorState(planArtifact())
    const slots = editor.days[0]!.workout_unit!.exercise_slots
    const sharedProgressionId = slots[0]!.variants[0]!.progression_id
    const second = createSlot(1)
    const secondVariant = createVariant('DEFAULT', 0, fallbackExercise.slug)
    secondVariant.progression_id = sharedProgressionId
    second.variants.push(secondVariant)
    slots.push(second)

    const duplicate = duplicateDay(editor.days, 0)!
    const copiedVariants = duplicate.workout_unit!.exercise_slots.map((slot) => slot.variants[0]!)

    expect(copiedVariants[0]!.progression_id).toBe(copiedVariants[1]!.progression_id)
    expect(copiedVariants[0]!.progression_id).not.toBe(sharedProgressionId)
  })

  it('adds exercise slots from the bottom control and the focused-day shortcut', async () => {
    const editor = toPlanEditorState(planArtifact())
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    await wrapper.get('.day-toggle').trigger('click')
    expect(wrapper.findAll('.add-slot-bottom')).toHaveLength(1)

    await wrapper.get('.add-slot-bottom').trigger('click')
    expect(editor.days[0]?.workout_unit?.exercise_slots).toHaveLength(2)

    await wrapper.get('.day-editor').trigger('keydown', {
      key: 'e',
      ctrlKey: true,
      shiftKey: true,
    })
    expect(editor.days[0]?.workout_unit?.exercise_slots).toHaveLength(3)
  })

  it('shows a compact anatomy intent map only when slot details with targets are open', async () => {
    const editor = toPlanEditorState(planArtifact())
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    await wrapper.get('.day-toggle').trigger('click')
    expect(wrapper.find('.slot-muscle-map').exists()).toBe(false)
    await wrapper.get('.slot-disclosure').trigger('click')
    expect(wrapper.find('.slot-muscle-map').exists()).toBe(true)
    expect(wrapper.get('.slot-muscle-map').text()).toContain('1 targets')
  })

  it('adds, removes, and reorders slots without changing their stable IDs', () => {
    const editor = toPlanEditorState(planArtifact())
    const slots = editor.days[0]!.workout_unit!.exercise_slots
    const second = createSlot(1)
    second.id = 52
    second.name = 'Secondary press'
    slots.push(second)
    const ids = slots.map((slot) => slot.id)

    moveOrdered(slots, 1, -1)
    expect(slots.map((slot) => slot.id)).toEqual([52, 51])
    expect(slots.map((slot) => slot.ordinal)).toEqual([0, 1])

    removeOrdered(slots, 1)
    expect(slots.map((slot) => slot.id)).toEqual([52])
    expect(ids).toEqual([51, 52])
  })

  it('deep-copies an exercise slot with fresh nested identities and independent values', async () => {
    const editor = toPlanEditorState(planArtifact())
    const slots = editor.days[0]!.workout_unit!.exercise_slots
    const source = slots[0]!
    source.variants[0]!.progression_model_slug = progressionModel.slug
    source.loading_cycle = ['high_load', 'low_load']
    source.variants[0]!.sets[0]!.loading_cycle = ['moderate_load', 'low_load']
    source.variants.push(createVariant('FALLBACK', 1, fallbackExercise.slug))
    source.variants[1]!.sets.push({
      id: 72,
      clientKey: 'set-72',
      ordinal: 0,
      reps: { min: 8, max: 10, semantics: 'undefined' },
      rir: 'RIR2',
      role: 'working',
      load_spec: { kind: 'absolute' },
      min_volume_level: 0,
      loading_mode: null,
      loading_cycle: null,
    })

    const wrapper = mount(PlanEditor, {
      props: {
        modelValue: editor,
        exercises: [exercise, fallbackExercise],
        muscles: [muscle],
        issues: [],
      },
    })
    await wrapper.get('.day-toggle').trigger('click')
    await wrapper.get('button[title="Duplicate exercise slot"]').trigger('click')

    expect(slots).toHaveLength(2)
    const duplicate = slots[1]!
    expect(duplicate.name).toBe('Primary chest press copy')
    expect(duplicate.ordinal).toBe(1)
    expect(duplicate.id).toBeNull()
    expect(duplicate.clientKey).not.toBe(source.clientKey)
    expect(duplicate.target_muscle_slugs).toEqual(source.target_muscle_slugs)
    expect(duplicate.target_muscle_slugs).not.toBe(source.target_muscle_slugs)
    expect(duplicate.loading_cycle).toEqual(source.loading_cycle)
    expect(duplicate.loading_cycle).not.toBe(source.loading_cycle)
    expect(duplicate.variants).toHaveLength(2)
    expect(duplicate.variants[0]?.progression_model_slug).toBe(progressionModel.slug)
    duplicate.variants.forEach((variant, index) => {
      expect(variant.id).toBeNull()
      expect(variant.clientKey).not.toBe(source.variants[index]!.clientKey)
      variant.sets.forEach((set, setIndex) => {
        expect(set.id).toBeNull()
        expect(set.clientKey).not.toBe(source.variants[index]!.sets[setIndex]!.clientKey)
        expect(set.reps).not.toBe(source.variants[index]!.sets[setIndex]!.reps)
        if (set.loading_cycle) {
          expect(set.loading_cycle).not.toBe(source.variants[index]!.sets[setIndex]!.loading_cycle)
        }
      })
    })

    duplicate.target_muscle_slugs.push('another_muscle')
    duplicate.variants[0]!.sets[0]!.reps.min = 99
    expect(source.target_muscle_slugs).toEqual([muscle.slug])
    expect(source.variants[0]!.sets[0]!.reps.min).toBe(5)

    const payload = toPlanDraftUpdate(editor)
    expect(payload.days[0]?.workout_unit?.exercise_slots[1]?.id).toBeNull()
    expect(payload.days[0]?.workout_unit?.exercise_slots[1]?.variants[0]?.id).toBeNull()
    expect(payload.days[0]?.workout_unit?.exercise_slots[1]?.variants[0]?.sets[0]?.id).toBeNull()
  })

  it('gives repeated slot copies deterministic unique names', () => {
    const editor = toPlanEditorState(planArtifact())
    const slots = editor.days[0]!.workout_unit!.exercise_slots
    duplicateSlot(slots, 0)
    duplicateSlot(slots, 0)

    expect(slots.map((slot) => slot.name)).toEqual([
      'Primary chest press',
      'Primary chest press copy 2',
      'Primary chest press copy',
    ])
    expect(slots.map((slot) => slot.ordinal)).toEqual([0, 1, 2])
  })

  it('creates three preferred-range sets after choosing an exercise and load', async () => {
    const slot = createSlot(0)
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    await wrapper.get('.catalog-selector-trigger').trigger('click')
    await wrapper.get('.catalog-option').trigger('click')
    expect(slot.variants).toHaveLength(0)
    expect(wrapper.get('.initial-load-options').text()).toContain('4–6 reps')
    expect(wrapper.get('.slot-exercise-thumb img').attributes('src')).toBe(
      '/media/exercises/barbell_bench_press.png',
    )

    await wrapper.get('.initial-load-options button[aria-label*="High load"]').trigger('click')
    expect(slot.variants).toHaveLength(1)
    expect(slot.variants[0]?.variant_type).toBe('DEFAULT')
    expect(slot.variants[0]?.exercise_slug).toBe(exercise.slug)
    expect(slot.loading_mode).toBe('high_load')
    expect(slot.variants[0]?.sets).toHaveLength(3)
    expect(slot.variants[0]?.sets.map((set) => set.reps)).toEqual([
      { min: 4, max: 6, semantics: 'undefined' },
      { min: 4, max: 6, semantics: 'undefined' },
      { min: 4, max: 6, semantics: 'undefined' },
    ])
    expect(slot.variants[0]?.sets.map((set) => set.loading_mode)).toEqual([
      'high_load',
      'high_load',
      'high_load',
    ])
  })

  it('keeps a plain selector click in the editor and exposes native modified-click navigation', async () => {
    const slot = createSlot(0)
    slot.variants.push(createVariant('DEFAULT', 0, exercise.slug))
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    const trigger = wrapper.get('.catalog-selector-trigger')
    expect(trigger.element.tagName).toBe('A')
    expect(trigger.attributes('href')).toBe('/atlas/exercises/barbell_bench_press')

    const modifiedClick = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
      ctrlKey: true,
    })
    modifiedClick.preventDefault()
    trigger.element.dispatchEvent(modifiedClick)
    expect(wrapper.find('.catalog-selector-panel').exists()).toBe(false)

    await trigger.trigger('click')
    expect(wrapper.find('.catalog-selector-panel').exists()).toBe(true)
  })

  it('shows mechanics class and systemic FCSA demand in the selected exercise and picker', async () => {
    const slot = createSlot(0)
    slot.variants.push(createVariant('DEFAULT', 0, exercise.slug))
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    expect(wrapper.get('.exercise-selector-facts').text()).toContain('Heavy Compound')
    expect(wrapper.get('.exercise-demand-tag').text()).toContain('175 cm² systemic FCSA')
    await wrapper.get('.catalog-selector-trigger').trigger('click')
    expect(wrapper.get('.exercise-option-facts').text()).toContain('Heavy Compound')
    expect(wrapper.get('.exercise-option-demand').text()).toContain('175 cm² FCSA')
    await wrapper.get('input[type="search"]').setValue('chest sternal')
    expect(wrapper.find('.catalog-option').exists()).toBe(true)
    await wrapper.get('input[type="search"]').setValue('hamstrings')
    expect(wrapper.find('.catalog-option').exists()).toBe(false)
  })

  it('adds and removes a FALLBACK inside the slot details', async () => {
    const slot = createSlot(0)
    slot.variants.push(createVariant('DEFAULT', 0, exercise.slug))
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise, fallbackExercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    await wrapper.get('.slot-disclosure').trigger('click')
    await wrapper.findAll('button').find((button) => button.text().includes('Add fallback'))?.trigger('click')
    expect(slot.variants.map((variant) => variant.variant_type)).toEqual(['DEFAULT', 'FALLBACK'])
    await wrapper.get('.variant-editor.fallback .danger-action').trigger('click')
    expect(slot.variants.map((variant) => variant.variant_type)).toEqual(['DEFAULT'])
  })

  it('keeps progression guidance compact and lets a new fallback inherit it once', async () => {
    const slot = createSlot(0)
    slot.variants.push(createVariant(
      'DEFAULT',
      0,
      exercise.slug,
      progressionModel.slug,
    ))
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise, fallbackExercise],
        muscles: [muscle],
        progressionModels: [progressionModel],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    expect(wrapper.get('.slot-progression-badge').text()).toContain('Double progression')
    expect(wrapper.get('.variant-editor.default .progression-model-trigger').text()).toContain(
      'Double progression',
    )
    await wrapper.get('.variant-editor.default .progression-info-button').trigger('click')
    expect(wrapper.get('.progression-model-info').text()).toContain(
      'Add repetitions, then increase load.',
    )
    await wrapper.get('.progression-model-info header button').trigger('click')

    await wrapper.get('.variant-editor.default .progression-model-trigger').trigger('click')
    expect(wrapper.find('.slot-details').exists()).toBe(true)
    expect(wrapper.find('input[type="search"]').exists()).toBe(false)
    await wrapper.get('.variant-editor.default .progression-option-info').trigger('click')
    expect(wrapper.get('.progression-model-menu .progression-model-info').text()).toContain(
      'Use when the repetition range is stable.',
    )
    expect(slot.variants[0]?.progression_model_slug).toBe(progressionModel.slug)
    await wrapper.get('.variant-editor.default .progression-model-trigger').trigger('click')

    await wrapper.findAll('button').find((button) => button.text().includes('Add fallback'))?.trigger('click')
    expect(slot.variants[1]?.progression_model_slug).toBe(progressionModel.slug)
    expect(wrapper.get('.variant-editor.fallback .progression-model-trigger').text()).toContain(
      'Double progression',
    )

    await wrapper.get('.variant-editor.fallback .progression-model-trigger').trigger('click')
    await wrapper.get('.variant-editor.fallback .progression-option.none').trigger('click')
    expect(slot.variants[1]?.progression_model_slug).toBeNull()
    expect(slot.variants[0]?.progression_model_slug).toBe(progressionModel.slug)
  })

  it('adds, edits, duplicates, reorders, and removes set prescriptions', async () => {
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    const wrapper = mount(ExerciseVariantEditor, {
      props: {
        modelValue: variant,
        exercises: [exercise],
        path: `variant.${variant.clientKey}`,
        issues: [],
      },
    })

    await wrapper.get('.add-set').trigger('click')
    expect(variant.sets).toHaveLength(1)
    expect(variant.sets[0]?.reps).toEqual({ min: 7, max: 11, semantics: 'undefined' })
    expect(variant.sets[0]?.loading_mode).toBe('moderate_load')
    await wrapper.get('.set-editor input[type="number"]').setValue('6')
    expect(variant.sets[0]?.reps.min).toBe(6)
    await wrapper.get('button[title="Duplicate set"]').trigger('click')
    expect(variant.sets).toHaveLength(2)
    expect(variant.sets[1]?.id).toBeNull()
    await wrapper.findAll('button[title="Move set up"]')[1]?.trigger('click')
    expect(variant.sets.map((item) => item.ordinal)).toEqual([0, 1])
    await wrapper.findAll('button[title="Remove set"]')[0]?.trigger('click')
    expect(variant.sets).toHaveLength(1)
  })

  it('provisions the catalog load step and allows an exercise override', async () => {
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    const wrapper = mount(ExerciseVariantEditor, {
      props: {
        modelValue: variant,
        exercises: [exercise],
        path: `variant.${variant.clientKey}`,
        issues: [],
      },
    })

    expect(variant.load_step_kg).toBe(2.5)
    await wrapper.get('.variant-load-step input').setValue('5')
    expect(variant.load_step_kg).toBe(5)
    await wrapper.get('.variant-load-step input').setValue('')
    expect(variant.load_step_kg).toBeNull()
  })

  it('updates an inherited load step when the selected exercise changes', async () => {
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    const machineExercise = {
      ...fallbackExercise,
      slug: 'selectorized_chest_press',
      name: 'Selectorized Chest Press',
      name_full: 'Selectorized Chest Press',
      resistance_source: 'Selectorized_Machine',
      default_load_step_kg: 5,
    }
    const wrapper = mount(ExerciseVariantEditor, {
      props: {
        modelValue: variant,
        exercises: [exercise, machineExercise],
        path: `variant.${variant.clientKey}`,
        issues: [],
      },
    })

    expect(variant.load_step_kg).toBe(2.5)
    await wrapper.get('.catalog-selector-trigger').trigger('click')
    await wrapper.findAll('.catalog-option')
      .find((option) => option.text().includes('Selectorized Chest Press'))
      ?.trigger('click')
    expect(variant.load_step_kg).toBe(5)

    await wrapper.get('.variant-load-step input').setValue('3')
    await wrapper.get('.catalog-selector-trigger').trigger('click')
    await wrapper.findAll('.catalog-option')
      .find((option) => option.text().includes('Barbell Bench Press'))
      ?.trigger('click')
    expect(variant.load_step_kg).toBe(3)
  })

  it('edits advanced set metadata without exposing it in the default flow', async () => {
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    variant.sets.push(createSet(0))
    const wrapper = mount(ExerciseVariantEditor, {
      props: {
        modelValue: variant,
        exercises: [exercise],
        path: `variant.${variant.clientKey}`,
        issues: [],
      },
    })

    expect(wrapper.find('.set-metadata-drawer').exists()).toBe(false)
    await wrapper.get('.set-role-control select').setValue('rampup')
    expect(variant.sets[0]!.rir).toBe('NOT_APPLICABLE')

    await wrapper.get('button[title="Set metadata"]').trigger('click')
    await wrapper.get('.load-spec-kind select').setValue('relative_to_working')
    await wrapper.get('.set-metadata-drawer input[type="number"]').setValue('50')
    expect(variant.sets[0]!.load_spec).toEqual({ kind: 'relative_to_working', pct: 50 })

    await wrapper.get('.set-role-control select').setValue('working')
    expect(variant.sets[0]!.rir).toBe('UNDEFINED')
  })

  it('keeps set references attached to logical sets during duplicate, move, and remove', () => {
    const sets = [createSet(0), createSet(1), createSet(2)]
    sets[2]!.load_spec = { kind: 'relative_to_set', ref_set_idx: 0, pct: 92 }

    moveSetPrescription(sets, 0, 1)
    expect(sets[2]!.load_spec).toEqual({ kind: 'relative_to_set', ref_set_idx: 1, pct: 92 })

    duplicateSetPrescription(sets, 2)
    expect(sets[3]!.load_spec).toEqual({ kind: 'relative_to_set', ref_set_idx: 1, pct: 92 })

    removeSetPrescription(sets, 1)
    expect(sets[1]!.load_spec).toEqual({ kind: 'absolute' })
    expect(sets[2]!.load_spec).toEqual({ kind: 'absolute' })
  })

  it('shares a progression loop and configures variable active working sets progressively', async () => {
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    variant.sets.push(createSet(0), createSet(1))
    const otherProgressionId = '22222222-2222-4222-8222-222222222222'
    const wrapper = mount(ExerciseUnitMetadataEditor, {
      props: {
        modelValue: variant,
        exerciseUnits: [
          { clientKey: variant.clientKey, progressionId: variant.progression_id, label: 'Push / Press / Bench' },
          { clientKey: 'other-unit', progressionId: otherProgressionId, label: 'Upper / Press / Dumbbell' },
        ],
      },
    })

    expect(wrapper.find('.exercise-unit-metadata-body').exists()).toBe(false)
    await wrapper.get('.exercise-unit-metadata-toggle').trigger('click')
    await wrapper.findAll('.metadata-mode-switch button')[1]!.trigger('click')
    expect(variant.progression_id).toBe(otherProgressionId)
    expect(wrapper.get('.metadata-field select').text()).toContain('Upper / Press / Dumbbell')

    await wrapper.get('.metadata-checkbox input').setValue(true)
    expect(variant.active_working_sets).toEqual({ min: 2, max: 2 })
    await wrapper.get('.active-set-range input').setValue('1')
    expect(variant.active_working_sets?.min).toBe(1)

    await wrapper.findAll('.metadata-mode-switch button')[0]!.trigger('click')
    expect(variant.progression_id).not.toBe(otherProgressionId)
  })

  it('starts from slot loading, supports compact set overrides and repeating patterns', async () => {
    const slot = createSlot(0)
    slot.loading_mode = 'high_load'
    slot.variants.push(createVariant('DEFAULT', 0, exercise.slug))
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    expect(wrapper.get('.slot-loading-badge').text()).toContain('High load')
    await wrapper.get('.add-set').trigger('click')
    expect(slot.variants[0]?.sets[0]?.reps).toEqual({ min: 4, max: 6, semantics: 'undefined' })

    await wrapper.get('.set-loading-control button[aria-label="Low load"]').trigger('click')
    expect(slot.variants[0]?.sets[0]?.loading_mode).toBe('low_load')
    expect(wrapper.find('.set-rep-recommendation').exists()).toBe(false)

    await wrapper.get('.set-loading-control .loading-cycle-toggle').trigger('click')
    expect(slot.variants[0]?.sets[0]?.loading_cycle).toEqual(['low_load', 'low_load'])
    const cycleSteps = wrapper.findAll('.set-loading-control .loading-cycle-steps select')
    await cycleSteps[1]!.setValue('high_load')
    expect(slot.variants[0]?.sets[0]?.loading_cycle).toEqual(['low_load', 'high_load'])
    // Beside a set the cycle shows only its pattern; the steps live in the popover.
    expect(wrapper.get('.set-loading-control .loading-cycle-trigger').text()).toContain('L·H')
    await wrapper.get('.set-loading-control .loading-cycle-trigger').trigger('click')
    expect(wrapper.find('.set-loading-control .loading-cycle-popover').exists()).toBe(false)
  })

  it('uses the slot loading control as a bulk replacement for every set', async () => {
    const slot = createSlot(0)
    const variant = createVariant('DEFAULT', 0, exercise.slug)
    variant.sets.push(
      createSet(0, undefined, 'high_load', exercise.recommended_rep_profile),
      createSet(1, undefined, 'low_load', exercise.recommended_rep_profile),
    )
    slot.variants.push(variant)
    const wrapper = mount(ExerciseSlotEditor, {
      props: {
        modelValue: slot,
        index: 0,
        count: 1,
        exercises: [exercise],
        muscles: [muscle],
        path: `days/day-new.slots.${slot.clientKey}`,
        issues: [],
      },
    })

    await wrapper.get('.slot-disclosure').trigger('click')
    await wrapper.get('.slot-loading-prescription button[aria-label="Moderate load"]').trigger('click')

    expect(slot.loading_mode).toBe('moderate_load')
    expect(slot.loading_cycle).toBeNull()
    expect(slot.variants[0]?.sets.map((set) => set.loading_mode)).toEqual([
      'moderate_load',
      'moderate_load',
    ])
    expect(slot.variants[0]?.sets.every((set) => set.loading_cycle === null)).toBe(true)
  })

  it('defines a slot loading cycle while preserving manually edited rep ranges', async () => {
    const editor = toPlanEditorState(planArtifact())
    const slot = editor.days[0]!.workout_unit!.exercise_slots[0]!
    const originalReps = { ...slot.variants[0]!.sets[0]!.reps }
    const wrapper = mount(PlanEditor, {
      props: { modelValue: editor, exercises: [exercise], muscles: [muscle], issues: [] },
    })

    await wrapper.get('.day-toggle').trigger('click')
    await wrapper.get('.slot-disclosure').trigger('click')
    await wrapper.get('.slot-loading-prescription .loading-cycle-toggle').trigger('click')
    expect(slot.loading_cycle).toEqual(['moderate_load', 'moderate_load'])
    const steps = wrapper.findAll('.slot-loading-prescription .loading-cycle-steps select')
    await steps[1]!.setValue('low_load')
    expect(slot.loading_cycle).toEqual(['moderate_load', 'low_load'])
    expect(slot.variants[0]!.sets[0]!.loading_cycle).toEqual(['moderate_load', 'low_load'])
    expect(slot.variants[0]!.sets[0]!.reps).toEqual(originalReps)
    expect(wrapper.get('.slot-loading-badge').text()).toContain('M·L')
  })

  it('preserves server IDs through edits and round-trip conversion', () => {
    const editor = toPlanEditorState(planArtifact())
    const set = editor.days[0]!.workout_unit!.exercise_slots[0]!.variants[0]!.sets[0]!
    set.reps = { min: 6, max: 8, semantics: 'undefined' }
    const payload = toPlanDraftUpdate(editor)

    expect(payload.days[0]?.id).toBe(31)
    expect(payload.days[0]?.workout_unit?.id).toBe(41)
    expect(payload.days[0]?.workout_unit?.exercise_slots[0]?.id).toBe(51)
    expect(payload.days[0]?.workout_unit?.exercise_slots[0]?.variants[0]?.id).toBe(61)
    expect(payload.days[0]?.workout_unit?.exercise_slots[0]?.variants[0]?.sets[0]?.id).toBe(71)
    expect(payload.days[0]?.workout_unit?.exercise_slots[0]?.variants[0]?.sets[0]?.reps).toEqual({ min: 6, max: 8, semantics: 'undefined' })

    const roundTripped = toPlanDraftUpdate(toPlanEditorState({ ...payload, image_url: null, scope: 'library', source_plan_id: null, plan_run_id: null }))
    expect(roundTripped).toEqual(payload)
  })

  it('validates rep ranges and required exercise selection before save', () => {
    const editor = toPlanEditorState(planArtifact())
    const variant = editor.days[0]!.workout_unit!.exercise_slots[0]!.variants[0]!
    variant.exercise_slug = ''
    variant.load_step_kg = 2.555
    variant.sets[0]!.reps = { min: 10, max: 8, semantics: 'undefined' }
    const messages = validatePlanEditor(editor).map((issue) => issue.message)

    expect(messages).toContain('Choose an exercise before saving.')
    expect(messages).toContain('Load step must be greater than 0, no more than 1000 kg, and use at most 2 decimal places.')
    expect(messages).toContain('Maximum reps must be at least the minimum.')
  })
})
