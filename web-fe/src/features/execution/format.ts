import { intlLocale } from '@/i18n'

export function executionDate(value: string, options: Intl.DateTimeFormatOptions = { day: '2-digit', month: 'short' }): string {
  return new Intl.DateTimeFormat(intlLocale(), { ...options, timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`))
}

export function executionDateTime(value: string | null): string {
  if (!value) return '—'
  return new Intl.DateTimeFormat(intlLocale(), { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}

/** The clock time a session was opened or closed, without the date the card already shows. */
export function executionTime(value: string | null): string | null {
  if (!value) return null
  return new Intl.DateTimeFormat(intlLocale(), { hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}

/**
 * The calendar day a timestamp falls on for the person reading it.
 *
 * `started_at` is UTC and the clock beside it is rendered local, so the day has to be
 * taken locally too: comparing the instant's UTC date against a scheduled date would
 * claim a session moved whenever the two sit on opposite sides of midnight.
 */
export function executionLocalDate(value: string): string {
  const date = new Date(value)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

/**
 * How long a session took, as `1h23min` or `46min`.
 *
 * Deliberately not localized into words: this sits in a calendar cell beside the
 * workout name, where it has to stay short and read the same in every language.
 * Returns null unless both ends are known, so an in-progress session shows nothing
 * rather than a figure that grows while you look at it.
 */
export function sessionDuration(startedAt: string | null, completedAt: string | null): string | null {
  if (!startedAt || !completedAt) return null
  const minutes = Math.round((new Date(completedAt).getTime() - new Date(startedAt).getTime()) / 60_000)
  if (!Number.isFinite(minutes) || minutes < 0) return null
  const hours = Math.floor(minutes / 60)
  return hours ? `${hours}h${String(minutes % 60).padStart(2, '0')}min` : `${minutes}min`
}

export function weekdayShort(index: number): string {
  const date = new Date('2026-10-05T12:00:00Z')
  date.setUTCDate(date.getUTCDate() + index)
  return new Intl.DateTimeFormat(intlLocale(), { weekday: 'short', timeZone: 'UTC' }).format(date)
}

export function loadValue(value: number | null): string {
  if (value == null) return '—'
  return new Intl.NumberFormat(intlLocale(), { maximumFractionDigits: 2 }).format(value)
}

export function parseLoad(value: string): number | null | undefined {
  if (!value.trim()) return null
  const normalized = value.trim().replace(',', '.')
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) return undefined
  const number = Number(normalized)
  return Number.isFinite(number) && number >= 0 && number <= 1000 ? number : undefined
}
