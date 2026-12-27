from backend.app.commerce.catalogue import RestaurantMatch
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.genie.discovery import (
    BROAD_RESTAURANTS, EXCLUSIVE, MORE, NAMED_RECOMMENDATION, NEARBY, QUICK, TOP_RATED,
    apply_user_constraints, total_budget, turn_constraints,
)
from backend.app.genie.graph import CatalogueCards, GenieReply, ToolEvent
from backend.app.genie.mcp_client import GenieMcp
from backend.app.models import Conversation

PAGE_SIZE = 5


def discovery_context(conversation: Conversation) -> tuple[dict, dict | None]:
    if conversation.memory and "constraints" in conversation.memory:
        return conversation.memory["constraints"].copy(), conversation.memory.get("page")
    constraints = {}
    page = None
    for turn in conversation.turns:
        for entry in turn:
            if entry["role"] == "user":
                constraints = turn_constraints(constraints, entry["content"])
            elif entry["role"] == "genie_discovery":
                page = entry["page"]
            elif entry["role"] == "genie_constraints":
                constraints = entry["constraints"].copy()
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


async def lookup(client: GenieMcp, arguments: dict, reply: GenieReply) -> tuple[list[RestaurantMatch], bool] | None:
    result = await client.call_tool("search_restaurants", arguments)
    reply.tools.append(ToolEvent(name="search_restaurants", ok=not result.isError))
    if result.isError:
        return None
    payload = result.structuredContent or {}
    matches = [RestaurantMatch.model_validate(row) for row in payload["restaurants"]]
    return matches, payload.get("has_more", len(matches) == arguments["limit"])


async def browse(
    client: GenieMcp, message: str, previous: dict, page: dict | None, reply: GenieReply,
) -> dict | None:
    more = bool(MORE.fullmatch(message))
    constraints = turn_constraints(previous, message)
    same_search = more and page is not None and page["constraints"] == constraints
    if same_search and page["exhausted"]:
        reply.message = "You’ve seen all the matches for these preferences. You can change your cuisine, spice, budget or delivery preferences."
        return page

    arguments = dict(page["arguments"]) if same_search else {"limit": PAGE_SIZE, "offset": 0}
    if not same_search:
        apply_user_constraints("search_restaurants", arguments, message, previous=constraints)
        if BROAD_RESTAURANTS.fullmatch(message) or EXCLUSIVE.search(message):
            arguments["use_saved_budget"] = False
        if TOP_RATED.search(message):
            arguments["sort"] = "top_rated"
        elif NEARBY.search(message):
            arguments["sort"] = "nearby"
        elif QUICK.fullmatch(message):
            arguments["sort"] = "quick"
    named = NAMED_RECOMMENDATION.fullmatch(message)
    if named:
        arguments["query"] = named[1]
    budget = total_budget(constraints)
    if budget is not None and budget * 100 < DELIVERY_FEE_PAISE:
        reply.message = "The delivery fee alone exceeds this meal budget. Enter a different budget to see options."
        return None
    result = await lookup(client, arguments, reply)
    if result is None:
        reply.message = "I couldn’t verify the catalogue right now. Please try again."
        return page

    matches, has_more = result
    heading = "Here are restaurants with matching dishes."
    if arguments.get("diet") == "jain":
        heading = "Here are top-rated Jain-friendly dishes from the catalogue."
    if arguments.get("sort") == "top_rated":
        heading = "Here are top-rated dishes from the catalogue."
    if EXCLUSIVE.search(message):
        heading = "The catalogue can verify compatible dishes. Here are restaurants that offer them."
    if same_search and page.get("alternative"):
        heading = "Here are more alternatives that keep your dietary, allergen, and budget limits:"
    using_alternative = bool(same_search and page.get("alternative"))
    if not matches and not arguments["offset"]:
        optional = {"query"} if named else {"max_eta_minutes", "min_spice", "max_spice", "cuisine"}
        alternative = {k: v for k, v in arguments.items() if k not in optional}
        if alternative != arguments:
            result = await lookup(client, alternative, reply)
            if result is None:
                reply.message = "I couldn’t verify alternatives right now. Please try again."
                return page
            relaxed_cuisine = "cuisine" in arguments and "cuisine" not in alternative
            arguments = alternative
            matches, has_more = result
            using_alternative = True
            heading = (
                "I couldn’t verify that restaurant with your preferences. Here are alternatives within your dietary, allergen, and budget limits:"
                if named else
                "I couldn’t find matches in the requested cuisine. Here are alternatives within your dietary, allergen, and budget limits."
                if relaxed_cuisine else
                "No exact matches for the requested spice or delivery time. These alternatives fit your dietary, allergen, and budget limits:"
            )

    card_type = page.get("card_type", "restaurant_recommendations") if same_search else (
        "dish_recommendations" if arguments.get("sort") == "top_rated" or arguments.get("max_price") is not None
        or arguments.get("diet") == "jain" and not BROAD_RESTAURANTS.fullmatch(message)
        else "restaurant_recommendations"
    )
    if matches:
        reply.components.append(CatalogueCards(
            type=card_type, heading=heading, matches=matches, has_more=has_more,
            servings=arguments.get("servings", 1),
            delivery_fee_paise=DELIVERY_FEE_PAISE if budget is not None or arguments.get("servings", 1) > 1 else None,
        ))
    reply.catalogue_dish_ids = [match.matching_dish.id for match in matches]
    reply.message = render_matches(matches, heading, arguments.get("servings", 1)) if matches else (
        "There are no more verified matches for these preferences." if more else
        "I found no matching dishes within your dietary, allergen, and budget limits. You can try another cuisine or change your budget."
    )
    return {
        "arguments": arguments | {"offset": arguments["offset"] + len(matches)},
        "exhausted": not has_more, "constraints": constraints,
        "alternative": using_alternative, "card_type": card_type,
    }
