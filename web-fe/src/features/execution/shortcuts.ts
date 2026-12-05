export type AnalysisShortcut = 'saveNext' | 'save' | 'next' | 'previous' | 'closeQueue'

/**
 * Keyboard mapping for the Analysis screen.
 *
 * Ctrl/Cmd+S is the reflex key, so it does the move a coach makes all day — save this
 * exercise and go to the next one. Ctrl/Cmd+Enter is the one that stays put. Both work
 * while typing in a load field, which is where the hands already are; the plain letter
 * keys do not, or they would be swallowed by the prescription the coach is writing.
 *
 * The screen holds other editors with their own save buttons — the setup note, an exposure
 * comment. Those claim the key by calling `preventDefault`, which they must do anyway to
 * keep the browser's own save dialog away, and this mapping then stands down. Without that
 * the page would save the prescription and advance, dropping what was typed in the editor.
 */
export function analysisShortcut(event: KeyboardEvent): AnalysisShortcut | null {
  if (event.defaultPrevented) return null
  const modified = event.ctrlKey || event.metaKey
  if (modified && event.key.toLowerCase() === 's') return 'saveNext'
  if (modified && event.key === 'Enter') return 'save'
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select, [contenteditable="true"]')) return null
  if (event.key.toLowerCase() === 'j') return 'next'
  if (event.key.toLowerCase() === 'k') return 'previous'
  return event.key === 'Escape' ? 'closeQueue' : null
}
