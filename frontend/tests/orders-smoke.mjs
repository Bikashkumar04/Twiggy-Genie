import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { app, click, openBrowserWithToken, setField, textVisible, waitFor } from './browser.mjs'

const email = `order-test-${randomUUID()}@example.com`
const password = randomUUID()
const profile = { address: '14 MG Road, Ashok Nagar, 560001', city: 'Bengaluru', diet: 'veg', allergens: ['peanut'], budget: 1500 }

async function request(path, { token, data, method = data === undefined ? 'GET' : 'POST', status = 200 } = {}) {
  const response = await fetch(`${app}/api${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  const result = await response.json()
  assert.equal(response.status, status, `${path}: ${JSON.stringify(result)}`)
  return result
}

const { token } = await request('/auth/signup', { data: { email, password, profile }, status: 201 })
const { token: other } = await request('/eval/token', { data: { city: profile.city, diet: 'veg', allergens: [], budget: 1500 } })
const matches = await request('/restaurants?limit=1', { token })
const dish = matches[0].matching_dish
assert.ok(dish && !dish.allergens.includes('peanut'))
const add = () => request('/cart/items', { token, data: { dish_id: dish.id, quantity: 1 } })
await add()
const quote = await request('/orders/preview', { token, data: {} })
const first = await request('/orders', { token, data: { confirmation_id: quote.confirmation_id } })
await add()
const browser = await openBrowserWithToken(token)
try {
  await click(browser, 'Preview order')
  await click(browser, 'Confirm ·')
  await waitFor(browser, 'document.querySelectorAll(".tracking-card").length === 2')
  const { orders } = await request('/orders?status=active', { token })
  assert.equal(orders.length, 2)
  const second = orders.find((order) => order.order_id !== first.order_id)
  assert.ok(second)
  assert.equal((await request('/orders?limit=1', { token })).next_offset, 1)
  for (const [path, data] of [
    [`/orders/${second.order_id}`], [`/orders/${second.order_id}/cancel`, { confirmed: true }],
    [`/orders/${second.order_id}/reorder`, {}], ['/orders/track', { order_ids: [second.order_id] }],
  ]) await request(path, { token: other, data, status: 404 })
  await request(`/orders/${second.order_id}/cancel`, { token, data: {}, status: 422 })

  const chat = await request('/genie/chat', { token, data: { message: 'Where is my order?' } })
  assert.equal(chat.usage.input_tokens, 0)
  assert.equal(chat.components[0].type, 'order_cards')
  assert.equal(chat.components[0].orders.length, 2)
  const cancelIntent = await request('/genie/chat', { token, data: { message: 'Cancel my order' } })
  assert.equal(cancelIntent.components[0].intent, 'cancel')
  assert.equal((await request('/orders?status=active', { token })).orders.length, 2)

  await click(browser, 'Cancel order', `[aria-label="Tracking order ${second.order_id}"] button`)
  await textVisible(browser, 'Cancel order?')
  await setField(browser, '.order-dialog input', 'Smoke test cancellation')
  await click(browser, 'Confirm cancellation', '.order-dialog button')
  await textVisible(browser, 'Smoke test cancellation')
  await click(browser, 'Close', '.order-dialog button')
  const cancelled = await request(`/orders/${second.order_id}`, { token })
  assert.equal(cancelled.status, 'CANCELLED')
  assert.equal(cancelled.history.at(-1).reason, 'Smoke test cancellation')
  assert.deepEqual((await request(`/orders/${second.order_id}/cancel`, { token, data: { confirmed: true } })).history, cancelled.history)

  await browser.reload()
  await waitFor(browser, `!!document.querySelector('[aria-label="Tracking order ${first.order_id}"]')`)
  await click(browser, 'Sign out')
  await textVisible(browser, 'Sign in')
  await setField(browser, 'input[name="email"]', email)
  await setField(browser, 'input[name="password"]', password)
  await click(browser, 'Sign in', '.auth-card button.primary')
  await waitFor(browser, `!!document.querySelector('[aria-label="Tracking order ${first.order_id}"]')`)
  await browser.evaluate(`(() => {
    const original = window.fetch.bind(window)
    window.trackRequests = 0
    window.fetch = (...args) => {
      if (args[0] === '/api/orders/track') window.trackRequests++
      return original(...args)
    }
  })()`)
  await waitFor(browser, `!!document.querySelector('[aria-label="Tracking order ${first.order_id}"] [data-status="DELIVERED"]')`, 65000)
  const requestCount = await browser.evaluate('window.trackRequests')
  assert.ok(requestCount > 0)
  await delay(4200)
  assert.equal(await browser.evaluate('window.trackRequests'), requestCount)

  const detail = await request(`/orders/${first.order_id}`, { token })
  assert.deepEqual(detail.history.map((event) => event.status), ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'])
  assert.deepEqual(detail.history.map((event) => Date.parse(event.occurred_at)).sort((a, b) => a - b),
    detail.history.map((event) => Date.parse(event.occurred_at)))
  assert.equal(detail.delivery.address, profile.address)
  assert.equal(detail.items[0].unit_price_paise, dish.price_paise)
  assert.equal((await request(`/orders/${second.order_id}`, { token })).history.length, cancelled.history.length)
  await request(`/orders/${first.order_id}/cancel`, { token, data: { confirmed: true }, status: 422 })

  await click(browser, 'Orders', 'header button')
  await click(browser, 'Delivered orders')
  await click(browser, 'View details', '.order-history button')
  await textVisible(browser, 'Total paid')
  await click(browser, 'Close', '.order-dialog button')
  await click(browser, 'Reorder', '.order-history button')
  await textVisible(browser, 'Added to cart')
  assert.equal((await request('/cart', { token })).items[0].dish_id, dish.id)
  assert.equal((await request('/orders', { token })).orders.length, 2)
  console.log('PASS checkout, live polling, terminal polling cleanup, multiple orders, auth isolation, history, refresh and login, details, cancellation, reorder and chat')
} finally {
  await browser.close()
}
