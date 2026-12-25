import re
from dataclasses import dataclass

from backend.app.commerce.cart import CartView
from backend.app.commerce.catalogue import RestaurantMenu
from backend.app.genie.graph import ToolEvent
from backend.app.genie.mcp_client import GenieMcp

MILD_SWAP = re.compile(
    r"(?:please )?(?:swap|replace) (.+?) (?:for|with) something less spicy(?: from the same restaurant)?[.!]?",
    re.IGNORECASE,
)


@dataclass
class CartChange:
    reply: str
    events: list[ToolEvent]
    cart: CartView | None = None


async def try_milder_swap(client: GenieMcp, message: str) -> CartChange | None:
    match = MILD_SWAP.fullmatch(message)
    if match is None:
        return None

    current = await client.call_tool("view_cart", {})
    events = [ToolEvent(name="view_cart", ok=not current.isError)]
    if current.isError:
        return CartChange("I couldn't read your cart. Please try again.", events)

    cart = CartView.model_validate(current.structuredContent)
    reference = match[1].casefold().removeprefix("the ")
    if reference in {"it", "this", "that"}:
        matching = cart.items
    else:
        matching = [line for line in cart.items if reference in line.name.casefold()]
    if len(matching) != 1 or not cart.restaurant_id:
        return CartChange("Which dish in your cart would you like to swap?", events, cart)

    line = matching[0]
    result = await client.call_tool("get_menu", {"restaurant_id": cart.restaurant_id})
    events.append(ToolEvent(name="get_menu", ok=not result.isError))
    if result.isError:
        return CartChange("I couldn't read that restaurant's menu. Please try again.", events, cart)
    menu = RestaurantMenu.model_validate(result.structuredContent)
    dish = next((dish for dish in menu.dishes if dish.id == line.dish_id), None)
    current_ids = {item.dish_id for item in cart.items}
    candidates = [
        item for item in menu.dishes
        if dish and item.spice_level < dish.spice_level and item.id not in current_ids
        and cart.total_paise - line.subtotal_paise + item.price_paise * line.quantity <= cart.budget_paise
    ]
    if not candidates:
        return CartChange("I couldn't find a milder option from this restaurant within your budget.", events, cart)

    replacement = min(candidates, key=lambda item: (item.spice_level, item.eta_minutes, item.id))
    result = await client.call_tool("add_to_cart", {
        "operation": "replace", "dish_id": line.dish_id, "replacement_dish_id": replacement.id,
    })
    events.append(ToolEvent(name="add_to_cart", ok=not result.isError))
    if result.isError:
        return CartChange("I couldn't make that swap. Your original cart is still available.", events, cart)
    return CartChange(f"I swapped {line.name} for {replacement.name}.", events, CartView.model_validate(result.structuredContent))
