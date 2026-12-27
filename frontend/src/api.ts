export type Diet = 'veg' | 'jain' | 'eggetarian' | 'nonveg'
export type DietChoice = 'guest' | 'this_order' | 'both' | 'keep' | 'personal'
export type OrderRecipient = 'self' | 'guest'
export interface DietaryCardScope {
  order_scope_id: string
  recipient: OrderRecipient
}
export interface DietaryOrder {
  scope_id: string
  recipient: OrderRecipient | null
  label: string
}

export interface Profile {
  user_id: string
  address: string | null
  city: string
  diet: Diet
  allergens: string[]
  budget: number
  latitude?: number | null
  longitude?: number | null
}

export interface CartLine {
  dish_id: string
  name: string
  quantity: number
  unit_price_paise: number
  subtotal_paise: number
}

export interface Cart {
  version: number
  budget_paise: number
  restaurant_id: string | null
  restaurant_name: string | null
  items: CartLine[]
  subtotal_paise: number
  delivery_fee_paise: number
  total_paise: number
  eta_minutes: number | null
  dietary_order?: { scope_id: string; conversation_id: string; recipient: OrderRecipient; diet: Diet | 'any' } | null
}

export interface Restaurant {
  id: string
  name: string
  cuisine: string
  rating: number
  is_open: boolean
  open_hours: string
}

export interface Dish {
  id: string
  name: string
  veg_type: 'veg' | 'egg' | 'nonveg'
  jain_friendly: boolean
  allergens: string[]
  price_paise: number
  prep_minutes: number
  eta_minutes: number
  spice_level: number
  rating: number
}

export interface RestaurantMatch {
  restaurant: Restaurant
  matching_dish: Dish
  compatible_dish_count: number | null
  starting_price_paise: number | null
  distance_km: number | null
  distance_estimated: boolean
}

export interface Menu {
  restaurant: Restaurant
  dishes: Dish[]
}

export type GenieComponent =
  | ({ type: 'restaurant_recommendations' | 'dish_recommendations'; heading: string; matches: RestaurantMatch[]; servings: number; has_more: boolean; delivery_fee_paise: number | null } & Partial<DietaryCardScope>)
  | { type: 'clarification_options'; options: string[]; custom_label?: string; custom_prefix?: string; diet_choices?: Record<string, DietChoice> | null }
  | { type: 'order_cards'; orders: OrderSummary[]; intent: 'track' | 'history' | 'last' | 'cancel' | 'reorder'; reorder_lines: ReorderLine[] }

export type CartEdit =
  | { operation: 'add' | 'set'; dish_id: string; quantity: number }
  | { operation: 'remove'; dish_id: string }

export interface Preview {
  confirmation_id: string
  expires_at: string
  cart: Cart
}

export type ApprovalStage = 'preview' | 'high_value'

export interface ToolEvent {
  name: string
  ok: boolean
}

export interface GenieReply {
  conversation_id: string
  message: string
  cart: Cart | null
  tools: ToolEvent[]
  preview: Preview | null
  approval_stage: ApprovalStage | null
  order_id: string | null
  components?: GenieComponent[]
  menu_context?: string
  title?: string
  scope_notice?: string | null
  selection?: DishSelection | null
  dietary_order?: DietaryOrder | null
}

export interface DishSelection extends Partial<DietaryCardScope> {
  restaurant_id: string
  dish_id: string
  dish_name?: string
  quantity: number
  dietary_order?: DietaryOrder | null
}

export interface ThreadSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
}

export interface ThreadList { conversations: ThreadSummary[]; next_offset: number | null }

export interface ThreadDetail extends ThreadSummary {
  messages: { id: string; role: 'user' | 'assistant'; content: string; data: { tools?: ToolEvent[]; components?: GenieComponent[]; scope_notice?: string | null } }[]
  before: number | null
  pending: { preview: Preview; challenge_id: string | null } | null
  menu_context: string
  selection: DishSelection | null
  dietary_order?: DietaryOrder | null
}

export interface ChatInput {
  message: string
  conversation_id?: string
  confirmation_id?: string
  approval_stage?: ApprovalStage
  diet_choice?: DietChoice
}

export type OrderStatus = 'PLACED' | 'ACCEPTED' | 'PREPARING' | 'OUT_FOR_DELIVERY' | 'DELIVERED' | 'CANCELLED'
export type OrderFilter = 'all' | 'active' | 'delivered' | 'cancelled'

export interface OrderSummary {
  order_id: string
  restaurant_id: string
  restaurant_name: string
  status: OrderStatus
  placed_at: string
  eta_minutes: number
  subtotal_paise: number
  delivery_fee_paise: number
  total_paise: number
  items: CartLine[]
  can_cancel: boolean
  simulated_seconds_remaining?: number | null
}

export interface Order extends OrderSummary {
  delivery: { city: string; address: string | null } | null
  history: { status: OrderStatus; occurred_at: string; reason?: string | null }[]
}

export interface OrderPage { orders: OrderSummary[]; next_offset: number | null }

export interface ReorderLine {
  dish_id: string
  name: string
  quantity: number
  previous_price_paise: number
  current_price_paise: number | null
  outcome: 'added' | 'skipped'
  reason: string | null
}

export interface ReorderResult { cart: Cart; lines: ReorderLine[] }

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')

function apiError(result: { detail?: string | { message?: string } | { msg?: string }[] }, status: number): Error {
  const detail = result.detail
  const message = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail[0]?.msg : detail?.message
  return new Error(message ?? `Request failed (${status})`)
}

export async function api<T>(path: string, token?: string, method = 'GET', data?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (data !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(`${apiBase}/api${path}`, {
    method,
    signal,
    headers,
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  if (response.status === 204) return undefined as T
  const result = await response.json()
  if (!response.ok) throw apiError(result, response.status)
  return result as T
}

type ChatEvent =
  | { type: 'tool_started'; data: { name: string } }
  | { type: 'tool'; data: ToolEvent }
  | { type: 'cart'; data: Cart }
  | { type: 'delta' | 'final_text'; data: { text: string } }

export async function streamChat(token: string, input: ChatInput, onEvent: (event: ChatEvent) => void): Promise<GenieReply> {
  const response = await fetch(`${apiBase}/api/genie/chat/stream`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(input),
  })
  if (!response.ok) throw apiError(await response.json(), response.status)
  if (!response.body) throw new Error('The chat stream is unavailable.')

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let remainder = ''
  try {
    while (true) {
      const next = await reader.read()
      if (next.done) break
      const frames = (remainder + next.value).split('\n\n')
      remainder = frames.pop() ?? ''
      for (const frame of frames) {
        const lines = frame.split('\n')
        const event = lines.find((line) => line.startsWith('event: '))?.slice(7)
        const body = lines.find((line) => line.startsWith('data: '))?.slice(6)
        if (!event || body === undefined) continue
        const data = JSON.parse(body)
        if (event === 'done') return data as GenieReply
        if (event === 'error') throw new Error(data.message)
        onEvent({ type: event, data } as ChatEvent)
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
  throw new Error('The chat stream ended before Genie finished.')
}
