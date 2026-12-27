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
SUPPORTED_CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
ADDRESS_PLACEHOLDERS = {"string", "address", "your address", "your delivery address", "delivery address", "n/a", "none", "null"}


def valid_address(value: str | None) -> bool:
    if not value:
        return False
    parts = [part.strip().casefold() for part in value.split(",")]
    return len(value.strip()) >= 3 and bool(parts[0]) and parts[0] not in ADDRESS_PLACEHOLDERS and any(char.isalpha() for char in value)


def normalize_allergen(value: str) -> tuple[str, ...]:
    name = "_".join(value.casefold().replace("-", " ").replace("_", " ").split())
    return ALLERGEN_ALIASES.get(name, (name,))


def normalize_city(value: str) -> str:
    city = " ".join(value.casefold().split())
    return {
        "bangalore": "bengaluru", "new delhi": "delhi", "bombay": "mumbai",
        "poona": "pune", "madras": "chennai",
    }.get(city, city)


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
            labels = normalize_allergen(value)
            if labels == ("",):
                raise ValueError("Allergen names must contain text")
            if labels == ("string",):
                raise ValueError("Replace the example allergen 'string' with an actual allergen, or leave the list empty")
            normalized.update(labels)
        return sorted(normalized)


class DeliveryProfile(FoodPreferences):
    address: Address
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("address")
    @classmethod
    def require_real_address(cls, value: str) -> str:
        if not valid_address(value):
            raise ValueError("Enter your complete delivery address")
        return value

    @field_validator("city")
    @classmethod
    def require_supported_city(cls, value: str) -> str:
        city = normalize_city(value)
        for supported in SUPPORTED_CITIES:
            if city == supported.casefold():
                return supported
        raise ValueError("Delivery is unavailable in this city. Choose a supported delivery city")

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
        address_confirmed = valid_address(profile.address)
        return cls(
            user_id=profile.user_id,
            city=profile.city,
            diet=profile.diet,
            allergens=profile.allergens,
            budget=profile.budget_paise // 100,
            address=profile.address if address_confirmed else None,
            latitude=profile.latitude if address_confirmed else None,
            longitude=profile.longitude if address_confirmed else None,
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
