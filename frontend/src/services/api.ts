/**
 * API client.
 *
 * Every failure is normalised into an `ApiError` carrying the backend's own
 * `code` and human-readable `message`, so components never have to reach into
 * a raw Response to work out what to tell the user.
 */

import type {
  AutoDetectResponse,
  ConfigTemplate,
  ExportFormat,
  ExtractionConfig,
  JobDetail,
  JobList,
  JobResults,
  JobStatus,
  JobSummary,
  PreviewResponse,
  RobotsCheckResponse,
  SavedConfig,
  ScrapeJobCreated,
  ScrapeRequest,
  ServerLimits,
} from '../types'

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? ''
const PREFIX = `${API_BASE}/api/v1`

/**
 * API key handling.
 *
 * The key is held in localStorage so a reload does not log you out. That makes
 * it readable by any script on this origin, which is an accepted trade for a
 * single-operator tool: the alternative, an httpOnly cookie, needs a session
 * endpoint the API deliberately does not have.
 *
 * When the server has no keys configured every request simply succeeds without
 * one, so this costs nothing in local development.
 */
const API_KEY_STORAGE = 'webscrape.apiKey'
const API_KEY_HEADER = 'X-API-Key'

export function getApiKey(): string {
  try {
    return localStorage.getItem(API_KEY_STORAGE) ?? ''
  } catch {
    // Private-mode browsers can throw on access rather than return null.
    return ''
  }
}

export function setApiKey(key: string): void {
  try {
    if (key) localStorage.setItem(API_KEY_STORAGE, key)
    else localStorage.removeItem(API_KEY_STORAGE)
  } catch {
    // Not fatal: the key simply will not survive a reload.
  }
}

/**
 * Broadcast that the server rejected our key.
 *
 * An event rather than a callback: the API module has no React context, and
 * every caller would otherwise have to handle 401 itself and get it wrong
 * somewhere.
 */
export const UNAUTHORIZED_EVENT = 'webscrape:unauthorized'

function notifyUnauthorized(): void {
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT))
}

function authHeaders(): Record<string, string> {
  const key = getApiKey()
  return key ? { [API_KEY_HEADER]: key } : {}
}

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly problems: Array<{ field: string; problem: string }>

  constructor(
    message: string,
    code: string,
    status: number,
    problems: Array<{ field: string; problem: string }> = [],
  ) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.problems = problems
  }
}

async function toApiError(response: Response): Promise<ApiError> {
  let code = 'http_error'
  let message = `Request failed with status ${response.status}.`
  let problems: Array<{ field: string; problem: string }> = []

  try {
    const body = await response.json()
    if (typeof body?.message === 'string') message = body.message
    if (typeof body?.code === 'string') code = body.code
    if (Array.isArray(body?.problems)) problems = body.problems
  } catch {
    // A non-JSON body (a proxy error page, say) leaves the defaults in place.
  }

  return new ApiError(message, code, response.status, problems)
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${PREFIX}${path}`, {
      ...init,
      headers: {
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...authHeaders(),
        ...init?.headers,
      },
    })
  } catch {
    // fetch only rejects on a network-level failure.
    throw new ApiError(
      'Could not reach the API. Check that the backend is running.',
      'network_error',
      0,
    )
  }

  if (!response.ok) {
    const error = await toApiError(response)
    if (error.status === 401) notifyUnauthorized()
    throw error
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

// --------------------------------------------------------------------------- //
// Jobs
// --------------------------------------------------------------------------- //

export const createScrapeJob = (payload: ScrapeRequest) =>
  request<ScrapeJobCreated>('/scrape', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getLimits = () => request<ServerLimits>('/limits')

export const getJob = (jobId: string) => request<JobDetail>(`/scrape/${jobId}`)

export const getJobResults = (
  jobId: string,
  options: { limit?: number; offset?: number; validOnly?: boolean } = {},
) => {
  const params = new URLSearchParams({
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  })
  if (options.validOnly) params.set('valid_only', 'true')
  return request<JobResults>(`/scrape/${jobId}/results?${params}`)
}

export const listJobs = (options: { limit?: number; offset?: number; status?: JobStatus } = {}) => {
  const params = new URLSearchParams({
    limit: String(options.limit ?? 20),
    offset: String(options.offset ?? 0),
  })
  if (options.status) params.set('status', options.status)
  return request<JobList>(`/jobs?${params}`)
}

export const cancelJob = (jobId: string) =>
  request<JobSummary>(`/scrape/${jobId}/cancel`, { method: 'POST' })

export const deleteJob = (jobId: string) =>
  request<void>(`/scrape/${jobId}`, { method: 'DELETE' })

// --------------------------------------------------------------------------- //
// Export
// --------------------------------------------------------------------------- //

export function exportUrl(jobId: string, format: ExportFormat, includeInvalid = false): string {
  const params = new URLSearchParams({ format })
  if (includeInvalid) params.set('include_invalid', 'true')
  return `${PREFIX}/scrape/${jobId}/export?${params}`
}

/**
 * Download an export.
 *
 * Fetched rather than linked so an error comes back as a readable message
 * instead of the browser navigating to a JSON error page, and so the filename
 * the server chose (via Content-Disposition) is preserved.
 */
export async function downloadExport(
  jobId: string,
  format: ExportFormat,
  includeInvalid = false,
): Promise<void> {
  const response = await fetch(exportUrl(jobId, format, includeInvalid), {
    headers: authHeaders(),
  })
  if (!response.ok) throw await toApiError(response)

  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename="?([^";]+)"?/.exec(disposition)
  const filename = match?.[1] ?? `webscrape-export.${format}`

  const href = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(href)
}

// --------------------------------------------------------------------------- //
// Tools
// --------------------------------------------------------------------------- //

export const autodetect = (targetUrl: string, render = false, maxFields = 8) =>
  request<AutoDetectResponse>('/tools/autodetect', {
    method: 'POST',
    body: JSON.stringify({ target_url: targetUrl, render, max_fields: maxFields }),
  })

export const preview = (targetUrl: string, config: ExtractionConfig, limit = 5) =>
  request<PreviewResponse>('/tools/preview', {
    method: 'POST',
    body: JSON.stringify({ target_url: targetUrl, config, limit }),
  })

export const checkRobots = (targetUrl: string) =>
  request<RobotsCheckResponse>('/tools/robots-check', {
    method: 'POST',
    body: JSON.stringify({ target_url: targetUrl }),
  })

// --------------------------------------------------------------------------- //
// Configurations
// --------------------------------------------------------------------------- //

export const listTemplates = () =>
  request<{ total: number; templates: ConfigTemplate[] }>('/configs/templates')

export const listConfigs = () =>
  request<{ total: number; configs: SavedConfig[] }>('/configs')

export const saveConfig = (payload: {
  name: string
  description?: string
  target_url?: string
  configuration: ExtractionConfig
}) => request<SavedConfig>('/configs', { method: 'POST', body: JSON.stringify(payload) })

export const deleteConfig = (configId: string) =>
  request<void>(`/configs/${configId}`, { method: 'DELETE' })
