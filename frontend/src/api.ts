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

function apiError(result: { detail?: string | { message?: string } | { msg?: string }[] }, status: number): Error {
  const detail = result.detail
  const message = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail[0]?.msg : detail?.message
  return new Error(message ?? `Request failed (${status})`)
}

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
  if (!response.ok) throw apiError(result, response.status)
  return result as T
}

type ChatEvent =
  | { type: 'tool_started'; data: { name: string } }
  | { type: 'tool'; data: ToolEvent }
  | { type: 'cart'; data: Cart }
  | { type: 'delta'; data: { text: string } }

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
