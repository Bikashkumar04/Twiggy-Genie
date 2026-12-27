import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { app, click, openBrowserWithToken, setField, textVisible, waitFor } from './browser.mjs'

const identity = { email: `conversation-test-${randomUUID()}@example.com`, password: randomUUID() }
const profile = { address: '14 MG Road, Ashok Nagar, 560001', city: 'Bengaluru', diet: 'veg', allergens: [], budget: 500 }
const signup = await fetch(`${app}/api/auth/signup`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...identity, profile }),
})
assert.equal(signup.status, 201)
const { token } = await signup.json()
const browser = await openBrowserWithToken(token)

async function send(message) {
  await setField(browser, '[aria-label="Message Genie"]', message)
  await click(browser, 'Send', '.composer button')
}

async function showSidebar() {
  if (!await browser.evaluate('!!document.querySelector("#conversation-sidebar")')) await click(browser, 'Chats', 'header button')
}

try {
  await textVisible(browser, 'What sounds')
  await send('Vegetarian food under ₹300')
  await click(browser, 'Select dish', '.featured-dish button')
  await waitFor(browser, 'document.querySelector(".chat-selection")?.textContent.includes("Selected")')
  await click(browser, 'Add to cart', '.featured-dish button')
  await textVisible(browser, '1 in cart')
  await browser.reload()
  await waitFor(browser, '!!document.querySelector(".featured-dish") && !!document.querySelector(".chat-selection")')
  assert.equal(await browser.evaluate('document.querySelector(".cart-count").textContent'), '1')

  await showSidebar()
  await click(browser, 'New chat', '.chat-history button')
  await send('Show me restaurants')
  await showSidebar()
  await waitFor(browser, 'document.querySelectorAll(".history-thread").length === 2')
  await click(browser, 'Vegetarian food under', '.history-thread')
  await textVisible(browser, 'Selected')
  await showSidebar()
  await waitFor(browser, '!!document.querySelector("li:has([aria-current=page]) summary")')
  await browser.evaluate('document.querySelector("li:has([aria-current=page]) summary").click()')
  await click(browser, 'Rename', 'li:has([aria-current=page]) .history-actions[open] button')
  await setField(browser, '.chat-history dialog input', 'My saved shortlist')
  await click(browser, 'Save title', '.chat-history dialog button')
  await textVisible(browser, 'My saved shortlist')
  await setField(browser, '.chat-history input[type=search]', 'vegetarian')
  await waitFor(browser, 'document.querySelectorAll(".history-thread").length === 1')
  await click(browser, 'Sign out', 'header button')
  await textVisible(browser, 'Sign in')
  await setField(browser, 'input[name=email]', identity.email)
  await setField(browser, 'input[name=password]', identity.password)
  await click(browser, 'Sign in', '.auth-card button.primary')
  await textVisible(browser, 'My saved shortlist')
  assert.equal(await browser.evaluate('document.querySelector(".cart-count").textContent'), '1')
  await showSidebar()
  await waitFor(browser, '!!document.querySelector("li:has([aria-current=page]) summary")')
  await browser.evaluate('document.querySelector("li:has([aria-current=page]) summary").click()')
  await click(browser, 'Delete', 'li:has([aria-current=page]) .history-actions[open] button')
  await click(browser, 'Delete conversation', '.chat-history dialog button')
  await textVisible(browser, 'What sounds')
  assert.equal(await browser.evaluate('document.querySelector(".cart-count").textContent'), '1')
  console.log('PASS streamed chat, selection, history sidebar, refresh, switch, rename, search, sign-in and delete without cart replay')
} finally {
  await browser.close()
}
