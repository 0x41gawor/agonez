import type { ExerciseExposure, ExerciseTraceResponse } from '@/api/execution-types'
import type { PrescriptionDraft } from '@/stores/executionDrafts'

/**
 * The session the NEXT entry stands for, or `undefined` when no entry stands for one.
 *
 * Saving the upcoming prescription gives that session an `exercise_prescriptions` row, so the
 * trace starts returning it as an ordinary exposure while it is still the next target. Drawn
 * naively the microcycle then appears twice, from one save to the next. The NEXT entry wins:
 * it is the one bound to the draft, so it follows the editor keystroke by keystroke. A target
 * the editor cannot write to (locked, blocked, run not active) keeps its exposure instead,
 * because there the NEXT entry only explains why the prescription is unavailable.
 */
export function nextEntrySessionId(
  trace: ExerciseTraceResponse,
  draft: PrescriptionDraft | undefined,
): number | undefined {
  if (!draft || trace.next?.state !== 'editable') return undefined
  return trace.next.target?.session_id
}

/** The exposures to draw: every one the NEXT entry does not already stand for. */
export function drawnExposures(
  trace: ExerciseTraceResponse,
  draft: PrescriptionDraft | undefined,
): ExerciseExposure[] {
  const entry = nextEntrySessionId(trace, draft)
  if (entry === undefined) return trace.exposures
  return trace.exposures.filter((exposure) => exposure.session.session_id !== entry)
}
