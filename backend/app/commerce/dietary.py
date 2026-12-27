from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

import jwt
from pydantic import BaseModel, ConfigDict, Field

from backend.app.auth import TOKEN_ALGORITHM, TOKEN_ISSUER
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eligibility import meets_diet
from backend.app.config import AuthSettings
from backend.app.models import Dish
from backend.app.profiles import Allergen, Diet

Recipient = Literal["self", "guest"]
OrderDiet = Literal["veg", "jain", "eggetarian", "nonveg", "any"]
GRANT_AUDIENCE = "twiggy-dietary-order"
GRANT_META = "twiggy/dietary-order"


class OrderDietPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    scope_id: UUID
    recipient: Recipient
    diet: OrderDiet
    allergens: list[Allergen] = Field(default_factory=list, max_length=80)
    budget_paise: int | None = Field(default=None, ge=0)
    max_eta_minutes: int | None = Field(default=None, ge=0)
    max_item_price_paise: int | None = Field(default=None, ge=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)

    def identity(self) -> tuple:
        return self.conversation_id, self.scope_id, self.recipient, self.diet


def matches_policy(dish: Dish, saved: Diet, requested: Diet | None, policy: OrderDietPolicy | None) -> bool:
    if policy is None:
        return meets_diet(dish, saved) and (requested is None or meets_diet(dish, requested))
    if policy.diet == "nonveg":
        return dish.veg_type == "nonveg"
    return policy.diet == "any" or meets_diet(dish, policy.diet)


def issue_grant(policy: OrderDietPolicy, user_id: UUID, settings: AuthSettings) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "sub": str(user_id), "iss": TOKEN_ISSUER, "aud": GRANT_AUDIENCE,
        "iat": now, "exp": now + timedelta(minutes=2), "policy": policy.model_dump(mode="json"),
    }, settings.auth_secret.get_secret_value(), algorithm=TOKEN_ALGORITHM)


def read_grant(value: str, user_id: UUID, settings: AuthSettings) -> OrderDietPolicy:
    try:
        claims = jwt.decode(
            value, settings.auth_secret.get_secret_value(), algorithms=[TOKEN_ALGORITHM], issuer=TOKEN_ISSUER,
            audience=GRANT_AUDIENCE, options={"require": ["sub", "iat", "exp", "policy"]},
        )
        if claims["sub"] != str(user_id):
            raise ValueError("different user")
        return OrderDietPolicy.model_validate(claims["policy"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise CommerceError("invalid_dietary_order", "The temporary dietary authorization is invalid or expired", 403) from None


def validate_cart_policy(stored: OrderDietPolicy | None, current: OrderDietPolicy | None) -> None:
    if stored and current and stored.identity() == current.identity():
        return
    if stored or current:
        raise CommerceError(
            "separate_dietary_order",
            "This cart belongs to a different dietary order. Return to its chat and recipient to finish it, or remove its items first.",
        )


def stricter_policy(stored: OrderDietPolicy | None, current: OrderDietPolicy) -> OrderDietPolicy:
    if stored is None:
        return current
    validate_cart_policy(stored, current)
    updates = {}
    for field in ("budget_paise", "max_eta_minutes", "max_item_price_paise", "max_spice"):
        limits = [value for policy in (stored, current) if (value := getattr(policy, field)) is not None]
        if limits:
            updates[field] = min(limits)
    minima = [policy.min_spice for policy in (stored, current) if policy.min_spice is not None]
    if minima:
        updates["min_spice"] = max(minima)
    return current.model_copy(update=updates | {"allergens": sorted(set(stored.allergens + current.allergens))})
