import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { app, click, openBrowserWithToken, setField, textVisible, waitFor } from './browser.mjs'

async function openBrowser(geolocation) {
  const account = await fetch(`${app}/api/auth/signup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: `menu-test-${randomUUID()}@example.com`, password: randomUUID() }),
  })
  assert.equal(account.status, 201)
  const { token } = await account.json()
  const browser = await openBrowserWithToken(token)
  await textVisible(browser, 'Delivery location')
  await browser.evaluate(`(() => {
    Object.defineProperty(navigator, 'geolocation', { value: {
      getCurrentPosition: (success, failure) => {
        window.locationRequests = (window.locationRequests ?? 0) + 1;
        if (${JSON.stringify(geolocation)} === 'denied') failure({ code: 1 });
        else success({ coords: { latitude: 12.97, longitude: 77.59 } });
      },
    }});
    const originalFetch = window.fetch.bind(window);
    window.fetch = (url, options) => {
      if (url === '/api/location/geocode') return Promise.resolve(Response.json(null));
      if (url === '/api/location/reverse') return Promise.resolve(Response.json({
        ...JSON.parse(options.body), city: 'Bangalore', house: '10',
        street: 'MG Road', locality: 'Ashok Nagar', pin: '560001',
      }));
      return originalFetch(url, options);
    };
  })()`)
  return browser
}

const manual = await openBrowser('denied')
try {
  await click(manual, 'Use my current location')
  await textVisible(manual, 'Location permission was denied')
  for (const [name, value] of Object.entries({ house: '14', street: 'MG Road', locality: 'Ashok Nagar', pin: '560001' })) {
    await setField(manual, `input[name="${name}"]`, value)
  }
  await click(manual, 'Confirm delivery address')
  await textVisible(manual, '14, MG Road')
  await manual.reload()
  await textVisible(manual, '14, MG Road')
  assert.equal(await manual.evaluate('document.querySelectorAll("dialog[open]").length'), 0)
  assert.equal(await manual.evaluate('window.locationRequests ?? 0'), 0)
  console.log('PASS geolocation denial, manual address, saved address reuse')
} finally {
  await manual.close()
}

const detected = await openBrowser('granted')
try {
  await click(detected, 'Use my current location')
  await textVisible(detected, 'Review the approximate address')
  await click(detected, 'Confirm delivery address')
  await textVisible(detected, '10, MG Road')
  await click(detected, 'Preferences')
  await textVisible(detected, 'Food preferences')
  await setField(detected, 'input[name="budget"]', '1500')
  await click(detected, 'Save preferences')
  await waitFor(detected, '!document.querySelector("dialog[open]")')
  await click(detected, 'Nearby restaurants')
  await click(detected, 'View menu')
  await textVisible(detected, 'Menu filter')
  await setField(detected, '.menu-filter select', 'price')
  await click(detected, 'Add to cart', '.menu-body button')
  await textVisible(detected, '1 in cart')
  await waitFor(detected, 'Boolean(document.querySelector(".cart-items button[aria-label^=Increase]:not(:disabled)"))')
  const increment = '.cart-items button[aria-label^=Increase]'
  await detected.evaluate(`document.querySelector(${JSON.stringify(increment)}).click()`)
  await textVisible(detected, '2 in cart')
  await click(detected, 'Preview order')
  await textVisible(detected, 'Would you like me to place this order?')
  assert.equal(await detected.evaluate('document.querySelectorAll(".order-status").length'), 0)
  console.log('PASS geolocation review, restaurant selection, expandable menu, cart quantity, checkout preview')
} finally {
  await detected.close()
}
