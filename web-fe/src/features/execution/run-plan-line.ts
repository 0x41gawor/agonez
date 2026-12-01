import type { PlanRunListItem } from '@/api/execution-types'

type Translate = (key: string, values: Record<string, unknown>) => string

/**
 * "Run plan: {name} · copied from {source}" (`05` §2.2): which plan a run executes, and where
 * its copy came from. The run plan's own code means nothing to the athlete and is left out.
 */
export function runPlanLine(run: Pick<PlanRunListItem, 'plan' | 'source_plan'>, t: Translate): string {
  const { plan, source_plan: source } = run
  return source
    ? t('execution.run.runPlanFrom', { plan: plan.name, source: `${source.code} · ${source.name}` })
    : t('execution.run.sourceDeleted', { plan: plan.name })
}
