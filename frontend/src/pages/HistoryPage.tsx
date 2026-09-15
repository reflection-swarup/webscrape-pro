/** Job history (design document section 4.11). */

import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  ErrorAlert,
  Spinner,
  StatusBadge,
  formatDateTime,
  formatDuration,
  hostOf,
} from '../components/common'
import * as api from '../services/api'
import type { JobStatus, JobSummary } from '../types'

const PAGE_SIZE = 20

const STATUSES: Array<JobStatus | 'ALL'> = [
  'ALL',
  'QUEUED',
  'RUNNING',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
]

export default function HistoryPage() {
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [filter, setFilter] = useState<JobStatus | 'ALL'>('ALL')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const response = await api.listJobs({
        limit: PAGE_SIZE,
        offset,
        status: filter === 'ALL' ? undefined : filter,
      })
      setJobs(response.jobs)
      setTotal(response.total)
      setError(null)
    } catch (caught) {
      setError(caught)
    } finally {
      setLoading(false)
    }
  }, [offset, filter])

  useEffect(() => {
    void load()
  }, [load])

  const handleDelete = async (jobId: string) => {
    if (!window.confirm('Delete this job and all of its records? This cannot be undone.')) {
      return
    }
    try {
      await api.deleteJob(jobId)
      await load()
    } catch (caught) {
      setError(caught)
    }
  }

  return (
    <>
      <div className="page-head">
        <h1>Job history</h1>
        <p>Every scraping job, newest first.</p>
      </div>

      <ErrorAlert error={error} onDismiss={() => setError(null)} />

      <div className="card">
        <div className="card-head">
          <div className="button-row">
            {STATUSES.map((status) => (
              <button
                key={status}
                type="button"
                className={`small ${filter === status ? 'primary' : 'ghost'}`}
                onClick={() => {
                  setFilter(status)
                  setOffset(0)
                }}
              >
                {status === 'ALL' ? 'All' : status}
              </button>
            ))}
          </div>
          <button type="button" className="small" onClick={() => void load()}>
            Refresh
          </button>
        </div>

        {loading && jobs.length === 0 ? (
          <div className="empty">
            <Spinner label="Loading jobs…" />
          </div>
        ) : jobs.length === 0 ? (
          <div className="empty">
            No jobs yet. <Link to="/">Start your first scrape.</Link>
          </div>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Site</th>
                    <th>Status</th>
                    <th>Records</th>
                    <th>Valid</th>
                    <th>Dupes</th>
                    <th>Duration</th>
                    <th>Created</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {jobs.map((job) => (
                    <tr key={job.id}>
                      <td>
                        <Link to={`/jobs/${job.id}`} style={{ fontWeight: 600 }}>
                          {hostOf(job.target_url)}
                        </Link>
                        {job.error_message && (
                          <div className="hint" style={{ color: 'var(--danger)' }}>
                            {job.error_message}
                          </div>
                        )}
                      </td>
                      <td>
                        <StatusBadge status={job.status} />
                      </td>
                      <td className="num">{job.records_found}</td>
                      <td className="num">{job.records_valid}</td>
                      <td className="num">{job.records_duplicate}</td>
                      <td className="num">{formatDuration(job.duration_seconds)}</td>
                      <td>{formatDateTime(job.created_at)}</td>
                      <td>
                        <button
                          type="button"
                          className="ghost small danger"
                          onClick={() => void handleDelete(job.id)}
                          aria-label="Delete job"
                          title="Delete job"
                        >
                          &times;
                        </button>
                      </td>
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
                {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
              </span>
              <button
                className="small"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                Next →
              </button>
            </div>
          </>
        )}
      </div>
    </>
  )
}
