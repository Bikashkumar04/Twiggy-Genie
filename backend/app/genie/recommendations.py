from backend.app.commerce.catalogue import RestaurantMatch
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.genie.discovery import NAMED_RECOMMENDATION, MORE, apply_user_constraints, merge_constraints, requested_constraints
from backend.app.genie.graph import GenieReply, ToolEvent
from backend.app.genie.mcp_client import GenieMcp
from backend.app.models import Conversation

PAGE_SIZE = 5


def discovery_context(conversation: Conversation) -> tuple[dict, dict | None]:
    constraints = {}
    page = None
    for turn in conversation.turns:
        for entry in turn:
            if entry["role"] == "user":
                constraints = merge_constraints(constraints, requested_constraints(entry["content"]))
            elif entry["role"] == "genie_discovery":
                page = entry["page"]
            elif entry["role"] == "genie_constraints":
                constraints = merge_constraints(constraints, entry["constraints"])
    return constraints, page


def render_matches(matches: list[RestaurantMatch], heading: str, servings: int = 1) -> str:
    lines = [heading]
    for match in matches:
        dish = match.matching_dish
        restaurant_name = " ".join(match.restaurant.name.split())
        dish_name = " ".join(dish.name.split())
        total = (dish.price_paise * servings + DELIVERY_FEE_PAISE) / 100
        quantity = f" × {servings}" if servings > 1 else ""
        lines.append(f"• {restaurant_name} — {dish_name}{quantity}, ₹{total:,.2f} with delivery, about {dish.eta_minutes} min")
    return "\n".join(lines)


async def lookup(client: GenieMcp, arguments: dict, reply: GenieReply) -> list[RestaurantMatch] | None:
    result = await client.call_tool("search_restaurants", arguments)
    reply.tools.append(ToolEvent(name="search_restaurants", ok=not result.isError))
    if result.isError:
        return None
    return [RestaurantMatch.model_validate(row) for row in (result.structuredContent or {})["restaurants"]]


async def browse(
    client: GenieMcp, message: str, previous: dict, page: dict | None, reply: GenieReply,
) -> dict | None:
    more = bool(MORE.fullmatch(message))
    constraints = merge_constraints(previous, requested_constraints(message))
    same_search = more and page is not None and page["constraints"] == constraints
    if same_search and page["exhausted"]:
        reply.message = "You’ve seen all the matches for these preferences. You can change your cuisine, spice, budget or delivery preferences."
        return page

    arguments = dict(page["arguments"]) if same_search else {"limit": PAGE_SIZE, "offset": 0}
    if not same_search:
        apply_user_constraints("search_restaurants", arguments, message, previous=previous)
    named = NAMED_RECOMMENDATION.fullmatch(message)
    if named:
        arguments["query"] = named[1]
    matches = await lookup(client, arguments, reply)
    if matches is None:
        reply.message = "I couldn’t verify the catalogue right now. Please try again."
        return page

    heading = "Here are restaurants with matching dishes:"
    if arguments.get("diet") == "jain":
        heading = "Here are top-rated Jain-friendly dishes from the catalogue:"
    if same_search and page.get("alternative"):
        heading = "Here are more alternatives that keep your dietary, allergen, and budget limits:"
    using_alternative = bool(same_search and page.get("alternative"))
    if not matches and not arguments["offset"]:
        optional = {"query"} if named else {"max_eta_minutes", "min_spice"}
        alternative = {k: v for k, v in arguments.items() if k not in optional}
        if alternative != arguments:
            matches = await lookup(client, alternative, reply)
            if matches is None:
                reply.message = "I couldn’t verify alternatives right now. Please try again."
                return page
            arguments = alternative
            using_alternative = True
            heading = (
                "I couldn’t verify that restaurant with your preferences. Here are alternatives within your dietary, allergen, and budget limits:"
                if named else
                "No exact matches for the requested spice or delivery time. These alternatives fit your dietary, allergen, and budget limits:"
            )

    reply.catalogue_dish_ids = [match.matching_dish.id for match in matches]
    reply.message = render_matches(matches, heading, arguments.get("servings", 1)) if matches else (
        "There are no more verified matches for these preferences." if more else
        "I found no verified matches. Would you like to try a different budget or delivery time?"
    )
    return {
        "arguments": arguments | {"offset": arguments["offset"] + len(matches)},
        "exhausted": len(matches) < arguments["limit"], "constraints": constraints,
        "alternative": using_alternative,
    }
