import type { QueryRecord } from './types'
import { apiUrl } from './url'
import { activeLocale, i18n } from '@/i18n'

/** The Execution API's error body (`/api/v1/exec`, `/api/v1/mobile`): `{"error": {code, message, details}}`. */
export interface ErrorBody<D = Record<string, unknown>> {
  code: string
  message: string
  details: D
}

/** One FastAPI request-validation issue. */
export interface RequestValidationIssue {
  loc: Array<string | number>
  msg: string
  type: string
}

/**
 * A non-2xx answer. `details` is the parsed body as received (text when it was not JSON).
 *
 * The two backend conventions are exposed separately:
 * - Execution API: `envelope` / `code` / `errorDetails` read `{"error": {code, message, details}}`;
 * - Plans API: `detail` reads FastAPI's `{"detail": "..."}` (a string) or its 422 issue list.
 * `validationIssues` gives the request-validation issues of either convention.
 */
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly details: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
  }

  /** The Execution error envelope's body, or `null` for any other body. */
  get envelope(): ErrorBody | null {
    return errorEnvelope(this.details)
  }

  get code(): string | null {
    return this.envelope?.code ?? null
  }

  /** The envelope's `details` object (`{}` when the backend sent none), or `null` without an envelope. */
  get errorDetails(): Record<string, unknown> | null {
    return this.envelope?.details ?? null
  }

  /** FastAPI's `detail` (Plans API): a message, or the request-validation issues; `null` otherwise. */
  get detail(): string | RequestValidationIssue[] | null {
    if (!isRecord(this.details) || !('detail' in this.details)) return null
    const detail = this.details.detail
    if (typeof detail === 'string') return detail
    return Array.isArray(detail) ? detail.filter(isValidationIssue) : null
  }

  get validationIssues(): RequestValidationIssue[] {
    const detail = this.detail
    if (Array.isArray(detail)) return detail
    const issues = this.code === 'request_validation' ? this.errorDetails?.issues : null
    return Array.isArray(issues) ? issues.filter(isValidationIssue) : []
  }
}

/** Narrows `error` to an Execution API error with this `code`. */
export function isApiErrorCode(error: unknown, code: string): error is ApiError {
  return error instanceof ApiError && error.code === code
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function isValidationIssue(value: unknown): value is RequestValidationIssue {
  return isRecord(value) && Array.isArray(value.loc) && typeof value.msg === 'string'
}

function errorEnvelope(body: unknown): ErrorBody | null {
  if (!isRecord(body) || !isRecord(body.error)) return null
  const { code, message, details } = body.error
  if (typeof code !== 'string') return null
  return {
    code,
    message: typeof message === 'string' ? message : '',
    details: isRecord(details) ? details : {},
  }
}

export function buildQuery(params: QueryRecord = {}): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value == null || value === '') continue
    if (Array.isArray(value)) {
      value.forEach((entry) => search.append(key, entry))
    } else {
      search.set(key, String(value))
    }
  }
  const encoded = search.toString()
  return encoded ? `?${encoded}` : ''
}

async function requestJson<T>(path: string, request: RequestInit): Promise<T> {
  const headers = new Headers(request.headers)
  headers.set('Accept-Language', activeLocale())
  request.headers = headers
  const response = await fetch(apiUrl(path), request)

  if (!response.ok) {
    const raw = await response.text()
    let details: unknown = raw
    try {
      details = JSON.parse(raw) as unknown
    } catch {
      // Keep a non-JSON proxy error as readable text.
    }
    const detail = apiErrorMessage(details) ?? response.statusText
    throw new ApiError(detail || i18n.global.t('errors.requestFailed'), response.status, details)
  }
  return response.json() as Promise<T>
}

function apiErrorMessage(details: unknown): string | null {
  if (!isRecord(details)) return null
  if (isRecord(details.error) && 'message' in details.error) return String(details.error.message)
  if (!('detail' in details)) return null
  const detail = details.detail
  if (Array.isArray(detail)) {
    const messages = detail.filter(isValidationIssue).map((issue) => issue.msg)
    return messages.length ? messages.join('; ') : null
  }
  return String(detail)
}

export async function getJson<T>(path: string, params?: QueryRecord, signal?: AbortSignal): Promise<T> {
  const request: RequestInit = {
    headers: { Accept: 'application/json' },
  }
  if (signal) request.signal = signal
  return requestJson<T>(`${path}${buildQuery(params)}`, request)
}

export async function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const request: RequestInit = {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
  if (signal) request.signal = signal
  return requestJson<T>(path, request)
}

export async function putJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const request: RequestInit = {
    method: 'PUT',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
  if (signal) request.signal = signal
  return requestJson<T>(path, request)
}

/** Upload a single binary body, such as an image, as the whole request. */
export async function putBinary<T>(
  path: string,
  body: Blob,
  signal?: AbortSignal,
): Promise<T> {
  const request: RequestInit = {
    method: 'PUT',
    headers: { Accept: 'application/json', 'Content-Type': body.type },
    body,
  }
  if (signal) request.signal = signal
  return requestJson<T>(path, request)
}

export async function patchJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const request: RequestInit = {
    method: 'PATCH',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
  if (signal) request.signal = signal
  return requestJson<T>(path, request)
}

export async function deleteRequest(path: string, signal?: AbortSignal): Promise<void> {
  const request: RequestInit = {
    method: 'DELETE',
    headers: { Accept: 'application/json', 'Accept-Language': activeLocale() },
  }
  if (signal) request.signal = signal
  const response = await fetch(apiUrl(path), request)
  if (response.ok) return

  const raw = await response.text()
  let details: unknown = raw
  try {
    details = JSON.parse(raw) as unknown
  } catch {
    // Keep a non-JSON proxy error as readable text.
  }
  const detail = apiErrorMessage(details) ?? response.statusText
  throw new ApiError(detail || i18n.global.t('errors.requestFailed'), response.status, details)
}
