import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'

import { RUN_PLAN_UI_ENABLED } from '@/features/execution/run-plan-flag'

/** The run plan's editor: a top-level route without the Execution tabs (`05` §1). */
const runPlanEditorRoute: RouteRecordRaw = {
  path: '/execution/runs/:runId(\\d+)/plan/edit',
  name: 'execution-run-plan-editor',
  component: () => import('@/views/execution/RunPlanEditorView.vue'),
  props: true,
}

/** The Run plan tab, a child of `/execution/runs/:runId`. */
const runPlanTabRoute: RouteRecordRaw = {
  path: 'plan',
  name: 'execution-run-plan',
  component: () => import('@/views/execution/ExecutionRunPlanView.vue'),
}

/** The app's routes; the run-plan routes exist only while `runPlanUi` is on. */
export function appRoutes(runPlanUi: boolean = RUN_PLAN_UI_ENABLED): RouteRecordRaw[] {
  return [
    { path: '/', redirect: '/home' },
    {
      path: '/home',
      name: 'home',
      component: () => import('@/views/HomeView.vue'),
    },
    {
      path: '/atlas/exercises',
      name: 'exercises',
      component: () => import('@/views/AtlasIndexView.vue'),
      props: { kind: 'exercises' },
    },
    {
      path: '/atlas/muscles',
      name: 'muscles',
      component: () => import('@/views/AtlasIndexView.vue'),
      props: { kind: 'muscles' },
    },
    {
      path: '/atlas/exercises/:slug',
      name: 'exercise-detail',
      component: () => import('@/views/ExerciseDetailView.vue'),
      props: true,
    },
    {
      path: '/atlas/muscles/:slug',
      name: 'muscle-detail',
      component: () => import('@/views/MuscleDetailView.vue'),
      props: true,
    },
    {
      path: '/plans',
      name: 'plans',
      component: () => import('@/views/PlanListView.vue'),
    },
    {
      path: '/plans/:planId(\\d+)',
      name: 'plan-editor',
      component: () => import('@/views/PlanCreatorView.vue'),
      props: true,
    },
    {
      path: '/execution',
      name: 'execution',
      component: () => import('@/views/execution/ExecutionLandingView.vue'),
    },
    {
      path: '/mobile-demo',
      name: 'mobile-demo',
      component: () => import('@/views/MobileDemoView.vue'),
    },
    {
      path: '/execution/runs/new',
      name: 'execution-new-run',
      component: () => import('@/views/execution/NewPlanRunView.vue'),
    },
    ...(runPlanUi ? [runPlanEditorRoute] : []),
    {
      path: '/execution/runs/:runId(\\d+)',
      component: () => import('@/views/execution/ExecutionLayout.vue'),
      props: true,
      children: [
        { path: '', name: 'execution-overview', component: () => import('@/views/execution/ExecutionOverviewView.vue') },
        { path: 'analysis', name: 'execution-analysis', component: () => import('@/views/execution/ExecutionAnalysisView.vue') },
        { path: 'analysis/workouts/:workoutTraceId(\\d+)', name: 'execution-workout-trace', component: () => import('@/views/execution/WorkoutTraceView.vue'), props: true },
        { path: 'timeline', name: 'execution-timeline', component: () => import('@/views/execution/ExecutionTimelineView.vue') },
        { path: 'loads', name: 'execution-loads', component: () => import('@/views/execution/ExecutionLoadsView.vue') },
        ...(runPlanUi ? [runPlanTabRoute] : []),
      ],
    },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/views/NotFoundView.vue') },
  ]
}

export function createAppRouter(
  history: RouterHistory = createWebHistory(import.meta.env.BASE_URL),
  runPlanUi: boolean = RUN_PLAN_UI_ENABLED,
) {
  return createRouter({
    history,
    routes: appRoutes(runPlanUi),
    scrollBehavior(to, from, savedPosition) {
      if (savedPosition) return savedPosition
      if (to.path !== from.path) return { top: 0 }
      return false
    },
  })
}

const router = createAppRouter()

export default router
