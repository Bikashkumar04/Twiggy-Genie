import { useEffect, useState } from 'react'
import { api } from './api'
import type { Cart, CartEdit, DietaryCardScope, Dish, DishSelection, GenieComponent, Menu, Profile, Restaurant } from './api'

const currency = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', maximumFractionDigits: 2,
})
export const money = (paise: number) => currency.format(paise / 100)
export const errorText = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong.'

type EditCart = (edit: CartEdit, scope?: DietaryCardScope) => Promise<void>
type SelectDish = (dish: DishSelection) => Promise<void>
type MenuFilter = 'recommended' | 'rating' | 'price' | 'spicy' | 'jain' | 'veg'

const filters: [MenuFilter, string][] = [
  ['recommended', 'Recommended'], ['rating', 'Top-rated'], ['price', 'Price low to high'],
  ['spicy', 'Spicy'], ['jain', 'Jain-friendly'], ['veg', 'Vegetarian'],
]
const diets = { veg: 'Vegetarian', egg: 'Eggetarian', nonveg: 'Non-vegetarian' }

function DishRow({ dish, restaurantId, servings, open, busy, editCart, cart, selected, selectDish }: {
  dish: Dish; restaurantId: string; servings: number; open: boolean; busy: boolean; editCart: EditCart; cart: Cart | null
  selected?: string; selectDish?: SelectDish
}) {
  const [quantity, setQuantity] = useState(servings)
  const [error, setError] = useState('')
  const inCart = cart?.items.find((item) => item.dish_id === dish.id)?.quantity ?? 0
  async function add() {
    setError('')
    try {
      await editCart({ operation: 'add', dish_id: dish.id, quantity })
    } catch (error) {
      setError(errorText(error))
    }
  }
  async function select() {
    setError('')
    try {
      await selectDish?.({ restaurant_id: restaurantId, dish_id: dish.id, quantity })
    } catch (error) {
      setError(errorText(error))
    }
  }
  return <li className="dish-row">
    <div className="dish-title"><h4>{dish.name}</h4><strong>{money(dish.price_paise)}</strong></div>
    <div className="dish-tags">
      <span data-diet={dish.veg_type}>{diets[dish.veg_type]}</span>
      {dish.jain_friendly && <span>Jain-friendly</span>}
      <span>{dish.spice_level === 0 ? 'No heat' : `Spice ${dish.spice_level}/5`}</span>
    </div>
    <p className="dish-details">★ {dish.rating.toFixed(1)} · {dish.prep_minutes} min prep · {dish.eta_minutes} min estimated delivery</p>
    <p className="dish-details">{dish.allergens.length ? `Contains ${dish.allergens.map((name) => name.replaceAll('_', ' ')).join(', ')}` : 'No allergens listed'}</p>
    {open && <div className="dish-actions">
      <div className="stepper" role="group" aria-label={`Quantity for ${dish.name}`}>
        <button type="button" disabled={busy || quantity <= 1} onClick={() => setQuantity(quantity - 1)} aria-label={`Select fewer ${dish.name}`}>−</button>
        <output>{quantity}</output>
        <button type="button" disabled={busy || quantity + inCart >= 99} onClick={() => setQuantity(quantity + 1)} aria-label={`Select more ${dish.name}`}>+</button>
      </div>
      <button type="button" className="primary" onClick={() => void add()} disabled={busy || quantity + inCart > 99}>Add to cart</button>
      {selectDish && <button type="button" className="quiet" disabled={busy} aria-pressed={selected === dish.id}
        onClick={() => void select()}>{selected === dish.id ? 'Selected' : 'Select dish'}</button>}
      {inCart > 0 && <span className="muted" role="status">{inCart} in cart</span>}
    </div>}
    {error && <p className="error" role="alert">{error}</p>}
  </li>
}

function RestaurantMenu({ restaurant, token, conversation, revision, profile, servings, busy, editCart, cart, selectedId, selectDish, scope }: {
  restaurant: Restaurant; token: string; conversation?: string; revision: string; profile: Profile;
  servings: number; busy: boolean; editCart: EditCart; cart: Cart | null
  selectedId?: string; selectDish?: SelectDish; scope?: DietaryCardScope
}) {
  const [menu, setMenu] = useState<Menu>()
  const [filter, setFilter] = useState<MenuFilter>('recommended')
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setMenu(undefined)
    setError('')
    const query = new URLSearchParams()
    if (conversation) query.set('conversation_id', conversation)
    if (scope) {
      query.set('order_scope_id', scope.order_scope_id)
      query.set('recipient', scope.recipient)
    }
    api<Menu>(`/genie/restaurants/${encodeURIComponent(restaurant.id)}/menu?${query}`, token)
      .then((value) => { if (active) setMenu(value) })
      .catch((error) => { if (active) setError(errorText(error)) })
    return () => { active = false }
  }, [restaurant.id, token, conversation, revision, attempt, scope?.order_scope_id, scope?.recipient])

  if (error) return <div className="menu-body"><p role="alert" className="error">{error}</p><button className="quiet" onClick={() => setAttempt(attempt + 1)}>Retry menu</button></div>
  if (!menu) return <p className="menu-body" role="status">Loading menu…</p>
  const available = filters.filter(([value]) => {
    if (value === 'spicy') return menu.dishes.some((dish) => dish.spice_level >= 3)
    if (value === 'jain') return profile.diet !== 'jain' && menu.dishes.some((dish) => !dish.jain_friendly) && menu.dishes.some((dish) => dish.jain_friendly)
    if (value === 'veg') return menu.dishes.some((dish) => dish.veg_type !== 'veg') && menu.dishes.some((dish) => dish.veg_type === 'veg')
    return true
  })
  const selected = available.some(([value]) => value === filter) ? filter : 'recommended'
  let dishes = menu.dishes
  if (selected === 'rating') dishes = [...dishes].sort((a, b) => b.rating - a.rating)
  if (selected === 'price') dishes = [...dishes].sort((a, b) => a.price_paise - b.price_paise)
  if (selected === 'spicy') dishes = dishes.filter((dish) => dish.spice_level >= 3)
  if (selected === 'jain') dishes = dishes.filter((dish) => dish.jain_friendly)
  if (selected === 'veg') dishes = dishes.filter((dish) => dish.veg_type === 'veg')
  return <div className="menu-body">
    {!menu.restaurant.is_open && <p className="muted">Closed · Hours {menu.restaurant.open_hours}</p>}
    {dishes.length ? <>
      <label className="menu-filter">Menu filter<select value={selected} onChange={(event) => setFilter(event.target.value as MenuFilter)}>
        {available.map(([value, label]) => <option value={value} key={value}>{label}</option>)}
      </select></label>
      <ul className="dish-list">{dishes.map((dish) => <DishRow key={dish.id} dish={dish} restaurantId={restaurant.id} servings={servings}
        open={menu.restaurant.is_open} busy={busy} editCart={editCart} cart={cart} selected={selectedId} selectDish={selectDish} />)}</ul>
    </> : <p className="muted">This menu has no dishes that match your preferences.</p>}
  </div>
}

export function RestaurantCards({ component, token, conversation, revision, profile, cart, busy, editCart, more, selected, selectDish }: {
  component: Extract<GenieComponent, { type: 'restaurant_recommendations' | 'dish_recommendations' }>; token: string; conversation?: string;
  revision: string; profile: Profile; cart: Cart | null; busy: boolean; editCart: EditCart; more?: () => void
  selected?: string; selectDish?: SelectDish
}) {
  const [open, setOpen] = useState<string>()
  const [visited, setVisited] = useState<string[]>([])
  const scope = component.order_scope_id && component.recipient
    ? { order_scope_id: component.order_scope_id, recipient: component.recipient } : undefined
  const editScoped: EditCart = (edit) => editCart(edit, scope)
  const selectScoped: SelectDish | undefined = selectDish && ((dish) => selectDish({ ...dish, ...scope }))
  function toggle(id: string) {
    setOpen(open === id ? undefined : id)
    setVisited((current) => current.includes(id) ? current : [...current, id])
  }
  return <section className="recommendations" aria-label="Food recommendations">
    <p>{component.heading}</p>
    {component.matches.map(({ restaurant, matching_dish: dish, compatible_dish_count, starting_price_paise, distance_km, distance_estimated }) =>
      <section key={`${restaurant.id}-${dish.id}`} className="restaurant-card">
        <div className="restaurant-card-heading">
          <div><h3>{restaurant.name}</h3><p>{restaurant.cuisine}</p></div>
          <span className="store-status" data-open={restaurant.is_open}>{restaurant.is_open ? 'Open' : 'Closed'}</span>
        </div>
        <p className="restaurant-meta">★ {restaurant.rating.toFixed(1)} · {dish.eta_minutes} min{distance_km != null &&
          ` · ${distance_km.toFixed(1)} km${distance_estimated ? ' (city estimate)' : ''}`}</p>
        {compatible_dish_count != null && <p className="restaurant-meta">{compatible_dish_count} matching {compatible_dish_count === 1 ? 'dish' : 'dishes'}{starting_price_paise != null && ` · From ${money(starting_price_paise)}`}</p>}
        {component.type === 'dish_recommendations' && <ul className="dish-list featured-dish">
          <DishRow dish={dish} restaurantId={restaurant.id} servings={component.servings} open={restaurant.is_open}
            busy={busy} editCart={editScoped} cart={cart} selected={selected} selectDish={selectScoped} />
        </ul>}
        {component.delivery_fee_paise != null && <p className="restaurant-meta">
          {money(dish.price_paise * component.servings + component.delivery_fee_paise)} including delivery
          {component.servings > 1 && ` for ${component.servings}`}
        </p>}
        <button className="quiet menu-toggle" aria-expanded={open === dish.id} disabled={busy} onClick={() => toggle(dish.id)}>
          {open === dish.id ? 'Hide menu' : 'View menu'} <span aria-hidden="true">{open === dish.id ? '−' : '+'}</span>
        </button>
        {visited.includes(dish.id) && <div hidden={open !== dish.id}>
          <RestaurantMenu restaurant={restaurant} token={token} conversation={conversation} revision={revision} profile={profile}
            servings={component.servings} busy={busy} editCart={editScoped} cart={cart} selectedId={selected} selectDish={selectScoped} scope={scope} />
        </div>}
      </section>,
    )}
    {component.has_more && more && <button className="quiet" disabled={busy} onClick={more}>Show more</button>}
  </section>
}
