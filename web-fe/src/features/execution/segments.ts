// Loads are only comparable within consecutive points of one core exercise (`04` §2, D9): a plan
// modification during a run can replace the exercise of a trace. Callers apply these rules only
// while the run-plan UI is shown.
import type { LoadSeries, WorkoutTraceResponse } from '@/api/execution-types'

/** Consecutive items with one exercise, in order. */
export function exerciseSegments<T>(items: readonly T[], exerciseId: (item: T) => number): T[][] {
  const segments: T[][] = []
  items.forEach((item) => {
    const current = segments.at(-1)
    if (current && exerciseId(current[0]!) === exerciseId(item)) current.push(item)
    else segments.push([item])
  })
  return segments
}

export interface SparkBar {
  /** Pixels; 2 for an occurrence without a load. */
  height: number
  /** The first drawn occurrence of another exercise than the one before it. */
  startsSegment: boolean
  /** `null` when the trace is not split by exercise, or the occurrence has no performance. */
  exerciseName: string | null
}

export interface ColumnLoads { bars: SparkBar[]; delta: number | null }

type Column = WorkoutTraceResponse['columns'][number]

function bars(
  values: Array<number | null>,
  segmentOf: (index: number) => { key: number; name: string } | null,
  split: boolean,
): SparkBar[] {
  const ranges = new Map<number | null, number[]>()
  values.forEach((value, index) => {
    if (value == null) return
    const key = segmentOf(index)?.key ?? null
    ranges.set(key, [...(ranges.get(key) ?? []), value])
  })
  let previous: number | null = null
  return values.map((value, index) => {
    const segment = segmentOf(index)
    const startsSegment = split && segment != null && previous != null && segment.key !== previous
    if (segment) previous = segment.key
    const range = ranges.get(segment?.key ?? null) ?? []
    const height = value == null
      ? 2
      : 4 + ((value - Math.min(...range)) / Math.max(1, Math.max(...range) - Math.min(...range))) * 16
    return { height, startsSegment, exerciseName: split ? segment?.name ?? null : null }
  })
}

/** A workout-trace column as the server summarises it: every occurrence on one scale. */
export function wholeColumnLoads(column: Column): ColumnLoads {
  return { bars: bars(column.top_load_series, () => null, false), delta: column.delta_pct_first_to_latest }
}

/**
 * A workout-trace column under the load-series segment rule. The workout trace names no exercise,
 * so `series` (the same track's `top_set_load` series, drafts included) supplies it: each
 * exercise's bars get their own scale and the change shown is that of the latest exercise.
 * `ordinals[i]` is the microcycle of `top_load_series[i]`.
 */
export function segmentedColumnLoads(column: Column, series: LoadSeries, ordinals: number[]): ColumnLoads {
  const byMicrocycle = new Map<number, { key: number; name: string }>()
  exerciseSegments(series.points, (point) => point.exercise_id).forEach((points, key) => {
    points.forEach((point) => byMicrocycle.set(point.microcycle_ordinal, { key, name: point.exercise_name }))
  })
  return {
    bars: bars(column.top_load_series, (index) => byMicrocycle.get(ordinals[index] ?? -1) ?? null, true),
    delta: series.delta_pct,
  }
}
