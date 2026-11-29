import type { PlanDraftArtifact } from '@/api/plan-types'
import type { ExerciseListItem, MuscleListItem } from '@/api/types'

export const exercise: ExerciseListItem = {
  slug: 'barbell_bench_press',
  name: 'Bench Press',
  name_full: 'Barbell Bench Press',
  body_part: 'Upper',
  target_category: 'Chest_Sternal',
  mechanics_tier: 'Heavy_Compound',
  resistance_source: 'Barbell',
  default_load_step_kg: 2.5,
  execution_pattern: 'Bilateral',
  load_capacity: 72,
  systemic_propulsive_fcsa_demand: 175,
  recommended_rep_profile: {
    high_load: { min: 4, max: 6 },
    moderate_load: { min: 7, max: 11 },
    low_load: { min: 12, max: 18 },
  },
  created_at: '2026-08-20T10:00:00Z',
  updated_at: '2026-08-21T10:00:00Z',
  has_engine_vectors: true,
  image_url: '/media/exercises/barbell_bench_press.png',
}

export const fallbackExercise: ExerciseListItem = {
  ...exercise,
  slug: 'barbell_california_press',
  name: 'California Press',
  name_full: 'Barbell California Press',
}

export const muscle: MuscleListItem = {
  slug: 'pectoralis_major_sternal',
  name: 'Pectoralis major sternal',
  display_name: 'Pectoralis major — sternal',
  body_part: 'Upper',
  complex: 'Chest',
  mass_g: 500,
  mv_cm3: 480,
  fiber_bias_type_i: 0.45,
  fiber_bias_type_ii: 0.55,
  pcsa_projected_fcsa_cm2: 53,
  image_url: null,
}

export function planArtifact(lockVersion = 4): PlanDraftArtifact {
  return {
    id: 11,
    revision_id: 21,
    revision_no: 1,
    lock_version: lockVersion,
    name: 'PPLPP',
    description: 'Five-day microcycle',
    accent: null,
    image_url: null,
    scope: 'library',
    source_plan_id: null,
    plan_run_id: null,
    days: [
      {
        id: 31,
        ordinal: 0,
        weekday: 1,
        name: 'Push A',
        description: null,
        icon: null,
        workout_unit: {
          id: 41,
          name: 'Push A workout',
          description: null,
          warmup_notes: null,
          stretch_notes: null,
          exercise_slots: [
            {
              id: 51,
              ordinal: 0,
              name: 'Primary chest press',
              description: null,
              goal: 'Main progressive chest stimulus',
              role: 'PRIMARY_PROGRESSIVE',
              volume_axis: null,
              loading_mode: 'moderate_load',
              loading_cycle: null,
              target_muscle_slugs: [muscle.slug],
              variants: [
                {
                  id: 61,
                  ordinal: 0,
                  variant_type: 'DEFAULT',
                  exercise_slug: exercise.slug,
                  progression_model_slug: null,
                  progression_id: '11111111-1111-4111-8111-111111111111',
                  load_step_kg: null,
                  active_working_sets: null,
                  sets: [
                    {
                      id: 71,
                      ordinal: 0,
                      reps: { min: 5, max: 7, semantics: 'undefined' },
                      rir: 'RIR2',
                      role: 'working',
                      load_spec: { kind: 'absolute' },
                      min_volume_level: 0,
                      loading_mode: null,
                      loading_cycle: null,
                    },
                  ],
                },
              ],
            },
          ],
        },
      },
    ],
  }
}
