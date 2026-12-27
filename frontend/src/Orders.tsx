import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { Order, OrderFilter, OrderPage, OrderStatus, OrderSummary, ReorderLine } from './api'
import { errorText, money } from './RestaurantCards'

const stages: OrderStatus[] = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']
const labels: Record<OrderStatus, string> = {
  PLACED: 'Placed', ACCEPTED: 'Accepted', PREPARING: 'Preparing',
  OUT_FOR_DELIVERY: 'Out for delivery', DELIVERED: 'Delivered', CANCELLED: 'Cancelled',
}
const filters: [OrderFilter, string][] = [
  ['all', 'All orders'], ['active', 'Active orders'], ['delivered', 'Delivered orders'], ['cancelled', 'Cancelled orders'],
]
const dateTime = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
const timestamp = (value: string) => dateTime.format(new Date(value))
export const activeOrder = (order: OrderSummary) => order.status !== 'DELIVERED' && order.status !== 'CANCELLED'

async function trackOrders(ids: string[], token: string, signal?: AbortSignal) {
  const orders: Order[] = []
  for (let index = 0; index < ids.length; index += 50) {
    orders.push(...await api<Order[]>('/orders/track', token, 'POST', { order_ids: ids.slice(index, index + 50) }, signal))
  }
  return orders
}

export function useOrderTracking(token: string, revision: number) {
  const [state, setState] = useState<{ token: string; orders: Order[] }>({ token: '', orders: [] })
  const [error, setError] = useState('')
  const orders = state.token === token ? state.orders : []

  function update(incoming: Order[]) {
    setState((current) => {
      const found = new Map(current.token === token ? current.orders.map((order) => [order.order_id, order]) : [])
      for (const order of incoming) {
        const existing = found.get(order.order_id)
        if (!existing || existing.history.length <= order.history.length && activeOrder(existing)) {
          found.set(order.order_id, order)
        }
      }
      return { token, orders: [...found.values()].sort((a, b) => b.placed_at.localeCompare(a.placed_at)) }
    })
  }

  useEffect(() => {
    if (!token) {
      setState({ token: '', orders: [] })
      setError('')
      return
    }
    const controller = new AbortController()
    const { signal } = controller
    let retry: ReturnType<typeof setTimeout> | undefined
    async function load() {
      let offset: number | null = 0
      const ids: string[] = []
      do {
        const page: OrderPage = await api<OrderPage>(`/orders?status=active&limit=50&offset=${offset}`, token, 'GET', undefined, signal)
        ids.push(...page.orders.map((order) => order.order_id))
        offset = page.next_offset
      } while (offset !== null)
      const found = await trackOrders(ids, token, signal)
      if (!signal.aborted) { update(found); setError('') }
    }
    function bootstrap() {
      void load().catch((error) => {
        if (signal.aborted) return
        setError(errorText(error))
        retry = setTimeout(bootstrap, 4000)
      })
    }
    bootstrap()
    return () => { controller.abort(); clearTimeout(retry) }
  }, [token, revision])

  const activeIds = orders.filter(activeOrder).map((order) => order.order_id).sort().join(',')
  useEffect(() => {
    if (!token || !activeIds) return
    const controller = new AbortController()
    const { signal } = controller
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const found = await trackOrders(activeIds.split(','), token, signal)
        if (!signal.aborted) { update(found); setError('') }
      } catch (error) {
        if (!signal.aborted) setError(errorText(error))
      } finally {
        if (!signal.aborted) timer = setTimeout(poll, 4000)
      }
    }
    timer = setTimeout(poll, 4000)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [token, activeIds])

  return { orders, error, update, dismiss: (id: string) => setState((current) => ({
    ...current, orders: current.orders.filter((order) => order.order_id !== id),
  })) }
}

function Badge({ status }: { status: OrderStatus }) {
  return <span className="order-badge" data-status={status}>{labels[status]}</span>
}

function Timeline({ order }: { order: Order }) {
  const events = new Map(order.history.map((event) => [event.status, event]))
  const sequence: OrderStatus[] = order.status === 'CANCELLED' ? [...stages.filter((stage) => events.has(stage)), 'CANCELLED'] : stages
  return <ol className="order-timeline" aria-label="Status timeline">
    {sequence.map((stage) => {
      const event = events.get(stage)
      const current = stage === order.status
      return <li key={stage} data-stage={current ? 'current' : event ? 'complete' : 'upcoming'} aria-current={current ? 'step' : undefined}>
        <span>{labels[stage]}</span>{event && <time dateTime={event.occurred_at}>{timestamp(event.occurred_at)}</time>}
        {event?.reason && <small>{event.reason}</small>}
      </li>
    })}
  </ol>
}

type OrderActions = {
  onDetails: (id: string) => void
  onTrack: (id: string) => void
  onCancel: (id: string) => void
  onReorder: (id: string) => void
  busy: boolean
}

function CardHeader({ order }: { order: OrderSummary }) {
  return <>
    <div className="order-heading"><h3>{order.restaurant_name}</h3><Badge status={order.status} /></div>
    <p className="order-id"><span>Order </span>{order.order_id}</p>
    <time className="muted" dateTime={order.placed_at}>{timestamp(order.placed_at)}</time>
  </>
}

export function SummaryCard({ order, actions, cancellation }: { order: OrderSummary; actions: OrderActions; cancellation?: boolean }) {
  return <article className="order-card">
    <CardHeader order={order} />
    <ul className="order-items">{order.items.map((item) => <li key={item.dish_id}>{item.quantity} × {item.name}</li>)}</ul>
    <strong>{money(order.total_paise)}</strong>
    <div className="order-actions">
      <button className="quiet" onClick={() => actions.onDetails(order.order_id)}>View details</button>
      {activeOrder(order) && <button className="quiet" onClick={() => actions.onTrack(order.order_id)}>Track order</button>}
      {cancellation && order.can_cancel && <button className="quiet" onClick={() => actions.onCancel(order.order_id)}>Cancel order</button>}
      {!activeOrder(order) && order.items.length > 0 && <button className="quiet" disabled={actions.busy} onClick={() => actions.onReorder(order.order_id)}>Reorder</button>}
    </div>
  </article>
}

export function TrackingCard({ order, actions, onDismiss }: { order: Order; actions: OrderActions; onDismiss: () => void }) {
  return <article className="order-card tracking-card" id={`tracked-${order.order_id}`} tabIndex={-1} aria-label={`Tracking order ${order.order_id}`}>
    <CardHeader order={order} />
    <ul className="order-items">{order.items.map((item) => <li key={item.dish_id}>{item.quantity} × {item.name}</li>)}</ul>
    <strong>{money(order.total_paise)}</strong>
    <p className="muted">{order.delivery?.address ? `${order.delivery.address}, ${order.delivery.city}` : 'Delivery address unavailable'}</p>
    <p className="muted">Estimated delivery {order.eta_minutes} min · Simulated tracking</p>
    {order.simulated_seconds_remaining != null && <p className="muted">Demo delivery in about {order.simulated_seconds_remaining}s</p>}
    <Timeline order={order} />
    <div className="order-actions">
      <button className="quiet" onClick={() => actions.onDetails(order.order_id)}>View details</button>
      {order.can_cancel && <button className="quiet" onClick={() => actions.onCancel(order.order_id)}>Cancel order</button>}
      {!activeOrder(order) && <button className="text-button" onClick={onDismiss}>Dismiss</button>}
    </div>
  </article>
}

export function ReorderNotice({ lines }: { lines: ReorderLine[] }) {
  if (!lines.length) return null
  return <ul className="reorder-notice" aria-label="Reorder changes">{lines.map((line) => <li key={line.dish_id}>
    <strong>{line.quantity} × {line.name}</strong>
    <span>{line.outcome === 'added' ? 'Added to cart' : line.reason ?? 'Unavailable'}</span>
    {line.current_price_paise != null && line.current_price_paise !== line.previous_price_paise &&
      <span>Price per item changed from {money(line.previous_price_paise)} to {money(line.current_price_paise)}</span>}
  </li>)}</ul>
}

export function OrderHistory({ token, revision, tracked, actions, notice, actionError, onBack }: {
  token: string; revision: string; tracked: Order[]; actions: OrderActions; notice: ReorderLine[]; actionError: string; onBack: () => void
}) {
  const [filter, setFilter] = useState<OrderFilter>('all')
  const [page, setPage] = useState<OrderPage | null>(null)
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const pending = useRef(false)
  const loadedQuery = useRef('')
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const query = `${token}|${filter}|${revision}`
    const next = loadedQuery.current === query ? offset : 0
    if (next === 0) setPage(null)
    if (next !== offset) setOffset(0)
    pending.current = true
    setError('')
    api<OrderPage>(`/orders?status=${filter}&offset=${next}`, token, 'GET', undefined, signal).then((data) => {
      if (signal.aborted) return
      loadedQuery.current = query
      setPage((current) => ({
        ...data, orders: next > 0 && current ? [...new Map([...current.orders, ...data.orders].map((order) => [order.order_id, order])).values()] : data.orders,
      }))
    }).catch((error) => { if (!signal.aborted) setError(errorText(error)) })
      .finally(() => { if (!signal.aborted) pending.current = false })
    return () => controller.abort()
  }, [token, filter, revision, offset, retry])
  const latest = new Map(tracked.map((order) => [order.order_id, order]))
  const visible = page?.orders.map((order) => latest.get(order.order_id) ?? order)
    .filter((order) => filter === 'all' || (filter === 'active' ? activeOrder(order) : order.status.toLowerCase() === filter))
  return <section className="order-history" aria-label="Order history">
    <div className="section-heading"><h1>Orders</h1><button className="quiet" onClick={onBack}>Back to Genie</button></div>
    <div className="order-filters" aria-label="Filter orders">{filters.map(([value, label]) =>
      <button className="quiet" key={value} aria-pressed={filter === value} onClick={() => { setFilter(value); setOffset(0) }}>{label}</button>,
    )}</div>
    <ReorderNotice lines={notice} />
    {actionError && <p className="error" role="alert">{actionError}</p>}
    {error && <div className="order-actions"><p className="error" role="alert">{error}</p><button className="quiet" onClick={() => setRetry(retry + 1)}>Try again</button></div>}
    {!page && !error && <p role="status" className="muted">Loading orders…</p>}
    {visible?.length === 0 && <p className="muted">There are no orders in this view.</p>}
    <div className="order-grid">{visible?.map((order) => <SummaryCard key={order.order_id} order={order} actions={actions} />)}</div>
    {page?.next_offset != null && <button className="quiet" onClick={() => { if (!pending.current && page.next_offset != null) setOffset(page.next_offset) }}>Load more orders</button>}
  </section>
}

export function OrderDialog({ token, id, tracked, cancelling, onClose, onAskCancel, onCancelled }: {
  token: string; id: string; tracked?: Order; cancelling: boolean; onClose: () => void;
  onAskCancel: () => void; onCancelled: (order: Order) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [loaded, setLoaded] = useState<Order>()
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    const controller = new AbortController()
    api<Order>(`/orders/${id}`, token, 'GET', undefined, controller.signal).then(setLoaded)
      .catch((error) => { if (!controller.signal.aborted) setError(errorText(error)) })
    return () => controller.abort()
  }, [id, token])
  const order = tracked && (!loaded || tracked.history.length >= loaded.history.length) ? tracked : loaded
  async function cancel() {
    setBusy(true)
    setError('')
    try {
      const updated = await api<Order>(`/orders/${id}/cancel`, token, 'POST', { confirmed: true, reason: reason.trim() || undefined })
      setLoaded(updated)
      onCancelled(updated)
    } catch (error) {
      setError(errorText(error))
    } finally {
      setBusy(false)
    }
  }
  return <dialog ref={dialog} className="order-dialog" aria-labelledby="order-dialog-title" onCancel={(event) => {
    event.preventDefault()
    if (!busy) onClose()
  }}>
    <div className="section-heading"><h2 id="order-dialog-title">{cancelling ? 'Cancel order?' : 'Order details'}</h2>
      <button className="quiet" disabled={busy} onClick={onClose}>Close</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {!order && !error && <p role="status">Loading order…</p>}
    {order && <>
      <CardHeader order={order} />
      {cancelling ? order.can_cancel ? <form onSubmit={(event) => { event.preventDefault(); void cancel() }}>
        <label>Reason (optional)<input value={reason} maxLength={250} onChange={(event) => setReason(event.target.value)} /></label>
        <button className="primary" disabled={busy}>{busy ? 'Cancelling…' : 'Confirm cancellation'}</button>
      </form> : <p className="muted">This order can no longer be cancelled.</p> : <>
        <ul className="order-items order-breakdown">{order.items.map((item) => <li key={item.dish_id}>
          <span>{item.name}<small>{item.quantity} × {money(item.unit_price_paise)}</small></span><strong>{money(item.subtotal_paise)}</strong>
        </li>)}</ul>
        <dl className="totals">
          <div><dt>Subtotal</dt><dd>{money(order.subtotal_paise)}</dd></div>
          <div><dt>Delivery fee</dt><dd>{money(order.delivery_fee_paise)}</dd></div>
          <div className="grand-total"><dt>Total paid</dt><dd>{money(order.total_paise)}</dd></div>
        </dl>
        <p>{order.delivery?.address ? `${order.delivery.address}, ${order.delivery.city}` : 'Delivery address unavailable'}</p>
        <p className="muted">Estimated delivery {order.eta_minutes} min · Simulated tracking</p>
        {order.simulated_seconds_remaining != null && <p className="muted">Demo delivery in about {order.simulated_seconds_remaining}s</p>}
        <Timeline order={order} />
        {order.can_cancel && <button className="quiet" onClick={onAskCancel}>Cancel order</button>}
      </>}
    </>}
  </dialog>
}
