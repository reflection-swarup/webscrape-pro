/**
 * Live job view: progress, timeline, quality report and results.
 *
 * Polls while the job is QUEUED or RUNNING and stops as soon as it reaches a
 * terminal state, so a finished job left open in a tab costs nothing.
 */

import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import {
  CellValue,
  ErrorAlert,
  HealthBadge,
  Spinner,
  Stat,
  StatusBadge,
  formatDateTime,
  formatDuration,
} from '../components/common'
import * as api from '../services/api'
import type { ExportFormat, JobDetail, JobResults } from '../types'

const POLL_INTERVAL_MS = 1500
const PAGE_SIZE = 25

export default function JobDetailPage() {
  const { jobId = '' } = useParams()

  const [job, setJob] = useState<JobDetail | null>(null)
  const [results, setResults] = useState<JobResults | null>(null)
  const [offset, setOffset] = useState(0)
  const [validOnly, setValidOnly] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [downloading, setDownloading] = useState<ExportFormat | null>(null)
  const [cancelling, setCancelling] = useState(false)

  const isLive = job ? job.status === 'QUEUED' || job.status === 'RUNNING' : true

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      try {
        const detail = await api.getJob(jobId)
        if (cancelled) return
        setJob(detail)
        setError(null)
        if (detail.status === 'QUEUED' || detail.status === 'RUNNING') {
          timer = window.setTimeout(tick, POLL_INTERVAL_MS)
        }
      } catch (caught) {
        if (!cancelled) setError(caught)
      }
    }

    void tick()
    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [jobId])

  const loadResults = useCallback(async () => {
    try {
      setResults(await api.getJobResults(jobId, { limit: PAGE_SIZE, offset, validOnly }))
    } catch (caught) {
      setError(caught)
    }
  }, [jobId, offset, validOnly])

  // Refresh the table as the record count moves, and once more when the job
  // reaches a terminal state. Deliberately not keyed on the whole job object,
  // which changes identity on every poll.
  const recordsFound = job?.records_found
  const jobStatus = job?.status
  useEffect(() => {
    if (jobStatus === undefined) return
    void loadResults()
  }, [recordsFound, jobStatus, loadResults])

  const handleDownload = async (format: ExportFormat) => {
    setDownloading(format)
    setError(null)
    try {
      await api.downloadExport(jobId, format)
    } catch (caught) {
      setError(caught)
    } finally {
      setDownloading(null)
    }
  }

  const handleCancel = async () => {
    setCancelling(true)
    try {
      await api.cancelJob(jobId)
      setJob(await api.getJob(jobId))
    } catch (caught) {
      setError(caught)
    } finally {
      setCancelling(false)
    }
  }

  if (!job) {
    return (
      <div className="card">
        <ErrorAlert error={error} />
        {!error && <Spinner label="Loading job…" />}
      </div>
    )
  }

  const hasRecords = job.records_found > 0
  const quality = job.quality_report

  return (
    <>
      <div className="page-head" style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
        <h1 style={{ margin: 0 }}>Scraping job</h1>
        <StatusBadge status={job.status} />
        <div style={{ marginLeft: 'auto' }}>
          <Link to="/history">← All jobs</Link>
        </div>
      </div>

      <ErrorAlert error={error} onDismiss={() => setError(null)} />

      {job.error_message && (
        <div className="alert error">
          <strong>{job.error_message}</strong>
        </div>
      )}

      <div className="grid-2">
        <div>
          <div className="card">
            <div className="card-head">
              <h3 style={{ overflowWrap: 'anywhere' }}>{job.target_url}</h3>
              {isLive && (
                <button className="small danger" onClick={handleCancel} disabled={cancelling}>
                  {cancelling ? 'Cancelling…' : 'Cancel'}
                </button>
              )}
            </div>

            <div className={`progress ${job.status === 'QUEUED' ? 'indeterminate' : ''}`}>
              <span style={{ width: `${job.progress_percent}%` }} />
            </div>
            <p className="hint">
              {job.status === 'QUEUED'
                ? 'Waiting for a worker…'
                : `${job.progress_percent}% — page ${job.pages_fetched} of ${job.pages_requested}`}
            </p>

            <div className="stats" style={{ marginTop: '0.9rem' }}>
              <Stat label="Pages" value={job.pages_fetched} />
              <Stat label="Extracted" value={job.records_found} />
              <Stat label="Valid" value={job.records_valid} tone="ok" />
              <Stat
                label="Failed"
                value={job.records_failed}
                tone={job.records_failed > 0 ? 'danger' : undefined}
              />
              <Stat
                label="Duplicates"
                value={job.records_duplicate}
                tone={job.records_duplicate > 0 ? 'warn' : undefined}
              />
              <Stat label="Duration" value={formatDuration(job.duration_seconds)} />
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <h3>Results</h3>
              <label className="checkbox" style={{ marginBottom: 0 }}>
                <input
                  type="checkbox"
                  checked={validOnly}
                  onChange={(event) => {
                    setValidOnly(event.target.checked)
                    setOffset(0)
                  }}
                />
                <span>Valid only</span>
              </label>
            </div>

            {!results || results.records.length === 0 ? (
              <div className="empty">
                {isLive ? 'Waiting for the first records…' : 'This job produced no records.'}
              </div>
            ) : (
              <>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>#</th>
                        {results.columns.map((column) => (
                          <th key={column}>{column}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {results.records.map((record, index) => (
                        <tr key={record.id} className={record.is_valid ? '' : 'invalid'}>
                          <td className="num">{offset + index + 1}</td>
                          {results.columns.map((column) => (
                            <td key={column}>
                              <CellValue value={record.data[column]} />
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="button-row" style={{ marginTop: '0.7rem' }}>
                  <button
                    className="small"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  >
                    ← Previous
                  </button>
                  <span className="hint">
                    {offset + 1}–{Math.min(offset + PAGE_SIZE, results.total)} of {results.total}
                  </span>
                  <button
                    className="small"
                    disabled={offset + PAGE_SIZE >= results.total}
                    onClick={() => setOffset(offset + PAGE_SIZE)}
                  >
                    Next →
                  </button>
                </div>
              </>
            )}
          </div>
        </div>

        <div>
          <div className="card">
            <h3>Download</h3>
            <p className="hint" style={{ marginTop: 0 }}>
              Exports contain records that passed validation.
            </p>
            <div className="button-row">
              {(['csv', 'xlsx', 'json'] as ExportFormat[]).map((format) => (
                <button
                  key={format}
                  className="primary"
                  disabled={!hasRecords || isLive || downloading !== null}
                  onClick={() => handleDownload(format)}
                >
                  {downloading === format ? (
                    <Spinner label="Preparing…" />
                  ) : format === 'xlsx' ? (
                    'Excel'
                  ) : (
                    format.toUpperCase()
                  )}
                </button>
              ))}
            </div>
            {isLive && <p className="hint">Available once the job finishes.</p>}
          </div>

          {quality && (
            <div className="card">
              <h3>Data quality</h3>
              <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', margin: '0.5rem 0 1rem' }}>
                <div
                  className="score-ring"
                  style={{
                    background: `conic-gradient(var(--accent) ${quality.score * 3.6}deg, var(--bg-input) 0deg)`,
                  }}
                >
                  <span
                    style={{
                      background: 'var(--bg-raised)',
                      width: 58,
                      height: 58,
                      borderRadius: '50%',
                      display: 'grid',
                      placeItems: 'center',
                      fontSize: '1.25rem',
                    }}
                  >
                    {quality.score}
                  </span>
                </div>
                <div>
                  <div style={{ fontWeight: 700, textTransform: 'capitalize' }}>{quality.grade}</div>
                  <div className="hint">
                    {Math.round(quality.completeness * 100)}% complete ·{' '}
                    {Math.round(quality.validity * 100)}% valid ·{' '}
                    {Math.round(quality.uniqueness * 100)}% unique
                  </div>
                </div>
              </div>

              {quality.warnings.length > 0 && (
                <div className="alert warn">
                  <ul style={{ margin: 0 }}>
                    {quality.warnings.map((warning, index) => (
                      <li key={index}>{warning}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}

          {job.selector_health && (
            <div className="card">
              <div className="card-head">
                <h3>Selector health</h3>
                <HealthBadge status={job.selector_health.overall} />
              </div>
              <p className="hint" style={{ marginTop: 0 }}>
                How often each selector matched. A sudden drop means the site changed
                its markup.
              </p>
              <table>
                <tbody>
                  {job.selector_health.fields.map((field) => (
                    <tr key={field.field}>
                      <td style={{ fontWeight: 600 }}>{field.field}</td>
                      <td style={{ width: '45%' }}>
                        <span className="meter">
                          <span
                            className={field.status}
                            style={{ width: `${Math.round(field.hit_rate * 100)}%` }}
                          />
                        </span>
                      </td>
                      <td className="num">{Math.round(field.hit_rate * 100)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="card">
            <h3>Activity</h3>
            <div className="log">
              {job.logs.length === 0 && <span className="log-time">No activity yet.</span>}
              {job.logs.map((entry, index) => (
                <div key={index} className={`log-line ${entry.level}`}>
                  <span className="log-time">
                    {new Date(entry.timestamp).toLocaleTimeString()}
                  </span>
                  <span className="log-message">{entry.message}</span>
                </div>
              ))}
            </div>
          </div>

          {job.robots_report && (
            <div className="card">
              <h3>Compliance</h3>
              <p className="hint" style={{ marginTop: 0 }}>{job.robots_report.note}</p>
              <p className="hint">
                Identified to the site as <code>{job.robots_report.user_agent}</code>.
                Started {formatDateTime(job.started_at)}.
              </p>
            </div>
          )}
        </div>
      </div>
    </>
  )
}
