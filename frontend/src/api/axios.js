/**
 * Axios instance pre-configured for the NoonDalton API.
 *
 * Features:
 *  - Base URL from VITE_API_URL env var
 *  - Automatically attaches Keycloak Bearer token on every request
 *  - Auto-refreshes the token if it's within 30 seconds of expiry
 *  - Shows toast on 500+ errors
 */
import axios from 'axios'
import toast from 'react-hot-toast'
import keycloak from '@/keycloak'

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api/v1'

const api = axios.create({
  baseURL: API_URL,
  headers: {
    'Content-Type': 'application/json',
    // Public demo behind ngrok (same-origin "/api/v1"): skip ngrok's free-plan
    // browser warning page on API calls. Not sent in local dev (cross-origin).
    ...(API_URL.startsWith('/') ? { 'ngrok-skip-browser-warning': 'true' } : {}),
  },
  timeout: 30_000,
})

// Synchronous LLM endpoints (chat / analysis) block until the model
// finishes writing — a full-chapter rewrite on a 120B model routinely takes
// longer than the 30s default above. Give those calls more room.
const LLM_TIMEOUT = { timeout: 180_000 }

// ── Request interceptor — attach token ────────────────────────────────────────
api.interceptors.request.use(async (config) => {
  if (keycloak.authenticated) {
    try {
      // Refresh token if it expires within 30 seconds
      await keycloak.updateToken(30)
    } catch {
      keycloak.login()
      return Promise.reject(new Error('Session expired — redirecting to login.'))
    }
    config.headers.Authorization = `Bearer ${keycloak.token}`
  }
  return config
})

// ── Response interceptor — handle errors globally ─────────────────────────────
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status  = error.response?.status
    const detail  = error.response?.data?.detail

    if (status === 401) {
      keycloak.login()
      return Promise.reject(error)
    }

    if (status === 403) {
      toast.error('No tienes permisos para realizar esta acción.')
      return Promise.reject(error)
    }

    if (status >= 500) {
      toast.error('Error del servidor. Por favor intenta nuevamente.')
    }

    return Promise.reject(error)
  }
)

export default api

// ── Safe error-message extraction ─────────────────────────────────────────────
// FastAPI sends `detail` as either a plain string (HTTPException) or an array
// of Pydantic validation-error objects ({type, loc, msg, input}, one per bad
// field) on 422s. Rendering that array directly as a React child crashes the
// whole app (uncaught "Objects are not valid as a React child"), which is
// exactly what happened before this helper existed. Always route API errors
// through this before handing them to toast.error() / any JSX.
export function getErrorMessage(err, fallback = 'Ocurrió un error inesperado.') {
  const detail = err?.response?.data?.detail
  if (!detail) return fallback
  if (typeof detail === 'string') return detail
  if (typeof detail === 'object' && !Array.isArray(detail) && typeof detail.message === 'string') {
    return detail.message   // {code, message} errors
  }
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (typeof d === 'string' ? d : d?.msg))
      .filter(Boolean)
      .join(' | ') || fallback
  }
  return fallback
}

// Same, for requests made with responseType: 'blob' (file downloads): the error
// body arrives as a Blob, so `detail` has to be read out of it first.
export async function getBlobErrorMessage(err, fallback = 'Ocurrió un error inesperado.') {
  const data = err?.response?.data
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text())
      return getErrorMessage({ response: { data: parsed } }, fallback)
    } catch {
      return fallback
    }
  }
  return getErrorMessage(err, fallback)
}

// ── Typed API helpers ─────────────────────────────────────────────────────────

// Books
export const booksApi = {
  list:    (params)      => api.get('/books', { params }),
  create:  (data)        => api.post('/books', data),
  get:     (id)          => api.get(`/books/${id}`),
  getBook: (id)          => api.get(`/books/${id}`),          // alias used in BookWorkflow
  update:  (id, data)    => api.put(`/books/${id}`, data),
  updateBook: (id, data) => api.put(`/books/${id}`, data),    // alias
  createBook: (data)     => api.post('/books', data),         // alias
  delete:  (id)          => api.delete(`/books/${id}`),
  getChapters: (id)      => api.get(`/books/${id}/chapters`),

  generateChapters: (id, data) => api.post(`/books/${id}/chapters/generate`, data),
  addChapter:       (id, data) => api.post(`/books/${id}/chapters`, data),
  updateChapter:    (id, cid, data) => api.put(`/books/${id}/chapters/${cid}`, data),
  reorderChapters:  (id, data) => api.put(`/books/${id}/chapters/reorder`, data),
  deleteChapter:    (id, cid) => api.delete(`/books/${id}/chapters/${cid}`),

  generateAllContent:    (id, data) => api.post(`/books/${id}/content/generate`, data),
  generateChapterContent:(id, cid, data) => api.post(`/books/${id}/chapters/${cid}/content/generate`, data),
  refineContent:         (id, cid, data) => api.post(`/books/${id}/chapters/${cid}/content/refine`, data),  // async job → poll /jobs
  saveContent:           (id, cid, data) => api.put(`/books/${id}/chapters/${cid}/content`, data),

  // PDF of one version of the book (chapterIds omitted → original chapters)
  exportPdf: (id, data = {}) =>
    api.post(`/books/${id}/export/pdf`, data, { responseType: 'blob', timeout: 120_000 }),
}

// Jobs
export const jobsApi = {
  get: (id) => api.get(`/jobs/${id}`),
}

// Proposals
export const proposalsApi = {
  list:     (params)       => api.get('/proposals', { params }),
  create:   (data)         => api.post('/proposals', data),
  get:      (id)           => api.get(`/proposals/${id}`),
  update:   (id, data)     => api.put(`/proposals/${id}`, data),
  delete:   (id)           => api.delete(`/proposals/${id}`),
  generate: (id, data)     => api.post(`/proposals/${id}/generate`, data),
  export:   (id, fmt)      => api.post(`/proposals/${id}/export`, { format: fmt }, { responseType: 'blob' }),
}

// Customers
export const customersApi = {
  list:   (params)     => api.get('/customers', { params }),
  create: (data)       => api.post('/customers', data),
  get:    (id)         => api.get(`/customers/${id}`),
  update: (id, data)   => api.put(`/customers/${id}`, data),
  delete: (id)         => api.delete(`/customers/${id}`),
  import: (file)       => {
    const fd = new FormData()
    fd.append('file', file)
    return api.post('/customers/import', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
  },
}

// Templates
export const templatesApi = {
  list:   (params)   => api.get('/templates', { params }),
  create: (data)     => api.post('/templates', data),
  get:    (id)       => api.get(`/templates/${id}`),
  update: (id, data) => api.put(`/templates/${id}`, data),
  delete: (id)       => api.delete(`/templates/${id}`),
}

// Assets
export const assetsApi = {
  list:                (params)         => api.get('/assets', { params }),
  get:                 (id)             => api.get(`/assets/${id}`),
  delete:              (id)             => api.delete(`/assets/${id}`),
  // RF-MKT-01: article / newsletter / one_pager / whitepaper / social_post, from a brief or a book
  generate:            (data)           => api.post('/assets/generate', data),
  generateOnePager:    (bookId, data)   => api.post(`/books/${bookId}/assets/one-pager`, data),
  generateWhitepaper:  (bookId, data)   => api.post(`/books/${bookId}/assets/whitepaper`, data),
  generateSocialPosts: (bookId, data)   => api.post(`/books/${bookId}/assets/social-posts`, data),
  generateInfographic: (bookId, data)   => api.post(`/books/${bookId}/assets/infographic`, data),
  download:            (id)             => api.get(`/assets/${id}/download`, { responseType: 'blob' }),
  // RF-MKT-05: edit the generated text ({ title?, content? } or { posts: [{ platform, content }] })
  updateContent:       (id, data)       => api.put(`/assets/${id}/content`, data),
}

// Settings
export const settingsApi = {
  get:    ()     => api.get('/settings'),
  update: (data) => api.put('/settings', data),
  // RF-MKT-07: generate a sample with the brand guidelines applied (sync LLM call)
  previewBrand: (data) => api.post('/settings/brand/preview', data, LLM_TIMEOUT),
}

// Reports
// Marketing home (Dashboard)
export const dashboardApi = {
  summary: () => api.get('/dashboard/summary'),
}

export const reportsApi = {
  overview: (params) => api.get('/reports/overview', { params }),
  books:    (params) => api.get('/reports/books', { params }),
  export:   (params) => api.get('/reports/export', { params, responseType: 'blob' }),
}

// AI Chat
export const chatApi = {
  send:    (data)       => api.post('/chat', data, LLM_TIMEOUT),
  history: (sessionId)  => api.get(`/chat/${sessionId}`),
}

// Content analysis
// Multi-agent orchestration (RF-MKT-03): research → writing → SEO → design
export const orchestrationApi = {
  list:        ()          => api.get('/orchestration/runs'),
  get:         (id)        => api.get(`/orchestration/runs/${id}`),
  create:      (data)      => api.post('/orchestration/runs', data),
  editDossier: (id, data)  => api.put(`/orchestration/runs/${id}/dossier`, data),
  continue:    (id)        => api.post(`/orchestration/runs/${id}/continue`),
  retry:       (id)        => api.post(`/orchestration/runs/${id}/retry`),
  remove:      (id)        => api.delete(`/orchestration/runs/${id}`),
}

// SEO of a stored piece (RF-MKT-06): kind = chapter | asset | publication
export const seoApi = {
  get:     (kind, id, bookId)       => api.get(`/seo/${kind}/${id}`, { params: bookId ? { bookId } : {} }),
  save:    (kind, id, data)         => api.put(`/seo/${kind}/${id}`, data),
  suggest: (kind, id, data)         => api.post(`/seo/${kind}/${id}/suggest`, data, LLM_TIMEOUT),
}

export const analysisApi = {
  seo:         (data) => api.post('/analysis/seo', data, LLM_TIMEOUT),
  plagiarism:  (data) => api.post('/analysis/plagiarism', data, LLM_TIMEOUT),
  aiDetection: (data) => api.post('/analysis/ai-detection', data, LLM_TIMEOUT),
}

// Publishing
export const publishingApi = {
  translate: (bookId, data) => api.post(`/books/${bookId}/translate`, data),
}

// Personalization by buyer segment (RF-MKT-02)
export const personalizationApi = {
  personalize: (bookId, data) => api.post(`/books/${bookId}/personalize`, data),
}

// Campaigns (RF-MKT-12)
export const campaignsApi = {
  list:            (params)            => api.get('/campaigns', { params }),
  create:          (data)              => api.post('/campaigns', data),
  get:             (id)                => api.get(`/campaigns/${id}`),
  update:          (id, data)          => api.put(`/campaigns/${id}`, data),
  delete:          (id)                => api.delete(`/campaigns/${id}`),
  addItem:         (id, data)          => api.post(`/campaigns/${id}/items`, data),
  removeItem:      (id, itemId)        => api.delete(`/campaigns/${id}/items/${itemId}`),
  toggleMilestone: (id, milestoneId, done) => api.patch(`/campaigns/${id}/milestones/${milestoneId}`, { done }),
}

// Multichannel publishing (RF-MKT-08)
export const publicationsApi = {
  list:     (params)          => api.get('/publications', { params }),
  create:   (data)            => api.post('/publications', data),
  get:      (id)              => api.get(`/publications/${id}`),
  update:   (id, data)        => api.put(`/publications/${id}`, data),
  delete:   (id)              => api.delete(`/publications/${id}`),
  adapt:    (id, data)        => api.post(`/publications/${id}/adapt`, data),
  publish:  (id, data)        => api.post(`/publications/${id}/publish`, data),
  export:   (id, fmt)         => api.get(`/publications/${id}/export`, { params: { format: fmt }, responseType: 'blob' }),
}

// Content review (RF-MKT-05): kind = chapter | asset | publication
export const reviewsApi = {
  decide: (kind, id, data)   => api.post(`/reviews/${kind}/${id}`, data),
  // RF-MKT-10: approval workflow with roles (redactor / revisor / aprobador)
  me:     ()                 => api.get('/reviews/me'),
  queue:  (scope = 'todo')   => api.get('/reviews/queue', { params: { scope } }),
  get:    (kind, id, bookId) => api.get(`/reviews/${kind}/${id}`, { params: bookId ? { bookId } : {} }),
}

// Content library (RF-MKT-04)
export const libraryApi = {
  search:      (params)       => api.get('/library', { params, paramsSerializer: { indexes: null } }),
  setLabels:   (type, id, data) => api.patch(`/library/items/${type}/${id}`, data),
  listBrand:   (params)       => api.get('/library/brand-assets', { params }),
  // FormData: let the browser set multipart/form-data with its boundary.
  uploadBrand: (formData)     => api.post('/library/brand-assets', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120_000,
  }),
  updateBrand: (id, data)     => api.put(`/library/brand-assets/${id}`, data),
  deleteBrand: (id)           => api.delete(`/library/brand-assets/${id}`),
  brandFile:   (id, download = false) =>
    api.get(`/library/brand-assets/${id}/file`, { params: { download }, responseType: 'blob' }),
}

// Content analytics (RF-MKT-11)
export const analyticsApi = {
  summary:      (params)            => api.get('/analytics/summary', { params }),
  getMetrics:   (id)                => api.get(`/analytics/publications/${id}/metrics`),
  addMetrics:   (id, data)          => api.post(`/analytics/publications/${id}/metrics`, data),
  deleteMetric: (id, metricId)      => api.delete(`/analytics/publications/${id}/metrics/${metricId}`),
  // FormData: file + dryRun (+ publicationId, tz). Let the browser set the boundary.
  importCsv:    (formData)          => api.post('/analytics/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120_000,
  }),
  template:     ()                  => api.get('/analytics/import/template', { responseType: 'blob' }),
}

// Pipeline (v2 — Prospecting Agents)
export const pipelineApi = {
  // Config
  getConfig:    ()           => api.get('/pipeline/config'),
  updateConfig: (data)       => api.put('/pipeline/config', data),
  testSource:   (source)     => api.post(`/pipeline/config/sources/${source.id}/test`, source),
  testSmtp:     (smtp)       => api.post('/pipeline/config/smtp/test', smtp),

  // Runs
  startRun:     ()           => api.post('/pipeline/runs'),
  listRuns:     (params)     => api.get('/pipeline/runs', { params }),
  getRun:       (id)         => api.get(`/pipeline/runs/${id}`),
  cancelRun:    (id)         => api.post(`/pipeline/runs/${id}/cancel`),

  // Leads
  listLeads:    (params)     => api.get('/leads', { params }),
  getLead:      (id)         => api.get(`/leads/${id}`),
  updateLead:   (id, data)   => api.put(`/leads/${id}`, data),
  deleteLead:   (id)         => api.delete(`/leads/${id}`),
  researchLead: (id)         => api.post(`/leads/${id}/research`),
  composeLead:  (id)         => api.post(`/leads/${id}/compose`),

  // Outreach emails
  listOutreach:    (params)     => api.get('/outreach', { params }),
  reviewQueue:     (params)     => api.get('/outreach/review-queue', { params }),
  getOutreach:     (id)         => api.get(`/outreach/${id}`),
  updateOutreach:  (id, data)   => api.put(`/outreach/${id}`, data),
  approveOutreach: (id)         => api.post(`/outreach/${id}/approve`),
  rejectOutreach:  (id)         => api.post(`/outreach/${id}/reject`),
  bulkApprove:     (ids)        => api.post('/outreach/bulk-approve', { ids }),
  bulkReject:      (ids)        => api.post('/outreach/bulk-reject', { ids }),
  regenerate:      (id)         => api.post(`/outreach/${id}/regenerate`),
  sendOutreach:    (id)         => api.post(`/outreach/${id}/send`),

  // Dashboard
  dashboard:   ()            => api.get('/pipeline/dashboard'),
  funnel:      ()            => api.get('/pipeline/dashboard/funnel'),
}
