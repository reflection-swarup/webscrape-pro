/**
 * Editor for an extraction configuration.
 *
 * Deliberately a plain form rather than a JSON textarea: the point of the
 * product is that a client who does not write CSS can still configure a scrape.
 * The raw JSON is still available behind a toggle for anyone who prefers it.
 */

import { useState } from 'react'

import type {
  ExtractionConfig,
  FieldConfig,
  FieldType,
  PaginationMode,
  RenderMode,
} from '../types'

const FIELD_TYPES: FieldType[] = [
  'text',
  'price',
  'number',
  'integer',
  'rating',
  'boolean',
  'date',
  'url',
  'image',
  'email',
]

const RENDER_MODES: Array<{ value: RenderMode; label: string; hint: string }> = [
  { value: 'auto', label: 'Auto', hint: 'Try plain HTML, fall back to a browser' },
  { value: 'static', label: 'Static only', hint: 'Fastest; no JavaScript' },
  { value: 'dynamic', label: 'Always render', hint: 'Slower; for JS-built pages' },
]

const PAGINATION_MODES: Array<{ value: PaginationMode; label: string }> = [
  { value: 'none', label: 'Single page' },
  { value: 'url_pattern', label: 'URL pattern with {page}' },
  { value: 'query_param', label: 'Add ?page=N to the URL' },
  { value: 'next_selector', label: 'Follow a "next" link' },
]

export function emptyField(index: number): FieldConfig {
  return {
    name: `field_${index}`,
    selector: '',
    type: 'text',
    extract: 'text',
    attribute: null,
    required: false,
    regex: null,
    multiple: false,
    separator: ' | ',
  }
}

export function emptyConfig(): ExtractionConfig {
  return {
    name: 'My extraction',
    item_selector: null,
    fields: [{ ...emptyField(1), name: 'title' }],
    pagination: {
      mode: 'none',
      next_selector: null,
      url_pattern: null,
      query_param: 'page',
      start_page: 1,
      step: 1,
    },
    render: 'auto',
    wait_for_selector: null,
    dedupe_keys: [],
    delay_seconds: null,
  }
}

interface Props {
  config: ExtractionConfig
  onChange: (config: ExtractionConfig) => void
  /** Per-field hit rate from the last preview, shown inline as feedback. */
  hitRates?: Record<string, number>
}

export default function ConfigBuilder({ config, onChange, hitRates }: Props) {
  const [showJson, setShowJson] = useState(false)
  const [jsonDraft, setJsonDraft] = useState('')
  const [jsonError, setJsonError] = useState<string | null>(null)

  const patch = (changes: Partial<ExtractionConfig>) => onChange({ ...config, ...changes })

  const patchField = (index: number, changes: Partial<FieldConfig>) => {
    const fields = config.fields.map((field, i) =>
      i === index ? { ...field, ...changes } : field,
    )
    patch({ fields })
  }

  const addField = () => patch({ fields: [...config.fields, emptyField(config.fields.length + 1)] })

  const removeField = (index: number) => {
    const removed = config.fields[index]
    patch({
      fields: config.fields.filter((_, i) => i !== index),
      // A dedupe key pointing at a deleted field would fail validation.
      dedupe_keys: config.dedupe_keys.filter((key) => key !== removed?.name),
    })
  }

  const openJson = () => {
    setJsonDraft(JSON.stringify(config, null, 2))
    setJsonError(null)
    setShowJson(true)
  }

  const applyJson = () => {
    try {
      onChange(JSON.parse(jsonDraft) as ExtractionConfig)
      setJsonError(null)
      setShowJson(false)
    } catch (error) {
      setJsonError(error instanceof Error ? error.message : 'Invalid JSON.')
    }
  }

  return (
    <div>
      <div className="card-head">
        <h3>Extraction configuration</h3>
        <button type="button" className="ghost small" onClick={showJson ? () => setShowJson(false) : openJson}>
          {showJson ? 'Use the form' : 'Edit as JSON'}
        </button>
      </div>

      {showJson ? (
        <div>
          <textarea
            value={jsonDraft}
            onChange={(event) => setJsonDraft(event.target.value)}
            spellCheck={false}
            rows={18}
            aria-label="Configuration JSON"
          />
          {jsonError && <div className="alert error">{jsonError}</div>}
          <div className="button-row" style={{ marginTop: '0.6rem' }}>
            <button type="button" className="primary small" onClick={applyJson}>
              Apply JSON
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="row">
            <div className="field">
              <label htmlFor="config-name">Configuration name</label>
              <input
                id="config-name"
                type="text"
                value={config.name}
                onChange={(event) => patch({ name: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="item-selector">
                Repeating item selector <span style={{ fontWeight: 400 }}>(optional)</span>
              </label>
              <input
                id="item-selector"
                type="text"
                className="mono"
                placeholder="Leave blank to detect automatically"
                value={config.item_selector ?? ''}
                onChange={(event) => patch({ item_selector: event.target.value || null })}
              />
            </div>
          </div>

          <label>Fields</label>
          <p className="hint" style={{ marginTop: 0, marginBottom: '0.5rem' }}>
            Selectors are relative to each item. Use <code>:scope</code> to read an
            attribute from the item element itself.
          </p>

          {config.fields.map((field, index) => {
            const hitRate = hitRates?.[field.name]
            return (
              <div key={index}>
                <div className="field-row">
                  <input
                    type="text"
                    value={field.name}
                    aria-label={`Field ${index + 1} name`}
                    placeholder="column_name"
                    onChange={(event) => patchField(index, { name: event.target.value })}
                  />
                  <input
                    type="text"
                    className="mono"
                    value={field.selector}
                    aria-label={`Field ${index + 1} selector`}
                    placeholder=".product-title"
                    onChange={(event) => patchField(index, { selector: event.target.value })}
                  />
                  <select
                    value={field.type}
                    aria-label={`Field ${index + 1} type`}
                    onChange={(event) =>
                      patchField(index, { type: event.target.value as FieldType })
                    }
                  >
                    {FIELD_TYPES.map((type) => (
                      <option key={type} value={type}>
                        {type}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="ghost small danger"
                    onClick={() => removeField(index)}
                    disabled={config.fields.length === 1}
                    aria-label={`Remove field ${field.name}`}
                    title="Remove field"
                  >
                    &times;
                  </button>
                </div>
                {hitRate !== undefined && (
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '0.5rem',
                      margin: '-0.2rem 0 0.5rem',
                      fontSize: '0.78rem',
                      color: 'var(--text-dim)',
                    }}
                  >
                    <span className="meter" style={{ flex: '0 0 70px' }}>
                      <span
                        className={hitRate < 0.1 ? 'broken' : hitRate < 0.6 ? 'degraded' : 'healthy'}
                        style={{ width: `${Math.round(hitRate * 100)}%` }}
                      />
                    </span>
                    matched {Math.round(hitRate * 100)}% of previewed items
                  </div>
                )}
              </div>
            )
          })}

          <div className="button-row" style={{ marginTop: '0.4rem', marginBottom: '1rem' }}>
            <button type="button" className="small" onClick={addField}>
              + Add field
            </button>
          </div>

          <div className="row">
            <div className="field">
              <label htmlFor="render-mode">Page rendering</label>
              <select
                id="render-mode"
                value={config.render}
                onChange={(event) => patch({ render: event.target.value as RenderMode })}
              >
                {RENDER_MODES.map((mode) => (
                  <option key={mode.value} value={mode.value}>
                    {mode.label}
                  </option>
                ))}
              </select>
              <p className="hint">
                {RENDER_MODES.find((mode) => mode.value === config.render)?.hint}
              </p>
            </div>

            <div className="field">
              <label htmlFor="pagination-mode">Pagination</label>
              <select
                id="pagination-mode"
                value={config.pagination.mode}
                onChange={(event) =>
                  patch({
                    pagination: {
                      ...config.pagination,
                      mode: event.target.value as PaginationMode,
                    },
                  })
                }
              >
                {PAGINATION_MODES.map((mode) => (
                  <option key={mode.value} value={mode.value}>
                    {mode.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {config.pagination.mode === 'url_pattern' && (
            <div className="field">
              <label htmlFor="url-pattern">URL pattern</label>
              <input
                id="url-pattern"
                type="text"
                className="mono"
                placeholder="https://example.com/products?p={page}"
                value={config.pagination.url_pattern ?? ''}
                onChange={(event) =>
                  patch({
                    pagination: { ...config.pagination, url_pattern: event.target.value },
                  })
                }
              />
              <p className="hint">
                Must contain <code>{'{page}'}</code>, which is replaced with the page number.
              </p>
            </div>
          )}

          {config.pagination.mode === 'query_param' && (
            <div className="field">
              <label htmlFor="query-param">Query parameter name</label>
              <input
                id="query-param"
                type="text"
                className="mono"
                value={config.pagination.query_param}
                onChange={(event) =>
                  patch({
                    pagination: { ...config.pagination, query_param: event.target.value },
                  })
                }
              />
            </div>
          )}

          {config.pagination.mode === 'next_selector' && (
            <div className="field">
              <label htmlFor="next-selector">Next-page link selector</label>
              <input
                id="next-selector"
                type="text"
                className="mono"
                placeholder="li.next a"
                value={config.pagination.next_selector ?? ''}
                onChange={(event) =>
                  patch({
                    pagination: { ...config.pagination, next_selector: event.target.value },
                  })
                }
              />
            </div>
          )}

          <div className="field">
            <label htmlFor="dedupe-keys">Deduplicate by</label>
            <select
              id="dedupe-keys"
              value={config.dedupe_keys[0] ?? ''}
              onChange={(event) =>
                patch({ dedupe_keys: event.target.value ? [event.target.value] : [] })
              }
            >
              <option value="">Automatic (a URL field, else every field)</option>
              {config.fields.map((field) => (
                <option key={field.name} value={field.name}>
                  {field.name}
                </option>
              ))}
            </select>
          </div>
        </>
      )}
    </div>
  )
}
