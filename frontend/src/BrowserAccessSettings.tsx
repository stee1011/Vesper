import { useEffect, useState, type FormEvent } from 'react'
import { Trash2 } from 'lucide-react'

type BrowserCredential = {
  id: number
  origin: string
  label: string
  created_at: string
}

type Props = {
  token: string
  localOrigins: string[]
  onLocalOriginsChange: (origins: string[]) => void
}

async function request(path: string, token: string, options: RequestInit = {}) {
  return fetch(`/api${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  })
}

export default function BrowserAccessSettings({
  token,
  localOrigins,
  onLocalOriginsChange,
}: Props) {
  const [credentials, setCredentials] = useState<BrowserCredential[]>([])
  const [origin, setOrigin] = useState('')
  const [label, setLabel] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function loadCredentials() {
    const response = await request('/browser-credentials', token)
    if (!response.ok) throw new Error('Could not load saved browser credentials.')
    setCredentials(await response.json())
  }

  useEffect(() => {
    let active = true
    request('/browser-credentials', token)
      .then(async response => {
        if (!response.ok) throw new Error('Could not load saved browser credentials.')
        const values: BrowserCredential[] = await response.json()
        if (active) setCredentials(values)
      })
      .catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load saved credentials.')
      })
    return () => { active = false }
  }, [token])

  async function saveCredential(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const response = await request('/browser-credentials', token, {
        method: 'POST',
        body: JSON.stringify({ origin, label, username, password }),
      })
      if (!response.ok) {
        const result = await response.json().catch(() => null)
        throw new Error(result?.detail || 'Could not save this credential.')
      }
      setOrigin('')
      setLabel('')
      setUsername('')
      setPassword('')
      await loadCredentials()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save this credential.')
    } finally {
      setBusy(false)
    }
  }

  async function removeCredential(id: number) {
    setBusy(true)
    setError('')
    try {
      const response = await request(`/browser-credentials/${id}`, token, { method: 'DELETE' })
      if (!response.ok) throw new Error('Could not remove this credential.')
      setCredentials(current => current.filter(item => item.id !== id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not remove this credential.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="browser-access-settings" aria-labelledby="browser-access-heading">
      <h3 id="browser-access-heading">Browser access</h3>
      <p>Approve exact localhost sites here. Other private-network addresses remain blocked; the Python kernel stays offline.</p>
      <label className="browser-origin-field">
        Approved localhost origins
        <textarea
          rows={3}
          value={localOrigins.join('\n')}
          placeholder={'http://localhost:5000\nhttp://127.0.0.1:5173'}
          onChange={event => onLocalOriginsChange(
            event.target.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean),
          )}
        />
      </label>
      <p className="browser-settings-help">One origin per line. Save Settings to apply changes. Local origins use HTTP.</p>

      <h4>Saved site credentials</h4>
      <p>Encrypted at rest and hidden from the model. To use one, request a login and enable “Use saved login” for that message. Page text is redacted; screenshots and PDFs are disabled for that browser session.</p>
      <form className="browser-credential-form" onSubmit={event => void saveCredential(event)}>
        <label>Site origin<input required value={origin} onChange={event => setOrigin(event.target.value)} placeholder="http://localhost:5000" autoComplete="url" /></label>
        <label>Label<input required maxLength={120} value={label} onChange={event => setLabel(event.target.value)} placeholder="School portal" /></label>
        <label>Username or email<input required maxLength={512} value={username} onChange={event => setUsername(event.target.value)} autoComplete="username" /></label>
        <label>Password<input required type="password" maxLength={2048} value={password} onChange={event => setPassword(event.target.value)} autoComplete="new-password" /></label>
        <button className="primary-button" type="submit" disabled={busy}>Save credential</button>
      </form>

      {credentials.length > 0 && (
        <ul className="browser-credential-list">
          {credentials.map(credential => (
            <li key={credential.id}>
              <span><strong>{credential.label}</strong><small>{credential.origin}</small></span>
              <button type="button" aria-label={`Remove ${credential.label}`} title="Remove saved credential" disabled={busy} onClick={() => void removeCredential(credential.id)}>
                <Trash2 size={15} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="settings-error" role="alert">{error}</p>}
    </section>
  )
}
