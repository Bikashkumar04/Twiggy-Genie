from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from backend.app.models import UserProfile

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Allergen = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Budget = Annotated[int, Field(strict=True, ge=0, le=21_474_836)]

ALLERGEN_ALIASES = {
    "eggs": ("egg",),
    "milk": ("dairy",),
    "nuts": ("peanut", "tree_nut"),
    "peanuts": ("peanut",),
    "soya": ("soy",),
    "tree_nuts": ("tree_nut",),
}


class FoodPreferences(BaseModel):
    city: City
    diet: Diet
    allergens: list[Allergen] = Field(max_length=40)
    budget: Budget

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values: list[str]) -> list[str]:
        normalized = set()
        for value in values:
            name = "_".join(value.lower().replace("-", " ").replace("_", " ").split())
            if not name:
                raise ValueError("Allergen names must contain text")
            normalized.update(ALLERGEN_ALIASES.get(name, (name,)))
        return sorted(normalized)


class DeliveryProfile(FoodPreferences):
    address: Address
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def require_coordinate_pair(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Supply both latitude and longitude")
        return self


class ProfileResponse(BaseModel):
    user_id: UUID
    city: str
    diet: Diet
    allergens: list[str]
    budget: int
    address: str | None
    latitude: float | None
    longitude: float | None

    @classmethod
    def from_record(cls, profile: UserProfile) -> Self:
        return cls(
            user_id=profile.user_id,
            city=profile.city,
            diet=profile.diet,
            allergens=profile.allergens,
            budget=profile.budget_paise // 100,
            address=profile.address,
            latitude=profile.latitude,
            longitude=profile.longitude,
        )


def save_preferences(profile: UserProfile, data: FoodPreferences) -> None:
    profile.city = data.city
    profile.diet = data.diet
    profile.allergens = data.allergens
    profile.budget_paise = data.budget * 100


def save_delivery_profile(profile: UserProfile, data: DeliveryProfile) -> None:
    save_preferences(profile, data)
    profile.address = data.address
    profile.latitude = data.latitude
    profile.longitude = data.longitude
