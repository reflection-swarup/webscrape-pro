/**
 * The job-creation screen.
 *
 * The flow it encourages is: paste a URL, let auto-detect propose the fields,
 * preview the first few records, then start the real job. That order matters --
 * previewing is cheap and instant, whereas a misconfigured 50-page job wastes
 * both our capacity and the target site's.
 */

import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'

import ConfigBuilder, { emptyConfig } from '../components/ConfigBuilder'
import { CellValue, ErrorAlert, Spinner } from '../components/common'
import Landing from '../components/Landing'
import * as api from '../services/api'
import type {
  ConfigTemplate,
  ExportFormat,
  ExtractionConfig,
  PreviewResponse,
  RobotsCheckResponse,
  ServerLimits,
} from '../types'

// Used only until the server reports its real caps on mount.
const FALLBACK_LIMITS: ServerLimits = {
  max_pages_per_job: 50,
  max_records_per_job: 5000,
  max_job_duration_seconds: 900,
  max_response_bytes: 5 * 1024 * 1024,
  default_delay_seconds: 1,
  respect_robots_txt: true,
  user_agent: 'WebScrapePro/1.0',
}

type Busy = 'autodetect' | 'preview' | 'robots' | 'submit' | null

export default function NewJobPage() {
  const navigate = useNavigate()

  const [targetUrl, setTargetUrl] = useState('')
  const [config, setConfig] = useState<ExtractionConfig>(emptyConfig)
  const [maxPages, setMaxPages] = useState(1)
  const [maxRecords, setMaxRecords] = useState(100)
  const [outputFormat, setOutputFormat] = useState<ExportFormat>('csv')
  const [renderForDetect, setRenderForDetect] = useState(false)

  const [limits, setLimits] = useState<ServerLimits>(FALLBACK_LIMITS)
  const [templates, setTemplates] = useState<ConfigTemplate[]>([])
  const [previewResult, setPreviewResult] = useState<PreviewResponse | null>(null)
  const [robots, setRobots] = useState<RobotsCheckResponse | null>(null)
  const [notes, setNotes] = useState<string[]>([])

  const [busy, setBusy] = useState<Busy>(null)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    api.listTemplates().then(
      (response) => setTemplates(response.templates),
      () => setTemplates([]), // the template list is a convenience, not a blocker
    )
    // Size the inputs from the server's actual configuration, so raising a
    // limit in the environment takes effect here without a code change.
    api.getLimits().then(setLimits, () => setLimits(FALLBACK_LIMITS))
  }, [])

  const hasUrl = targetUrl.trim().length > 0
  const configReady = config.fields.some((field) => field.selector.trim().length > 0)

  const run = async (kind: Exclude<Busy, null>, action: () => Promise<void>) => {
    setBusy(kind)
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(null)
    }
  }

  const handleAutodetect = () =>
    run('autodetect', async () => {
      setPreviewResult(null)
      const result = await api.autodetect(targetUrl.trim(), renderForDetect)
      setNotes(result.notes)
      if (result.suggested_config) {
        setConfig(result.suggested_config)
      }
    })

  const handlePreview = () =>
    run('preview', async () => {
      const result = await api.preview(targetUrl.trim(), config, 5)
      setPreviewResult(result)
      setNotes(result.warnings)
    })

  const handleRobots = () =>
    run('robots', async () => {
      setRobots(await api.checkRobots(targetUrl.trim()))
    })

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    void run('submit', async () => {
      const created = await api.createScrapeJob({
        target_url: targetUrl.trim(),
        config,
        max_pages: maxPages,
        max_records: maxRecords,
        output_format: outputFormat,
        respect_robots: true,
      })
      navigate(`/jobs/${created.job_id}`)
    })
  }

  const applyTemplate = (template: ConfigTemplate) => {
    setConfig(template.configuration)
    setPreviewResult(null)
    setRobots(null)
    setNotes([`Loaded template "${template.name}".`])
    if (template.demo_url) setTargetUrl(template.demo_url)
  }

  return (
    <>
      <Landing />

      <div className="page-head section-head">
        <h2>Start a job</h2>
        <p>Paste a URL, or load a template to see it work straight away.</p>
      </div>

      <ErrorAlert error={error} onDismiss={() => setError(null)} />

      <form onSubmit={handleSubmit}>
        <div className="grid-2">
          <div>
            <div className="card">
              <div className="field">
                <label htmlFor="target-url">Target URL</label>
                <input
                  id="target-url"
                  type="url"
                  required
                  placeholder="https://books.toscrape.com/"
                  value={targetUrl}
                  onChange={(event) => setTargetUrl(event.target.value)}
                />
                <p className="hint">
                  Public http(s) pages only. Private and internal addresses are refused.
                </p>
              </div>

              <div className="button-row">
                <button
                  type="button"
                  onClick={handleAutodetect}
                  disabled={!hasUrl || busy !== null}
                >
                  {busy === 'autodetect' ? <Spinner label="Analysing…" /> : 'Auto-detect fields'}
                </button>
                <button
                  type="button"
                  onClick={handlePreview}
                  disabled={!hasUrl || !configReady || busy !== null}
                >
                  {busy === 'preview' ? <Spinner label="Fetching…" /> : 'Preview 5 records'}
                </button>
                <button
                  type="button"
                  className="ghost"
                  onClick={handleRobots}
                  disabled={!hasUrl || busy !== null}
                >
                  {busy === 'robots' ? <Spinner label="Checking…" /> : 'Check robots.txt'}
                </button>
              </div>

              <label className="checkbox" style={{ marginTop: '0.7rem' }}>
                <input
                  type="checkbox"
                  checked={renderForDetect}
                  onChange={(event) => setRenderForDetect(event.target.checked)}
                />
                <span>
                  Render with JavaScript when detecting — slower, but needed for pages
                  that build their content in the browser.
                </span>
              </label>

              {robots && (
                <div className={`alert ${robots.allowed ? 'ok' : 'error'}`} style={{ marginTop: '0.9rem', marginBottom: 0 }}>
                  <strong>{robots.allowed ? 'Allowed by robots.txt' : 'Disallowed by robots.txt'}</strong>
                  <div style={{ fontWeight: 400, marginTop: '0.2rem' }}>{robots.note}</div>
                  {robots.crawl_delay !== null && (
                    <div style={{ fontWeight: 400 }}>
                      Requested crawl delay: {robots.crawl_delay}s (this will be honoured).
                    </div>
                  )}
                </div>
              )}

              {notes.length > 0 && (
                <div className="alert info" style={{ marginTop: '0.9rem', marginBottom: 0 }}>
                  <ul style={{ margin: 0 }}>
                    {notes.map((note, index) => (
                      <li key={index}>{note}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div className="card">
              <ConfigBuilder
                config={config}
                onChange={setConfig}
                hitRates={previewResult?.field_hit_rate}
              />
            </div>

            <div className="card">
              <h3>Job limits</h3>
              <p className="hint" style={{ marginTop: 0 }}>
                Limits protect both this service and the site being scraped. A job
                also stops after {Math.round(limits.max_job_duration_seconds / 60)}{' '}
                minutes.
              </p>
              <div className="row">
                <div className="field">
                  <label htmlFor="max-pages">Maximum pages</label>
                  <input
                    id="max-pages"
                    type="number"
                    min={1}
                    max={limits.max_pages_per_job}
                    value={maxPages}
                    onChange={(event) => setMaxPages(Number(event.target.value))}
                  />
                  <p className="hint">Server cap: {limits.max_pages_per_job}</p>
                </div>
                <div className="field">
                  <label htmlFor="max-records">Maximum records</label>
                  <input
                    id="max-records"
                    type="number"
                    min={1}
                    max={limits.max_records_per_job}
                    value={maxRecords}
                    onChange={(event) => setMaxRecords(Number(event.target.value))}
                  />
                  <p className="hint">
                    Server cap: {limits.max_records_per_job.toLocaleString()}
                  </p>
                </div>
                <div className="field">
                  <label htmlFor="output-format">Preferred download</label>
                  <select
                    id="output-format"
                    value={outputFormat}
                    onChange={(event) => setOutputFormat(event.target.value as ExportFormat)}
                  >
                    <option value="csv">CSV</option>
                    <option value="xlsx">Excel (.xlsx)</option>
                    <option value="json">JSON</option>
                  </select>
                </div>
              </div>

              <div className="button-row" style={{ marginTop: '0.4rem' }}>
                <button
                  type="submit"
                  className="primary"
                  disabled={!hasUrl || !configReady || busy !== null}
                >
                  {busy === 'submit' ? <Spinner label="Starting…" /> : 'Start scraping job'}
                </button>
                {!configReady && (
                  <span className="hint">Add at least one field selector to continue.</span>
                )}
              </div>
            </div>
          </div>

          <div>
            {previewResult && <PreviewPanel preview={previewResult} config={config} />}

            <div className="card">
              <div className="card-head">
                <h3>Templates</h3>
              </div>
              <p className="hint" style={{ marginTop: 0 }}>
                Verified templates run as written against public demo sites. The rest are
                starting points to adapt.
              </p>
              {templates.length === 0 && <p className="hint">No templates available.</p>}
              {templates.map((template) => (
                <div
                  key={template.key}
                  className="template"
                  role="button"
                  tabIndex={0}
                  onClick={() => applyTemplate(template)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault()
                      applyTemplate(template)
                    }
                  }}
                >
                  <div className="name">
                    {template.name}
                    {template.verified && <span className="badge verified">verified</span>}
                  </div>
                  <div className="desc">{template.description}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </form>
    </>
  )
}

function PreviewPanel({
  preview,
  config,
}: {
  preview: PreviewResponse
  config: ExtractionConfig
}) {
  const columns = config.fields.map((field) => field.name)

  return (
    <div className="card">
      <div className="card-head">
        <h3>Preview</h3>
        <span className="badge queued">{preview.rendered_with}</span>
      </div>

      <p className="hint" style={{ marginTop: 0 }}>
        Found {preview.items_found} item{preview.items_found === 1 ? '' : 's'} using{' '}
        <code>{preview.item_selector}</code>. Showing {preview.records.length}.
      </p>

      {preview.robots_allowed === false && (
        <div className="alert error">
          robots.txt disallows this URL, so a full job will be refused.
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.records.map((record, index) => (
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column}>
                    <CellValue value={record[column]} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
