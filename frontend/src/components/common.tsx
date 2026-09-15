/** Small presentational pieces shared across pages. */

import type { ReactNode } from 'react'

import type { JobStatus } from '../types'
import { ApiError } from '../services/api'

export function StatusBadge({ status }: { status: JobStatus }) {
  return <span className={`badge ${status.toLowerCase()}`}>{status}</span>
}

export function HealthBadge({ status }: { status: 'healthy' | 'degraded' | 'broken' }) {
  return <span className={`badge ${status}`}>{status}</span>
}

/**
 * Renders an error from the API.
 *
 * The backend returns only `{code, message}`, so there is nothing sensitive to
 * filter here -- the message is written to be shown to the user as-is.
 */
export function ErrorAlert({ error, onDismiss }: { error: unknown; onDismiss?: () => void }) {
  if (!error) return null

  const apiError = error instanceof ApiError ? error : null
  const message =
    apiError?.message ??
    (error instanceof Error ? error.message : 'Something went wrong.')

  return (
    <div className="alert error">
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.5rem' }}>
        <strong>{message}</strong>
        {onDismiss && (
          <button className="ghost small" onClick={onDismiss} aria-label="Dismiss">
            &times;
          </button>
        )}
      </div>
      {apiError && apiError.problems.length > 0 && (
        <ul>
          {apiError.problems.map((problem, index) => (
            <li key={index}>
              <code>{problem.field}</code>: {problem.problem}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export function Stat({
  label,
  value,
  tone,
}: {
  label: string
  value: ReactNode
  tone?: 'ok' | 'warn' | 'danger'
}) {
  return (
    <div className={`stat ${tone ?? ''}`}>
      <div className="value">{value}</div>
      <div className="label">{label}</div>
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
      <span className="spinner" aria-hidden="true" />
      {label}
    </span>
  )
}

/** Renders a scraped cell value, distinguishing an empty value from "false". */
export function CellValue({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === '') {
    return <span className="null">—</span>
  }
  if (typeof value === 'boolean') return <>{value ? 'Yes' : 'No'}</>
  if (typeof value === 'number') return <>{value.toLocaleString()}</>

  const text = String(value)
  if (/^https?:\/\//.test(text)) {
    return (
      <a href={text} target="_blank" rel="noopener noreferrer nofollow">
        {text.length > 60 ? `${text.slice(0, 57)}…` : text}
      </a>
    )
  }
  return <>{text}</>
}

export function formatDateTime(iso: string | null): string {
  if (!iso) return '—'
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return '—'
  if (seconds < 60) return `${seconds.toFixed(1)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m ${Math.round(seconds % 60)}s`
}

export function hostOf(url: string): string {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}
