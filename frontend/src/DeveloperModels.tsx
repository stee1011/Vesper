import { useEffect, useState, type FormEvent } from 'react'
import { BookOpen, Check, Edit3, Plus, Server, Trash2, X } from 'lucide-react'
import DeveloperSkills from './DeveloperSkills.tsx'

type RegisteredModel = {
  id: number
  model_id: string
  name: string
  description: string
  api_url: string
  has_api_key: boolean
  supports_images: boolean
  tier: 'standard' | 'premium'
}

type ModelDraft = {
  model_id: string
  name: string
  description: string
  api_url: string
  api_key: string
  supports_images: boolean
  tier: 'standard' | 'premium'
}

const EMPTY_DRAFT: ModelDraft = {
  model_id: '',
  name: '',
  description: '',
  api_url: '',
  api_key: '',
  supports_images: false,
  tier: 'premium',
}

function request(path: string, token: string, options: RequestInit = {}) {
  return fetch(`/api${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...options.headers,
    },
  })
}

export default function DeveloperModels({
  token,
  onClose,
  onModelsChanged,
}: {
  token: string
  onClose: () => void
  onModelsChanged: () => Promise<void>
}) {
  const [models, setModels] = useState<RegisteredModel[]>([])
  const [draft, setDraft] = useState<ModelDraft>(EMPTY_DRAFT)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [activeSection, setActiveSection] = useState<'models' | 'skills'>('models')

  async function loadModels() {
    const response = await request('/developer/models', token)
    const result = await response.json()
    if (!response.ok) throw new Error(result.detail || 'Could not load registered models')
    setModels(result)
  }

  useEffect(() => {
    let active = true
    request('/developer/models', token)
      .then(async response => {
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || 'Could not load registered models')
        if (active) setModels(result)
      })
      .catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load registered models')
      })
    return () => { active = false }
  }, [token])

  function resetForm() {
    setDraft(EMPTY_DRAFT)
    setEditingId(null)
    setError('')
  }

  function editModel(model: RegisteredModel) {
    setDraft({
      model_id: model.model_id,
      name: model.name,
      description: model.description,
      api_url: model.api_url,
      api_key: '',
      supports_images: model.supports_images,
      tier: model.tier,
    })
    setEditingId(model.id)
    setError('')
    setNotice('')
  }

  async function saveModel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const { api_key, ...fields } = draft
      const payload = editingId === null
        ? draft
        : { ...fields, ...(api_key.trim() ? { api_key } : {}) }
      const response = await request(
        editingId === null ? '/developer/models' : `/developer/models/${editingId}`,
        token,
        {
          method: editingId === null ? 'POST' : 'PATCH',
          body: JSON.stringify(payload),
        },
      )
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not save this model')
      await loadModels()
      await onModelsChanged()
      resetForm()
      setNotice(editingId === null ? 'Model registered.' : 'Model updated.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save this model')
    } finally {
      setBusy(false)
    }
  }

  async function deleteModel(model: RegisteredModel) {
    if (!window.confirm(`Delete ${model.name}?`)) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await request(`/developer/models/${model.id}`, token, { method: 'DELETE' })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not delete this model')
      if (editingId === model.id) resetForm()
      await loadModels()
      await onModelsChanged()
      setNotice('Model deleted.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete this model')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop developer-backdrop" onMouseDown={onClose}>
      <section
        className="developer-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="developer-title"
        onMouseDown={event => event.stopPropagation()}
      >
        <div className="modal-header">
          <div>
            <h2 id="developer-title">Developer options</h2>
            <p>Manage models and shared AI skills for Vesper.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close developer page"><X size={18} /></button>
        </div>

        <nav className="developer-tabs" aria-label="Developer options">
          <button type="button" aria-pressed={activeSection === 'models'} onClick={() => setActiveSection('models')}>
            <Server size={15} />Models
          </button>
          <button type="button" aria-pressed={activeSection === 'skills'} onClick={() => setActiveSection('skills')}>
            <BookOpen size={15} />Shared skills
          </button>
        </nav>

        {activeSection === 'models' && <>
        <form className="developer-model-form" onSubmit={event => void saveModel(event)}>
          <p className="developer-model-security-note">Provider keys are encrypted at rest and never shown after saving.</p>
          <div className="developer-form-grid">
            <label>Display name
              <input required maxLength={120} value={draft.name} onChange={event => setDraft(current => ({ ...current, name: event.target.value }))} />
            </label>
            <label>Model ID
              <input required maxLength={200} pattern="[A-Za-z0-9][A-Za-z0-9._/-]*" value={draft.model_id} readOnly={editingId !== null} onChange={event => setDraft(current => ({ ...current, model_id: event.target.value }))} />
            </label>
          </div>
          <label>Description
            <input maxLength={300} value={draft.description} onChange={event => setDraft(current => ({ ...current, description: event.target.value }))} />
          </label>
          <label>Chat completions API URL
            <input required type="url" maxLength={1000} placeholder="https://provider.example/v1/chat/completions" value={draft.api_url} onChange={event => setDraft(current => ({ ...current, api_url: event.target.value }))} />
          </label>
          <label>API key {editingId !== null && <small>(leave blank to keep the current key)</small>}
            <input required={editingId === null} type="password" autoComplete="new-password" maxLength={8192} value={draft.api_key} onChange={event => setDraft(current => ({ ...current, api_key: event.target.value }))} />
          </label>
          <div className="developer-form-grid developer-form-options">
            <label>Availability
              <select value={draft.tier} onChange={event => setDraft(current => ({ ...current, tier: event.target.value as ModelDraft['tier'] }))}>
                <option value="standard">Standard</option>
                <option value="premium">Premium</option>
              </select>
            </label>
            <label className="developer-checkbox">
              <input type="checkbox" checked={draft.supports_images} onChange={event => setDraft(current => ({ ...current, supports_images: event.target.checked }))} />
              Supports image input
            </label>
          </div>
          <div className="developer-form-actions">
            {editingId !== null && <button type="button" onClick={resetForm} disabled={busy}>Cancel edit</button>}
            <button type="submit" className="primary-button" disabled={busy}>
              {editingId === null ? <Plus size={15} /> : <Check size={15} />}
              {busy ? 'Saving…' : editingId === null ? 'Register model' : 'Save model'}
            </button>
          </div>
        </form>

        {error && <p className="developer-error" role="alert">{error}</p>}
        {notice && <p className="developer-notice" role="status">{notice}</p>}

        <div className="developer-model-list">
          <h3>Registered models</h3>
          {models.length === 0
            ? <p className="developer-empty">No custom models registered yet.</p>
            : models.map(model => (
              <article className="developer-model-row" key={model.id}>
                <div>
                  <strong>{model.name}</strong>
                  <code>{model.model_id}</code>
                  <small>{model.tier} · {model.supports_images ? 'vision enabled' : 'text only'} · {model.has_api_key ? 'key saved' : 'key missing'}</small>
                </div>
                <div className="developer-model-actions">
                  <button type="button" title={`Edit ${model.name}`} disabled={busy} onClick={() => editModel(model)}><Edit3 size={15} /></button>
                  <button type="button" title={`Delete ${model.name}`} disabled={busy} onClick={() => void deleteModel(model)}><Trash2 size={15} /></button>
                </div>
              </article>
            ))}
        </div>
        </>}
        {activeSection === 'skills' && <DeveloperSkills token={token} />}
      </section>
    </div>
  )
}
