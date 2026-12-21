import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { BarChart3, Check, ChevronDown, ChevronLeft, Code2, Copy, Crown, Database, Download, Edit3, ExternalLink, FileText, Globe2, Image as ImageIcon, LockKeyhole, LogOut, Menu, MessageSquare, Mic, MoreHorizontal, Paperclip, Plus, RotateCcw, Search, Send, Settings, ShieldCheck, Sparkles, Square, ThumbsDown, ThumbsUp, Trash2, Upload, UserRound, Video, X } from 'lucide-react'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import html from 'highlight.js/lib/languages/xml'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import python from 'highlight.js/lib/languages/python'
import sql from 'highlight.js/lib/languages/sql'
import typescript from 'highlight.js/lib/languages/typescript'
import GraphView from './GraphView.tsx'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import './App.css'
import './refinements.css'
import DeveloperModels from './DeveloperModels.tsx'
import BrowserAccessSettings from './BrowserAccessSettings.tsx'

const DiagramView = lazy(() => import('./FlowchartView.tsx'))

const API = '/api'
const DRIZBY_BI_URL = import.meta.env.VITE_DRIZBY_URL || `http://${window.location.hostname}:3461`
type Conversation = { id: number; user_id: number; title: string; model: string; created_at: string; updated_at: string }
type ImageAttachment = { id?: number; name: string; media_type: string; data_url: string }
type PendingImage = { id: string; file: File; previewUrl: string }
type PendingDocument = { id: string; file: File }
type DashboardConfirmation = { id: string; name: string; description: string; portlet_count: number; charts: { title: string; chart_type: string }[]; status: 'pending' | 'processing' | 'saved' | 'cancelled' | 'failed' | 'expired'; expires_at: string; page_id: number | null }
type Message = { id: number; role: 'user' | 'assistant'; content: string; reasoning_content: string; status: string; created_at: string; activity?: string; attachments?: ImageAttachment[]; dashboard_confirmation?: DashboardConfirmation | null }
type PythonOutput = { output_type: string; name?: string; text?: string; data?: Record<string, unknown>; ename?: string; evalue?: string; traceback?: string[] }
type PythonExecution = { id: string; code: string; source: string; language?: string; status: string; outputs: PythonOutput[]; error: string; created_at: string }
type TerminalEntry = { id: string; command: string; cwd: string; stdout: string; stderr: string; exit_code?: number; timed_out?: boolean; truncated?: boolean; running: boolean }
type BrowserAction = { id: string; message_id: number; action: string; status: string; url: string; title: string; text: string; error: string; screenshot: string; pdf: string; download_filename: string; download_path: string; download_size: number; download_media_type: string; created_at: string }
type DocumentArtifact = { id: string; conversation_id: number; message_id: number | null; filename: string; media_type: string; size: number; kind: 'upload' | 'generated' | 'converted' | 'map'; created_at: string }
type ChatTimelineEntry =
  | { type: 'message'; message: Message; index: number }
  | { type: 'execution'; execution: PythonExecution; index: number }
  | { type: 'browser'; action: BrowserAction; index: number }
  | { type: 'document'; asset: DocumentArtifact; index: number }
type User = { id: number; username: string; email: string; is_developer: boolean }
type DrizbyStatus = { connected: boolean; connected_at: string | null; can_write_dashboards: boolean }
type ModelOption = { id: string; name: string; tier: 'standard' | 'premium'; description: string; supports_images: boolean }
type ModelCatalog = { premium_enabled: boolean; premium_configured: boolean; models: ModelOption[] }
const PREMIUM_MODEL_ID = 'stepfun-ai/step-5-preview'
const SUPPORTED_IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp', 'image/gif'])
const MAX_IMAGE_COUNT = 4
const MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024
const MAX_TOTAL_IMAGE_SIZE_BYTES = 12 * 1024 * 1024
const MAX_DOCUMENT_COUNT = 4
const MAX_DOCUMENT_SIZE_BYTES = 20 * 1024 * 1024
const MAX_TOTAL_DOCUMENT_SIZE_BYTES = 40 * 1024 * 1024
const SUPPORTED_DOCUMENT_EXTENSIONS = new Set(['.docx', '.xlsx', '.pptx', '.pdf', '.geojson', '.gpkg', '.zip', '.csv', '.tif', '.tiff'])
const CODE_LANGUAGE_ALIASES: Record<string, string> = { bash: 'bash', css: 'css', html: 'xml', js: 'javascript', json: 'json', py: 'python', python: 'python', sh: 'bash', sql: 'sql', ts: 'typescript', typescript: 'typescript', xml: 'xml' }

hljs.registerLanguage('bash', bash)
hljs.registerLanguage('css', css)
hljs.registerLanguage('xml', html)
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('json', json)
hljs.registerLanguage('python', python)
hljs.registerLanguage('sql', sql)
hljs.registerLanguage('typescript', typescript)

async function copyCodeToClipboard(text: string) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return
    } catch {
      // Fall back to the selection-based copy path when clipboard permissions are unavailable.
    }
  }
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  let copied = false
  try {
    copied = document.execCommand('copy')
  } finally {
    textarea.remove()
  }
  if (!copied) throw new Error('Clipboard copy was blocked')
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copyStatus, setCopyStatus] = useState('')
  const normalizedLanguage = CODE_LANGUAGE_ALIASES[language.toLowerCase()] || language.toLowerCase()
  const highlightedCode = useMemo(() => {
    if (!hljs.getLanguage(normalizedLanguage)) return null
    return hljs.highlight(code, { language: normalizedLanguage, ignoreIllegals: true }).value
  }, [code, normalizedLanguage])

  async function copyCode() {
    try {
      await copyCodeToClipboard(code)
      setCopyStatus('Copied!')
    } catch {
      setCopyStatus('Copy failed')
    }
    window.setTimeout(() => setCopyStatus(''), 1800)
  }

  return (
    <div className="code-block">
      <div className="code-toolbar">
        <span>{language}</span>
        <button type="button" onClick={() => void copyCode()} aria-live="polite" title={copyStatus || 'Copy code'}>
          {copyStatus === 'Copied!' ? <Check size={13} /> : <Copy size={13} />}
          {copyStatus || 'Copy'}
        </button>
      </div>
      <pre>
        {highlightedCode !== null
          ? <code className={`hljs language-${normalizedLanguage}`} dangerouslySetInnerHTML={{ __html: highlightedCode }} />
          : <code className={`language-${normalizedLanguage}`}>{code}</code>}
      </pre>
    </div>
  )
}

function VesperLogo({ className = '', chat = false }: { className?: string; chat?: boolean }) {
  return <img className={`vesper-logo ${className}`.trim()} src={chat ? '/vesper-logo-chat.svg' : '/vesper-logo.svg'} alt="" aria-hidden="true" />
}

function HtmlPreview({ html, title }: { html: string; title: string }) {
  const srcDoc = `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; style-src 'unsafe-inline' https://cdn.plot.ly; script-src 'unsafe-inline' https://cdn.plot.ly; connect-src 'none';"><meta name="viewport" content="width=device-width, initial-scale=1">${html}`
  return <iframe className="python-html-output" title={title} sandbox="allow-scripts" srcDoc={srcDoc} />
}

function ZoomableImage({
  src,
  alt,
  className,
  loading,
}: {
  src: string
  alt: string
  className?: string
  loading?: 'eager' | 'lazy'
}) {
  const [open, setOpen] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [offset, setOffset] = useState({ x: 0, y: 0 })
  const closeButton = useRef<HTMLButtonElement>(null)
  const zoomRef = useRef(zoom)
  const drag = useRef<{ pointerId: number; startX: number; startY: number; x: number; y: number } | null>(null)
  const zoomTo = (value: number) => {
    const nextZoom = Math.max(1, Math.min(6, value))
    zoomRef.current = nextZoom
    setZoom(nextZoom)
    if (nextZoom === 1) setOffset({ x: 0, y: 0 })
  }
  const resetZoom = () => {
    zoomRef.current = 1
    setZoom(1)
    setOffset({ x: 0, y: 0 })
  }

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeButton.current?.focus()
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false)
        resetZoom()
      }
      if (event.key === '+' || event.key === '=') zoomTo(zoomRef.current * 1.25)
      if (event.key === '-') zoomTo(zoomRef.current / 1.25)
      if (event.key === '0') resetZoom()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      previousFocus?.focus()
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  const close = () => {
    setOpen(false)
    resetZoom()
  }

  return (
    <>
      <button
        type="button"
        className="zoomable-image-trigger"
        aria-label={`Enlarge image: ${alt}`}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <img className={className} src={src} alt={alt} loading={loading} />
      </button>
      {open && (
        <div
          className="image-lightbox"
          role="dialog"
          aria-modal="true"
          aria-label={`Image preview: ${alt}`}
          onMouseDown={event => {
            if (event.target === event.currentTarget) close()
          }}
        >
          <div className="image-lightbox-toolbar">
            <span className="image-lightbox-title">{alt}</span>
            <div className="image-lightbox-controls">
              <button type="button" aria-label="Zoom out" onClick={() => zoomTo(zoom / 1.25)}>−</button>
              <span aria-live="polite">{Math.round(zoom * 100)}%</span>
              <button type="button" aria-label="Zoom in" onClick={() => zoomTo(zoom * 1.25)}>+</button>
              <button type="button" onClick={resetZoom}>Reset</button>
              <button ref={closeButton} type="button" aria-label="Close image preview" onClick={close}><X size={17} /></button>
            </div>
          </div>
          <div
            className={`image-lightbox-viewport${zoom > 1 ? ' can-pan' : ''}`}
            onWheel={event => {
              event.preventDefault()
              zoomTo(zoom * (event.deltaY < 0 ? 1.15 : 1 / 1.15))
            }}
            onPointerDown={event => {
              if (zoom <= 1) return
              event.currentTarget.setPointerCapture(event.pointerId)
              drag.current = {
                pointerId: event.pointerId,
                startX: event.clientX,
                startY: event.clientY,
                x: offset.x,
                y: offset.y,
              }
            }}
            onPointerMove={event => {
              const activeDrag = drag.current
              if (!activeDrag || activeDrag.pointerId !== event.pointerId) return
              setOffset({
                x: activeDrag.x + event.clientX - activeDrag.startX,
                y: activeDrag.y + event.clientY - activeDrag.startY,
              })
            }}
            onPointerUp={event => {
              if (drag.current?.pointerId === event.pointerId) drag.current = null
            }}
            onPointerCancel={() => { drag.current = null }}
          >
            <img
              className="image-lightbox-image"
              src={src}
              alt={alt}
              draggable={false}
              style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${zoom})` }}
            />
          </div>
        </div>
      )}
    </>
  )
}

function PythonOutputView({ output }: { output: PythonOutput }) {
  if (output.output_type === 'stream') {
    return <pre className={`python-stream ${output.name === 'stderr' ? 'is-stderr' : ''}`}>{output.text}</pre>
  }
  if (output.output_type === 'error') {
    return <pre className="python-traceback">{(output.traceback || []).join('\n') || `${output.ename || 'Error'}: ${output.evalue || ''}`}</pre>
  }
  const data = output.data || {}
  if (typeof data['image/png'] === 'string') {
    return <ZoomableImage className="python-image-output" src={`data:image/png;base64,${data['image/png']}`} alt="Generated plot" />
  }
  const plotly = data['application/vnd.plotly.v1+json']
  if (plotly && typeof plotly === 'object') {
    const figure = JSON.stringify(plotly).replace(/</g, '\\u003c')
    return <HtmlPreview title="Interactive Plotly chart" html={`<div id="plot"></div><script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script><script>const f=${figure};Plotly.newPlot('plot',f.data||[],f.layout||{}, {responsive:true});</script>`} />
  }
  if (typeof data['text/html'] === 'string') {
    return <HtmlPreview title="Python HTML output" html={data['text/html']} />
  }
  if (typeof data['text/markdown'] === 'string') {
    return <div className="python-markdown-output"><ReactMarkdown remarkPlugins={[remarkGfm]}>{data['text/markdown']}</ReactMarkdown></div>
  }
  const plain = data['text/plain']
  const jsonOutput = data['application/json']
  if (typeof plain === 'string' || jsonOutput !== undefined) {
    const value = typeof plain === 'string' ? plain : JSON.stringify(jsonOutput, null, 2)
    return <pre className="python-stream">{value}</pre>
  }
  return null
}

function PythonExecutionCell({ execution }: { execution: PythonExecution }) {
  const language = execution.language || 'python'
  const statusLabel = execution.status === 'complete' ? 'Complete' : execution.status === 'error' ? 'Error' : 'Running'
  return (
    <details className={`python-execution-cell ${execution.status}`} open>
      <summary><Code2 size={14} /><span>{language === 'r' ? 'R execution' : 'Python execution'}</span><small>{statusLabel}</small></summary>
      <CodeBlock language={language} code={execution.code} />
      {execution.outputs.map((output, index) => <PythonOutputView key={`${execution.id}-${index}`} output={output} />)}
      {execution.error && !execution.outputs.some(output => output.output_type === 'error') && <pre className="python-traceback">{execution.error}</pre>}
    </details>
  )
}

function DrizbyDashboard({
  executions,
  conversationTitle,
  summary,
  error,
  canGenerate,
  generating,
  onClose,
  onCreateAnalysis,
  onUploadData,
}: {
  executions: PythonExecution[]
  conversationTitle: string
  summary: string
  error: string
  canGenerate: boolean
  generating: boolean
  onClose: () => void
  onCreateAnalysis: (prompt: string) => void
  onUploadData: () => void
}) {
  const [prompt, setPrompt] = useState('')
  const orderedExecutions = [...executions].reverse()
  const chartCount = executions.reduce((count, execution) => count + execution.outputs.filter(output =>
    typeof output.data?.['image/png'] === 'string'
    || (output.data?.['application/vnd.plotly.v1+json'] !== null && typeof output.data?.['application/vnd.plotly.v1+json'] === 'object')
  ).length, 0)
  const reportCount = executions.filter(execution => execution.outputs.some(output =>
    typeof output.data?.['text/html'] === 'string'
    || typeof output.data?.['text/markdown'] === 'string'
  )).length
  const submitAnalysis = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const request = prompt.trim()
    if (!request || !canGenerate || generating) return
    onCreateAnalysis(request)
    setPrompt('')
  }

  return (
    <div className="drizby-backdrop" role="presentation" onMouseDown={event => {
      if (event.target === event.currentTarget) onClose()
    }}>
      <section className="drizby-dashboard" role="dialog" aria-modal="true" aria-labelledby="drizby-title">
        <header className="drizby-header">
          <div className="drizby-brand">
            <span className="drizby-brand-icon"><BarChart3 size={20} /></span>
            <div><h2 id="drizby-title">Drizby</h2><p>AI analytics · {conversationTitle}</p></div>
          </div>
          <div className="drizby-header-actions">
            {canGenerate && <button type="button" className="drizby-upload-button" onClick={onUploadData}><Upload size={15} />Upload CSV or Excel</button>}
            <button type="button" className="drizby-close-button" aria-label="Close Drizby" onClick={onClose}><X size={18} /></button>
          </div>
        </header>

        <div className="drizby-metrics" aria-label="Dashboard summary">
          <article><span>AI runs</span><strong>{executions.length}</strong></article>
          <article><span>Charts</span><strong>{chartCount}</strong></article>
          <article><span>Reports</span><strong>{reportCount}</strong></article>
        </div>

        <form className="drizby-prompt-form" onSubmit={submitAnalysis}>
          <label htmlFor="drizby-prompt">Create an analysis</label>
          <p>Ask Vesper to explore this conversation’s data and build a visual report.</p>
          <div>
            <textarea
              id="drizby-prompt"
              value={prompt}
              onChange={event => setPrompt(event.target.value)}
              placeholder="For example: show monthly revenue trends and compare regions"
              rows={2}
              disabled={!canGenerate || generating}
            />
            <button type="submit" disabled={!prompt.trim() || !canGenerate || generating}>
              {generating ? <><span className="drizby-spinner" />Analyzing…</> : <><BarChart3 size={16} />Create analysis</>}
            </button>
          </div>
          {!canGenerate && <small className="drizby-permission-note">Only the conversation owner can create analytics here.</small>}
          {generating && <small className="drizby-status" role="status" aria-live="polite">Vesper is working. New Python charts and report outputs will appear below.</small>}
        </form>

        <div className="drizby-work" aria-label="Saved analytical work">
          <div className="drizby-work-heading"><div><h3>Analytical work</h3><span>Saved to this conversation</span></div><span>{executions.length} {executions.length === 1 ? 'run' : 'runs'}</span></div>
          {error && <p className="drizby-error" role="alert">{error}</p>}
          {summary.trim() && <section className="drizby-summary">
            <h3>Vesper’s findings</h3>
            <div><ReactMarkdown remarkPlugins={[remarkGfm]}>{summary}</ReactMarkdown></div>
          </section>}
          {orderedExecutions.length
            ? <div className="drizby-work-list">
              {orderedExecutions.map((execution, index) => (
                <article className={`drizby-analysis-card ${execution.status}`} key={execution.id}>
                  <header>
                    <div><BarChart3 size={16} /><strong>Analysis {executions.length - index}</strong><time>{new Date(execution.created_at).toLocaleString()}</time></div>
                    <span className={`drizby-run-status ${execution.status}`}>{execution.status === 'complete' ? 'Complete' : execution.status === 'running' ? 'Running' : 'Needs attention'}</span>
                  </header>
                  {execution.status === 'running' && <p className="drizby-running-note" role="status">Building your analysis…</p>}
                  {execution.outputs.length
                    ? <div className="drizby-analysis-outputs">{execution.outputs.map((output, outputIndex) =>
                      <PythonOutputView key={`${execution.id}-${outputIndex}`} output={output} />
                    )}</div>
                    : execution.status !== 'running' && <p className="drizby-empty-output">{execution.error || 'This run did not return a displayable result.'}</p>}
                  {execution.error && execution.outputs.some(output => output.output_type !== 'error') && <p className="drizby-analysis-error">{execution.error}</p>}
                  <details className="drizby-code-details">
                    <summary>View generated {execution.language === 'r' ? 'R' : 'Python'} code</summary>
                    <CodeBlock language={execution.language || 'python'} code={execution.code} />
                  </details>
                </article>
              ))}
            </div>
            : <div className="drizby-empty-state">
              <span><BarChart3 size={24} /></span>
              <h3>Your analysis workspace is ready</h3>
              <p>Ask Vesper to analyze uploaded CSV or Excel data and create charts and written findings. Each result is saved with this conversation.</p>
              {canGenerate && <button type="button" onClick={onUploadData}><Upload size={15} />Upload a dataset</button>}
            </div>}
        </div>
      </section>
    </div>
  )
}

function BrowserActionCell({
  action,
  onDownload,
  canDownload,
}: {
  action: BrowserAction
  onDownload: (path: string, filename: string) => void
  canDownload: boolean
}) {
  const labels: Record<string, string> = {
    navigate: 'Opened website',
    click: 'Clicked website control',
    fill: 'Filled website field',
    fill_saved_credential: 'Filled saved login field',
    download: 'Website download',
    screenshot: 'Website screenshot',
    pdf: 'Website PDF',
    open_workspace_file: 'Kernel workspace preview',
    close: 'Closed browser session',
  }
  const downloadSize = (action.download_size || 0) < 1024 * 1024
    ? `${Math.max(1, Math.round((action.download_size || 0) / 1024))} KB`
    : `${((action.download_size || 0) / (1024 * 1024)).toFixed(1)} MB`
  return (
    <details className={`browser-action-card ${action.status}`} open>
      <summary><Globe2 size={14} /><span>{labels[action.action] || 'Browser action'}</span><small>{action.status === 'complete' ? 'Complete' : 'Error'}</small></summary>
      {action.title && <strong className="browser-action-title">{action.title}</strong>}
      {action.url && <a className="browser-action-link" href={action.url} target="_blank" rel="noreferrer"><ExternalLink size={13} />{action.url}</a>}
      {action.text && <pre className="browser-action-text">{action.text}</pre>}
      {action.error && <p className="browser-action-error">{action.error}</p>}
      {action.screenshot && <ZoomableImage className="browser-action-screenshot" src={`data:image/png;base64,${action.screenshot}`} alt={`Screenshot of ${action.title || action.url}`} />}
      {action.pdf && <a className="browser-action-download" href={`data:application/pdf;base64,${action.pdf}`} download="vesper-page.pdf"><Download size={14} />Download PDF</a>}
      {action.download_path && <div className="document-artifact-details browser-action-file">
        <strong title={action.download_filename}>{action.download_filename}</strong>
        <span>{downloadSize} · saved to {action.download_path}</span>
        {canDownload && <button type="button" onClick={() => onDownload(action.download_path, action.download_filename)}><Download size={14} />Download file</button>}
      </div>}
    </details>
  )
}

function DocumentArtifactCell({
  asset,
  onDownload,
  token,
}: {
  asset: DocumentArtifact
  onDownload: (asset: DocumentArtifact) => void
  token: string
}) {
  const [previewUrl, setPreviewUrl] = useState('')
  const [previewError, setPreviewError] = useState('')
  useEffect(() => {
    if (asset.kind !== 'map') return
    let cancelled = false
    let objectUrl = ''
    api(`/conversations/${asset.conversation_id}/documents/${asset.id}/download`, token)
      .then(response => {
        if (!response.ok) throw new Error('Map preview is unavailable.')
        return response.blob()
      })
      .then(blob => {
        objectUrl = URL.createObjectURL(blob)
        if (cancelled) URL.revokeObjectURL(objectUrl)
        else setPreviewUrl(objectUrl)
      })
      .catch(error => {
        if (!cancelled) setPreviewError(error instanceof Error ? error.message : 'Map preview is unavailable.')
      })
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [asset.conversation_id, asset.id, asset.kind, token])
  const kindLabel = asset.kind === 'map' ? 'QGIS map' : asset.kind === 'upload' ? 'Uploaded file' : asset.kind === 'converted' ? 'Converted document' : 'Generated document'
  const extension = asset.filename.split('.').pop()?.toUpperCase() || 'FILE'
  const sizeLabel = asset.size < 1024 * 1024
    ? `${Math.max(1, Math.round(asset.size / 1024))} KB`
    : `${(asset.size / (1024 * 1024)).toFixed(1)} MB`
  return (
    <details className={`document-artifact-card ${asset.kind}`} open>
      <summary><FileText size={14} /><span>{kindLabel}</span><small>{extension}</small></summary>
      <div className="document-artifact-details">
        <strong title={asset.filename}>{asset.filename}</strong>
        <span>{extension} · {sizeLabel}</span>
        <button type="button" onClick={() => onDownload(asset)}><Download size={14} />Download</button>
      </div>
      {asset.kind === 'map' && (previewUrl
        ? <ZoomableImage className="map-artifact-preview" src={previewUrl} alt={`Rendered map: ${asset.filename}`} />
        : <p className="map-preview-status" role={previewError ? 'alert' : 'status'}>{previewError || 'Loading map preview…'}</p>)}
    </details>
  )
}

function buildChatTimeline(
  messages: Message[],
  executions: PythonExecution[],
  browserActions: BrowserAction[],
  documents: DocumentArtifact[],
): ChatTimelineEntry[] {
  const timestamp = (value: string) => Date.parse(/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`)
  const orderedMessages = messages
    .map((message, index) => ({ message, index }))
    .sort((left, right) => timestamp(left.message.created_at) - timestamp(right.message.created_at) || left.index - right.index)
  const orderedExecutions = [...executions].sort((left, right) => timestamp(left.created_at) - timestamp(right.created_at))
  const executionsByAssistant = new Map<number, PythonExecution[]>()
  const unassignedExecutions: PythonExecution[] = []
  const browserActionsByAssistant = new Map<number, BrowserAction[]>()
  const unassignedBrowserActions: BrowserAction[] = []
  const documentsByMessage = new Map<number, DocumentArtifact[]>()
  const unassignedDocuments: DocumentArtifact[] = []

  for (const execution of orderedExecutions) {
    const executionTime = timestamp(execution.created_at)
    let assistantMessage: Message | undefined
    for (const entry of orderedMessages) {
      if (timestamp(entry.message.created_at) > executionTime) break
      assistantMessage = entry.message.role === 'user' ? undefined : entry.message
    }
    if (!assistantMessage) {
      unassignedExecutions.push(execution)
      continue
    }
    const assistantExecutions = executionsByAssistant.get(assistantMessage.id) || []
    assistantExecutions.push(execution)
    executionsByAssistant.set(assistantMessage.id, assistantExecutions)
  }

  for (const action of browserActions) {
    let assistantMessage = orderedMessages.find(entry => entry.message.id === action.message_id)?.message
    if (!assistantMessage) {
      const precedingAssistants = orderedMessages.filter(entry =>
        entry.message.role === 'assistant' && timestamp(entry.message.created_at) <= timestamp(action.created_at))
      assistantMessage = precedingAssistants[precedingAssistants.length - 1]?.message
    }
    if (!assistantMessage) {
      unassignedBrowserActions.push(action)
      continue
    }
    const assistantActions = browserActionsByAssistant.get(assistantMessage.id) || []
    assistantActions.push(action)
    browserActionsByAssistant.set(assistantMessage.id, assistantActions)
  }

  for (const asset of documents) {
    let message = asset.message_id
      ? orderedMessages.find(entry => entry.message.id === asset.message_id)?.message
      : undefined
    if (!message) {
      if (asset.kind === 'upload') {
        message = orderedMessages.find(entry =>
          entry.message.role === 'user' && timestamp(entry.message.created_at) >= timestamp(asset.created_at)
        )?.message
      } else {
        const precedingAssistants = orderedMessages.filter(entry =>
          entry.message.role === 'assistant' && timestamp(entry.message.created_at) <= timestamp(asset.created_at)
        )
        message = precedingAssistants[precedingAssistants.length - 1]?.message
      }
    }
    if (!message) {
      unassignedDocuments.push(asset)
      continue
    }
    const messageDocuments = documentsByMessage.get(message.id) || []
    messageDocuments.push(asset)
    documentsByMessage.set(message.id, messageDocuments)
  }

  const timeline: ChatTimelineEntry[] = []
  for (const { message, index } of orderedMessages) {
    if (message.role === 'assistant') {
      for (const execution of executionsByAssistant.get(message.id) || []) {
        timeline.push({ type: 'execution', execution, index })
      }
      for (const action of browserActionsByAssistant.get(message.id) || []) {
        timeline.push({ type: 'browser', action, index })
      }
      for (const asset of documentsByMessage.get(message.id) || []) {
        if (asset.kind !== 'upload') timeline.push({ type: 'document', asset, index })
      }
    }
    timeline.push({ type: 'message', message, index })
    if (message.role === 'user') {
      for (const asset of documentsByMessage.get(message.id) || []) {
        if (asset.kind === 'upload') timeline.push({ type: 'document', asset, index })
      }
    }
  }

  for (const [index, execution] of unassignedExecutions.entries()) {
    timeline.push({ type: 'execution', execution, index: orderedMessages.length + index })
  }
  for (const [index, action] of unassignedBrowserActions.entries()) {
    timeline.push({ type: 'browser', action, index: orderedMessages.length + index })
  }
  for (const [index, asset] of unassignedDocuments.entries()) {
    timeline.push({ type: 'document', asset, index: orderedMessages.length + index })
  }
  return timeline
}

function readImageAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => typeof reader.result === 'string'
      ? resolve(reader.result)
      : reject(new Error(`Could not read ${file.name} as an image`))
    reader.onerror = () => reject(reader.error || new Error(`Could not read ${file.name}`))
    reader.readAsDataURL(file)
  })
}

function api(path: string, token: string, options: RequestInit = {}) {
  return fetch(`${API}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...options.headers },
  })
}

async function fetchModelCatalog(token: string): Promise<ModelCatalog> {
  const response = await api('/models', token, { cache: 'no-store' })
  if (!response.ok) throw new Error('Could not load available models')
  return response.json()
}

function normalizeMathDelimiters(markdown: string, isStreaming: boolean) {
  return markdown
    .split(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/g)
    .map((segment, index) => {
      if (index % 2 === 1) return segment
      const cleanLatex = (formula: string) =>
        formula.replace(/\\\\(?=[A-Za-z()\[\]])/g, '\\')

      const normalized = cleanLatex(segment)
        .replace(
          /(^|\n)([ \t]{2,})\\\[([\s\S]*?)\\\][ \t]*(?=\n|$)/g,
          (_match, prefix: string, indent: string, formula: string) =>
            `${prefix}${indent}$${formula.trim().replace(/[ \t]*\n[ \t]*/g, ' ')}$`,
        )
        .replace(/\\\[([\s\S]*?)\\\]/g, (_match, formula: string) => `$$\n${formula}\n$$`)
        .replace(/\\\(([\s\S]*?)\\\)/g, (_match, formula: string) => `$${formula}$`)
        .replace(/\$\$([\s\S]*?)\$\$|\$(?!\$)([^$\n]+)\$(?!\$)/g, (_match, block: string | undefined, inline: string | undefined) =>
          block !== undefined ? `$$${cleanLatex(block)}$$` : `$${cleanLatex(inline || '')}$`,
        )

      const normalizedEnvironments = normalized
        .split(/(\$\$[\s\S]*?\$\$|\$(?!\$)[^$\n]+\$(?!\$))/g)
        .map((part, partIndex) =>
          partIndex % 2 === 0
            ? part.replace(
                /\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|aligned|displaymath)\}([\s\S]*?)\\end\{\1\}/g,
                (_match, _environment: string, formula: string) => `$$\n${formula}\n$$`,
              )
            : part,
        )
        .join('')

      if (isStreaming && /(?:^|\n)\s*(```|~~~)/.test(normalizedEnvironments)) return normalizedEnvironments

      let insideDisplayMath = false
      const withStandaloneMath = normalizedEnvironments
        .split('\n')
        .map((line, lineIndex, lines) => {
          if (isStreaming && lineIndex === lines.length - 1) return line
          const displayDelimiters = line.match(/\$\$/g)?.length || 0
          if (insideDisplayMath || displayDelimiters > 0) {
            if (displayDelimiters % 2 === 1) insideDisplayMath = !insideDisplayMath
            return line
          }
          const formula = line.trim()
          if (
            !formula ||
            line.includes('$') ||
            line.startsWith('    ') ||
            formula.length > 240 ||
            /^(```|~~~|#{1,6}\s|[-*+]\s|\d+[.)]\s|>)/.test(formula) ||
            !/\\[A-Za-z]+/.test(formula) ||
            !/[=<>+*/]/.test(formula)
          ) {
            return line
          }
          return `$$\n${cleanLatex(formula)}\n$$`
        })
        .join('\n')

      insideDisplayMath = false
      return withStandaloneMath
        .split('\n')
        .map((line, lineIndex, lines) => {
          const displayDelimiters = line.match(/\$\$/g)?.length || 0
          if (insideDisplayMath || displayDelimiters > 0) {
            if (displayDelimiters % 2 === 1) insideDisplayMath = !insideDisplayMath
            return line
          }
          if (isStreaming && lineIndex === lines.length - 1) return line

          return line
            .split(/(\$(?!\$)[^$\n]+\$(?!\$))/g)
            .map((part, partIndex) =>
              partIndex % 2 === 0
                ? part.replace(
                    /(^|[^$\w])([A-Za-z]{1,2}_(?:[A-Za-z0-9]{1,2}|\{[A-Za-z0-9]{1,2}\}))(?![\w$])/g,
                    (_match, prefix: string, variable: string) => `${prefix}$${variable}$`,
                  )
                : part,
            )
            .join('')
        })
        .join('\n')
    })
    .join('')
}

type LampFirefly = { size: number; duration: number; delay: number; x: number[]; y: number[] }
type LampInlineStyle = React.CSSProperties & { [key: `--${string}`]: string | number }

function AnimatedLamp({ isOn, onToggle }: { isOn: boolean; onToggle: () => void }) {
  const [fireflies] = useState<LampFirefly[]>(() => Array.from({ length: 18 }, () => ({
    size: Math.random() * 4 + 3,
    duration: Math.random() * 30 + 35,
    delay: Math.random() * 3,
    x: Array.from({ length: 5 }, () => Math.random() * 100),
    y: Array.from({ length: 5 }, () => Math.random() * 100),
  })))
  const [pull, setPull] = useState({ x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)
  const drag = useRef<{ pointerId: number; startX: number; startY: number; x: number; y: number } | null>(null)

  function pointerDown(event: React.PointerEvent<HTMLButtonElement>) {
    drag.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      x: 0,
      y: 0,
    }
    setDragging(true)
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function pointerMove(event: React.PointerEvent<HTMLButtonElement>) {
    const activeDrag = drag.current
    if (!activeDrag || activeDrag.pointerId !== event.pointerId) return
    activeDrag.x = Math.max(-35, Math.min(35, (event.clientX - activeDrag.startX) * 0.3))
    activeDrag.y = Math.min(180, Math.max(0, event.clientY - activeDrag.startY) * 0.6)
    setPull({ x: activeDrag.x, y: activeDrag.y })
  }

  function pointerUp(event: React.PointerEvent<HTMLButtonElement>) {
    const activeDrag = drag.current
    if (!activeDrag || activeDrag.pointerId !== event.pointerId) return
    const pulled = activeDrag.y > 30
    drag.current = null
    setDragging(false)
    setPull({ x: 0, y: 0 })
    if (pulled) onToggle()
  }

  function pointerCancel(event: React.PointerEvent<HTMLButtonElement>) {
    if (drag.current?.pointerId !== event.pointerId) return
    drag.current = null
    setDragging(false)
    setPull({ x: 0, y: 0 })
  }

  return (
    <>
      {isOn && (
        <div className="lamp-fireflies" aria-hidden="true">
          {fireflies.map((firefly, index) => {
            const style: LampInlineStyle = {
              width: `${firefly.size}px`,
              height: `${firefly.size}px`,
              '--duration': `${firefly.duration}s`,
              '--delay': `${firefly.delay}s`,
              '--x1': `${firefly.x[0]}vw`,
              '--x2': `${firefly.x[1]}vw`,
              '--x3': `${firefly.x[2]}vw`,
              '--x4': `${firefly.x[3]}vw`,
              '--x5': `${firefly.x[4]}vw`,
              '--y1': `${firefly.y[0]}vh`,
              '--y2': `${firefly.y[1]}vh`,
              '--y3': `${firefly.y[2]}vh`,
              '--y4': `${firefly.y[3]}vh`,
              '--y5': `${firefly.y[4]}vh`,
            }
            return <span className="lamp-firefly" key={index} style={style} />
          })}
        </div>
      )}
      <section className="lamp-side" aria-label="Animated desk lamp">
        <div className={`lamp-prompt${isOn ? ' is-hidden' : ''}`} aria-hidden="true">
          <span>Pull to turn on</span><i />
        </div>
        <div className="lamp-container">
          <div className="lamp-glow" />
          <div className="lamp-head" />
          <div className="lamp-beam" />
          <div className="lamp-stem" />
          <div className="lamp-base" />
          <div className="lamp-desk-surface" />
          <svg className="lamp-string-svg" aria-hidden="true">
            <path d={`M 0 0 L ${pull.x} ${80 + pull.y}`} />
          </svg>
          <button
            type="button"
            className={`lamp-string-handle${dragging ? ' is-dragging' : ''}`}
            aria-label={isOn ? 'Pull lamp cord to turn the light off' : 'Pull lamp cord to turn the light on'}
            aria-pressed={isOn}
            style={{ transform: `translate(${pull.x}px, ${pull.y}px)` }}
            onPointerDown={pointerDown}
            onPointerMove={pointerMove}
            onPointerUp={pointerUp}
            onPointerCancel={pointerCancel}
            onClick={event => {
              if (event.detail === 0) onToggle()
            }}
          />
        </div>
      </section>
    </>
  )
}

function AuthScreen({ onAuth }: { onAuth: (token: string, user: User) => void }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loginOpen, setLoginOpen] = useState(false)
  const [lampOn, setLampOn] = useState(false)
  const landingFrameRef = useRef<HTMLIFrameElement>(null)
  const loginDialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const handleLandingMessage = (event: MessageEvent) => {
      if (event.source !== landingFrameRef.current?.contentWindow || event.data !== 'vesper:open-login') return
      setMode('login')
      setError('')
      setLampOn(false)
      setLoginOpen(true)
    }

    window.addEventListener('message', handleLandingMessage)
    return () => window.removeEventListener('message', handleLandingMessage)
  }, [])

  useEffect(() => {
    const dialog = loginDialogRef.current
    if (!dialog) return
    if (loginOpen && !dialog.open) dialog.showModal()
    else if (!loginOpen && dialog.open) dialog.close()
  }, [loginOpen])

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true); setError('')
    const data = new FormData(e.currentTarget)
    const body = Object.fromEntries(data.entries())
    try {
      const endpoint = mode === 'login' ? '/auth/login' : '/auth/register'
      const res = await fetch(`${API}${endpoint}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const result = await res.json().catch(() => null)
      if (!res.ok) throw new Error(result?.detail || `Request failed (HTTP ${res.status})`)
      if (!result) throw new Error('The server returned an invalid response. Please try again.')
      if (mode === 'register') {
        setMode('login')
        setError('Account created. Sign in to continue.')
      } else {
        const me = await fetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${result.access_token}` } })
        if (!me.ok) throw new Error('Could not load profile')
        onAuth(result.access_token, await me.json())
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Request failed')
    } finally { setBusy(false) }
  }

  return (
    <main className="mini-landing-page">
      <iframe
        ref={landingFrameRef}
        className="mini-landing-frame"
        src="/vesper-mini/index.html"
        title="Vesper introduction"
        sandbox="allow-scripts"
      />

      <dialog
        ref={loginDialogRef}
        className="landing-login-dialog"
        aria-labelledby="landing-login-title"
        onClose={() => {
          setLoginOpen(false)
          setLampOn(false)
        }}
        onKeyDown={event => {
          if (event.key === 'Escape') setLoginOpen(false)
        }}
        onClick={event => {
          if (event.target === event.currentTarget) setLoginOpen(false)
        }}
      >
        <div className={`lamp-login-room${lampOn ? ' is-on' : ''}`}>
          <div className="lamp-room-light" aria-hidden="true" />
          <AnimatedLamp isOn={lampOn} onToggle={() => setLampOn(on => !on)} />
          <button
            type="button"
            className="landing-dialog-close lamp-dialog-close"
            aria-label="Close sign-in dialog"
            onClick={() => setLoginOpen(false)}
          >
            <X size={18} />
          </button>
          <form
            id="home-login"
            className="auth-card lamp-login-form"
            onSubmit={submit}
            aria-hidden={!lampOn}
            inert={!lampOn}
          >
            <div className="glass-line" />
            <div className="login-heading">
              <h2 id="landing-login-title">{mode === 'login' ? 'Welcome Back' : 'Create Your Account'}</h2>
              <p>{mode === 'login' ? 'Enter your details to access your account' : 'Create your Vesper workspace'}</p>
            </div>
            <div className="inputs lamp-inputs">
              {mode === 'register' && (
                <label className="input-wrap">
                  <span className="input-icon user-icon" aria-hidden="true" />
                  <input name="username" minLength={2} autoComplete="username" placeholder="Username" aria-label="Username" required />
                </label>
              )}
              <label className="input-wrap">
                <span className="input-icon mail-icon" aria-hidden="true" />
                <input name="email" type="email" autoComplete="email" placeholder="Email Address" aria-label="Email Address" required />
              </label>
              <label className="input-wrap">
                <span className="input-icon lock-icon" aria-hidden="true" />
                <input
                  name="password"
                  type="password"
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  minLength={8}
                  placeholder="Password"
                  aria-label="Password"
                  required
                />
              </label>
              {mode === 'register' && (
                <label className="input-wrap">
                  <span className="input-icon lock-icon" aria-hidden="true" />
                  <input name="confirm_password" type="password" autoComplete="new-password" minLength={8} placeholder="Confirm Password" aria-label="Confirm Password" required />
                </label>
              )}
            </div>
            {error && <div className={`lamp-auth-message ${error.includes('created') ? 'is-note' : ''}`} role="alert">{error}</div>}
            <button className="sign-in" type="submit" disabled={busy}>
              {busy ? 'Working…' : mode === 'login' ? 'Sign In' : 'Create Account'}
            </button>
            <div className="divider">
              <span />
              <b>OR CONTINUE WITH</b>
              <span />
            </div>
            <div className="socials">
              <button className="social-btn" type="button" aria-label="Google sign-in placeholder">
                <span className="google-icon" aria-hidden="true">G</span> Google
              </button>
              <button className="social-btn" type="button" aria-label="GitHub sign-in placeholder">
                <span className="github-icon" aria-hidden="true">●</span> GitHub
              </button>
            </div>
            <p className="lamp-auth-switch">
              {mode === 'login' ? 'New to Vesper?' : 'Already have an account?'}
              <button
                type="button"
                onClick={() => {
                  setMode(mode === 'login' ? 'register' : 'login')
                  setError('')
                }}
              >
                {mode === 'login' ? 'Create account' : 'Sign in'}
              </button>
            </p>
          </form>
        </div>
      </dialog>
    </main>
  )
}

function groupConversations(items: Conversation[]) {
  const groups: Record<string, Conversation[]> = { Today: [], Yesterday: [], 'Previous 7 days': [], Older: [] }
  const now = new Date()
  items.forEach(item => {
    const date = new Date(item.updated_at)
    const days = Math.floor((now.setHours(0,0,0,0) - new Date(date).setHours(0,0,0,0)) / 86400000)
    if (days <= 0) groups.Today.push(item)
    else if (days === 1) groups.Yesterday.push(item)
    else if (days < 7) groups['Previous 7 days'].push(item)
    else groups.Older.push(item)
  })
  return groups
}

function MessageView({ message, canManage, onCopy, onEdit, onDelete, onDashboardAction }: { message: Message; canManage: boolean; onCopy: () => void; onEdit: () => void; onDelete: () => void; onDashboardAction: (draftId: string, action: 'confirm' | 'cancel') => Promise<void> }) {
  const [thinkingOpen, setThinkingOpen] = useState(false)
  const [feedback, setFeedback] = useState<'up' | 'down' | null>(null)
  const [dashboardBusy, setDashboardBusy] = useState(false)
  const [dashboardError, setDashboardError] = useState('')
  const isWorking = message.role === 'assistant' && ['connecting', 'streaming'].includes(message.status)
  const dashboard = message.dashboard_confirmation
  const runDashboardAction = async (action: 'confirm' | 'cancel') => {
    if (!dashboard || dashboardBusy) return
    setDashboardBusy(true)
    setDashboardError('')
    try {
      await onDashboardAction(dashboard.id, action)
    } catch (error) {
      setDashboardError(error instanceof Error ? error.message : 'Could not update this dashboard draft.')
    } finally {
      setDashboardBusy(false)
    }
  }
  return (
    <article className={`message ${message.role}`}>
      {isWorking && (
        <div className="assistant-busy" role="status" aria-live="polite">
          <span>{message.activity || (message.status === 'connecting' ? 'Connecting' : 'Thinking')}</span><i /><i /><i />
        </div>
      )}
      {message.role === 'assistant' && message.reasoning_content && (
        <div className={`thinking ${message.status === 'streaming' ? 'is-live' : ''}`}>
          <button onClick={() => setThinkingOpen(v => !v)}><span>{message.status === 'streaming' ? 'Model-provided reasoning · live' : 'Model-provided reasoning'}</span>{thinkingOpen ? <ChevronDown size={16} /> : <ChevronLeft size={16} />}</button>
          {thinkingOpen && <div className="thinking-text">{message.reasoning_content}</div>}
        </div>
      )}
      {message.role === 'assistant' ? (
        <ReactMarkdown
          remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: true }]]}
          rehypePlugins={[[rehypeKatex, { throwOnError: false, errorColor: '#9a6247' }]]}
          components={{
          code({ className, children, ...props }) {
            const match = /language-([\w-]+)/.exec(className || '')
            const text = String(children).replace(/\n$/, '')
            if (match && ['vesper-graph', 'graph', 'plot'].includes(match[1].toLowerCase())) {
              return message.status === 'streaming'
                ? <div className="graph-pending" role="status">Preparing interactive graph…</div>
                : <GraphView source={text} />
            }
            if (match && ['flowchart', 'mermaid'].includes(match[1].toLowerCase())) {
              return message.status === 'streaming'
                ? <div className="graph-pending" role="status">Preparing Excalidraw diagram…</div>
                : <Suspense fallback={<div className="flowchart-status" role="status">Loading drawing tools…</div>}><DiagramView source={text} /></Suspense>
            }
            if (match && ['vesper-drawing', 'drawing', 'illustration'].includes(match[1].toLowerCase())) {
              return message.status === 'streaming'
                ? <div className="graph-pending" role="status">Preparing Excalidraw illustration…</div>
                : <Suspense fallback={<div className="flowchart-status" role="status">Loading drawing tools…</div>}><DiagramView source={text} format="drawing" /></Suspense>
            }
            return match ? <CodeBlock language={match[1]} code={text} /> : <code className="inline-code" {...props}>{children}</code>
          }
        }}>{normalizeMathDelimiters(message.content, message.status === 'streaming')}</ReactMarkdown>
      ) : (
        <div className="user-content">
          {message.content && <div className="user-text">{message.content}</div>}
          {!!message.attachments?.length && (
            <div className="message-attachments" aria-label="Attached images">
              {message.attachments.map(attachment => (
                <figure key={attachment.id || `${attachment.name}-${attachment.data_url.slice(-16)}`}>
                  <ZoomableImage src={attachment.data_url} alt={attachment.name} loading="lazy" />
                  <figcaption>{attachment.name}</figcaption>
                </figure>
              ))}
            </div>
          )}
          {dashboard && (
            <section className={`dashboard-confirmation ${dashboard.status}`} aria-label="Drizby dashboard draft">
              <header><BarChart3 size={17} /><div><strong>{dashboard.name}</strong><span>Drizby dashboard draft · {dashboard.portlet_count} charts</span></div><small>{dashboard.status}</small></header>
              {dashboard.description && <p>{dashboard.description}</p>}
              <ul>{dashboard.charts.map((chart, index) => <li key={`${chart.title}-${index}`}><span>{chart.title}</span><small>{chart.chart_type}</small></li>)}</ul>
              {dashboard.status === 'pending' && canManage && (
                <div className="dashboard-confirmation-actions">
                  <span>Review the chart list, then explicitly confirm to save this dashboard in Drizby.</span>
                  <div>
                    <button type="button" className="dashboard-save-button" disabled={dashboardBusy} onClick={() => void runDashboardAction('confirm')}>
                      {dashboardBusy ? 'Saving…' : 'Save to Drizby'}
                    </button>
                    <button type="button" className="dashboard-cancel-button" disabled={dashboardBusy} onClick={() => void runDashboardAction('cancel')}>Cancel</button>
                  </div>
                </div>
              )}
              {dashboard.status === 'saved' && <p role="status">Saved to Drizby.</p>}
              {dashboard.status === 'expired' && <p>This draft expired. Ask Vesper to prepare it again.</p>}
              {dashboard.status === 'cancelled' && <p>This draft was cancelled.</p>}
              {dashboard.status === 'failed' && <p>The save did not complete. You can ask Vesper to prepare a new draft.</p>}
              {dashboard.status === 'processing' && <p role="status">Saving dashboard to Drizby…</p>}
              {dashboardError && <p className="dashboard-confirmation-error" role="alert">{dashboardError}</p>}
            </section>
          )}
        </div>
      )}
      {message.status === 'streaming' && <span className="stream-cursor" />}
      {message.role === 'assistant' && message.status !== 'streaming' && <div className="message-actions"><button title="Copy" onClick={onCopy}><Copy size={14} /></button><button title="Good response" className={feedback === 'up' ? 'selected' : ''} onClick={() => setFeedback('up')}><ThumbsUp size={14} /></button><button title="Poor response" className={feedback === 'down' ? 'selected' : ''} onClick={() => setFeedback('down')}><ThumbsDown size={14} /></button></div>}
      {message.role === 'user' && canManage && <div className="message-actions user-actions"><button title="Edit and resend" onClick={onEdit}><Edit3 size={14} /></button><button title="Delete" onClick={onDelete}><Trash2 size={14} /></button></div>}
    </article>
  )
}

function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem('vesper-token') || '')
  const [user, setUser] = useState<User | null>(() => { const saved = sessionStorage.getItem('vesper-user'); return saved ? JSON.parse(saved) : null })
  const drizbyCallbackResult = useMemo(
    () => new URLSearchParams(window.location.search).get('drizby'),
    [],
  )
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [pendingImages, setPendingImages] = useState<PendingImage[]>([])
  const [pendingDocuments, setPendingDocuments] = useState<PendingDocument[]>([])
  const [attachmentMenuOpen, setAttachmentMenuOpen] = useState(false)
  const [attachmentError, setAttachmentError] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [browserMode, setBrowserMode] = useState(false)
  const [useSavedCredentials, setUseSavedCredentials] = useState(false)
  const [pythonPanelOpen, setPythonPanelOpen] = useState(false)
  const [drizbyOpen, setDrizbyOpen] = useState(false)
  const [drizbyError, setDrizbyError] = useState('')
  const [pythonPanelView, setPythonPanelView] = useState<'python' | 'terminal'>('python')
  const [pythonExecutions, setPythonExecutions] = useState<PythonExecution[]>([])
  const [terminalEntries, setTerminalEntries] = useState<TerminalEntry[]>([])
  const [terminalInput, setTerminalInput] = useState('')
  const [terminalCwd, setTerminalCwd] = useState('/workspace')
  const [terminalBusy, setTerminalBusy] = useState(false)
  const [workspaceDownloadPath, setWorkspaceDownloadPath] = useState('')
  const [workspaceDownloadBusy, setWorkspaceDownloadBusy] = useState(false)
  const [browserActions, setBrowserActions] = useState<BrowserAction[]>([])
  const [documentAssets, setDocumentAssets] = useState<DocumentArtifact[]>([])
  const [documentActivity, setDocumentActivity] = useState('')
  const [pythonConnected, setPythonConnected] = useState(false)
  const [internetAccessEnabled, setInternetAccessEnabled] = useState(false)
  const [internetAccessBusy, setInternetAccessBusy] = useState(false)
  const [pythonError, setPythonError] = useState('')
  const [pythonNotice, setPythonNotice] = useState('')
  const [pythonFileBusy, setPythonFileBusy] = useState(false)
  const [documentFileBusy, setDocumentFileBusy] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [search, setSearch] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(() => Boolean(drizbyCallbackResult))
  const [settingsError, setSettingsError] = useState('')
  const [drizbyStatus, setDrizbyStatus] = useState<DrizbyStatus | null>(null)
  const [drizbyBusy, setDrizbyBusy] = useState(false)
  const [drizbyConnectionError, setDrizbyConnectionError] = useState(() => (
    drizbyCallbackResult === 'denied'
      ? 'Drizby authorization was cancelled.'
      : drizbyCallbackResult === 'expired'
        ? 'The Drizby authorization link expired. Please connect again.'
        : drizbyCallbackResult && drizbyCallbackResult !== 'connected'
          ? 'Could not complete the Drizby connection. Check its MCP settings and try again.'
          : ''
  ))
  const [drizbyNotice, setDrizbyNotice] = useState(() => (
    drizbyCallbackResult === 'connected'
      ? 'Drizby authorization is complete. Check the connection status below.'
      : ''
  ))
  const [developerOpen, setDeveloperOpen] = useState(false)
  const [settings, setSettings] = useState({ preferred_model: 'thinkingmachines/inkling-2-mini', temperature: 1, top_p: 1, max_tokens: 16384, reasoning_effort: 'medium', theme: 'light', local_browser_origins: [] as string[], drizby_auto_approve_dashboards: false })
  const [modelCatalog, setModelCatalog] = useState<ModelCatalog>({ premium_enabled: false, premium_configured: false, models: [] })
  const [modelCatalogLoading, setModelCatalogLoading] = useState(false)
  const [modelMenuOpen, setModelMenuOpen] = useState(false)
  const [unlockPanelOpen, setUnlockPanelOpen] = useState(false)
  const [unlockModelId, setUnlockModelId] = useState(PREMIUM_MODEL_ID)
  const [unlockCode, setUnlockCode] = useState('')
  const [unlockError, setUnlockError] = useState('')
  const [modelError, setModelError] = useState('')
  const [modelBusy, setModelBusy] = useState(false)
  const [unlockBusy, setUnlockBusy] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const modelPickerRef = useRef<HTMLDivElement>(null)
  const attachmentPickerRef = useRef<HTMLDivElement>(null)
  const imageInputRef = useRef<HTMLInputElement>(null)
  const textInputRef = useRef<HTMLInputElement>(null)
  const documentInputRef = useRef<HTMLInputElement>(null)
  const pythonFileInputRef = useRef<HTMLInputElement>(null)
  const pythonSocketRef = useRef<WebSocket | null>(null)
  const terminalCwdRef = useRef('/workspace')
  const shouldAutoScrollRef = useRef(true)
  const sendingRef = useRef(false)
  const temporaryMessageId = useRef(-1)

  useEffect(() => {
    const preloader = document.getElementById('app-preloader')
    if (!preloader) return

    preloader.classList.add('is-leaving')
    const timeout = window.setTimeout(() => preloader.remove(), 500)
    return () => window.clearTimeout(timeout)
  }, [])

  useEffect(() => {
    if (!token) return
    api('/conversations', token).then(r => r.ok ? r.json() : []).then(setConversations)
    api('/settings', token).then(r => r.ok ? r.json() : null).then(v => {
      if (!v) return
      setSettings(v)
      document.documentElement.dataset.theme = v.theme === 'dark' ? 'dark' : 'light'
    })
    api('/auth/me', token).then(r => r.ok ? r.json() : null).then((profile: User | null) => {
      if (profile) {
        setUser(profile)
        sessionStorage.setItem('vesper-user', JSON.stringify(profile))
      }
    })
  }, [token])
  useEffect(() => {
    if (!token || !drizbyCallbackResult) return
    window.history.replaceState({}, '', `${window.location.pathname}${window.location.hash}`)
  }, [token, drizbyCallbackResult])
  useEffect(() => {
    if (!token || !settingsOpen) return
    let cancelled = false
    api('/drizby/status', token)
      .then(async response => {
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || 'Could not check Drizby connection.')
        return result as DrizbyStatus
      })
      .then(result => { if (!cancelled) setDrizbyStatus(result) })
      .catch(error => {
        if (!cancelled) setDrizbyConnectionError(error instanceof Error ? error.message : 'Could not check Drizby connection.')
      })
    return () => { cancelled = true }
  }, [token, settingsOpen])
  useEffect(() => {
    if (!token || !activeId) return
    let cancelled = false
    api(`/conversations/${activeId}/browser/actions`, token)
      .then(response => response.ok ? response.json() : [])
      .then((items: BrowserAction[]) => {
        if (!cancelled) setBrowserActions(current => {
          const byId = new Map(current.map(item => [item.id, item]))
          items.forEach(item => byId.set(item.id, item))
          return [...byId.values()].sort((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at))
        })
      })
      .catch(() => undefined)
    api(`/conversations/${activeId}/python/executions`, token)
      .then(response => response.ok ? response.json() : [])
      .then((items: PythonExecution[]) => { if (!cancelled) setPythonExecutions(items.filter(item => item.source === 'assistant')) })
      .catch(() => { if (!cancelled) setPythonError('Could not load Python execution history.') })
    api(`/conversations/${activeId}/documents`, token)
      .then(response => response.ok ? response.json() : [])
      .then((items: DocumentArtifact[]) => { if (!cancelled) setDocumentAssets(items) })
      .catch(() => { if (!cancelled) setAttachmentError('Could not load conversation documents.') })
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const socket = new WebSocket(`${protocol}//${window.location.host}/api/conversations/${activeId}/python/ws`)
    pythonSocketRef.current = socket
    socket.onopen = () => socket.send(JSON.stringify({ action: 'authenticate', token }))
    socket.onclose = () => {
      if (!cancelled) {
        setPythonConnected(false)
        setInternetAccessBusy(false)
        setTerminalBusy(false)
        setTerminalEntries(current => current.map(item => item.running
          ? { ...item, stderr: 'Terminal disconnected before the command finished.', exit_code: 2, running: false }
          : item))
        setPythonError(current => current || 'Python/R session disconnected. Check the backend and reconnect.')
        pythonSocketRef.current = null
      }
    }
    socket.onerror = () => {
      if (!cancelled) {
        setTerminalBusy(false)
        setPythonError('Python/R session connection failed. Check the backend and Docker Engine.')
      }
    }
    socket.onmessage = event => {
      const update = JSON.parse(event.data) as {
        type: string
        enabled?: boolean
        execution_id?: string
        code?: string
        source?: string
        language?: string
        output?: PythonOutput
        execution?: PythonExecution
        status?: string
        outputs?: PythonOutput[]
        error?: string
        message?: string
        request_id?: string
        command?: string
        stdout?: string
        stderr?: string
        exit_code?: number
        timed_out?: boolean
        truncated?: boolean
        cwd?: string
      }
      if (update.type === 'authenticated') {
        if (!cancelled) {
          setPythonConnected(true)
          socket.send(JSON.stringify({ action: 'internet_status' }))
        }
      } else if (update.type === 'internet_access_status' && typeof update.enabled === 'boolean') {
        setInternetAccessEnabled(update.enabled)
        setInternetAccessBusy(false)
      } else if (update.type === 'started' && update.execution_id && update.code !== undefined && update.source === 'assistant') {
        setPythonError('')
        setPythonNotice('')
        const executionId = update.execution_id
        const code = update.code
        setPythonExecutions(current => current.some(item => item.id === executionId)
          ? current
          : [...current, { id: executionId, code, source: 'assistant', language: update.language || 'python', status: 'running', outputs: [], error: '', created_at: new Date().toISOString() }])
      } else if (update.type === 'output' && update.execution_id && update.output) {
        const output = update.output
        setPythonExecutions(current => current.map(item => item.id === update.execution_id
          ? { ...item, outputs: [...item.outputs, output] }
          : item))
      } else if (update.type === 'complete' && update.execution_id) {
        setPythonExecutions(current => current.map(item => item.id === update.execution_id
          ? { ...item, status: update.status || 'complete', outputs: update.outputs || item.outputs, error: update.error || '' }
          : item))
      } else if (update.type === 'stored' && update.execution) {
        const execution = update.execution
        if (execution.source !== 'assistant') return
        setPythonExecutions(current => {
          const index = current.findIndex(item => item.id === execution.id)
          if (index < 0) return [...current, execution]
          return current.map(item => item.id === execution.id
            ? { ...execution, created_at: item.created_at || execution.created_at }
            : item)
        })
      } else if (update.type === 'runtime_error') {
        setPythonError(update.message || 'Python execution failed.')
        setInternetAccessBusy(false)
        setTerminalBusy(false)
        setTerminalEntries(current => current.map(item => item.running
          ? { ...item, stderr: update.message || 'Terminal request failed.', exit_code: 2, running: false }
          : item))
      } else if (update.type === 'terminal_started' && update.request_id && update.command !== undefined) {
        setTerminalEntries(current => current.some(item => item.id === update.request_id)
          ? current.map(item => item.id === update.request_id ? { ...item, running: true } : item)
          : [...current, {
            id: update.request_id!,
            command: update.command!,
            cwd: terminalCwdRef.current,
            stdout: '',
            stderr: '',
            running: true,
          }])
      } else if (update.type === 'terminal_output' && update.request_id) {
        setTerminalEntries(current => current.map(item => item.id === update.request_id
          ? {
            ...item,
            stdout: update.stdout || '',
            stderr: update.stderr || '',
            exit_code: update.exit_code,
            timed_out: update.timed_out,
            truncated: update.truncated,
            running: false,
          }
          : item))
        if (update.cwd) {
          terminalCwdRef.current = update.cwd
          setTerminalCwd(update.cwd)
        }
        setTerminalBusy(false)
      } else if (update.type === 'restarted') {
        setPythonError('')
        setPythonNotice('Python and R kernels restarted; variables were cleared.')
      } else if (update.type === 'cleaned') {
        setPythonError('')
        setPythonNotice('Python and R kernels and uploaded files were removed.')
        setInternetAccessEnabled(false)
        setInternetAccessBusy(false)
        setTerminalEntries([])
        setTerminalInput('')
        setTerminalBusy(false)
        setWorkspaceDownloadPath('')
        setWorkspaceDownloadBusy(false)
        terminalCwdRef.current = '/workspace'
        setTerminalCwd('/workspace')
      }
    }
    return () => {
      cancelled = true
      socket.close()
      if (pythonSocketRef.current === socket) pythonSocketRef.current = null
    }
  }, [token, activeId])
  useEffect(() => {
    if (!token) return
    let cancelled = false
    fetchModelCatalog(token)
      .then((catalog: ModelCatalog) => {
        if (!cancelled) {
          setModelCatalog(catalog)
          setModelError('')
        }
      })
      .catch(() => {
        if (!cancelled) setModelError('Could not load available models. Please try again.')
      })
      .finally(() => {
        if (!cancelled) setModelCatalogLoading(false)
      })
    return () => { cancelled = true }
  }, [token])
  useEffect(() => {
    if (!modelMenuOpen) return
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (modelPickerRef.current && !modelPickerRef.current.contains(event.target as Node)) setModelMenuOpen(false)
    }
    window.addEventListener('pointerdown', closeOnOutsideClick)
    return () => window.removeEventListener('pointerdown', closeOnOutsideClick)
  }, [modelMenuOpen])
  useEffect(() => {
    if (!attachmentMenuOpen) return
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (attachmentPickerRef.current && !attachmentPickerRef.current.contains(event.target as Node)) setAttachmentMenuOpen(false)
    }
    window.addEventListener('pointerdown', closeOnOutsideClick)
    return () => window.removeEventListener('pointerdown', closeOnOutsideClick)
  }, [attachmentMenuOpen])
  useEffect(() => {
    if (!shouldAutoScrollRef.current) return
    bottomRef.current?.scrollIntoView({ behavior: streaming ? 'auto' : 'smooth', block: 'end' })
  }, [messages, pythonExecutions, browserActions, documentAssets, streaming])
  useEffect(() => {
    if (!drizbyOpen) return
    const previousOverflow = document.body.style.overflow
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    document.body.style.overflow = 'hidden'
    document.querySelector<HTMLElement>('.drizby-close-button')?.focus()
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setDrizbyOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      document.body.style.overflow = previousOverflow
      previousFocus?.focus()
      window.removeEventListener('keydown', closeOnEscape)
    }
  }, [drizbyOpen])

  function handleAuth(newToken: string, newUser: User) {
    sessionStorage.setItem('vesper-token', newToken); sessionStorage.setItem('vesper-user', JSON.stringify(newUser))
    setToken(newToken); setUser(newUser)
  }
  function openPremiumUnlock(model: string) {
    setUnlockModelId(model)
    setUnlockPanelOpen(true)
    setUnlockError('')
    setModelError('')
    setModelMenuOpen(true)
  }
  async function openConversation(id: number) {
    shouldAutoScrollRef.current = true
    setDrizbyOpen(false)
    setDrizbyError('')
    setModelMenuOpen(false)
    resetTerminalView()
    setPythonExecutions([])
    setBrowserActions([])
    setDocumentAssets([])
    setDocumentActivity('')
    setPythonError('')
    setPythonNotice('')
    setPythonConnected(false)
    setInternetAccessEnabled(false)
    setInternetAccessBusy(false)
    setActiveId(id); setSidebarOpen(false)
    const res = await api(`/conversations/${id}/messages`, token)
    if (res.ok) setMessages(await res.json())
  }
  function sendPythonAction(action: 'restart' | 'interrupt' | 'cleanup') {
    const socket = pythonSocketRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setPythonError('Python/R session is not connected yet. Try again in a moment.')
      return
    }
    setPythonError('')
    setPythonNotice('')
    socket.send(JSON.stringify({ action }))
  }
  function setInternetAccess(enabled: boolean) {
    const socket = pythonSocketRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setPythonError('Python workspace is not connected yet. Try again in a moment.')
      return
    }
    setPythonError('')
    setPythonNotice('')
    setInternetAccessBusy(true)
    socket.send(JSON.stringify({ action: 'internet_access', enabled }))
  }
  function resetTerminalView() {
    setTerminalEntries([])
    setTerminalInput('')
    terminalCwdRef.current = '/workspace'
    setTerminalCwd('/workspace')
    setTerminalBusy(false)
    setWorkspaceDownloadPath('')
    setWorkspaceDownloadBusy(false)
  }
  function sendTerminalCommand(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const command = terminalInput.trim()
    if (!command || terminalBusy || !isConversationOwner) return
    const socket = pythonSocketRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setPythonError('Python workspace is not connected yet. Try again in a moment.')
      return
    }
    setPythonError('')
    setPythonNotice('')
    setTerminalInput('')
    setTerminalBusy(true)
    const requestId = crypto.randomUUID()
    setTerminalEntries(current => [
      ...current,
      { id: requestId, command, cwd: terminalCwdRef.current, stdout: '', stderr: '', running: true },
    ])
    socket.send(JSON.stringify({ action: 'terminal', request_id: requestId, command }))
  }
  async function exportPythonNotebook() {
    if (!activeId) return
    try {
      const response = await api(`/conversations/${activeId}/python/notebook`, token, { headers: {} })
      if (!response.ok) throw new Error('Could not export this Python session.')
      const blobUrl = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = blobUrl
      link.download = `vesper-${activeId}.ipynb`
      link.click()
      URL.revokeObjectURL(blobUrl)
    } catch (error) {
      setPythonError(error instanceof Error ? error.message : 'Could not export this Python session.')
    }
  }
  async function downloadWorkspacePath(path: string, preferredFilename = '') {
    if (!activeId || !isConversationOwner) throw new Error('Only the conversation owner can download workspace files.')
    const response = await api(
      `/conversations/${activeId}/python/files/download?path=${encodeURIComponent(path)}`,
      token,
      { headers: {} },
    )
    if (!response.ok) {
      const detail = await response.json() as { detail?: string }
      throw new Error(detail.detail || 'Could not download this workspace file.')
    }
    const disposition = response.headers.get('Content-Disposition') || ''
    const encodedFilename = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1]
    const filename = preferredFilename || (encodedFilename
      ? decodeURIComponent(encodedFilename)
      : path.split(/[\\/]/).pop() || 'workspace-file')
    const blobUrl = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
    return filename
  }
  async function downloadWorkspaceFile(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!activeId || !isConversationOwner || workspaceDownloadBusy) return
    const path = workspaceDownloadPath.trim()
    if (!path) return
    setWorkspaceDownloadBusy(true)
    setPythonError('')
    setPythonNotice('')
    try {
      const filename = await downloadWorkspacePath(path)
      setPythonNotice(`Downloaded ${filename}.`)
    } catch (error) {
      setPythonError(error instanceof Error ? error.message : 'Could not download this workspace file.')
    } finally {
      setWorkspaceDownloadBusy(false)
    }
  }
  async function downloadBrowserFile(path: string, filename: string) {
    setPythonError('')
    setPythonNotice('')
    try {
      await downloadWorkspacePath(path, filename)
      setPythonNotice(`Downloaded ${filename}.`)
    } catch (error) {
      setPythonError(error instanceof Error ? error.message : 'Could not download this browser file.')
    }
  }
  async function uploadPythonFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file || !activeId) return
    setPythonFileBusy(true)
    setPythonError('')
    setPythonNotice('')
    try {
      const form = new FormData()
      form.append('file', file)
      const response = await fetch(`${API}/conversations/${activeId}/python/files`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not upload this file.')
      setPythonNotice(`Uploaded ${file.name}. Use pandas to open "${result.path}".`)
    } catch (error) {
      setPythonError(error instanceof Error ? error.message : 'Could not upload this file.')
    } finally {
      setPythonFileBusy(false)
    }
  }
  async function uploadDocuments(conversationId: number, files: File[]): Promise<DocumentArtifact[]> {
    const form = new FormData()
    files.forEach(file => form.append('files', file))
    const response = await fetch(`${API}/conversations/${conversationId}/documents`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    })
    const result = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(result.detail || 'Could not upload these documents.')
    return result as DocumentArtifact[]
  }
  async function togglePythonPanel() {
    if (!activeId) await newChat()
    setPythonPanelOpen(open => !open)
  }
  async function newChat() {
    const model = modelCatalog.models.find(option => option.id === settings.preferred_model)
    if (model?.tier === 'premium' && !modelCatalog.premium_enabled) {
      openPremiumUnlock(model.id)
      return
    }
    const res = await api('/conversations', token, { method: 'POST', body: JSON.stringify({ title: 'New conversation', model: settings.preferred_model }) })
    if (!res.ok) return
    const conversation = await res.json()
    shouldAutoScrollRef.current = true
    setDrizbyOpen(false)
    setDrizbyError('')
    resetTerminalView()
    setPythonExecutions([])
    setBrowserActions([])
    setDocumentAssets([])
    setDocumentActivity('')
    setPythonError('')
    setPythonNotice('')
    setPythonConnected(false)
    setInternetAccessEnabled(false)
    setInternetAccessBusy(false)
    setConversations(v => [conversation, ...v]); setActiveId(conversation.id); setMessages([])
  }
  async function renameConversation(conversation: Conversation) {
    const title = window.prompt('Rename conversation', conversation.title)?.trim()
    if (!title) return
    const res = await api(`/conversations/${conversation.id}`, token, { method: 'PATCH', body: JSON.stringify({ title }) })
    if (res.ok) setConversations(v => v.map(c => c.id === conversation.id ? { ...c, title } : c))
  }
  async function deleteConversation(id: number) {
    if (!window.confirm('Delete this conversation?')) return
    await api(`/conversations/${id}`, token, { method: 'DELETE' })
    setConversations(v => v.filter(c => c.id !== id))
    if (activeId === id) {
      setDrizbyOpen(false)
      setDrizbyError('')
      resetTerminalView()
      setActiveId(null)
      setMessages([])
      setPythonExecutions([])
      setBrowserActions([])
      setDocumentAssets([])
      setDocumentActivity('')
      setPythonConnected(false)
      setInternetAccessEnabled(false)
      setInternetAccessBusy(false)
    }
  }

  function handleImageSelection(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files || [])
    event.currentTarget.value = ''
    setAttachmentError('')

    let totalBytes = pendingImages.reduce((total, image) => total + image.file.size, 0)
    const accepted: PendingImage[] = []
    let error = ''
    for (const file of files) {
      if (file.name.length > 255) {
        error = 'Image filenames must be 255 characters or fewer.'
        continue
      }
      if (!SUPPORTED_IMAGE_TYPES.has(file.type)) {
        error = `${file.name} is not a supported image. Use JPG, PNG, WEBP, or GIF.`
        continue
      }
      if (!file.size || file.size > MAX_IMAGE_SIZE_BYTES) {
        error = `${file.name} must be smaller than 5 MB.`
        continue
      }
      if (pendingImages.length + accepted.length >= MAX_IMAGE_COUNT) {
        error = `Attach up to ${MAX_IMAGE_COUNT} images per message.`
        continue
      }
      if (totalBytes + file.size > MAX_TOTAL_IMAGE_SIZE_BYTES) {
        error = 'Combined images must be smaller than 12 MB.'
        continue
      }
      totalBytes += file.size
      const previewUrl = URL.createObjectURL(file)
      accepted.push({ id: previewUrl, file, previewUrl })
    }

    if (accepted.length) {
      setPendingImages(current => [...current, ...accepted])
      setAttachmentMenuOpen(false)
    }
    if (error) setAttachmentError(error)
  }

  async function handleTextSelection(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file) return
    setAttachmentError('')
    if (file.size > 200_000) {
      setAttachmentError('Text and code files must be smaller than 200 KB.')
      return
    }
    try {
      const text = await file.text()
      setInput(value => `${value}${value ? '\n' : ''}\`\`\`\n${text}\n\`\`\``)
      setAttachmentMenuOpen(false)
    } catch (error) {
      setAttachmentError(error instanceof Error ? `Could not read ${file.name}: ${error.message}` : `Could not read ${file.name}.`)
    }
  }

  function handleDocumentSelection(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files || [])
    event.currentTarget.value = ''
    setAttachmentError('')
    let totalBytes = pendingDocuments.reduce((total, item) => total + item.file.size, 0)
    const accepted: PendingDocument[] = []
    let error = ''
    for (const file of files) {
      const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
      if (file.name.length > 255 || !SUPPORTED_DOCUMENT_EXTENSIONS.has(extension)) {
        error = `${file.name} is not a supported Office, PDF, or GIS file.`
        continue
      }
      if (!file.size || file.size > MAX_DOCUMENT_SIZE_BYTES) {
        error = `${file.name} must be smaller than 20 MB.`
        continue
      }
      if (pendingDocuments.length + accepted.length >= MAX_DOCUMENT_COUNT) {
        error = `Attach up to ${MAX_DOCUMENT_COUNT} documents per message.`
        continue
      }
      if (totalBytes + file.size > MAX_TOTAL_DOCUMENT_SIZE_BYTES) {
        error = 'Combined documents must be smaller than 40 MB.'
        continue
      }
      totalBytes += file.size
      accepted.push({ id: crypto.randomUUID(), file })
    }
    if (accepted.length) {
      setPendingDocuments(current => [...current, ...accepted])
      setAttachmentMenuOpen(false)
    }
    if (error) setAttachmentError(error)
  }

  function removePendingImage(id: string) {
    const image = pendingImages.find(item => item.id === id)
    if (image) URL.revokeObjectURL(image.previewUrl)
    setPendingImages(current => current.filter(item => item.id !== id))
    setAttachmentError('')
  }

  function removePendingDocument(id: string) {
    setPendingDocuments(current => current.filter(item => item.id !== id))
    setAttachmentError('')
  }

  async function downloadDocument(asset: DocumentArtifact) {
    try {
      const response = await api(
        `/conversations/${asset.conversation_id}/documents/${asset.id}/download`,
        token,
        { headers: {} },
      )
      if (!response.ok) throw new Error('Could not download this document.')
      const blobUrl = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = blobUrl
      link.download = asset.filename
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
      setAttachmentError('')
    } catch (error) {
      setAttachmentError(error instanceof Error ? error.message : 'Could not download this document.')
    }
  }

  async function send(text = input, drizbyRequest = false) {
    const content = text.trim()
    const images = pendingImages
    const documents = pendingDocuments
    const useBrowser = browserMode
    const allowSavedCredentials = useSavedCredentials
    if ((!content && !images.length && !documents.length) || sendingRef.current) return
    const selectedModelId = conversations.find(conversation => conversation.id === activeId)?.model || settings.preferred_model
    const selectedModel = modelCatalog.models.find(model => model.id === selectedModelId)
    if (selectedModel?.tier === 'premium' && !modelCatalog.premium_enabled) {
      if (drizbyRequest) setDrizbyError('Unlock the selected premium model before creating analytics.')
      else openPremiumUnlock(selectedModel.id)
      return
    }
    if (drizbyRequest) setDrizbyError('')
    sendingRef.current = true
    setStreaming(true)
    setAttachmentError('')
    shouldAutoScrollRef.current = true
    let id = activeId
    let assistantId: number | null = null
    let completed = false
    let failureMessage = ''
    try {
      const attachments = await Promise.all(images.map(async image => ({
        name: image.file.name,
        media_type: image.file.type,
        data_url: await readImageAsDataUrl(image.file),
      })))

      if (!id) {
        const conversationResponse = await api('/conversations', token, { method: 'POST', body: JSON.stringify({ title: 'New conversation', model: settings.preferred_model }) })
        if (!conversationResponse.ok) throw new Error(await conversationResponse.text() || 'Unable to create a conversation')
        const conversation: Conversation = await conversationResponse.json()
        id = conversation.id
        setPythonExecutions([])
        setBrowserActions([])
        setDocumentAssets([])
        setDocumentActivity('')
        setPythonError('')
        setPythonNotice('')
        setPythonConnected(false)
        setInternetAccessEnabled(false)
        setInternetAccessBusy(false)
        setActiveId(id)
        setConversations(current => [conversation, ...current])
      }

      let uploadedDocuments: DocumentArtifact[] = []
      if (documents.length) {
        setDocumentFileBusy(true)
        setDocumentActivity('Uploading documents…')
        try {
          uploadedDocuments = await uploadDocuments(id, documents.map(item => item.file))
        } finally {
          setDocumentFileBusy(false)
          setDocumentActivity('')
        }
        setDocumentAssets(current => {
          const byId = new Map(current.map(item => [item.id, item]))
          uploadedDocuments.forEach(item => byId.set(item.id, item))
          return [...byId.values()].sort((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at))
        })
      }

      const now = new Date().toISOString()
      const userMessageId = temporaryMessageId.current--
      assistantId = temporaryMessageId.current--
      const assistant: Message = { id: assistantId, role: 'assistant', content: '', reasoning_content: '', status: 'connecting', activity: 'Connecting', created_at: now }
      setMessages(current => [...current,
        { id: userMessageId, role: 'user', content, attachments, status: 'complete', reasoning_content: '', created_at: now },
        assistant,
      ])
      setInput('')
      setBrowserMode(false)
      setUseSavedCredentials(false)
      setPendingImages([])
      setPendingDocuments([])
      images.forEach(image => URL.revokeObjectURL(image.previewUrl))

      const controller = new AbortController()
      abortRef.current = controller
      const res = await fetch(`${API}/conversations/${id}/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          content,
          attachments,
          document_ids: uploadedDocuments.map(item => item.id),
          browser_mode: useBrowser,
          use_saved_credentials: allowSavedCredentials,
        }),
        signal: controller.signal,
      })
      if (!res.ok || !res.body) throw new Error(await res.text() || 'Unable to reach Vesper')
      const reader = res.body.getReader(); const decoder = new TextDecoder(); let buffer = ''
      while (true) {
        const { done, value } = await reader.read(); if (done) break
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
        const parts = buffer.split('\n\n'); buffer = parts.pop() || ''
        for (const part of parts) {
          let event = 'message', data = ''
          for (const line of part.split('\n')) {
            if (line.startsWith('event:')) event = line.slice(6).trim()
            if (line.startsWith('data:')) data += (data ? '\n' : '') + line.slice(5).trim()
          }
          if (!data) continue
          if (event === 'content') {
            const text = JSON.parse(data).text
            setMessages(v => v.map(m => m.id === assistant.id ? { ...m, content: m.content + text, status: 'streaming' } : m))
          } else if (event === 'reasoning') {
            const text = JSON.parse(data).text
            setMessages(v => v.map(m => m.id === assistant.id ? { ...m, reasoning_content: m.reasoning_content + text, activity: 'Reasoning', status: 'streaming' } : m))
          } else if (event === 'activity') {
            const update = JSON.parse(data) as { label: string }
            setMessages(v => v.map(m => m.id === assistant.id ? { ...m, activity: update.label, status: 'streaming' } : m))
          } else if (event === 'browser_action') {
            const action = JSON.parse(data) as BrowserAction
            setBrowserActions(current => current.some(item => item.id === action.id)
              ? current.map(item => item.id === action.id ? action : item)
              : [...current, action])
          } else if (event === 'document_status') {
            const update = JSON.parse(data) as { action: string; status: string }
            const status = update.status === 'processing'
              ? update.action === 'convert' ? 'Converting document…'
                : update.action === 'qgis_inspect' ? 'Inspecting geospatial data with QGIS…'
                  : update.action === 'qgis_render' ? 'Rendering map with QGIS…'
                    : 'Creating document…'
              : update.status === 'error'
                ? 'Operation failed; Vesper is checking the error.'
                : ''
            setDocumentActivity(status)
          } else if (event === 'document_output') {
            const asset = JSON.parse(data) as DocumentArtifact
            setDocumentAssets(current => current.some(item => item.id === asset.id)
              ? current.map(item => item.id === asset.id ? asset : item)
              : [...current, asset].sort((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at)))
            setDocumentActivity('')
          } else if (event === 'dashboard_confirmation') {
            const draft = JSON.parse(data) as DashboardConfirmation
            setMessages(current => current.map(message => message.id === assistant.id
              ? { ...message, dashboard_confirmation: draft }
              : message))
          } else if (event === 'done') completed = true
          else if (event === 'error') throw new Error(data)
        }
      }
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        failureMessage = err instanceof Error ? err.message : 'Unexpected error while sending the message.'
        if (drizbyRequest) setDrizbyError(failureMessage)
        if (assistantId === null) setAttachmentError(failureMessage)
        else setMessages(v => v.map(m => m.id === assistantId ? { ...m, content: m.content || `I couldn’t complete that request. ${failureMessage}`, status: 'error' } : m))
      }
    } finally {
      if (assistantId !== null) {
        setMessages(v => v.map(m => m.id === assistantId ? { ...m, activity: '', status: failureMessage ? 'error' : completed ? 'complete' : 'interrupted' } : m))
        if (id !== null) {
          api(`/conversations/${id}/messages`, token).then(r => r.ok ? r.json() : null).then(v => v && setMessages(v))
          api(`/conversations/${id}/documents`, token).then(r => r.ok ? r.json() : null).then(v => v && setDocumentAssets(v))
          api('/conversations', token).then(r => r.ok ? r.json() : []).then(setConversations)
        }
      }
      setDocumentActivity('')
      setDocumentFileBusy(false)
      setStreaming(false)
      abortRef.current = null
      sendingRef.current = false
    }
  }

  async function handleDashboardAction(draftId: string, action: 'confirm' | 'cancel') {
    const response = await api(`/drizby/dashboard-drafts/${draftId}/${action}`, token, { method: 'POST' })
    const result = await response.json()
    if (!response.ok) {
      if (activeId !== null) {
        const messagesResponse = await api(`/conversations/${activeId}/messages`, token)
        if (messagesResponse.ok) setMessages(await messagesResponse.json())
      }
      if (response.status === 410) {
        setMessages(current => current.map(message => message.dashboard_confirmation?.id === draftId
          ? {
              ...message,
              dashboard_confirmation: {
                ...message.dashboard_confirmation,
                status: 'expired',
              },
            }
          : message))
      }
      throw new Error(result.detail || `Could not ${action} this dashboard draft.`)
    }
    setMessages(current => current.map(message => message.dashboard_confirmation?.id === draftId
      ? { ...message, dashboard_confirmation: result as DashboardConfirmation }
      : message))
  }

  async function editMessage(message: Message) {
    const content = window.prompt('Edit message', message.content)?.trim()
    if (!content) return
    await api(`/messages/${message.id}`, token, { method: 'PATCH', body: JSON.stringify({ content }) })
    await send(content)
  }
  async function deleteMessage(message: Message) {
    await api(`/messages/${message.id}`, token, { method: 'DELETE' })
    setMessages(v => v.filter(m => m.id !== message.id))
    setDocumentAssets(current => current.filter(asset => asset.message_id !== message.id))
  }
  async function saveSettings() {
    try {
      const res = await api('/settings', token, { method: 'PATCH', body: JSON.stringify(settings) })
      if (!res.ok) {
        setSettingsError(`Could not save settings (HTTP ${res.status}).`)
        return false
      }
      const savedSettings = await res.json()
      setSettings(savedSettings)
      document.documentElement.dataset.theme = savedSettings.theme === 'dark' ? 'dark' : 'light'
      setSettingsError('')
      return true
    } catch (error) {
      setSettingsError(error instanceof Error ? error.message : 'Could not save settings.')
      return false
    }
  }
  async function connectDrizby() {
    setDrizbyBusy(true)
    setDrizbyConnectionError('')
    setDrizbyNotice('')
    try {
      const response = await api('/drizby/connect', token, { method: 'POST' })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not start Drizby authorization.')
      const authorizationUrl = new URL(result.authorization_url)
      if (!['http:', 'https:'].includes(authorizationUrl.protocol) || authorizationUrl.username || authorizationUrl.password) {
        throw new Error('Drizby returned an unsupported authorization URL.')
      }
      window.location.assign(authorizationUrl.toString())
    } catch (error) {
      setDrizbyConnectionError(error instanceof Error ? error.message : 'Could not start Drizby authorization.')
      setDrizbyBusy(false)
    }
  }
  async function disconnectDrizby() {
    setDrizbyBusy(true)
    setDrizbyConnectionError('')
    setDrizbyNotice('')
    try {
      const response = await api('/drizby/connection', token, { method: 'DELETE' })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not disconnect Drizby.')
      setDrizbyStatus({ connected: false, connected_at: null, can_write_dashboards: false })
      setDrizbyNotice(
        result.revoked
          ? 'Drizby has been disconnected from this Vesper account.'
          : 'Disconnected from Vesper. Drizby could not revoke the token; it will remain active until it expires.',
      )
    } catch (error) {
      setDrizbyConnectionError(error instanceof Error ? error.message : 'Could not disconnect Drizby.')
    } finally {
      setDrizbyBusy(false)
    }
  }
  async function applyModelSelection(model: string) {
    const option = modelCatalog.models.find(item => item.id === model)
    if (!option) throw new Error('That model is unavailable')
    if (activeId) {
      const res = await api(`/conversations/${activeId}/model`, token, { method: 'PATCH', body: JSON.stringify({ model }) })
      const result = await res.json()
      if (!res.ok) throw new Error(result.detail || 'Could not change the conversation model')
      setConversations(current => current.map(conversation => conversation.id === activeId ? result : conversation))
    } else {
      const res = await api('/settings', token, { method: 'PATCH', body: JSON.stringify({ preferred_model: model }) })
      const result = await res.json()
      if (!res.ok) throw new Error(result.detail || 'Could not change the default model')
      setSettings(result)
    }
    setSettings(current => ({ ...current, preferred_model: model }))
    setModelMenuOpen(false)
    setUnlockPanelOpen(false)
  }
  async function reloadModelCatalog() {
    setModelCatalogLoading(true)
    setModelError('')
    try {
      setModelCatalog(await fetchModelCatalog(token))
    } catch {
      setModelError('Could not load available models. Please try again.')
    } finally {
      setModelCatalogLoading(false)
    }
  }
  async function selectModel(model: string) {
    const option = modelCatalog.models.find(item => item.id === model)
    if (!option) {
      setModelError('That model is unavailable')
      return
    }
    if (option.tier === 'premium' && !modelCatalog.premium_enabled) {
      openPremiumUnlock(option.id)
      return
    }
    setModelBusy(true)
    setModelError('')
    try {
      await applyModelSelection(model)
    } catch (error) {
      setModelError(error instanceof Error ? error.message : 'Could not change the model')
    } finally {
      setModelBusy(false)
    }
  }
  async function unlockPremium(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setUnlockBusy(true)
    setUnlockError('')
    try {
      const res = await api('/premium/unlock', token, { method: 'POST', body: JSON.stringify({ code: unlockCode }) })
      const result = await res.json()
      if (!res.ok) throw new Error(result.detail || 'Could not unlock premium access')
      setModelCatalog(current => ({ ...current, premium_enabled: true }))
      await applyModelSelection(unlockModelId)
      setUnlockCode('')
    } catch (error) {
      setUnlockError(error instanceof Error ? error.message : 'Could not unlock premium access')
    } finally {
      setUnlockBusy(false)
    }
  }
  function logout() {
    resetTerminalView()
    setDrizbyOpen(false)
    setDrizbyError('')
    setUseSavedCredentials(false)
    setBrowserMode(false)
    pendingImages.forEach(image => URL.revokeObjectURL(image.previewUrl))
    setPendingImages([])
    setPendingDocuments([])
    setAttachmentError('')
    setActiveId(null)
    setPythonExecutions([])
    setBrowserActions([])
    setDocumentAssets([])
    setDocumentActivity('')
    setPythonConnected(false)
    setInternetAccessEnabled(false)
    setInternetAccessBusy(false)
    sessionStorage.removeItem('vesper-token')
    sessionStorage.removeItem('vesper-user')
    setToken('')
    setUser(null)
  }

  if (!token || !user) return <AuthScreen onAuth={handleAuth} />
  const timeline = buildChatTimeline(messages, pythonExecutions, browserActions, documentAssets)
  let latestDrizbyRequestIndex = -1
  messages.forEach((message, index) => {
    if (message.role === 'user' && message.content.startsWith('Use Drizby to create an analytical dashboard for this conversation.')) {
      latestDrizbyRequestIndex = index
    }
  })
  const latestDrizbySummary = latestDrizbyRequestIndex < 0
    ? ''
    : messages.slice(latestDrizbyRequestIndex + 1).find(message => message.role === 'assistant')?.content || ''
  const groups = groupConversations(conversations)
  const active = conversations.find(c => c.id === activeId)
  const isConversationOwner = active?.user_id === user.id
  const canManageActiveConversation = activeId === null || isConversationOwner
  const selectedModel = active?.model || settings.preferred_model
  const selectedModelOption = modelCatalog.models.find(model => model.id === selectedModel)
  const unlockModelOption = modelCatalog.models.find(model => model.id === unlockModelId)
  const imageInputSupported = Boolean(selectedModelOption?.supports_images)
  const filtered = search ? conversations.filter(c => c.title.toLowerCase().includes(search.toLowerCase())) : null

  return (
    <div className={`app-shell ${sidebarOpen ? '' : 'sidebar-collapsed'}`}>
      <aside className="sidebar">
        <div className="sidebar-top"><button className="collapse-button" onClick={() => setSidebarOpen(v => !v)} title="Collapse sidebar"><ChevronLeft size={17} /></button><div className="brand"><VesperLogo className="sidebar-logo" chat /><span>Vesper</span></div></div>
        <button className="new-chat" onClick={newChat}><Plus size={17} /><span>New chat</span></button>
        <div className="search-box"><Search size={15} /><input aria-label="Search conversations" placeholder="Search" value={search} onChange={e => setSearch(e.target.value)} /></div>
        <nav className="conversation-list">
          {filtered ? filtered.map(c => <div className={`conversation-row ${activeId === c.id ? 'active' : ''}`} key={c.id}><button onClick={() => openConversation(c.id)}><MessageSquare size={14} /><span>{c.title}{c.user_id === user.id ? '' : ' · Shared'}</span></button>{c.user_id === user.id && <button className="row-menu" onClick={() => renameConversation(c)} title="Rename"><Edit3 size={13} /></button>}</div>) :
            Object.entries(groups).filter(([, items]) => items.length).map(([label, items]) => <section key={label}><h3>{label}</h3>{items.map(c => <div className={`conversation-row ${activeId === c.id ? 'active' : ''}`} key={c.id}><button onClick={() => openConversation(c.id)}><span>{c.title}{c.user_id === user.id ? '' : ' · Shared'}</span></button>{c.user_id === user.id && <div className="row-actions"><button onClick={() => renameConversation(c)} title="Rename"><Edit3 size={13} /></button><button onClick={() => deleteConversation(c.id)} title="Delete"><Trash2 size={13} /></button></div>}</div>)}</section>)}
        </nav>
        <div className="sidebar-footer"><button onClick={() => setSettingsOpen(true)}><Settings size={16} /><span>Settings</span></button>{user.is_developer && <button className="developer-nav-button" onClick={() => setDeveloperOpen(true)}><ShieldCheck size={16} /><span>Developer</span></button>}<button className="profile" onClick={logout}><div className="avatar">{user.username.slice(0, 1).toUpperCase()}</div><div><strong>{user.username}</strong><small>{user.email}</small></div><UserRound size={15} /></button><button className="logout-button" onClick={logout}><LogOut size={16} /><span>Log out</span></button></div>
      </aside>
      <main className="chat-shell">
        <header className="chat-header"><button className="mobile-menu" onClick={() => setSidebarOpen(v => !v)}><Menu size={19} /></button><div><h2>{active?.title || 'New conversation'}</h2><span className="model-indicator"><i className={selectedModelOption?.tier === 'premium' ? 'premium' : ''} /> {selectedModelOption?.name || 'Inkling 2 Mini'}{active && !isConversationOwner ? ' · Shared' : ''}</span></div><button className="header-more" title="Conversation options"><MoreHorizontal size={18} /></button></header>
        <section className="chat-scroll" onScroll={event => {
          const { scrollHeight, scrollTop, clientHeight } = event.currentTarget
          shouldAutoScrollRef.current = scrollHeight - scrollTop - clientHeight <= 100
        }}>
          {timeline.length === 0
            ? <div className="welcome"><VesperLogo className="welcome-logo" chat /><h1>Intelligence at your fingertips.</h1><p>Explore ideas, solve problems, write code, and think deeper.</p><div className="prompt-grid">{[['Design a system','Sketch a clear architecture for a small collaborative workspace'],['Review my code','Help me find edge cases and improve maintainability'],['Explain a concept','Explain an advanced topic with practical examples'],['Write something','Draft a concise technical document or thoughtful email']].map(([title,prompt]) => <button key={title} onClick={() => send(prompt)}><strong>{title}</strong><span>{prompt}</span></button>)}</div></div>
            : <div className="message-list">
              {timeline.map(entry => entry.type === 'message'
                ? <MessageView key={`${entry.message.role}-${entry.message.id}`} message={entry.message} canManage={isConversationOwner} onCopy={() => navigator.clipboard.writeText(entry.message.content)} onEdit={() => editMessage(entry.message)} onDelete={() => deleteMessage(entry.message)} onDashboardAction={handleDashboardAction} />
                : entry.type === 'execution'
                  ? <div className="python-execution-list" key={`python-${entry.execution.id}`}><PythonExecutionCell execution={entry.execution} /></div>
                  : entry.type === 'browser'
                    ? <div className="python-execution-list" key={`browser-${entry.action.id}`}><BrowserActionCell action={entry.action} onDownload={(path, filename) => void downloadBrowserFile(path, filename)} canDownload={isConversationOwner} /></div>
                    : <div className="python-execution-list" key={`document-${entry.asset.id}`}><DocumentArtifactCell asset={entry.asset} onDownload={downloadDocument} token={token} /></div>)}
              <div ref={bottomRef} />
            </div>}
        </section>
        <div className="composer-wrap">
          {pythonPanelOpen && (
            <section className="python-panel" aria-label="Python and Linux workspace">
              <div className="python-panel-heading">
                <div><strong>Python workspace</strong><small>{pythonConnected ? `Connected · internet access ${internetAccessEnabled ? 'enabled' : 'disabled'}` : 'Connecting to isolated workspace…'}</small></div>
                <button type="button" aria-label="Close Python panel" onClick={() => setPythonPanelOpen(false)}><X size={16} /></button>
              </div>
              <div className="python-panel-tabs" role="tablist" aria-label="Workspace view">
                <button type="button" role="tab" aria-selected={pythonPanelView === 'python'} className={pythonPanelView === 'python' ? 'active' : ''} onClick={() => setPythonPanelView('python')}>Python</button>
                <button type="button" role="tab" aria-selected={pythonPanelView === 'terminal'} className={pythonPanelView === 'terminal' ? 'active' : ''} onClick={() => setPythonPanelView('terminal')}>Terminal</button>
              </div>
              {pythonPanelView === 'python'
                ? <div className="python-panel-tools">
                  {isConversationOwner && <>
                    <button type="button" onClick={() => sendPythonAction('interrupt')} disabled={!pythonConnected}><Square size={13} />Interrupt</button>
                    <button type="button" onClick={() => sendPythonAction('restart')} disabled={!pythonConnected}><RotateCcw size={13} />Restart</button>
                    <button type="button" onClick={() => { if (window.confirm('Remove this kernel session and its uploaded files?')) sendPythonAction('cleanup') }} disabled={!pythonConnected}><Trash2 size={13} />Delete session</button>
                    <button type="button" title="Upload CSV or Excel files up to 128 MB each (128 MB total per conversation)" onClick={() => pythonFileInputRef.current?.click()} disabled={!activeId || pythonFileBusy}><Upload size={13} />{pythonFileBusy ? 'Uploading…' : 'Upload data'}</button>
                  </>}
                  <button type="button" onClick={() => void exportPythonNotebook()} disabled={!activeId}><Download size={13} />Export notebook</button>
                </div>
                : <div className="linux-terminal">
                  <div className="linux-terminal-history" role="log" aria-live="polite">
                    {terminalEntries.length === 0 && <p className="linux-terminal-empty">Commands run in the isolated Python container. Internet access is {internetAccessEnabled ? 'enabled' : 'disabled'}.</p>}
                    {terminalEntries.map(entry => (
                      <div className="linux-terminal-entry" key={entry.id}>
                        <code>{entry.cwd} $ {entry.command}</code>
                        {entry.stdout && <pre>{entry.stdout}</pre>}
                        {entry.stderr && <pre className="is-stderr">{entry.stderr}</pre>}
                        {entry.running
                          ? <small>Running…</small>
                          : <small>{entry.timed_out ? 'Stopped at the 30 second limit' : `Exit code ${entry.exit_code ?? 0}`}{entry.truncated ? ' · output truncated at 64 KB' : ''}</small>}
                      </div>
                    ))}
                  </div>
                  {isConversationOwner
                    ? <>
                    <label className="linux-terminal-network-toggle">
                      <span><strong>Internet access</strong><small>Allow this workspace to reach the internet. This also applies to Python code.</small></span>
                      <input
                        type="checkbox"
                        checked={internetAccessEnabled}
                        onChange={event => setInternetAccess(event.currentTarget.checked)}
                        disabled={!pythonConnected || internetAccessBusy}
                        aria-label="Enable internet access for the Python workspace"
                      />
                    </label>
                    <form className="linux-terminal-form" onSubmit={sendTerminalCommand}>
                      <label htmlFor="linux-terminal-input">{terminalCwd} $</label>
                      <input id="linux-terminal-input" value={terminalInput} onChange={event => setTerminalInput(event.target.value)} placeholder={pythonConnected ? 'Enter a command' : 'Connecting…'} disabled={!pythonConnected || terminalBusy} autoComplete="off" />
                      <button type="submit" aria-label="Run terminal command" disabled={!pythonConnected || terminalBusy || !terminalInput.trim()}>{terminalBusy ? 'Running…' : <Send size={14} />}</button>
                    </form>
                    <form className="linux-terminal-download" onSubmit={event => void downloadWorkspaceFile(event)}>
                      <label htmlFor="workspace-download-path">Download file</label>
                      <input id="workspace-download-path" value={workspaceDownloadPath} onChange={event => setWorkspaceDownloadPath(event.target.value)} placeholder="relative/path or /workspace/file" disabled={!pythonConnected || workspaceDownloadBusy} />
                      <button type="submit" disabled={!pythonConnected || workspaceDownloadBusy || !workspaceDownloadPath.trim()}><Download size={13} />{workspaceDownloadBusy ? 'Preparing…' : 'Download'}</button>
                    </form>
                    </>
                    : <p className="python-panel-notice">Only the conversation owner can run terminal commands.</p>}
                  <p className="linux-terminal-note">30-second limit · 64 KB output · browser downloads are shared from /uploads · files are shared with Python and R · download up to 128 MB from /workspace, /uploads, or /tmp · no interactive TTY</p>
                </div>}
              {pythonError && <p className="python-panel-error" role="status">{pythonError}</p>}
              {pythonNotice && <p className="python-panel-notice" role="status">{pythonNotice}</p>}
              {isConversationOwner && <input ref={pythonFileInputRef} className="file-input-hidden" type="file" accept=".csv,.xls,.xlsx" onChange={event => void uploadPythonFile(event)} />}
            </section>
          )}
          {!!pendingImages.length && (
            <div className="pending-images" aria-label={`${pendingImages.length} attached images`}>
              {pendingImages.map(image => (
                <div className="pending-image" key={image.id}>
                  <ZoomableImage src={image.previewUrl} alt={image.file.name} />
                  <span title={image.file.name}>{image.file.name}</span>
                  <button type="button" aria-label={`Remove ${image.file.name}`} disabled={streaming} onClick={() => removePendingImage(image.id)}><X size={14} /></button>
                </div>
              ))}
            </div>
          )}
          {!!pendingDocuments.length && (
            <div className="pending-documents" aria-label={`${pendingDocuments.length} attached documents`}>
              {pendingDocuments.map(item => (
                <div className="pending-document" key={item.id}>
                  <FileText size={17} />
                  <span title={item.file.name}>{item.file.name}</span>
                  <small>{Math.max(1, Math.round(item.file.size / 1024))} KB</small>
                  <button type="button" aria-label={`Remove ${item.file.name}`} disabled={streaming} onClick={() => removePendingDocument(item.id)}><X size={14} /></button>
                </div>
              ))}
            </div>
          )}
          {documentActivity && <p className="document-activity" role="status">{documentActivity}</p>}
          {attachmentError && <p className="attachment-error" role="alert">{attachmentError}</p>}
          <div className="composer">
          <textarea aria-label="Message Vesper" value={input} placeholder={browserMode ? 'Ask Vesper to browse a website…' : 'Message Vesper'} rows={1} onChange={e => { setInput(e.target.value); e.target.style.height='auto'; e.target.style.height=`${Math.min(e.target.scrollHeight,180)}px` }} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} />
          <div className="composer-tools">
            <div className="composer-tool-group">
              <div className="model-picker" ref={modelPickerRef}>
                <button type="button" className={`model-picker-trigger ${selectedModelOption?.tier === 'premium' ? 'is-premium' : ''}`} disabled={!canManageActiveConversation} title={canManageActiveConversation ? 'Choose a model' : 'Only the conversation owner can change the model'} onClick={() => { setModelMenuOpen(open => !open); setModelError('') }} aria-haspopup="dialog" aria-expanded={modelMenuOpen && canManageActiveConversation}>
                  {selectedModelOption?.tier === 'premium' ? <Crown size={15} /> : <Sparkles size={15} />}
                  <span>{selectedModelOption?.name || 'Inkling 2 Mini'}</span>
                  {selectedModelOption?.tier === 'premium' && <span className="premium-badge">PREMIUM</span>}
                  {canManageActiveConversation && <ChevronDown size={14} />}
                </button>
                {modelMenuOpen && canManageActiveConversation && <div className="model-menu" role="dialog" aria-label="Choose a model">
                  <div className="model-menu-heading"><span>Choose a model</span><button type="button" aria-label="Close model menu" onClick={() => setModelMenuOpen(false)}><X size={15} /></button></div>
                  {modelCatalog.models.map(option => {
                    const locked = option.tier === 'premium' && !modelCatalog.premium_enabled
                    return <button type="button" key={option.id} className={`model-option ${option.tier === 'premium' ? 'is-premium' : ''} ${locked ? 'is-locked' : ''}`} aria-pressed={selectedModel === option.id} disabled={modelBusy} onClick={() => {
                      if (locked) openPremiumUnlock(option.id)
                      else void selectModel(option.id)
                    }}>
                      <span className="model-option-icon">{locked ? <LockKeyhole size={16} /> : option.tier === 'premium' ? <Crown size={16} /> : <Sparkles size={16} />}</span>
                      <span className="model-option-copy"><strong>{option.name}{option.tier === 'premium' && <span className="premium-badge">PREMIUM</span>}</strong><small>{option.description}</small></span>
                      {locked ? <span className="model-lock-label">Unlock</span> : selectedModel === option.id && <span className="model-selected-label">Selected</span>}
                    </button>
                  })}
                  {(modelCatalogLoading || !modelError) && modelCatalog.models.length === 0 && <p className="model-catalog-status" role="status">Loading available models…</p>}
                  {!modelCatalogLoading && modelCatalog.models.length === 0 && (
                    <div className="model-catalog-status">
                      <p role="status">{modelError || 'No models are available right now.'}</p>
                      <button type="button" onClick={() => void reloadModelCatalog()}>Retry</button>
                    </div>
                  )}
                  {unlockPanelOpen && <form className="premium-unlock-form" onSubmit={unlockPremium}>
                    <strong>Unlock {unlockModelOption?.name || 'premium model'}</strong>
                    <p>{modelCatalog.premium_configured ? 'Enter your access code to enable premium models.' : 'Premium access is not configured on this server.'}</p>
                    {modelCatalog.premium_configured && <><label htmlFor="premium-access-code">Access code</label><input id="premium-access-code" type="password" autoComplete="off" value={unlockCode} onChange={event => setUnlockCode(event.target.value)} disabled={unlockBusy} /><button type="submit" disabled={unlockBusy || !unlockCode.trim()}>{unlockBusy ? 'Unlocking…' : 'Unlock premium'}</button></>}
                    {unlockError && <span role="alert">{unlockError}</span>}
                  </form>}
                  {modelError && modelCatalog.models.length > 0 && <p className="model-picker-error" role="alert">{modelError}</p>}
                </div>}
              </div>
              <div className="attachment-picker" ref={attachmentPickerRef}>
                <button
                  type="button"
                  className="attach-button"
                  title="Add attachments"
                  aria-label="Add attachments"
                  aria-haspopup="dialog"
                  aria-expanded={attachmentMenuOpen}
                  onClick={() => setAttachmentMenuOpen(open => !open)}
                >
                  <Paperclip size={17} />
                </button>
                {attachmentMenuOpen && (
                  <div className="attachment-menu" role="dialog" aria-label="Add to your message">
                    <strong>Add to your message</strong>
                    <button type="button" disabled={!imageInputSupported} onClick={() => imageInputRef.current?.click()}>
                      <ImageIcon size={17} /><span><b>Image</b><small>{imageInputSupported ? 'Inkling 2 Mini & Step 5 Preview · JPG, PNG, WEBP, GIF' : 'Select an image-capable model'}</small></span>
                    </button>
                    <button type="button" onClick={() => textInputRef.current?.click()}>
                      <FileText size={17} /><span><b>Text or code</b><small>Attach as message text</small></span>
                    </button>
                    <div className="attachment-menu-divider" />
                    <button type="button" disabled={!canManageActiveConversation || streaming || documentFileBusy} onClick={() => documentInputRef.current?.click()}>
                      <FileText size={17} /><span><b>Files & maps</b><small>{canManageActiveConversation ? 'Office, PDF, GeoJSON, GeoPackage, Shapefile ZIP, CSV, GeoTIFF · up to 20 MB each' : 'Only the conversation owner can upload'}</small></span>
                    </button>
                    <button type="button" disabled><Mic size={17} /><span><b>Audio</b><small>Coming soon</small></span></button>
                    <button type="button" disabled><Video size={17} /><span><b>Video</b><small>Coming soon</small></span></button>
                  </div>
                )}
              </div>
              <button type="button" className={`attach-button python-toggle ${pythonPanelOpen ? 'active' : ''}`} onClick={() => void togglePythonPanel()} title="Python and R session controls" aria-label="Python and R session controls" aria-expanded={pythonPanelOpen}><Code2 size={17} /></button>
              <button type="button" className={`attach-button drizby-toggle ${drizbyOpen ? 'active' : ''}`} onClick={() => { setDrizbyError(''); setDrizbyOpen(true) }} title="Open Drizby analytics dashboard" aria-label="Open Drizby analytics dashboard" aria-expanded={drizbyOpen}><BarChart3 size={16} /><span>Drizby</span></button>
              <a className="attach-button drizby-bi-toggle" href={DRIZBY_BI_URL} target="_blank" rel="noopener noreferrer" title="Open the full Drizby BI app" aria-label="Open the full Drizby BI app"><Database size={16} /><span>Drizby BI</span></a>
              <button type="button" className={`attach-button browser-toggle ${browserMode ? 'active' : ''}`} onClick={() => setBrowserMode(mode => !mode)} title="Use the browser for the next message" aria-label="Use browser for the next message" aria-pressed={browserMode} disabled={streaming}><Globe2 size={16} /><span className="browser-toggle-label">Browser</span></button>
              <label className={`saved-credential-toggle ${useSavedCredentials ? 'active' : ''}`} title="Allow saved credentials for an explicitly requested login in this message">
                <input type="checkbox" checked={useSavedCredentials} onChange={event => setUseSavedCredentials(event.target.checked)} disabled={streaming} />
                <LockKeyhole size={14} /><span>Saved login</span>
              </label>
              <input ref={imageInputRef} className="file-input-hidden" type="file" accept="image/jpeg,image/png,image/webp,image/gif" multiple onChange={handleImageSelection} />
              <input ref={textInputRef} className="file-input-hidden" type="file" accept=".txt,.md,.py,.js,.ts,.tsx,.json,.csv" onChange={handleTextSelection} />
              <input ref={documentInputRef} className="file-input-hidden" type="file" accept=".docx,.xlsx,.pptx,.pdf,.geojson,.gpkg,.zip,.csv,.tif,.tiff" multiple onChange={handleDocumentSelection} />
            </div>
            {streaming ? <button className="send-button stop" onClick={() => abortRef.current?.abort()} title="Stop generation"><Square size={15} fill="currentColor" /></button> : <button className="send-button" onClick={() => send()} disabled={!input.trim() && !pendingImages.length && !pendingDocuments.length} title="Send message"><Send size={16} /></button>}
          </div>
          </div>
        </div>
      </main>
      {drizbyOpen && <DrizbyDashboard
        executions={pythonExecutions}
        conversationTitle={active?.title || 'New conversation'}
        summary={latestDrizbySummary}
        error={drizbyError}
        canGenerate={canManageActiveConversation}
        generating={streaming}
        onClose={() => setDrizbyOpen(false)}
        onCreateAnalysis={prompt => void send(`Use Drizby to create an analytical dashboard for this conversation. The analysis request is: ${prompt}\n\nUse the persistent Python tool to inspect files available under /uploads and any data already loaded in the kernel. Produce a useful analysis with concise written findings and an interactive Plotly chart when the data supports one. Do not invent data or assume files exist. If no analyzable dataset is available, explain that and ask me to upload a CSV or Excel file using Drizby's upload control.`, true)}
        onUploadData={() => {
          setDrizbyOpen(false)
          setPythonPanelView('python')
          if (!activeId) void togglePythonPanel()
          else setPythonPanelOpen(true)
        }}
      />}
      {settingsOpen && (
        <div className="modal-backdrop" onMouseDown={() => setSettingsOpen(false)}>
          <section className="settings-modal" onMouseDown={e => e.stopPropagation()}>
            <div className="modal-header">
              <div><h2>Settings</h2><p>Personalize appearance and inference behavior.</p></div>
              <button onClick={() => setSettingsOpen(false)}><X size={18} /></button>
            </div>
            <p className="model-settings-note">Choose your model from the message composer.</p>
            <label>Appearance<select value={settings.theme} onChange={e => setSettings(v => ({ ...v, theme: e.target.value }))}><option value="light">Light</option><option value="dark">Dark</option></select></label>
            <label>Temperature <span>{settings.temperature}</span><input type="range" min="0" max="2" step="0.1" value={settings.temperature} onChange={e => setSettings(v => ({ ...v, temperature: Number(e.target.value) }))} /></label>
            <label>Top P <span>{settings.top_p}</span><input type="range" min="0" max="1" step="0.05" value={settings.top_p} onChange={e => setSettings(v => ({ ...v, top_p: Number(e.target.value) }))} /></label>
            <label>Maximum tokens<input type="number" min="1" max="16384" value={settings.max_tokens} onChange={e => setSettings(v => ({ ...v, max_tokens: Number(e.target.value) }))} /></label>
            <label>Reasoning effort<select value={settings.reasoning_effort} onChange={e => setSettings(v => ({ ...v, reasoning_effort: e.target.value }))}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
            <BrowserAccessSettings
              token={token}
              localOrigins={settings.local_browser_origins}
              onLocalOriginsChange={local_browser_origins => setSettings(current => ({ ...current, local_browser_origins }))}
            />
            <section className="drizby-access-settings">
              <h3>Drizby BI connection</h3>
              <p>
                Connect Vesper to your standalone Drizby instance to use its analytics tools.
                Dashboard saves require the separate Drizby write authorization. Auto-save applies
                only to your account and only when you enable the option below.
              </p>
              <div className="drizby-connection-row">
                <span className={drizbyStatus?.connected ? 'drizby-connected' : ''}>
                  {drizbyStatus === null
                    ? 'Checking connection…'
                    : drizbyStatus.connected
                      ? drizbyStatus.can_write_dashboards ? 'Connected · dashboard writes authorized' : 'Connected · read only'
                      : 'Not connected'}
                </span>
                {drizbyStatus?.connected ? (
                  <button type="button" className="drizby-secondary-button" disabled={drizbyBusy} onClick={() => void disconnectDrizby()}>
                    {drizbyBusy ? 'Disconnecting…' : 'Disconnect'}
                  </button>
                ) : (
                  <button type="button" className="drizby-connect-button" disabled={drizbyBusy || drizbyStatus === null} onClick={() => void connectDrizby()}>
                    {drizbyBusy ? 'Connecting…' : 'Connect Drizby'}
                  </button>
                )}
              </div>
              {drizbyStatus?.connected && !drizbyStatus.can_write_dashboards && (
                <button type="button" className="drizby-connect-button" disabled={drizbyBusy} onClick={() => void connectDrizby()}>
                  {drizbyBusy ? 'Connecting…' : 'Enable dashboard writes'}
                </button>
              )}
              <label className="drizby-auto-approve-toggle">
                <input
                  type="checkbox"
                  checked={settings.drizby_auto_approve_dashboards}
                  onChange={event => setSettings(current => ({
                    ...current,
                    drizby_auto_approve_dashboards: event.target.checked,
                  }))}
                />
                <span>
                  <strong>Automatically save Drizby dashboards</strong>
                  <small>When enabled, your requested dashboards are saved immediately without an approval click.</small>
                </span>
              </label>
              {drizbyConnectionError && <p className="drizby-connection-error" role="alert">{drizbyConnectionError}</p>}
              {drizbyNotice && <p className="drizby-connection-notice" role="status">{drizbyNotice}</p>}
            </section>
            {settingsError && <p className="settings-error" role="alert">{settingsError}</p>}
            <button className="primary-button" onClick={async () => { if (await saveSettings()) setSettingsOpen(false) }}>Save settings</button>
          </section>
        </div>
      )}
      {developerOpen && user.is_developer && <DeveloperModels token={token} onClose={() => setDeveloperOpen(false)} onModelsChanged={reloadModelCatalog} />}
    </div>
  )
}

export default App
