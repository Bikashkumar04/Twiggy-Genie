export type Diet = 'veg' | 'jain' | 'eggetarian' | 'nonveg'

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
  subtotal_paise: number
}

export interface Cart {
  version: number
  restaurant_name: string | null
  items: CartLine[]
  subtotal_paise: number
  delivery_fee_paise: number
  total_paise: number
  eta_minutes: number | null
}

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
}

export interface ChatInput {
  message: string
  conversation_id?: string
  confirmation_id?: string
  approval_stage?: ApprovalStage
}

export interface Order {
  order_id: string
  status: string
  history: { status: string; occurred_at: string }[]
}

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')

export async function api<T>(path: string, token?: string, method = 'GET', data?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (data !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(`${apiBase}/api${path}`, {
    method,
    headers,
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  const result = await response.json()
  if (!response.ok) {
    const detail = result.detail
    const message = typeof detail === 'string' ? detail : detail?.message ?? detail?.[0]?.msg
    throw new Error(message ?? `Request failed (${response.status})`)
  }
  return result as T
}
