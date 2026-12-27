import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { ThreadList, ThreadSummary } from './api'
import { errorText } from './RestaurantCards'

function sectionFor(timestamp: string) {
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  const week = new Date(today)
  week.setDate(today.getDate() - 7)
  const date = new Date(timestamp)
  if (date >= today) return 'Today'
  if (date >= yesterday) return 'Yesterday'
  return date >= week ? 'Previous seven days' : 'Older'
}

export function ConversationHistory({ token, active, revision, busy, open, onOpen, onNew, onOrders, onChanged }: {
  token: string; active?: string; revision: number; busy: boolean; open: boolean
  onOpen: (id: string) => void; onNew: () => void; onOrders: () => void
  onChanged: (thread: ThreadSummary | null, id: string) => void
}) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState<ThreadList>()
  const [error, setError] = useState('')
  const [mutation, setMutation] = useState<{ thread: ThreadSummary; action: 'rename' | 'delete' }>()
  const [name, setName] = useState('')
  const [working, setWorking] = useState(false)
  const [reload, setReload] = useState(0)
  const controllerRef = useRef<AbortController>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    controllerRef.current = controller
    setPage(undefined)
    setError('')
    const timer = setTimeout(() => {
      api<ThreadList>(`/genie/conversations?q=${encodeURIComponent(search)}`, token, 'GET', undefined, controller.signal)
        .then((result) => { if (!controller.signal.aborted) setPage(result) })
        .catch((error) => { if (!controller.signal.aborted) setError(errorText(error)) })
    }, search ? 220 : 0)
    return () => { clearTimeout(timer); controller.abort() }
  }, [token, search, revision, open, reload])
  useEffect(() => { if (mutation) dialog.current?.showModal() }, [mutation])

  async function save() {
    if (!mutation) return
    setWorking(true)
    setError('')
    try {
      const { thread, action } = mutation
      const path = `/genie/conversations/${thread.id}`
      const result = action === 'rename' ? await api<ThreadSummary>(path, token, 'PATCH', { title: name.trim() }) :
        await api<void>(path, token, 'DELETE').then(() => null)
      setMutation(undefined)
      onChanged(result, thread.id)
      setReload((value) => value + 1)
    } catch (error) {
      setError(errorText(error))
    } finally {
      setWorking(false)
    }
  }

  async function more() {
    if (page?.next_offset == null || working) return
    const signal = controllerRef.current?.signal
    setWorking(true)
    try {
      const result = await api<ThreadList>(`/genie/conversations?q=${encodeURIComponent(search)}&offset=${page.next_offset}`, token, 'GET', undefined, signal)
      if (!signal?.aborted) setPage({ ...result, conversations: [...page.conversations, ...result.conversations] })
    } catch (error) {
      if (!signal?.aborted) setError(errorText(error))
    } finally {
      setWorking(false)
    }
  }

  if (!open) return null
  const groups = new Map<string, ThreadSummary[]>()
  for (const thread of page?.conversations ?? []) {
    const section = sectionFor(thread.updated_at)
    groups.set(section, [...(groups.get(section) ?? []), thread])
  }
  return <nav className="chat-history" aria-label="Conversation history">
    <div className="history-nav">
      <button className="primary" disabled={busy} onClick={onNew}>New chat</button>
      <button className="quiet" disabled={busy} onClick={onOrders}>My orders</button>
    </div>
    <label>Search conversations<input type="search" value={search} onChange={(event) => setSearch(event.target.value)} /></label>
    {error && !mutation && <p className="error" role="alert">{error}</p>}
    {!page && !error && <p role="status">Loading chats…</p>}
    {page?.conversations.length === 0 && <p className="muted">{search ? 'No matching conversations.' : 'No conversations yet.'}</p>}
    {[...groups].map(([label, threads]) => <section key={label}>
      <h3>{label}</h3>
      <ul>{threads.map((thread) => <li key={thread.id}>
        <button className="history-thread" type="button" aria-current={thread.id === active ? 'page' : undefined}
          disabled={busy} onClick={() => onOpen(thread.id)}>{thread.title}</button>
        <details className="history-actions">
          <summary aria-label={`Actions for ${thread.title}`}>⋯</summary>
          <div>
            <button className="text-button" disabled={busy} onClick={() => { setError(''); setName(thread.title); setMutation({ thread, action: 'rename' }) }}>Rename</button>
            <button className="text-button" disabled={busy} onClick={() => { setError(''); setMutation({ thread, action: 'delete' }) }}>Delete</button>
          </div>
        </details>
      </li>)}</ul>
    </section>)}
    {page?.next_offset != null && <button className="quiet" disabled={working} onClick={() => void more()}>More conversations</button>}
    {mutation && <dialog ref={dialog} onCancel={(event) => { event.preventDefault(); if (!working) setMutation(undefined) }}>
      <form onSubmit={(event) => { event.preventDefault(); void save() }}>
        <h2>{mutation.action === 'rename' ? 'Rename conversation' : 'Delete conversation?'}</h2>
        {mutation.action === 'rename' ? <label>Title<input required value={name} maxLength={100} onChange={(event) => setName(event.target.value)} /></label>
          : <p>{mutation.thread.title}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="order-actions"><button type="button" className="quiet" disabled={working} onClick={() => setMutation(undefined)}>Cancel</button>
          <button className="primary" disabled={working}>{mutation.action === 'rename' ? 'Save title' : 'Delete conversation'}</button></div>
      </form>
    </dialog>}
  </nav>
}
