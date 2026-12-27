import re
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from backend.app.commerce.dietary import OrderDiet, OrderDietPolicy, Recipient
from backend.app.commerce.errors import CommerceError
from backend.app.genie.discovery import requested_constraints, total_budget
from backend.app.models import Conversation, UserProfile

DietChoice = Literal["guest", "this_order", "both", "keep", "personal"]
CHOICES: dict[str, DietChoice] = {
    "Ordering for guests": "guest",
    "Switch to non-veg for this order": "this_order",
    "Show both veg and non-veg": "both",
    "Keep vegetarian": "keep",
}
DIET_LABELS = {"veg": "Vegetarian", "jain": "Jain-friendly", "eggetarian": "Eggetarian",
               "nonveg": "Non-vegetarian", "any": "Any diet"}
GUEST = re.compile(
    r"\b(guests?|friends?|family|parents?|mom|mum|dad|mother|father|partner|wife|husband|"
    r"sisters?|brothers?|kids?|children|colleagues?|visitors?|relatives?|neighbou?rs?|roommates?|"
    r"coworkers?|in-laws?|someone else|dost|mehmaan|mata|pita|bhai|behen)\b"
    r"|मेहमान|दोस्त|माता|पिता|परिवार", re.I,
)


class DietTarget(BaseModel):
    recipient: Recipient = "self"
    diet: OrderDiet | None = None
    evidence: str = Field(default="", max_length=160)
    query: str = Field(default="", max_length=100)


class DietaryRequest(BaseModel):
    action: Literal["request", "guest", "this_order", "both", "keep", "personal", "browse"] = "request"
    targets: list[DietTarget] = Field(default_factory=list, max_length=2)
    sort: Literal["price", "quick"] | None = None
    query: str = Field(default="", max_length=100)


class DietaryPlan(BaseModel):
    scope_id: UUID = Field(default_factory=uuid4)
    saved_diet: OrderDiet
    targets: dict[Recipient, DietTarget]
    active: Recipient | None = None
    budget_shares: int = 1
    combined_budget_paise: int | None = None
    constraints: dict = Field(default_factory=dict)
    pages: dict[Recipient, dict] = Field(default_factory=dict)


def choice_labels(saved: OrderDiet, requested: OrderDiet) -> dict[str, DietChoice]:
    if saved == "veg" and requested == "nonveg":
        return CHOICES
    return {
        "Ordering for guests": "guest", f"Use {DIET_LABELS[requested]} for this order": "this_order",
        "Show both diets": "both", "Keep my saved diet": "keep",
    }


def active_choice(conversation: Conversation, profile: UserProfile, text: str, choice: DietChoice | None) -> DietChoice | None:
    if choice == "personal":
        return choice if text == "Use my saved preferences" and get_plan(conversation) else None
    pending = (conversation.memory or {}).get("dietary_pending")
    if choice and pending and choice_labels(profile.diet, pending["diet"]).get(text) == choice:
        return choice
    return None


def get_plan(conversation: Conversation) -> DietaryPlan | None:
    data = (conversation.memory or {}).get("dietary_plan")
    return DietaryPlan.model_validate(data) if data else None


def put_plan(conversation: Conversation, plan: DietaryPlan | None, *, reset_selection: bool = False) -> None:
    memory = dict(conversation.memory or {})
    memory["dietary_plan"] = plan.model_dump(mode="json") if plan else None
    if reset_selection:
        for key in ("selection", "options", "option_constraints", "page", "observed_at"):
            memory.pop(key, None)
        memory["constraints"] = without_diet(memory.get("constraints", {}))
        conversation.pending_approval = None
    conversation.memory = memory


def without_diet(constraints: dict) -> dict:
    return {key: value for key, value in constraints.items() if key != "diet"}


def guest_evidence(target: DietTarget, text: str) -> bool:
    return bool(target.evidence and target.evidence.casefold() in text.casefold() and GUEST.search(target.evidence))


def conflicts(saved: OrderDiet, requested: OrderDiet) -> bool:
    allowed = {
        "jain": {"jain"}, "veg": {"jain", "veg"},
        "eggetarian": {"jain", "veg", "eggetarian"},
    }
    return saved in allowed and requested not in allowed[saved]


def diet_request(text: str) -> DietaryRequest | None:
    # Keep explicit dietary labels usable if the semantic router omits optional details.
    diet = requested_constraints(text).get("diet")
    if diet and re.fullmatch(r"(?:non[ -]?veg(?:etarian)?|veg(?:etarian)?|jain|eggetarian)[.!]?", text.strip(), re.I):
        return DietaryRequest(targets=[DietTarget(diet=diet)])
    return None


def summary(plan: DietaryPlan | None) -> dict | None:
    if plan is None:
        return None
    target = plan.targets.get(plan.active) if plan.active else None
    label = (
        f"{'Ordering for guest' if target.recipient == 'guest' else 'Ordering for this meal'} — {DIET_LABELS[target.diet]}"
        if target else "Separate personal and guest orders"
    )
    return {"scope_id": str(plan.scope_id), "recipient": plan.active, "label": label}


def order_policy(plan: DietaryPlan, conversation_id: UUID, profile: UserProfile, recipient: Recipient) -> OrderDietPolicy:
    target = plan.targets[recipient]
    constraints = plan.constraints
    budget = total_budget(constraints)
    budget_paise = budget * 100 if budget is not None else profile.budget_paise
    if plan.combined_budget_paise is not None:
        budget_paise = min(budget_paise, plan.combined_budget_paise)
    return OrderDietPolicy(
        conversation_id=conversation_id, scope_id=plan.scope_id, recipient=recipient, diet=target.diet or profile.diet,
        allergens=constraints.get("exclude_allergens", []),
        budget_paise=budget_paise // plan.budget_shares if budget_paise is not None else None,
        max_eta_minutes=constraints.get("max_eta_minutes"),
        max_item_price_paise=constraints["max_total"] * 100 if constraints.get("budget_scope") == "dish" else None,
        min_spice=constraints.get("min_spice"), max_spice=constraints.get("max_spice"),
    )


def card_policy(
    conversation: Conversation | None, profile: UserProfile, scope_id: UUID | None, recipient: Recipient | None,
) -> OrderDietPolicy | None:
    plan = get_plan(conversation) if conversation is not None else None
    if scope_id is None and recipient is None and plan is None:
        return None
    if plan is None or scope_id != plan.scope_id or recipient not in plan.targets:
        raise CommerceError("invalid_dietary_order", "These recommendations have expired. Ask Genie for fresh options.", 409)
    return order_policy(plan, conversation.id, profile, recipient)
