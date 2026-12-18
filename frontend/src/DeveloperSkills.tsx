import { useEffect, useState, type FormEvent } from 'react'
import { Check, Edit3, Plus, Trash2 } from 'lucide-react'

type SharedSkill = {
  id: number
  name: string
  description: string
  content: string
  enabled: boolean
  updated_at: string
}

type SkillDraft = Pick<SharedSkill, 'name' | 'description' | 'content' | 'enabled'>

const EMPTY_DRAFT: SkillDraft = { name: '', description: '', content: '', enabled: true }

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

export default function DeveloperSkills({ token }: { token: string }) {
  const [skills, setSkills] = useState<SharedSkill[]>([])
  const [draft, setDraft] = useState<SkillDraft>(EMPTY_DRAFT)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function loadSkills() {
    const response = await request('/developer/skills', token)
    const result = await response.json()
    if (!response.ok) throw new Error(result.detail || 'Could not load shared skills')
    setSkills(result)
  }

  useEffect(() => {
    let active = true
    request('/developer/skills', token)
      .then(async response => {
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || 'Could not load shared skills')
        if (active) setSkills(result)
      })
      .catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load shared skills')
      })
    return () => { active = false }
  }, [token])

  function resetForm() {
    setDraft(EMPTY_DRAFT)
    setEditingId(null)
    setError('')
  }

  function editSkill(skill: SharedSkill) {
    setDraft({
      name: skill.name,
      description: skill.description,
      content: skill.content,
      enabled: skill.enabled,
    })
    setEditingId(skill.id)
    setError('')
    setNotice('')
  }

  async function saveSkill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await request(
        editingId === null ? '/developer/skills' : `/developer/skills/${editingId}`,
        token,
        {
          method: editingId === null ? 'POST' : 'PATCH',
          body: JSON.stringify(draft),
        },
      )
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not save this skill')
      await loadSkills()
      resetForm()
      setNotice(editingId === null ? 'Shared skill added.' : 'Shared skill updated.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save this skill')
    } finally {
      setBusy(false)
    }
  }

  async function toggleSkill(skill: SharedSkill) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await request(`/developer/skills/${skill.id}`, token, {
        method: 'PATCH',
        body: JSON.stringify({ enabled: !skill.enabled }),
      })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not update this skill')
      await loadSkills()
      setNotice(result.enabled ? 'Skill shared with all models.' : 'Skill disabled for all models.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not update this skill')
    } finally {
      setBusy(false)
    }
  }

  async function deleteSkill(skill: SharedSkill) {
    if (!window.confirm(`Delete the shared skill “${skill.name}”?`)) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await request(`/developer/skills/${skill.id}`, token, { method: 'DELETE' })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Could not delete this skill')
      if (editingId === skill.id) resetForm()
      await loadSkills()
      setNotice('Shared skill deleted.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete this skill')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="developer-skills">
      <form className="developer-model-form developer-skill-form" onSubmit={event => void saveSkill(event)}>
        <p className="developer-model-security-note">
          Add reusable Markdown instructions. Enabled skills are shared with every model and loaded only when relevant.
        </p>
        <label>Skill name
          <input required maxLength={120} value={draft.name} onChange={event => setDraft(current => ({ ...current, name: event.target.value }))} />
        </label>
        <label>What is this skill for?
          <input maxLength={400} value={draft.description} onChange={event => setDraft(current => ({ ...current, description: event.target.value }))} />
        </label>
        <label>Instructions (Markdown)
          <textarea required maxLength={40000} rows={10} value={draft.content} onChange={event => setDraft(current => ({ ...current, content: event.target.value }))} placeholder={'# Workflow\n\nDescribe when this skill applies and the steps the assistant should follow.'} />
          <small>{draft.content.length.toLocaleString()} / 40,000 characters</small>
        </label>
        <label className="developer-checkbox">
          <input type="checkbox" checked={draft.enabled} onChange={event => setDraft(current => ({ ...current, enabled: event.target.checked }))} />
          Share with all AI models
        </label>
        <div className="developer-form-actions">
          {editingId !== null && <button type="button" onClick={resetForm} disabled={busy}>Cancel edit</button>}
          <button type="submit" className="primary-button" disabled={busy}>
            {editingId === null ? <Plus size={15} /> : <Check size={15} />}
            {busy ? 'Saving…' : editingId === null ? 'Add shared skill' : 'Save skill'}
          </button>
        </div>
      </form>

      {error && <p className="developer-error" role="alert">{error}</p>}
      {notice && <p className="developer-notice" role="status">{notice}</p>}

      <div className="developer-model-list">
        <h3>Shared skills</h3>
        {skills.length === 0
          ? <p className="developer-empty">No shared skills yet. Add one above.</p>
          : skills.map(skill => (
            <article className="developer-model-row developer-skill-row" key={skill.id}>
              <div>
                <strong>{skill.name}</strong>
                <small>{skill.enabled ? 'Enabled for all models' : 'Disabled'} · {skill.description || 'No description'}</small>
                <details>
                  <summary>Preview instructions</summary>
                  <pre>{skill.content}</pre>
                </details>
              </div>
              <div className="developer-model-actions">
                <button type="button" title={`Edit ${skill.name}`} disabled={busy} onClick={() => editSkill(skill)}><Edit3 size={15} /></button>
                <button type="button" title={`${skill.enabled ? 'Disable' : 'Enable'} ${skill.name}`} disabled={busy} onClick={() => void toggleSkill(skill)}>{skill.enabled ? 'On' : 'Off'}</button>
                <button type="button" title={`Delete ${skill.name}`} disabled={busy} onClick={() => void deleteSkill(skill)}><Trash2 size={15} /></button>
              </div>
            </article>
          ))}
      </div>
    </div>
  )
}
