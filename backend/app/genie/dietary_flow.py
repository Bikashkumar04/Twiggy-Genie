import re

from backend.app.commerce.dietary import Recipient, issue_grant
from backend.app.commerce.cart import CartView
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.config import AuthSettings
from backend.app.genie.dietary import (
    DIET_LABELS, DietTarget, DietaryPlan, choice_labels, conflicts, diet_request, get_plan, guest_evidence,
    order_policy, put_plan, without_diet,
)
from backend.app.genie.discovery import MORE, apply_user_constraints, total_budget, turn_constraints
from backend.app.genie.graph import CatalogueCards, ClarificationOptions, GenieReply, ToolEvent
from backend.app.genie.mcp_client import GenieMcp
from backend.app.genie.recommendations import PAGE_SIZE, discovery_context, lookup, render_matches
from backend.app.genie.routing import Intent, IntentRoute
from backend.app.models import Conversation, UserProfile

ADD_ORDINAL = re.compile(r"add (?:the )?(first|second|third|fourth|fifth)(?: one| dish)?[.!]?", re.I)
ORDINALS = ("first", "second", "third", "fourth", "fifth")


def set_pending(conversation: Conversation, target: DietTarget | None) -> None:
    conversation.memory = {**(conversation.memory or {}),
                           "dietary_pending": target.model_dump(mode="json") if target else None}


async def recommendations(
    client: GenieMcp, auth: AuthSettings, profile: UserProfile, conversation: Conversation, plan: DietaryPlan,
    reply: GenieReply, message: str, sort: str | None = None, *, fresh: bool = False,
) -> None:
    more = bool(MORE.fullmatch(message))
    multiple = plan.budget_shares > 1
    recipients = plan.targets if fresh or plan.active is None else {plan.active: plan.targets[plan.active]}
    lines = []
    for recipient, target in recipients.items():
        policy = order_policy(plan, conversation.id, profile, recipient)
        client.dietary_grant = issue_grant(policy, profile.user_id, auth)
        prior = plan.pages.get(recipient, {})
        offset = prior.get("offset", 0) if more else 0
        arguments = {"limit": PAGE_SIZE, "offset": offset}
        apply_user_constraints("search_restaurants", arguments, "", previous=plan.constraints)
        if target.query:
            arguments["query"] = target.query
        if sort or (more and prior.get("sort")):
            arguments["sort"] = sort or prior["sort"]
        label = DIET_LABELS[policy.diet]
        heading = f"{'For your guest' if recipient == 'guest' else 'For you'} — {label}"
        if policy.budget_paise is not None:
            heading += f" · up to ₹{policy.budget_paise / 100:,.2f} with delivery"
        if multiple:
            heading += " · separate checkout"
        result = await lookup(client, arguments, reply)
        if result is None:
            lines.append(f"{heading}. I couldn’t verify the catalogue. Try again.")
            continue
        matches, has_more = result
        if matches:
            reply.components.append(CatalogueCards(
                type="dish_recommendations", heading=heading, matches=matches, has_more=has_more,
                servings=arguments.get("servings", 1), delivery_fee_paise=DELIVERY_FEE_PAISE,
                recipient=recipient, order_scope_id=plan.scope_id,
            ))
            reply.catalogue_dish_ids.extend(row.matching_dish.id for row in matches)
            lines.append(render_matches(matches, heading, arguments.get("servings", 1)))
        else:
            lines.append(f"{heading}. {'There are no more matching dishes.' if more else 'I found no dishes within these requirements.'}")
        plan.pages[recipient] = {"offset": offset + len(matches), "sort": arguments.get("sort"),
                                 "dish_ids": [row.matching_dish.id for row in matches]}
    if multiple:
        lines.append("Choose a dish from one group and finish its checkout before ordering for the next group.")
    reply.message = "\n\n".join(lines)
    put_plan(conversation, plan)


async def route_dietary_order(
    client: GenieMcp, auth: AuthSettings, profile: UserProfile, conversation: Conversation,
    route: IntentRoute, message: str, reply: GenieReply, choice: str | None,
) -> bool:
    plan = get_plan(conversation)
    previous, _ = discovery_context(conversation)
    constraints = without_diet(turn_constraints(previous, message))
    data = route.dietary or diet_request(message)
    action = choice or (data.action if data else None)
    pending_data = (conversation.memory or {}).get("dietary_pending")
    pending = DietTarget.model_validate(pending_data) if pending_data else None
    if action in {"personal", "keep"}:
        if action == "keep" and pending is None:
            reply.message = "Your saved dietary preferences are already in use."
            return True
        put_plan(conversation, None, reset_selection=True)
        set_pending(conversation, None)
        arguments = {"limit": PAGE_SIZE, "offset": 0}
        apply_user_constraints("search_restaurants", arguments, "", previous=constraints)
        found = await lookup(client, arguments, reply)
        heading = f"Using your saved preferences · {DIET_LABELS[profile.diet]}"
        matches, more = found or ([], False)
        if matches:
            reply.components.append(CatalogueCards(type="dish_recommendations", heading=heading, matches=matches, has_more=more))
        reply.message = render_matches(matches, heading) if matches else heading + ". I found no verified matches."
        return True

    targets: dict[Recipient, DietTarget] = {}
    explicit = data.targets if data else []
    if action in {"guest", "this_order", "both"}:
        if pending is None:
            reply.message = "Tell me which food you’d like and who it’s for."
            return True
        recipient: Recipient = "self" if action == "this_order" else "guest"
        targets[recipient] = pending.model_copy(update={"recipient": recipient})
        if action == "both":
            targets["self"] = DietTarget(diet=profile.diet if profile.diet != "nonveg" else "veg")
    elif explicit and route.intent != Intent.FOOD_INFORMATION and route.scope == "in_scope":
        actual_guest = any(target.recipient == "guest" and guest_evidence(target, message) for target in explicit)
        show_two_diets = len(explicit) == 2 and len({target.diet for target in explicit}) == 2
        if show_two_diets and not actual_guest:
            explicit = sorted(explicit, key=lambda target: conflicts(profile.diet, target.diet or profile.diet))
        for index, target in enumerate(explicit):
            recipient = "guest" if (target.recipient == "guest" and guest_evidence(target, message)) or (
                show_two_diets and not actual_guest and index == 1
            ) else "self"
            requested = target.diet or ("any" if profile.diet == "nonveg" else profile.diet)
            target = target.model_copy(update={"recipient": recipient, "diet": requested})
            if recipient == "self" and conflicts(profile.diet, requested):
                if show_two_diets and not actual_guest:
                    targets["guest"] = target.model_copy(update={"recipient": "guest"})
                    continue
                if plan and plan.active and plan.targets[plan.active].diet == requested:
                    recipient = plan.active
                    targets[recipient] = target.model_copy(update={"recipient": recipient})
                    continue
                set_pending(conversation, target)
                labels = choice_labels(profile.diet, requested)
                reply.message = f"You usually order {DIET_LABELS[profile.diet].lower()} food. How should I handle this {DIET_LABELS[requested].lower()} request?"
                reply.components.append(ClarificationOptions(options=list(labels), diet_choices=labels, custom_label="Custom response"))
                return True
            if recipient == "guest" or show_two_diets or target.diet in {"nonveg", "jain", "eggetarian"} or (
                plan is not None and target.diet != "any"
            ):
                targets[recipient] = target

    if targets:
        if len(targets) == 1 and plan and plan.active in targets and plan.targets[plan.active].diet == targets[plan.active].diet:
            active = plan.active
            target = targets[active]
            if target.query:
                plan.targets[active] = target
        else:
            active = next(iter(targets)) if len(targets) == 1 else None
            budget = total_budget(constraints)
            plan = DietaryPlan(
                saved_diet=profile.diet, targets=targets, active=active, budget_shares=len(targets),
                combined_budget_paise=(budget * 100 if budget is not None else profile.budget_paise) if len(targets) > 1 else None,
            )
            put_plan(conversation, plan, reset_selection=True)
        set_pending(conversation, None)
        plan.constraints = constraints
        await recommendations(client, auth, profile, conversation, plan, reply, message, data.sort if data else None, fresh=True)
        return True

    if plan is None:
        return False
    if route.scope != "in_scope":
        return False
    plan.constraints = constraints
    put_plan(conversation, plan)
    if action == "browse" or MORE.fullmatch(message) or route.intent in {Intent.FOOD_DISCOVERY, Intent.RESTAURANT_DISCOVERY}:
        if data and data.query:
            for recipient, target in plan.targets.items():
                if plan.active is None or plan.active == recipient:
                    target.query = data.query
                    plan.pages.pop(recipient, None)
        await recommendations(client, auth, profile, conversation, plan, reply, message, data.sort if data else None)
        return True
    if plan.active is None:
        if route.may_write:
            reply.message = "Choose a dish using its personal or guest recommendation card to start that order."
            return True
        return False
    policy = order_policy(plan, conversation.id, profile, plan.active)
    client.dietary_grant = issue_grant(policy, profile.user_id, auth)
    ordinal = ADD_ORDINAL.fullmatch(message)
    if ordinal and route.may_write:
        dishes = plan.pages.get(plan.active, {}).get("dish_ids", [])
        index = ORDINALS.index(ordinal[1].casefold())
        if index >= len(dishes):
            reply.message = "Show me which recommendation you’d like to add."
            return True
        arguments = {"dish_id": dishes[index]}
        apply_user_constraints("add_to_cart", arguments, "", previous=constraints)
        result = await client.call_tool("add_to_cart", arguments)
        reply.tools.append(ToolEvent(name="add_to_cart", ok=not result.isError))
        if result.isError:
            reply.message = "I couldn’t add that dish with your current cart and dietary requirements. Check the cart or pick another dish."
        else:
            reply.cart = CartView.model_validate(result.structuredContent)
            reply.message = "I added the dish. Open the cart and select Preview order when you’re ready."
        return True
    return False
