import { setTimeout as delay } from 'node:timers/promises'

export const app = process.env.TWIGGY_TEST_URL ?? 'http://127.0.0.1:8000'
const chrome = process.env.TWIGGY_CHROME_URL ?? 'http://127.0.0.1:9222'

export async function openBrowserWithToken(token) {
  const tab = await (await fetch(`${chrome}/json/new?about:blank`, { method: 'PUT' })).json()
  const socket = new WebSocket(tab.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true })
    socket.addEventListener('error', reject, { once: true })
  })
  let sequence = 0
  const commands = new Map()
  socket.addEventListener('message', ({ data }) => {
    const { id, result, error } = JSON.parse(data)
    if (!commands.has(id)) return
    const { resolve, reject } = commands.get(id)
    commands.delete(id)
    if (error) reject(new Error(error.message))
    else resolve(result)
  })
  function command(method, params = {}) {
    const id = ++sequence
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        commands.delete(id)
        reject(new Error(`Browser did not respond to ${method}`))
      }, 10000)
      commands.set(id, {
        resolve(value) { clearTimeout(timeout); resolve(value) },
        reject(error) { clearTimeout(timeout); reject(error) },
      })
      socket.send(JSON.stringify({ id, method, params }))
    })
  }
  const browser = {
    async evaluate(expression) {
      const response = await command('Runtime.evaluate', { expression, returnByValue: true })
      if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description ?? expression)
      return response.result.value
    },
    reload: () => command('Page.reload'),
    async close() {
      socket.close()
      await fetch(`${chrome}/json/close/${tab.id}`)
    },
  }
  await command('Page.enable')
  await command('Page.navigate', { url: app })
  await waitFor(browser, `location.origin === ${JSON.stringify(new URL(app).origin)} && !!document.body`)
  if (token) {
    await browser.evaluate(`sessionStorage.setItem('twiggy.session', ${JSON.stringify(token)})`)
    await browser.reload()
  }
  return browser
}

export async function waitFor(browser, expression, timeout = 12000) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    if (await browser.evaluate(expression)) return
    await delay(150)
  }
  const page = await browser.evaluate('({url: location.href, text: document.body?.innerText.slice(0, 300)})')
  throw new Error(`Browser did not reach ${expression}. Page: ${JSON.stringify(page)}`)
}

export function textVisible(browser, text) {
  return waitFor(browser, `document.body?.innerText.includes(${JSON.stringify(text)})`)
}

export async function click(browser, text, selector = 'button') {
  const find = `[...document.querySelectorAll(${JSON.stringify(selector)})].find(b =>
    !b.disabled && b.getClientRects().length && b.textContent.trim().startsWith(${JSON.stringify(text)}))`
  await waitFor(browser, `Boolean(${find})`)
  await browser.evaluate(`${find}.click()`)
}

export async function setField(browser, selector, value) {
  await browser.evaluate(`(() => {
    const field = document.querySelector(${JSON.stringify(selector)});
    const prototype = field.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(prototype, 'value').set.call(field, ${JSON.stringify(value)});
    field.dispatchEvent(new Event(field.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
  })()`)
}
