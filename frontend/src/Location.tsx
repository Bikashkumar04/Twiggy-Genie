import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './api'
import type { Profile } from './api'
import { errorText } from './RestaurantCards'

export const cities = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune']
const aliases: Record<string, string> = { bangalore: 'bengaluru', 'new delhi': 'delhi', bombay: 'mumbai', madras: 'chennai', poona: 'pune' }

export function supportedCity(value: string) {
  const normalized = value.trim().toLowerCase().replace(/\s+/g, ' ')
  return cities.find((city) => city.toLowerCase() === (aliases[normalized] ?? normalized))
}

export function hasDeliveryAddress(profile: Profile) {
  return Boolean(profile.address?.trim() && supportedCity(profile.city))
}

type Coordinates = { latitude: number; longitude: number }
type Fields = { city: string; house: string; street: string; locality: string; pin: string }
export type DeliveryAddress = { address: string; city: string; latitude: number | null; longitude: number | null }

function currentCoordinates(): Promise<Coordinates> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('Location is unavailable in this browser. Enter your address manually.'))
      return
    }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => resolve({ latitude: coords.latitude, longitude: coords.longitude }),
      ({ code }) => reject(new Error(
        code === 1 ? 'Location permission was denied. Enter your address manually.' :
          code === 3 ? 'Finding your location timed out. Try again or enter your address manually.' :
            'Your location is unavailable. Enter your address manually.',
      )),
      { timeout: 8000, maximumAge: 0 },
    )
  })
}

export function LocationDialog({ profile, token, onSave, onClose, onViewOrders }: {
  profile: Profile; token: string; onSave: (address: DeliveryAddress) => Promise<void>; onClose?: () => void; onViewOrders?: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [showForm, setShowForm] = useState(false)
  const [fields, setFields] = useState<Fields>({
    city: supportedCity(profile.city) ?? '', house: '', street: '', locality: '', pin: '',
  })
  const [detected, setDetected] = useState<(Coordinates & Fields) | null>(null)
  const [busy, setBusy] = useState<'location' | 'save'>()
  const [error, setError] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])

  async function locate() {
    setBusy('location')
    setError('')
    setDetected(null)
    try {
      const coordinates = await currentCoordinates()
      const match = await api<Coordinates & Fields>('/location/reverse', token, 'POST', coordinates)
      const city = supportedCity(match.city)
      if (!city) throw new Error('Delivery is unavailable here. Choose a supported delivery city.')
      const address = { ...match, city }
      setFields(address)
      setDetected(address)
    } catch (error) {
      setError(errorText(error))
    } finally {
      setShowForm(true)
      setBusy(undefined)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const city = supportedCity(fields.city)
    const house = fields.house.trim()
    const street = fields.street.trim()
    const locality = fields.locality.trim()
    const pin = fields.pin.trim()
    if (!city || !house || !street || !locality || !/^[1-9]\d{5}$/.test(pin)) {
      setError('Complete the delivery address and enter a six-digit PIN code.')
      return
    }
    setError('')
    setBusy('save')
    try {
      const keep = detected && detected.city === city && detected.street === street &&
        detected.locality === locality && (!detected.pin || detected.pin === pin)
      const coordinates = keep ? detected :
        await api<Coordinates | null>('/location/geocode', token, 'POST', { street, locality, city, pin }).catch(() => null)
      await onSave({
        address: [house, street, locality, pin].join(', '), city,
        latitude: coordinates?.latitude ?? null, longitude: coordinates?.longitude ?? null,
      })
    } catch (error) {
      setError(errorText(error))
    } finally {
      setBusy(undefined)
    }
  }

  return <dialog ref={dialog} className="location-dialog" aria-labelledby="location-title" onCancel={(event) => {
    event.preventDefault()
    if (!busy) onClose?.()
  }}>
    <div className="section-heading"><h2 id="location-title">Delivery location</h2>
      {onClose && <button className="quiet" disabled={Boolean(busy)} onClick={onClose}>Close</button>}
    </div>
    {onClose && <p className="muted">Current address · {profile.address}, {profile.city}</p>}
    <div className="location-actions">
      <button className="primary" disabled={Boolean(busy)} onClick={() => void locate()}>{busy === 'location' ? 'Finding your location…' : 'Use my current location'}</button>
      <button className="quiet" disabled={Boolean(busy)} onClick={() => { setShowForm(true); setDetected(null) }}>Enter delivery address manually</button>
      {onViewOrders && <button className="text-button" disabled={Boolean(busy)} onClick={onViewOrders}>View orders</button>}
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {showForm && <form onSubmit={submit}>
      {detected && <p className="muted">Review the approximate address and complete any missing details.</p>}
      <label>City<select required value={fields.city} disabled={Boolean(busy)} onChange={(event) => setFields({ ...fields, city: event.target.value })}>
        <option value="">Select a city</option>
        {cities.map((city) => <option key={city}>{city}</option>)}
      </select></label>
      {([
        ['house', 'House or flat number', 'address-line1', 90],
        ['street', 'Street', 'address-line2', 140],
        ['locality', 'Locality', 'address-line3', 140],
        ['pin', 'PIN code', 'postal-code', 6],
      ] as const).map(([name, label, autoComplete, maxLength]) =>
        <label key={name}>{label}<input required value={fields[name]} name={name} autoComplete={autoComplete} maxLength={maxLength}
          disabled={Boolean(busy)} inputMode={name === 'pin' ? 'numeric' : undefined} pattern={name === 'pin' ? '[1-9][0-9]{5}' : undefined}
          onChange={(event) => setFields({ ...fields, [name]: event.target.value })} /></label>,
      )}
      <button className="primary" disabled={Boolean(busy)}>{busy === 'save' ? 'Saving address…' : 'Confirm delivery address'}</button>
    </form>}
  </dialog>
}
