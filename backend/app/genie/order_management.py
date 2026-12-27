import re
from uuid import UUID

from backend.app.commerce.orders import OrderPage, OrderView
from backend.app.commerce.reorder import ReorderResult
from backend.app.genie.approval import normalized_choice
from backend.app.genie.discovery import apply_user_constraints
from backend.app.genie.graph import GenieReply, OrderCards, ToolEvent
from backend.app.genie.mcp_client import GenieMcp

REQUESTS = {
    "reorder": re.compile(r"(?:reorder|order again)(?: my| the)? (?:last|previous) (?:meal|order)"),
    "cancel": re.compile(r"cancel (?:my |the )?order"),
    "last": re.compile(r"(?:(?:show|view) (?:me )?(?:my |the )?(?:last|previous) order|what did i order last time)"),
    "history": re.compile(r"(?:(?:show|view|list) (?:me )?)?(?:my )?(?:order history|past orders)"),
    "track": re.compile(
        r"(?:(?:where is|where's|track) (?:my |the )?order|(?:show|list|track) (?:me )?(?:my )?active orders|my active orders)"
    ),
}
ORDER_ID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I)


async def call(client: GenieMcp, reply: GenieReply, name: str, args: dict) -> dict | None:
    result = await client.call_tool(name, args)
    reply.tools.append(ToolEvent(name=name, ok=not result.isError))
    return result.structuredContent if not result.isError else None


async def manage_orders(client: GenieMcp, message: str, reply: GenieReply, previous: dict, *, allow_reorder: bool = True) -> bool:
    choice = normalized_choice(message).rstrip("?")
    order_id = ORDER_ID.search(choice)
    query = choice[:order_id.start()].strip() if order_id else choice
    intent = next((name for name, pattern in REQUESTS.items() if pattern.fullmatch(query)), None)
    if intent is None:
        return False

    if order_id:
        selected = await call(client, reply, "track_order", {"order_id": str(UUID(order_id[0]))})
        orders = [OrderView.model_validate(selected)] if selected else []
    else:
        payload = await call(client, reply, "list_orders", {
            "status": "active" if intent in {"track", "cancel"} else "all",
            "limit": 1 if intent in {"last", "reorder"} else 20,
        })
        orders = OrderPage.model_validate(payload).orders if payload is not None else []
        if intent == "track" and len(orders) == 1:
            latest = await call(client, reply, "track_order", {"order_id": str(orders[0].order_id)})
            if latest:
                orders = [OrderView.model_validate(latest)]

    if not orders:
        reply.message = (
            "I couldn’t retrieve that order." if order_id or not reply.tools[-1].ok else
            "You have no active orders." if intent in {"track", "cancel"} else "You haven’t placed any orders yet."
        )
        return True

    component = OrderCards(orders=orders, intent=intent)
    reply.components.append(component)
    if intent == "reorder":
        if not allow_reorder:
            reply.message = "Here’s your most recent order. You can review its items or choose Reorder."
            return True
        constraints: dict = {}
        apply_user_constraints("preview_order", constraints, "", previous=previous)
        arguments = {"order_id": str(orders[0].order_id), **({"constraints": constraints} if constraints else {})}
        payload = await call(client, reply, "reorder_items", arguments)
        if not payload:
            reply.message = "I couldn’t reorder that meal. Check that the previous order has ended and your cart is compatible."
            return True
        result = ReorderResult.model_validate(payload)
        component.reorder_lines = result.lines
        changed = any(line.outcome == "added" for line in result.lines)
        reply.cart = result.cart if changed else None
        reply.message = "I added eligible items to your cart. Review the changes before checkout." if changed else "None of the previous items could be added."
        return True

    reply.message = {
        "track": "Select an order to see its live status." if len(orders) > 1 else "Here’s the current status of your order.",
        "cancel": "Choose an order to review and confirm cancellation." if any(order.can_cancel for order in orders)
        else "None of these orders can still be cancelled.",
        "history": "Here are your latest orders.",
        "last": "Here’s your most recent order.",
    }[intent]
    return True
