import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, streamChat } from './api'
import type { ApprovalStage, Cart, CartEdit, ChatInput, Diet, DietaryCardScope, DietaryOrder, DietChoice, DishSelection, GenieComponent, Order, Preview, Profile, ReorderLine, ReorderResult, ThreadDetail, ThreadList, ToolEvent } from './api'
import { hasDeliveryAddress, LocationDialog, supportedCity } from './Location'
import type { DeliveryAddress } from './Location'
import { errorText, money, RestaurantCards } from './RestaurantCards'
import { activeOrder, OrderDialog, OrderHistory, ReorderNotice, SummaryCard, TrackingCard, useOrderTracking } from './Orders'
import { ConversationHistory } from './ConversationHistory'

const tokenKey = 'twiggy.session'
function suggestions(profile: Profile) {
  const meals = profile.diet === 'jain' ? 'Jain meals' : profile.diet === 'veg' ? 'Vegetarian meals' : 'Meals'
  return [
    'Top-rated dishes near me', `${meals} under ₹300`, `${meals} under ₹500`,
    'Nearby restaurants', 'Quick delivery', 'Spicy food', 'Healthy meals', 'Recommended for me',
  ]
}
const toolLabels: Record<string, string> = {
  search_restaurants: 'Searched restaurants', get_menu: 'Checked the menu',
  add_to_cart: 'Updated your cart', view_cart: 'Read your cart',
  preview_order: 'Prepared your quote', place_order: 'Submitted checkout',
  track_order: 'Checked order status', list_orders: 'Read your orders', reorder_items: 'Reviewed your previous items',
}
const readable = (value: string) => value.toLowerCase().replaceAll('_', ' ')

interface Message {
  id?: string
  role: 'user' | 'genie'
  text: string
  tools?: ToolEvent[]
  components?: GenieComponent[]
  scopeNotice?: string | null
}

function restoredMessages(thread: ThreadDetail): Message[] {
  return thread.messages.map((message) => ({
    id: message.id, role: message.role === 'assistant' ? 'genie' : 'user', text: message.content,
    tools: message.data.tools, components: message.data.components, scopeNotice: message.data.scope_notice,
  }))
}

function profileData(form: FormData, existing: Profile) {
  return {
    address: existing.address, city: existing.city, diet: form.get('diet') as Diet,
    budget: Number(form.get('budget')),
    allergens: String(form.get('allergens') ?? '').split(',').map((name) => name.trim()).filter(Boolean),
    latitude: existing.latitude,
    longitude: existing.longitude,
  }
}

function ProfileFields({ profile }: { profile: Profile }) {
  return <>
    <label>Diet<select name="diet" defaultValue={profile.diet}>
      <option value="nonveg">Non-vegetarian</option><option value="veg">Vegetarian</option>
      <option value="jain">Jain</option><option value="eggetarian">Eggetarian</option>
    </select></label>
    <label>Allergens<input name="allergens" defaultValue={profile.allergens.join(', ')} placeholder="e.g. peanut, dairy" /></label>
    <label>Default budget (₹)<input name="budget" type="number" min="0" max="21474836" required defaultValue={profile.budget} /></label>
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
      const data = { email: form.get('email'), password: form.get('password') }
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
  return <dialog ref={dialog} onCancel={(event) => {
    event.preventDefault()
    if (!busy) onClose()
  }}>
    <form onSubmit={submit}>
      <div className="section-heading"><h2>Food preferences</h2><button type="button" className="quiet" disabled={busy} onClick={onClose}>Close</button></div>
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
  const [changingLocation, setChangingLocation] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [cart, setCart] = useState<Cart | null>(null)
  const [conversation, setConversation] = useState<string>()
  const [title, setTitle] = useState('New chat')
  const [selected, setSelected] = useState<DishSelection | null>(null)
  const [dietaryOrder, setDietaryOrder] = useState<DietaryOrder | null>(null)
  const [before, setBefore] = useState<number | null>(null)
  const [loadingThread, setLoadingThread] = useState(false)
  const [chatRevision, setChatRevision] = useState(0)
  const [sidebarOpen, setSidebarOpen] = useState(() => window.matchMedia('(min-width: 1000px)').matches)
  const [cartOpen, setCartOpen] = useState(true)
  const threadRequest = useRef(0)
  const scrollRestore = useRef<{ top: number; height: number }>(null)
  const [menuContext, setMenuContext] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [stage, setStage] = useState<ApprovalStage | null>(null)
  const [view, setView] = useState<'chat' | 'orders'>('chat')
  const [orderDialog, setOrderDialog] = useState<{ id: string; cancelling: boolean }>()
  const [orderNotice, setOrderNotice] = useState<ReorderLine[]>([])
  const [orderError, setOrderError] = useState('')
  const [historyRevision, setHistoryRevision] = useState(0)
  const tracking = useOrderTracking(token, historyRevision)
  const trackingPanel = useRef<HTMLElement>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [cartBusy, setCartBusy] = useState(false)
  const [error, setError] = useState('')
  const [liveText, setLiveText] = useState('')
  const [liveTools, setLiveTools] = useState<ToolEvent[]>([])
  const [runningTool, setRunningTool] = useState<string>()
  const history = useRef<HTMLDivElement>(null)
  const composer = useRef<HTMLInputElement>(null)
  const actionPending = useRef(false)
  const busyActions = busy || cartBusy || loadingThread
  const scopedCart = cart?.dietary_order
  const canEditCartQuantity = !scopedCart || (scopedCart.conversation_id === conversation &&
    scopedCart.scope_id === dietaryOrder?.scope_id)
  const canCheckoutCart = canEditCartQuantity && (!scopedCart || scopedCart.recipient === dietaryOrder?.recipient)

  useEffect(() => {
    if (!token) return
    let active = true
    setLoadingThread(true)
    Promise.all([api<Profile>('/profile', token), api<Cart>('/cart', token), api<ThreadList>('/genie/conversations?limit=1', token)])
      .then(async ([profile, cart, threads]) => {
        if (!active) return
        setProfile(profile); setCart(cart)
        const remembered = sessionStorage.getItem(`twiggy.thread.${profile.user_id}`)
        const latest = threads.conversations[0]?.id
        if (remembered === 'new' || !(remembered || latest)) return
        let thread: ThreadDetail | undefined
        if (remembered) {
          thread = await api<ThreadDetail>(`/genie/conversations/${remembered}`, token).catch(() => undefined)
        }
        if (!thread && latest) thread = await api<ThreadDetail>(`/genie/conversations/${latest}`, token)
        if (active && thread) restoreThread(thread, profile.user_id)
      })
      .catch((error) => { if (active) setError(errorText(error)) })
      .finally(() => { if (active) setLoadingThread(false) })
    return () => { active = false }
  }, [token])

  useEffect(() => {
    const panel = history.current
    if (!panel) return
    if (scrollRestore.current) {
      const { top, height } = scrollRestore.current
      scrollRestore.current = null
      panel.scrollTop = top + panel.scrollHeight - height
      return
    }
    const latest = panel.lastElementChild
    if (!busy && latest?.querySelector('.recommendations')) {
      panel.scrollBy(0, latest.getBoundingClientRect().top - panel.getBoundingClientRect().top - 12)
    } else {
      panel.scrollTo(0, panel.scrollHeight)
    }
  }, [messages, busy, liveText, liveTools])

  function signIn(value: string) {
    sessionStorage.setItem(tokenKey, value)
    setError('')
    setToken(value)
  }

  function signOut() {
    sessionStorage.removeItem(tokenKey)
    setToken(''); setProfile(null); setCart(null); setMessages([]); setConversation(undefined); setMenuContext('')
    setPreview(null); setStage(null); setError(''); setDraft(''); setEditing(false); setChangingLocation(false)
    setView('chat'); setOrderDialog(undefined); setOrderNotice([]); setOrderError(''); setHistoryRevision(0)
    threadRequest.current++
    setTitle('New chat'); setSelected(null); setBefore(null); setLoadingThread(false)
    setDietaryOrder(null)
  }

  function restoreThread(thread: ThreadDetail, userId: string) {
    setConversation(thread.id); setTitle(thread.title); setMessages(restoredMessages(thread))
    setBefore(thread.before); setMenuContext(thread.menu_context); setSelected(thread.selection)
    setDietaryOrder(thread.dietary_order ?? null)
    setPreview(thread.pending?.preview ?? null)
    setStage(thread.pending ? thread.pending.challenge_id ? 'high_value' : 'preview' : null)
    sessionStorage.setItem(`twiggy.thread.${userId}`, thread.id)
  }

  function newChat() {
    threadRequest.current++
    if (profile) sessionStorage.setItem(`twiggy.thread.${profile.user_id}`, 'new')
    setConversation(undefined); setTitle('New chat'); setMessages([]); setSelected(null); setBefore(null)
    setDietaryOrder(null)
    setMenuContext(''); setPreview(null); setStage(null); setDraft(''); setError(''); setView('chat'); setLoadingThread(false)
    if (!window.matchMedia('(min-width: 1000px)').matches) setSidebarOpen(false)
    requestAnimationFrame(() => composer.current?.focus())
  }

  async function openConversation(id: string, older = false) {
    if (!profile || actionPending.current || loadingThread) return
    const request = ++threadRequest.current
    setLoadingThread(true); setError('')
    try {
      const thread = await api<ThreadDetail>(`/genie/conversations/${id}${older && before ? `?before=${before}` : ''}`, token)
      if (request !== threadRequest.current) return
      if (older) {
        const panel = history.current
        if (panel) scrollRestore.current = { height: panel.scrollHeight, top: panel.scrollTop }
        setMessages((messages) => [...restoredMessages(thread), ...messages]); setBefore(thread.before)
      } else {
        restoreThread(thread, profile.user_id); setView('chat'); setDraft('')
        if (!window.matchMedia('(min-width: 1000px)').matches) setSidebarOpen(false)
      }
    } catch (error) {
      if (request === threadRequest.current) setError(errorText(error))
    } finally {
      if (request === threadRequest.current) setLoadingThread(false)
    }
  }

  async function selectDish(dish: DishSelection) {
    if (!conversation || actionPending.current) return
    actionPending.current = true
    setCartBusy(true)
    try {
      const selection = await api<DishSelection>(`/genie/conversations/${conversation}/selection`, token, 'PUT', dish)
      setSelected(selection)
      if (selection.dietary_order) {
        if (selection.dietary_order.recipient !== dietaryOrder?.recipient) { setPreview(null); setStage(null) }
        setDietaryOrder(selection.dietary_order)
      }
      composer.current?.focus()
    } finally {
      actionPending.current = false
      setCartBusy(false)
    }
  }

  async function track(orderId: string, focus = false) {
    try {
      const order = await api<Order>(`/orders/${orderId}`, token)
      if (sessionStorage.getItem(tokenKey) !== token) return
      tracking.update([order])
      setOrderError('')
      if (focus) requestAnimationFrame(() => {
        const card = document.getElementById(`tracked-${orderId}`) ?? trackingPanel.current
        card?.scrollIntoView({ block: 'nearest' })
        card?.focus({ preventScroll: true })
      })
    } catch (error) {
      if (sessionStorage.getItem(tokenKey) === token) setOrderError(errorText(error))
    }
  }

  async function send(text: string, approval?: { confirmation_id: string; approval_stage: ApprovalStage }, dietChoice?: DietChoice) {
    if (!text.trim() || actionPending.current || loadingThread) return
    actionPending.current = true
    setDraft('')
    setError('')
    setBusy(true)
    setLiveText(''); setLiveTools([]); setRunningTool(undefined)
    setMessages((current) => [...current, { role: 'user', text }])
    try {
      const input: ChatInput = { message: text, conversation_id: conversation, diet_choice: dietChoice, ...approval }
      const reply = await streamChat(token, input, (event) => {
        if (event.type === 'delta') setLiveText((text) => text + event.data.text)
        if (event.type === 'final_text') setLiveText(event.data.text)
        if (event.type === 'tool_started') setRunningTool(event.data.name)
        if (event.type === 'tool') { setRunningTool(undefined); setLiveTools((tools) => [...tools, event.data]) }
        if (event.type === 'cart') setCart(event.data)
      })
      setConversation(reply.conversation_id)
      if (profile) sessionStorage.setItem(`twiggy.thread.${profile.user_id}`, reply.conversation_id)
      setTitle(reply.title ?? title)
      if (reply.selection !== undefined) setSelected(reply.selection)
      setDietaryOrder(reply.dietary_order ?? null)
      setChatRevision((value) => value + 1)
      setMenuContext(reply.menu_context ?? '')
      setMessages((current) => [...current, { role: 'genie', text: reply.message, tools: reply.tools, components: reply.components, scopeNotice: reply.scope_notice }])
      setPreview(reply.preview)
      setStage(reply.approval_stage)
      if (reply.cart) setCart(reply.cart)
      if (reply.order_id) {
        setHistoryRevision((revision) => revision + 1)
        await Promise.all([track(reply.order_id), api<Cart>('/cart', token).then(setCart)])
      }
    } catch (error) {
      setError(errorText(error))
      setDraft(text)
      setMessages((current) => current.at(-1)?.role === 'user' ? current.slice(0, -1) : current)
    } finally {
      actionPending.current = false
      setBusy(false)
      setLiveText(''); setLiveTools([]); setRunningTool(undefined)
    }
  }

  async function reorder(orderId: string) {
    if (actionPending.current) return
    actionPending.current = true
    setCartBusy(true)
    setOrderError('')
    setOrderNotice([])
    try {
      const result = await api<ReorderResult>(`/orders/${orderId}/reorder`, token, 'POST', { conversation_id: conversation })
      setCart(result.cart)
      if (result.lines.some((line) => line.outcome === 'added')) { setPreview(null); setStage(null) }
      setOrderNotice(result.lines)
    } catch (error) {
      setOrderError(errorText(error))
    } finally {
      setCartBusy(false)
      actionPending.current = false
    }
  }

  async function editCart(edit: CartEdit, scope?: DietaryCardScope) {
    if (actionPending.current) return
    actionPending.current = true
    setCartBusy(true)
    setError('')
    try {
      const updated = await api<Cart>('/genie/cart/items', token, 'POST', { edit, conversation_id: conversation, ...scope })
      setCart(updated)
      if (scope && updated.dietary_order) {
        const diet = { veg: 'Vegetarian', jain: 'Jain-friendly', eggetarian: 'Eggetarian', nonveg: 'Non-vegetarian', any: 'Any diet' }
        setDietaryOrder({
          scope_id: scope.order_scope_id, recipient: scope.recipient,
          label: `${scope.recipient === 'guest' ? 'Ordering for guest' : 'Ordering for this meal'} — ${diet[updated.dietary_order.diet]}`,
        })
      }
      const selectedLine = updated.items.find((item) => item.dish_id === edit.dish_id)
      if (selectedLine && updated.restaurant_id) setSelected({
        dish_id: selectedLine.dish_id, dish_name: selectedLine.name, restaurant_id: updated.restaurant_id, quantity: selectedLine.quantity,
      })
      setPreview(null)
      setStage(null)
    } finally {
      setCartBusy(false)
      actionPending.current = false
    }
  }

  function setQuantity(dishId: string, quantity: number) {
    const scope = cart?.dietary_order
    void editCart(quantity > 0 ? { operation: 'set', dish_id: dishId, quantity } :
      { operation: 'remove', dish_id: dishId }, scope && scope.conversation_id === conversation
      ? { order_scope_id: scope.scope_id, recipient: scope.recipient } : undefined).catch((error) => setError(errorText(error)))
  }

  async function saveProfile(data: ReturnType<typeof profileData> | DeliveryAddress) {
    if (!profile) return
    const { user_id: _userId, ...preferences } = profile
    const updated = await api<Profile>('/profile', token, 'PUT', { ...preferences, ...data })
    setProfile(updated)
    setMenuContext((value) => value + ' ')
    setPreview(null)
    setStage(null)
    setChangingLocation(false)
    try {
      setCart(await api<Cart>('/cart', token))
      setError('')
    } catch (error) {
      setError(errorText(error))
    }
  }

  const ready = profile && hasDeliveryAddress(profile)
  const latestReply = messages.reduce((last, message, index) => message.role === 'genie' ? index : last, -1)
  const orderActions = {
    onDetails: (id: string) => setOrderDialog({ id, cancelling: false }),
    onTrack: (id: string) => { void track(id, true) },
    onCancel: (id: string) => setOrderDialog({ id, cancelling: true }),
    onReorder: (id: string) => { void reorder(id) },
    busy: busyActions,
  }
  const terminalOrders = tracking.orders.filter((order) => !activeOrder(order)).map((order) => order.order_id).join(',')
  return <>
    <header className="topbar"><span className="brand"><span className="brand-mark" aria-hidden="true">✦</span>Twiggy Genie</span>
      {token && <nav aria-label="Account">
        {ready && view === 'chat' && <button className="quiet" aria-expanded={sidebarOpen} aria-controls="conversation-sidebar"
          onClick={() => setSidebarOpen(!sidebarOpen)}>Chats</button>}
        {ready && <div className="header-location">
          <span title={profile.address ?? ''}>{profile.address}, {supportedCity(profile.city)}</span>
          <button className="text-button" disabled={busyActions} onClick={() => setChangingLocation(true)}>Change location</button>
        </div>}
        {ready && <button className="quiet" disabled={busyActions} onClick={() => setEditing(true)}>Preferences</button>}
        {profile && <button className="quiet" aria-pressed={view === 'orders'} onClick={() => setView(view === 'orders' ? 'chat' : 'orders')}>Orders</button>}
        <button className="text-button" disabled={busyActions} onClick={signOut}>Sign out</button>
      </nav>}
    </header>
    {!token ? <AuthPanel onToken={signIn} /> : !profile ? <main className="loading">{error || 'Loading your profile…'}</main> : !ready && view === 'chat' ? null :
      <main className={`workspace${view === 'chat' && sidebarOpen ? ' workspace-with-history' : ''}${cartOpen ? '' : ' workspace-cart-collapsed'}`}>
        {view === 'chat' && sidebarOpen && <div id="conversation-sidebar" className="conversation-sidebar">
          <ConversationHistory token={token} active={conversation} revision={chatRevision} busy={busyActions}
            open={sidebarOpen} onOpen={(id) => void openConversation(id)} onNew={newChat} onOrders={() => setView('orders')}
            onChanged={(thread, id) => {
              if (id !== conversation) return
              if (thread) setTitle(thread.title)
              else newChat()
            }} />
        </div>}
        {view === 'orders' ? <OrderHistory token={token} revision={`${historyRevision}|${terminalOrders}`} tracked={tracking.orders}
          actions={orderActions} notice={orderNotice} actionError={orderError} onBack={() => setView('chat')} /> : <section className="chat" aria-label="Genie chat">
          <div className="chat-title"><h2>{title}</h2>
            {!sidebarOpen && <button className="text-button" disabled={busyActions} onClick={newChat}>New chat</button>}
            <button className="quiet cart-mobile-toggle" aria-expanded={cartOpen} aria-controls="cart-and-orders" onClick={() => setCartOpen(!cartOpen)}>Cart</button>
          </div>
          <div className="conversation" ref={history} role="log" aria-live="polite">
            {before && conversation && <button className="quiet" disabled={loadingThread} onClick={() => void openConversation(conversation, true)}>Load older messages</button>}
            {loadingThread && !messages.length && <p role="status">Opening conversation…</p>}
            {messages.length === 0 && !loadingThread && <div className="welcome">
              <h1>What sounds<br />good today?</h1>
              <p>Tell Genie what you’re craving.</p>
              <div className="suggestions">
                {suggestions(profile).map((suggestion) => <button key={suggestion} disabled={busyActions} onClick={() => void send(suggestion)}>{suggestion} <span aria-hidden="true">↗</span></button>)}
              </div>
            </div>}
            {messages.map((message, index) => <article key={message.id ?? index} className={`message ${message.role}`}>
              {message.role === 'genie' && <span className="speaker">Genie</span>}
              {!message.components?.some((component) => component.type === 'restaurant_recommendations' || component.type === 'dish_recommendations') && <p>{message.text}</p>}
              {message.components?.map((component, componentIndex) => component.type === 'clarification_options' ? (
                <div className="suggestions clarification" key={componentIndex}>
                  {component.options.map((option) => <button key={option} disabled={busyActions || Boolean(component.diet_choices && index !== latestReply)} onClick={() => void send(option, undefined, component.diet_choices?.[option])}>{option}</button>)}
                  <button disabled={busyActions} onClick={() => {
                    if (component.custom_prefix) setDraft(component.custom_prefix)
                    composer.current?.focus()
                  }}>{component.custom_label ?? 'Type my own choice'}</button>
                </div>
              ) : component.type === 'order_cards' ? <div className="chat-orders" key={componentIndex}>
                {component.orders.map((order) => <SummaryCard key={order.order_id}
                  order={tracking.orders.find((tracked) => tracked.order_id === order.order_id) ?? order}
                  actions={orderActions} cancellation={component.intent === 'cancel'} />)}
                <ReorderNotice lines={component.reorder_lines} />
                <button className="quiet" onClick={() => setView('orders')}>Open order history</button>
              </div> : <RestaurantCards key={componentIndex} component={component} profile={profile} token={token}
                conversation={conversation} revision={menuContext} busy={busyActions} cart={cart} editCart={editCart}
                selected={selected?.dish_id} selectDish={conversation ? selectDish : undefined}
                more={index === latestReply ? () => void send('Show more restaurants') : undefined} />)}
              {message.scopeNotice && message.components?.some((component) =>
                component.type === 'restaurant_recommendations' || component.type === 'dish_recommendations'
              ) && <p className="muted">{message.scopeNotice}</p>}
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
            {dietaryOrder && <div className="dietary-order">
              <span role="status">{dietaryOrder.label}</span>
              <button className="text-button" disabled={busyActions} onClick={() => void send('Use my saved preferences', undefined, 'personal')}>Use my saved preferences</button>
            </div>}
            {selected?.dish_name && <p className="chat-selection" role="status">Selected · {selected.quantity} × {selected.dish_name}</p>}
            <form className="composer" onSubmit={(event) => { event.preventDefault(); void send(draft) }}>
              <input ref={composer} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Ask Genie for a meal…" aria-label="Message Genie" maxLength={2000} />
              <button className="primary" disabled={busyActions || !draft.trim()}>Send <span aria-hidden="true">↑</span></button>
            </form>
          </div>
        </section>}
        <aside id="cart-and-orders" className="cart-panel" aria-label="Cart and tracking">
          <div className="section-heading"><h2>Your cart</h2><span className="cart-count">{cart?.items.reduce((total, item) => total + item.quantity, 0) ?? 0}</span></div>
          {ready && <p className="cart-location muted">{profile.address}, {supportedCity(profile.city)}</p>}
          {view === 'chat' && orderError && <p className="error" role="alert">{orderError}</p>}
          {view === 'chat' && <ReorderNotice lines={orderNotice} />}
          {!cart?.items.length ? <p className="muted">Your cart is empty.</p> : <>
            <p className="restaurant">{cart.restaurant_name}</p>
            {!canCheckoutCart && scopedCart && <p className="muted">
              {scopedCart.conversation_id !== conversation ? <>
                This cart belongs to another chat. <button className="text-button" disabled={busyActions}
                  onClick={() => void openConversation(scopedCart.conversation_id)}>Open its chat</button>
              </> : canEditCartQuantity ? 'Select a dish from this cart’s recipient group to resume checkout.'
                : 'This temporary order has ended. Remove its items to start another order.'}
            </p>}
            <ul className="cart-items">{cart.items.map((item) => <li key={item.dish_id}>
              <div>{item.name}<div className="cart-line-actions">
                <div className="stepper" role="group" aria-label={`Cart quantity for ${item.name}`}>
                  <button disabled={busyActions || !canEditCartQuantity || item.quantity <= 1} onClick={() => setQuantity(item.dish_id, item.quantity - 1)} aria-label={`Decrease ${item.name} quantity`}>−</button>
                  <output>{item.quantity}</output>
                  <button disabled={busyActions || !canEditCartQuantity || item.quantity >= 99} onClick={() => setQuantity(item.dish_id, item.quantity + 1)} aria-label={`Increase ${item.name} quantity`}>+</button>
                </div>
                <button className="text-button" disabled={busyActions} onClick={() => setQuantity(item.dish_id, 0)} aria-label={`Remove ${item.name}`}>Remove</button>
              </div></div><strong>{money(item.subtotal_paise)}</strong>
            </li>)}</ul>
            <dl className="totals">
              <div><dt>Subtotal</dt><dd>{money(cart.subtotal_paise)}</dd></div>
              <div><dt>Delivery</dt><dd>{money(cart.delivery_fee_paise)}</dd></div>
              {cart.eta_minutes !== null && <div><dt>Estimated arrival</dt><dd>{cart.eta_minutes} min</dd></div>}
              <div className="grand-total"><dt>Total</dt><dd>{money(cart.total_paise)}</dd></div>
              <div><dt>{cart.total_paise > cart.budget_paise ? 'Over budget' : 'Remaining budget'}</dt><dd>{money(Math.abs(cart.budget_paise - cart.total_paise))}</dd></div>
            </dl>
            {canCheckoutCart && (preview && stage ? <div className="approval">
              <button className="primary" disabled={busyActions} onClick={() => void send(stage === 'high_value' ? 'Confirm high-value order' : 'Confirm order', { confirmation_id: preview.confirmation_id, approval_stage: stage })}>
                {stage === 'high_value' ? `Confirm again · ${money(preview.cart.total_paise)}` : `Confirm · ${money(preview.cart.total_paise)}`}
              </button>
              <button className="quiet" disabled={busyActions} onClick={() => void send('No')}>Decline</button>
            </div> : <button className="quiet" disabled={busyActions} onClick={() => {
              if (!ready || view === 'orders') { setView('chat'); return }
              void send('Preview order')
            }}>{!ready ? 'Set delivery address' : view === 'orders' ? 'Review cart in Genie' : 'Preview order'}</button>)}
          </>}
          {(tracking.orders.length > 0 || tracking.error) && <section className="tracking-panel" ref={trackingPanel} tabIndex={-1} aria-label="Order tracking">
            <h2>Order tracking</h2>
            {tracking.error && <p className="error" role="alert">{tracking.error}</p>}
            {tracking.orders.map((order) => <TrackingCard key={order.order_id} order={order} actions={orderActions}
              onDismiss={() => tracking.dismiss(order.order_id)} />)}
          </section>}
        </aside>
      </main>}
    {profile && ((!ready && view === 'chat') || changingLocation) && <LocationDialog profile={profile} token={token} onSave={saveProfile}
      onClose={ready ? () => setChangingLocation(false) : undefined} onViewOrders={!ready ? () => setView('orders') : undefined} />}
    {editing && profile && <ProfileDialog profile={profile} onClose={() => setEditing(false)} onSave={saveProfile} />}
    {orderDialog && <OrderDialog key={orderDialog.id} token={token} id={orderDialog.id} cancelling={orderDialog.cancelling}
      tracked={tracking.orders.find((order) => order.order_id === orderDialog.id)}
      onClose={() => setOrderDialog(undefined)} onAskCancel={() => setOrderDialog({ ...orderDialog, cancelling: true })}
      onCancelled={(order) => {
        tracking.update([order])
        setHistoryRevision((revision) => revision + 1)
        setOrderDialog({ id: order.order_id, cancelling: false })
      }} />}
  </>
}
