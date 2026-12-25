import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, streamChat } from './api'
import type { ApprovalStage, Cart, ChatInput, Diet, Order, Preview, Profile, ToolEvent } from './api'

const tokenKey = 'twiggy.session'
const suggestions = ['Spicy vegetarian food under ₹300', 'A Jain dinner for two', 'Find something ready in 30 minutes']
const toolLabels: Record<string, string> = {
  search_restaurants: 'Searched restaurants', get_menu: 'Checked the menu',
  add_to_cart: 'Updated your cart', view_cart: 'Read your cart',
  preview_order: 'Prepared your quote', place_order: 'Submitted checkout',
  track_order: 'Checked order status',
}
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const money = (paise: number) => currency.format(paise / 100)
const readable = (value: string) => value.toLowerCase().replaceAll('_', ' ')
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong.'

interface Message {
  role: 'user' | 'genie'
  text: string
  tools?: ToolEvent[]
}

function profileData(form: FormData, existing?: Profile) {
  const address = String(form.get('address') ?? '').trim()
  const city = String(form.get('city') ?? '')
  const keepCoordinates = existing?.address === address && existing.city === city
  return {
    address, city, diet: form.get('diet') as Diet,
    budget: Number(form.get('budget')),
    allergens: String(form.get('allergens') ?? '').split(',').map((name) => name.trim()).filter(Boolean),
    latitude: keepCoordinates ? existing?.latitude : undefined,
    longitude: keepCoordinates ? existing?.longitude : undefined,
  }
}

function ProfileFields({ profile }: { profile?: Profile }) {
  return <>
    <label>Address<input name="address" required defaultValue={profile?.address ?? ''} autoComplete="street-address" /></label>
    <div className="field-pair">
      <label>City<select name="city" defaultValue={profile?.city ?? 'Bengaluru'}>
        {['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'].map((city) => <option key={city}>{city}</option>)}
      </select></label>
      <label>Diet<select name="diet" defaultValue={profile?.diet ?? 'nonveg'}>
        <option value="nonveg">Non-vegetarian</option><option value="veg">Vegetarian</option>
        <option value="jain">Jain</option><option value="eggetarian">Eggetarian</option>
      </select></label>
    </div>
    <label>Allergens<input name="allergens" defaultValue={profile?.allergens.join(', ')} placeholder="e.g. peanut, dairy" /></label>
    <label>Default budget (₹)<input name="budget" type="number" min="0" required defaultValue={profile?.budget ?? 500} /></label>
  </>
}

function AuthPanel({ onToken }: { onToken: (token: string) => void }) {
  const [signup, setSignup] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      const data = { email: form.get('email'), password: form.get('password'), ...(signup ? { profile: profileData(form) } : {}) }
      const result = await api<{ token: string }>(signup ? '/auth/signup' : '/auth/login', undefined, 'POST', data)
      onToken(result.token)
    } catch (error) {
      setError(errorText(error))
    } finally {
      setBusy(false)
    }
  }
  return <main className="auth-layout">
    <div className="auth-copy"><h1>What sounds good?</h1><p>Find your next meal around your taste, time, and budget.</p></div>
    <form className="auth-card" onSubmit={submit}>
      <h2>{signup ? 'Create your account' : 'Sign in'}</h2>
      <label>Email<input name="email" type="email" required autoComplete="email" /></label>
      <label>Password<input name="password" type="password" required minLength={signup ? 8 : undefined} autoComplete={signup ? 'new-password' : 'current-password'} /></label>
      {signup && <ProfileFields />}
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Please wait…' : signup ? 'Create account' : 'Sign in'}</button>
      <button className="text-button" type="button" onClick={() => { setSignup(!signup); setError('') }}>
        {signup ? 'Already have an account? Sign in' : 'New to Twiggy? Create an account'}
      </button>
    </form>
  </main>
}

function ProfileDialog({ profile, onSave, onClose }: { profile: Profile; onSave: (data: ReturnType<typeof profileData>) => Promise<void>; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { dialog.current?.showModal() }, [])
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      await onSave(profileData(form, profile))
      onClose()
    } catch (error) {
      setError(errorText(error))
    } finally {
      setBusy(false)
    }
  }
  return <dialog ref={dialog} onCancel={onClose}>
    <form onSubmit={submit}>
      <div className="section-heading"><h2>Delivery preferences</h2><button type="button" className="quiet" onClick={onClose}>Close</button></div>
      <ProfileFields profile={profile} />
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>Save preferences</button>
    </form>
  </dialog>
}

export function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(tokenKey) ?? '')
  const [profile, setProfile] = useState<Profile | null>(null)
  const [editing, setEditing] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [cart, setCart] = useState<Cart | null>(null)
  const [conversation, setConversation] = useState<string>()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [stage, setStage] = useState<ApprovalStage | null>(null)
  const [order, setOrder] = useState<Order | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [liveText, setLiveText] = useState('')
  const [liveTools, setLiveTools] = useState<ToolEvent[]>([])
  const [runningTool, setRunningTool] = useState<string>()
  const history = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!token) return
    let active = true
    Promise.all([api<Profile>('/profile', token), api<Cart>('/cart', token)])
      .then(([profile, cart]) => { if (active) { setProfile(profile); setCart(cart) } })
      .catch((error) => { if (active) setError(errorText(error)) })
    return () => { active = false }
  }, [token])

  useEffect(() => { history.current?.scrollTo(0, history.current.scrollHeight) }, [messages, busy, liveText, liveTools])

  function signIn(value: string) {
    sessionStorage.setItem(tokenKey, value)
    setError('')
    setToken(value)
  }

  function signOut() {
    sessionStorage.removeItem(tokenKey)
    setToken(''); setProfile(null); setCart(null); setMessages([]); setConversation(undefined)
    setPreview(null); setStage(null); setOrder(null); setError(''); setDraft(''); setEditing(false)
  }

  async function track(orderId: string) {
    try {
      setOrder(await api<Order>(`/orders/${orderId}`, token))
    } catch (error) {
      setError(errorText(error))
    }
  }

  async function send(text: string, approval?: { confirmation_id: string; approval_stage: ApprovalStage }) {
    if (!text.trim() || busy) return
    setDraft('')
    setError('')
    setBusy(true)
    setLiveText(''); setLiveTools([]); setRunningTool(undefined)
    setMessages((current) => [...current, { role: 'user', text }])
    try {
      const input: ChatInput = { message: text, conversation_id: conversation, ...approval }
      const reply = await streamChat(token, input, (event) => {
        if (event.type === 'delta') setLiveText((text) => text + event.data.text)
        if (event.type === 'tool_started') setRunningTool(event.data.name)
        if (event.type === 'tool') { setRunningTool(undefined); setLiveTools((tools) => [...tools, event.data]) }
        if (event.type === 'cart') setCart(event.data)
      })
      setConversation(reply.conversation_id)
      setMessages((current) => [...current, { role: 'genie', text: reply.message, tools: reply.tools }])
      setPreview(reply.preview)
      setStage(reply.approval_stage)
      if (reply.cart) setCart(reply.cart)
      if (reply.order_id) {
        await Promise.all([track(reply.order_id), api<Cart>('/cart', token).then(setCart)])
      }
    } catch (error) {
      setError(errorText(error))
      setDraft(text)
    } finally {
      setBusy(false)
      setLiveText(''); setLiveTools([]); setRunningTool(undefined)
    }
  }

  return <>
    <header className="topbar"><span className="brand"><span className="brand-mark" aria-hidden="true">✦</span>Twiggy Genie</span>
      {token && <nav aria-label="Account">
        {profile && <button className="quiet" disabled={busy} onClick={() => setEditing(true)}>{profile.city} · Preferences</button>}
        <button className="text-button" disabled={busy} onClick={signOut}>Sign out</button>
      </nav>}
    </header>
    {!token ? <AuthPanel onToken={signIn} /> : !profile ? <main className="loading">{error || 'Loading your profile…'}</main> :
      <main className="workspace">
        <section className="chat" aria-label="Genie chat">
          <div className="conversation" ref={history} role="log" aria-live="polite">
            {messages.length === 0 && <div className="welcome">
              <h1>What sounds<br />good today?</h1>
              <p>Tell Genie what you’re craving.</p>
              <div className="suggestions">
                {suggestions.map((suggestion) => <button key={suggestion} disabled={busy} onClick={() => void send(suggestion)}>{suggestion} <span aria-hidden="true">↗</span></button>)}
              </div>
            </div>}
            {messages.map((message, index) => <article key={index} className={`message ${message.role}`}>
              {message.role === 'genie' && <span className="speaker">Genie</span>}
              <p>{message.text}</p>
              {Boolean(message.tools?.length) && <div className="tool-trace">
                {message.tools?.map((tool, toolIndex) => <span className={tool.ok ? '' : 'tool-error'} key={toolIndex}>{toolLabels[tool.name] ?? readable(tool.name)}{tool.ok ? '' : ' · unsuccessful'}</span>)}
              </div>}
            </article>)}
            {busy && <article className="message genie">
              <span className="speaker">Genie</span>
              <p>{liveText || (runningTool ? `Using ${readable(runningTool)}…` : 'Working on your request…')}</p>
              {liveTools.length > 0 && <div className="tool-trace">
                {liveTools.map((tool, index) => <span className={tool.ok ? '' : 'tool-error'} key={index}>{toolLabels[tool.name] ?? readable(tool.name)}{tool.ok ? '' : ' · unsuccessful'}</span>)}
              </div>}
            </article>}
          </div>
          <div className="composer-area">
            {error && <p className="error" role="alert">{error}</p>}
            <form className="composer" onSubmit={(event) => { event.preventDefault(); void send(draft) }}>
              <input value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Ask Genie for a meal…" aria-label="Message Genie" maxLength={2000} />
              <button className="primary" disabled={busy || !draft.trim()}>Send <span aria-hidden="true">↑</span></button>
            </form>
          </div>
        </section>
        <aside className="cart-panel" aria-label="Your cart">
          <div className="section-heading"><h2>Your cart</h2><span className="cart-count">{cart?.items.reduce((total, item) => total + item.quantity, 0) ?? 0}</span></div>
          {!cart?.items.length ? <p className="muted">Your cart is empty.</p> : <>
            <p className="restaurant">{cart.restaurant_name}</p>
            <ul className="cart-items">{cart.items.map((item) => <li key={item.dish_id}><span>{item.name}<small>Qty {item.quantity}</small></span><strong>{money(item.subtotal_paise)}</strong></li>)}</ul>
            <dl className="totals">
              <div><dt>Subtotal</dt><dd>{money(cart.subtotal_paise)}</dd></div>
              <div><dt>Delivery</dt><dd>{money(cart.delivery_fee_paise)}</dd></div>
              {cart.eta_minutes !== null && <div><dt>Estimated arrival</dt><dd>{cart.eta_minutes} min</dd></div>}
              <div className="grand-total"><dt>Total</dt><dd>{money(cart.total_paise)}</dd></div>
            </dl>
            {preview && stage ? <div className="approval">
              <button className="primary" disabled={busy} onClick={() => void send(stage === 'high_value' ? 'Confirm high-value order' : 'Confirm order', { confirmation_id: preview.confirmation_id, approval_stage: stage })}>
                {stage === 'high_value' ? `Confirm again · ${money(preview.cart.total_paise)}` : `Confirm · ${money(preview.cart.total_paise)}`}
              </button>
              <button className="quiet" disabled={busy} onClick={() => void send('No')}>Decline</button>
            </div> : <button className="quiet" disabled={busy} onClick={() => void send('Preview order')}>Preview order</button>}
          </>}
          {order && <div className="order-status"><div className="section-heading"><h3>Order status</h3><button className="text-button" disabled={busy} onClick={() => void track(order.order_id)}>Refresh</button></div>
            <p>{readable(order.status)}</p>
          </div>}
        </aside>
      </main>}
    {editing && profile && <ProfileDialog profile={profile} onClose={() => setEditing(false)} onSave={async (data) => {
      setProfile(await api<Profile>('/profile', token, 'PUT', data))
      setConversation(undefined); setPreview(null); setStage(null)
    }} />}
  </>
}
