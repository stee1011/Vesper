import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronLeft, Copy, Edit3, LogOut, Menu, MessageSquare, MoreHorizontal, Paperclip, Plus, Search, Send, Settings, Square, ThumbsDown, ThumbsUp, Trash2, UserRound, X } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import './App.css'
import './refinements.css'

const API = '/api'
type Conversation = { id: number; title: string; model: string; created_at: string; updated_at: string }
type Message = { id: number; role: 'user' | 'assistant'; content: string; reasoning_content: string; status: string; created_at: string }
type User = { id: number; username: string; email: string }
const authStory = 'Ideas often begin as fragments: a question, a stubborn problem, a note worth keeping. Vesper gives them room to become something clearer.'

function api(path: string, token: string, options: RequestInit = {}) {
  return fetch(`${API}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...options.headers },
  })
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

function AuthScreen({ onAuth }: { onAuth: (token: string, user: User) => void }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [typedStory, setTypedStory] = useState('')
  const backgroundVideo = useRef<HTMLVideoElement>(null)
  const [prefersReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  const [introFinished, setIntroFinished] = useState(prefersReducedMotion)

  useEffect(() => {
    if (prefersReducedMotion) {
      backgroundVideo.current?.pause()
      setTypedStory(authStory)
      return
    }

    let index = 0
    const timer = window.setInterval(() => {
      index += 1
      setTypedStory(authStory.slice(0, index))
      if (index >= authStory.length) window.clearInterval(timer)
    }, 28)

    return () => window.clearInterval(timer)
  }, [prefersReducedMotion])

  function finishVideoIntro() {
    setIntroFinished(true)
    const video = backgroundVideo.current
    if (!video) return

    video.loop = true
    video.currentTime = 0
    void video.play().catch(() => setIntroFinished(true))
  }

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true); setError('')
    const data = new FormData(e.currentTarget)
    const body = Object.fromEntries(data.entries())
    try {
      const endpoint = mode === 'login' ? '/auth/login' : '/auth/register'
      const res = await fetch(`${API}${endpoint}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const result = await res.json()
      if (!res.ok) throw new Error(result.detail || 'Request failed')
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
    <main className="auth-shell">
      <video
        ref={backgroundVideo}
        className="auth-background-video"
        autoPlay={!prefersReducedMotion}
        loop={introFinished}
        muted
        playsInline
        onEnded={finishVideoIntro}
        onError={() => setIntroFinished(true)}
        aria-hidden="true"
      >
        <source src="/video/vesper-background.mp4" type="video/mp4" />
      </video>
      <div className="auth-video-scrim" aria-hidden="true" />
      <section className={`auth-brand intro-panel ${introFinished ? 'is-visible' : ''}`}>
        <div className="brand-mark">V</div>
        <h1>Vesper</h1>
        <p className="auth-story" aria-label={authStory}>
          <span aria-hidden="true">{typedStory}</span>
          <span className="typing-caret" aria-hidden="true" />
        </p>
        <p className="auth-tagline">A considered workspace for ideas, code, and research.</p>
        <p className="developer-credit"><strong>Stee1011</strong><span>Data Scientist · Computer Security Enthusiast</span></p>
      </section>
      <form className={`auth-card intro-panel ${introFinished ? 'is-visible' : ''}`} onSubmit={submit}>
        <div className="auth-tabs">
          <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => setMode('login')}>Sign in</button>
          <button type="button" className={mode === 'register' ? 'active' : ''} onClick={() => setMode('register')}>Create account</button>
        </div>
        {mode === 'register' && <label>Username<input name="username" minLength={2} required /></label>}
        <label>Email<input name="email" type="email" required /></label>
        <label>Password<input name="password" type="password" minLength={8} required /></label>
        {mode === 'register' && <label>Confirm password<input name="confirm_password" type="password" minLength={8} required /></label>}
        {error && <div className={error.includes('created') ? 'auth-note' : 'auth-error'}>{error}</div>}
        <button className="primary-button" disabled={busy}>{busy ? 'Working…' : mode === 'login' ? 'Enter Vesper' : 'Create account'}</button>
      </form>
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

function MessageView({ message, onCopy, onEdit, onDelete }: { message: Message; onCopy: () => void; onEdit: () => void; onDelete: () => void }) {
  const [thinkingOpen, setThinkingOpen] = useState(false)
  const [feedback, setFeedback] = useState<'up' | 'down' | null>(null)
  return (
    <article className={`message ${message.role}`}>
      {message.role === 'assistant' && message.reasoning_content && (
        <div className={`thinking ${message.status === 'streaming' ? 'is-live' : ''}`}>
          <button onClick={() => setThinkingOpen(v => !v)}><span>{message.status === 'streaming' ? 'Thinking…' : 'Model thinking'}</span>{thinkingOpen ? <ChevronDown size={16} /> : <ChevronLeft size={16} />}</button>
          {thinkingOpen && <div className="thinking-text">{message.reasoning_content}</div>}
        </div>
      )}
      {message.role === 'assistant' ? (
        <ReactMarkdown
          remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: true }]]}
          rehypePlugins={[[rehypeKatex, { throwOnError: false, errorColor: '#9a6247' }]]}
          components={{
          code({ className, children, ...props }) {
            const match = /language-(\w+)/.exec(className || '')
            const text = String(children).replace(/\n$/, '')
            return match ? <div className="code-block"><div className="code-toolbar"><span>{match[1]}</span><button onClick={() => navigator.clipboard.writeText(text)}><Copy size={13} /> Copy</button></div><pre><code className={className} {...props}>{children}</code></pre></div> : <code className="inline-code" {...props}>{children}</code>
          }
        }}>{normalizeMathDelimiters(message.content, message.status === 'streaming')}</ReactMarkdown>
      ) : <div className="user-text">{message.content}</div>}
      {message.status === 'streaming' && <span className="stream-cursor" />}
      {message.role === 'assistant' && message.status !== 'streaming' && <div className="message-actions"><button title="Copy" onClick={onCopy}><Copy size={14} /></button><button title="Good response" className={feedback === 'up' ? 'selected' : ''} onClick={() => setFeedback('up')}><ThumbsUp size={14} /></button><button title="Poor response" className={feedback === 'down' ? 'selected' : ''} onClick={() => setFeedback('down')}><ThumbsDown size={14} /></button></div>}
      {message.role === 'user' && <div className="message-actions user-actions"><button title="Edit and resend" onClick={onEdit}><Edit3 size={14} /></button><button title="Delete" onClick={onDelete}><Trash2 size={14} /></button></div>}
    </article>
  )
}

function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem('vesper-token') || '')
  const [user, setUser] = useState<User | null>(() => { const saved = sessionStorage.getItem('vesper-user'); return saved ? JSON.parse(saved) : null })
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [search, setSearch] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settings, setSettings] = useState({ preferred_model: 'thinkingmachines/inkling-2-mini', temperature: 1, top_p: 1, max_tokens: 1024, reasoning_effort: 'high', theme: 'light' })
  const abortRef = useRef<AbortController | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const shouldAutoScrollRef = useRef(true)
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
    api('/settings', token).then(r => r.ok ? r.json() : null).then(v => v && setSettings(v))
  }, [token])
  useEffect(() => {
    if (!shouldAutoScrollRef.current) return
    bottomRef.current?.scrollIntoView({ behavior: streaming ? 'auto' : 'smooth', block: 'end' })
  }, [messages, streaming])

  function handleAuth(newToken: string, newUser: User) {
    sessionStorage.setItem('vesper-token', newToken); sessionStorage.setItem('vesper-user', JSON.stringify(newUser))
    setToken(newToken); setUser(newUser)
  }
  async function openConversation(id: number) {
    shouldAutoScrollRef.current = true
    setActiveId(id); setSidebarOpen(false)
    const res = await api(`/conversations/${id}/messages`, token)
    if (res.ok) setMessages(await res.json())
  }
  async function newChat() {
    const res = await api('/conversations', token, { method: 'POST', body: JSON.stringify({ title: 'New conversation' }) })
    if (!res.ok) return
    const conversation = await res.json()
    shouldAutoScrollRef.current = true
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
    if (activeId === id) { setActiveId(null); setMessages([]) }
  }

  async function send(text = input) {
    const content = text.trim()
    if (!content || streaming) return
    shouldAutoScrollRef.current = true
    let id = activeId
    if (!id) {
      const res = await api('/conversations', token, { method: 'POST', body: JSON.stringify({ title: 'New conversation' }) })
      if (!res.ok) return
      const conversation = await res.json(); id = conversation.id
      setActiveId(id); setConversations(v => [conversation, ...v])
    }
    setInput('')
    const now = new Date().toISOString()
    const userMessageId = temporaryMessageId.current--
    const assistantMessageId = temporaryMessageId.current--
    setMessages(v => [...v, { id: userMessageId, role: 'user', content, status: 'complete', reasoning_content: '', created_at: now }])
    setStreaming(true)
    const assistant: Message = { id: assistantMessageId, role: 'assistant', content: '', reasoning_content: '', status: 'streaming', created_at: now }
    setMessages(v => [...v, assistant])
    const controller = new AbortController(); abortRef.current = controller
    let completed = false
    try {
      const res = await fetch(`${API}/conversations/${id}/stream`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }, body: JSON.stringify({ content }), signal: controller.signal })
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
            setMessages(v => v.map(m => m.id === assistant.id ? { ...m, content: m.content + text } : m))
          } else if (event === 'reasoning') {
            const text = JSON.parse(data).text
            setMessages(v => v.map(m => m.id === assistant.id ? { ...m, reasoning_content: m.reasoning_content + text } : m))
          } else if (event === 'done') completed = true
          else if (event === 'error') throw new Error(data)
        }
      }
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) setMessages(v => v.map(m => m.id === assistant.id ? { ...m, content: m.content || `I couldn’t complete that request. ${err instanceof Error ? err.message : ''}`, status: 'error' } : m))
    } finally {
      setMessages(v => v.map(m => m.id === assistant.id ? { ...m, status: completed ? 'complete' : 'interrupted' } : m))
      setStreaming(false); abortRef.current = null
      api(`/conversations/${id}/messages`, token).then(r => r.ok ? r.json() : null).then(v => v && setMessages(v))
      api('/conversations', token).then(r => r.ok ? r.json() : []).then(setConversations)
    }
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
  }
  async function saveSettings() {
    const res = await api('/settings', token, { method: 'PATCH', body: JSON.stringify(settings) })
    if (res.ok) setSettings(await res.json())
  }
  function logout() { sessionStorage.removeItem('vesper-token'); sessionStorage.removeItem('vesper-user'); setToken(''); setUser(null) }

  if (!token || !user) return <AuthScreen onAuth={handleAuth} />
  const groups = groupConversations(conversations)
  const active = conversations.find(c => c.id === activeId)
  const filtered = search ? conversations.filter(c => c.title.toLowerCase().includes(search.toLowerCase())) : null

  return (
    <div className={`app-shell ${sidebarOpen ? '' : 'sidebar-collapsed'}`}>
      <aside className="sidebar">
        <div className="sidebar-top"><button className="collapse-button" onClick={() => setSidebarOpen(v => !v)} title="Collapse sidebar"><ChevronLeft size={17} /></button><div className="brand"><div className="brand-mark">V</div><span>Vesper</span></div></div>
        <button className="new-chat" onClick={newChat}><Plus size={17} /><span>New chat</span></button>
        <div className="search-box"><Search size={15} /><input aria-label="Search conversations" placeholder="Search" value={search} onChange={e => setSearch(e.target.value)} /></div>
        <nav className="conversation-list">
          {filtered ? filtered.map(c => <div className={`conversation-row ${activeId === c.id ? 'active' : ''}`} key={c.id}><button onClick={() => openConversation(c.id)}><MessageSquare size={14} /><span>{c.title}</span></button><button className="row-menu" onClick={() => renameConversation(c)} title="Rename"><Edit3 size={13} /></button></div>) :
            Object.entries(groups).filter(([, items]) => items.length).map(([label, items]) => <section key={label}><h3>{label}</h3>{items.map(c => <div className={`conversation-row ${activeId === c.id ? 'active' : ''}`} key={c.id}><button onClick={() => openConversation(c.id)}><span>{c.title}</span></button><div className="row-actions"><button onClick={() => renameConversation(c)} title="Rename"><Edit3 size={13} /></button><button onClick={() => deleteConversation(c.id)} title="Delete"><Trash2 size={13} /></button></div></div>)}</section>)}
        </nav>
        <div className="sidebar-footer"><button onClick={() => setSettingsOpen(true)}><Settings size={16} /><span>Settings</span></button><button className="profile" onClick={logout}><div className="avatar">{user.username.slice(0, 1).toUpperCase()}</div><div><strong>{user.username}</strong><small>{user.email}</small></div><UserRound size={15} /></button><button className="logout-button" onClick={logout}><LogOut size={16} /><span>Log out</span></button></div>
      </aside>
      <main className="chat-shell">
        <header className="chat-header"><button className="mobile-menu" onClick={() => setSidebarOpen(v => !v)}><Menu size={19} /></button><div><h2>{active?.title || 'New conversation'}</h2><span className="model-indicator"><i /> Inkling 2 Mini</span></div><button className="header-more" title="Conversation options"><MoreHorizontal size={18} /></button></header>
        <section className="chat-scroll" onScroll={event => {
          const { scrollHeight, scrollTop, clientHeight } = event.currentTarget
          shouldAutoScrollRef.current = scrollHeight - scrollTop - clientHeight <= 100
        }}>
          {messages.length === 0 ? <div className="welcome"><div className="welcome-mark">V</div><h1>Intelligence at your fingertips.</h1><p>Explore ideas, solve problems, write code, and think deeper.</p><div className="prompt-grid">{[['Design a system','Sketch a clear architecture for a small collaborative workspace'],['Review my code','Help me find edge cases and improve maintainability'],['Explain a concept','Explain an advanced topic with practical examples'],['Write something','Draft a concise technical document or thoughtful email']].map(([title,prompt]) => <button key={title} onClick={() => send(prompt)}><strong>{title}</strong><span>{prompt}</span></button>)}</div></div> :
            <div className="message-list">{messages.map(message => <MessageView key={`${message.role}-${message.id}`} message={message} onCopy={() => navigator.clipboard.writeText(message.content)} onEdit={() => editMessage(message)} onDelete={() => deleteMessage(message)} />)}<div ref={bottomRef} /></div>}
        </section>
        <div className="composer-wrap"><div className="composer"><textarea aria-label="Message Vesper" value={input} placeholder="Message Vesper" rows={1} onChange={e => { setInput(e.target.value); e.target.style.height='auto'; e.target.style.height=`${Math.min(e.target.scrollHeight,180)}px` }} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} /><div className="composer-tools"><label className="attach-button" title="Attach file"><Paperclip size={17} /><input type="file" accept=".txt,.md,.py,.js,.ts,.tsx,.json,.csv" onChange={e => { const file=e.target.files?.[0]; if(file){ if(file.size>200000){alert('File must be smaller than 200 KB');return}; file.text().then(text=>setInput(v=>`${v}${v?'\\n':''}\`\`\`\n${text}\n\`\`\``)) } }} /></label>{streaming ? <button className="send-button stop" onClick={() => abortRef.current?.abort()} title="Stop generation"><Square size={15} fill="currentColor" /></button> : <button className="send-button" onClick={() => send()} disabled={!input.trim()} title="Send message"><Send size={16} /></button>}</div></div></div>
      </main>
      {settingsOpen && <div className="modal-backdrop" onMouseDown={() => setSettingsOpen(false)}><section className="settings-modal" onMouseDown={e => e.stopPropagation()}><div className="modal-header"><div><h2>Model settings</h2><p>Configure Vesper’s inference behavior.</p></div><button onClick={() => setSettingsOpen(false)}><X size={18} /></button></div><label>Model<input value={settings.preferred_model} onChange={e => setSettings(v => ({...v,preferred_model:e.target.value}))} /></label><label>Temperature <span>{settings.temperature}</span><input type="range" min="0" max="2" step="0.1" value={settings.temperature} onChange={e => setSettings(v => ({...v,temperature:Number(e.target.value)}))} /></label><label>Top P <span>{settings.top_p}</span><input type="range" min="0" max="1" step="0.05" value={settings.top_p} onChange={e => setSettings(v => ({...v,top_p:Number(e.target.value)}))} /></label><label>Maximum tokens<input type="number" min="1" max="4096" value={settings.max_tokens} onChange={e => setSettings(v => ({...v,max_tokens:Number(e.target.value)}))} /></label><label>Reasoning effort<select value={settings.reasoning_effort} onChange={e => setSettings(v => ({...v,reasoning_effort:e.target.value}))}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label><button className="primary-button" onClick={async()=>{await saveSettings();setSettingsOpen(false)}}>Save settings</button></section></div>}
    </div>
  )
}

export default App
