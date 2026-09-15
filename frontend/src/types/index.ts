/**
 * Types mirroring the backend's Pydantic schemas.
 *
 * Kept hand-written rather than generated so the shapes the UI actually relies
 * on are visible in one place; the backend's /openapi.json is the source of
 * truth if the two ever drift.
 */

export type JobStatus = 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'CANCELLED'

export type ExportFormat = 'csv' | 'xlsx' | 'json'

export type FieldType =
  | 'text'
  | 'number'
  | 'price'
  | 'rating'
  | 'integer'
  | 'boolean'
  | 'date'
  | 'url'
  | 'image'
  | 'email'

export type ExtractFrom = 'text' | 'html' | 'attribute'

export type RenderMode = 'static' | 'dynamic' | 'auto'

export type PaginationMode = 'none' | 'next_selector' | 'url_pattern' | 'query_param'

export interface FieldConfig {
  name: string
  selector: string
  type: FieldType
  extract: ExtractFrom
  attribute?: string | null
  required: boolean
  default?: unknown
  regex?: string | null
  multiple: boolean
  separator: string
}

export interface PaginationConfig {
  mode: PaginationMode
  next_selector?: string | null
  url_pattern?: string | null
  query_param: string
  start_page: number
  step: number
}

export interface ExtractionConfig {
  name: string
  item_selector?: string | null
  fields: FieldConfig[]
  pagination: PaginationConfig
  render: RenderMode
  wait_for_selector?: string | null
  dedupe_keys: string[]
  delay_seconds?: number | null
}

export interface ScrapeRequest {
  target_url: string
  config?: ExtractionConfig
  config_id?: string
  max_pages: number
  max_records: number
  output_format: ExportFormat
  respect_robots: boolean
  delay_seconds?: number | null
}

export interface ScrapeJobCreated {
  job_id: string
  status: JobStatus
  target_url: string
  message: string
  status_url: string
  results_url: string
}

export interface JobLogEntry {
  timestamp: string
  level: 'info' | 'warning' | 'error'
  message: string
}

export interface QualityFieldReport {
  field: string
  matched: number
  fill_rate: number
  conversion_errors: number
  status: 'healthy' | 'degraded' | 'broken'
}

export interface QualityReport {
  score: number
  grade: 'excellent' | 'good' | 'fair' | 'poor'
  completeness: number
  validity: number
  uniqueness: number
  totals: {
    records_kept: number
    records_valid: number
    records_invalid: number
    records_duplicate: number
    pages_fetched: number
  }
  fields: QualityFieldReport[]
  warnings: string[]
}

export interface SelectorHealth {
  item_selector_matched: boolean
  fields: Array<{
    field: string
    selector: string
    hit_rate: number
    status: 'healthy' | 'degraded' | 'broken'
  }>
  broken_count: number
  overall: 'healthy' | 'degraded' | 'broken'
}

export interface RobotsReport {
  target_url: string
  robots_url: string
  allowed: boolean
  has_robots_txt: boolean
  crawl_delay: number | null
  user_agent: string
  note: string
}

export interface JobSummary {
  id: string
  target_url: string
  status: JobStatus
  created_at: string
  started_at: string | null
  completed_at: string | null
  records_found: number
  records_valid: number
  records_failed: number
  records_duplicate: number
  error_message: string | null
  duration_seconds: number | null
}

export interface JobDetail extends JobSummary {
  pages_fetched: number
  pages_requested: number
  progress_percent: number
  error_code: string | null
  configuration: ExtractionConfig
  logs: JobLogEntry[]
  quality_report: QualityReport | null
  selector_health: SelectorHealth | null
  robots_report: RobotsReport | null
}

export interface ScrapedRecord {
  id: string
  data: Record<string, unknown>
  source_url: string | null
  page_number: number
  position: number
  is_valid: boolean
  validation_errors: string[] | null
}

export interface JobResults {
  job_id: string
  status: JobStatus
  columns: string[]
  total: number
  limit: number
  offset: number
  records: ScrapedRecord[]
}

export interface JobList {
  total: number
  limit: number
  offset: number
  jobs: JobSummary[]
}

export interface PreviewResponse {
  target_url: string
  rendered_with: 'static' | 'dynamic'
  item_selector: string | null
  items_found: number
  records: Array<Record<string, unknown>>
  field_hit_rate: Record<string, number>
  warnings: string[]
  robots_allowed: boolean | null
}

export interface AutoDetectResponse {
  target_url: string
  confidence: number
  items_found: number
  suggested_config: ExtractionConfig | null
  sample_records: Array<Record<string, unknown>>
  notes: string[]
}

export interface RobotsCheckResponse {
  target_url: string
  robots_url: string
  allowed: boolean
  has_robots_txt: boolean
  crawl_delay: number | null
  user_agent: string
  note: string
}

export interface ConfigTemplate {
  key: string
  name: string
  description: string
  verified: boolean
  demo_url: string | null
  configuration: ExtractionConfig
}

export interface SavedConfig {
  id: string
  name: string
  description: string | null
  target_url: string | null
  configuration: ExtractionConfig
  is_template: boolean
  version: number
  created_at: string
  updated_at: string
}

export interface ServerLimits {
  max_pages_per_job: number
  max_records_per_job: number
  max_job_duration_seconds: number
  max_response_bytes: number
  default_delay_seconds: number
  respect_robots_txt: boolean
  user_agent: string
}

/** The single error shape every endpoint returns on failure. */
export interface ApiErrorBody {
  code: string
  message: string
  problems?: Array<{ field: string; problem: string }>
}
