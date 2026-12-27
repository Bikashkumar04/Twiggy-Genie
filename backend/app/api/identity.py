from typing import Annotated

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.api.dependencies import AuthConfig, CurrentProfile, DbSession, unauthorized
from backend.app.auth import issue_token, password_hasher, password_matches
from backend.app.models import User, UserProfile
from backend.app.profiles import (
    DeliveryProfile,
    FoodPreferences,
    ProfileResponse,
    SUPPORTED_CITIES,
    normalize_city,
    save_delivery_profile,
    save_preferences,
)

router = APIRouter(prefix="/api", tags=["identity"])


class Credentials(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class Signup(Credentials):
    password: str = Field(min_length=8, max_length=128)
    profile: DeliveryProfile | None = None


class TokenResponse(BaseModel):
    token: str


Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class Coordinates(BaseModel):
    latitude: Latitude
    longitude: Longitude


class AddressSearch(BaseModel):
    locality: str = Field(min_length=1, max_length=150)
    street: str = Field(min_length=1, max_length=150)
    city: str = Field(min_length=1, max_length=100)
    pin: str = Field(pattern=r"^[1-9][0-9]{5}$")


class DetectedAddress(Coordinates):
    city: str
    street: str = ""
    locality: str = ""
    house: str = ""
    pin: str = ""


async def geocode(request: Request, path: str, params: dict):
    base = request.app.state.genie_settings.geocoder_base_url
    if not base:
        raise HTTPException(status_code=503, detail="Address lookup is unavailable. Enter your delivery address manually.")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            result = await client.get(f"{base.rstrip('/')}/{path}", params={
                "format": "jsonv2", "addressdetails": 1, "accept-language": "en", **params,
            })
            result.raise_for_status()
            return result.json()
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Address lookup is unavailable. Enter your address manually.") from error


def resolve_city(address: dict) -> str | None:
    if address.get("country_code") != "in":
        return None
    names = {normalize_city(str(address.get(field, ""))) for field in (
        "city", "town", "municipality", "city_district", "county", "state_district", "state",
    )}
    return next((city for city in SUPPORTED_CITIES if city.casefold() in names), None)


@router.post("/location/reverse")
async def reverse_lookup(data: Coordinates, request: Request, profile: CurrentProfile) -> DetectedAddress:
    row = await geocode(request, "reverse", {"lat": data.latitude, "lon": data.longitude, "zoom": 18})
    address = row.get("address", {}) if isinstance(row, dict) else {}
    city = resolve_city(address)
    if city is None:
        raise HTTPException(status_code=422, detail="Delivery is unavailable at this location. Choose a supported delivery city.")
    return DetectedAddress(
        **data.model_dump(), city=city, street=address.get("road", ""),
        locality=address.get("suburb") or address.get("neighbourhood") or address.get("city_district", ""),
        house=address.get("house_number", ""), pin=address.get("postcode", ""),
    )


@router.post("/location/geocode")
async def forward_lookup(data: AddressSearch, request: Request, profile: CurrentProfile) -> Coordinates | None:
    city = normalize_city(data.city)
    if city not in {name.casefold() for name in SUPPORTED_CITIES}:
        raise HTTPException(status_code=422, detail="Choose a supported delivery city.")
    rows = await geocode(request, "search", {
        "q": f"{data.street}, {data.locality}, {data.city}, {data.pin}, India", "countrycodes": "in", "limit": 5,
    })
    for row in rows if isinstance(rows, list) else []:
        address = row.get("address", {})
        if normalize_city(resolve_city(address) or "") == city and address.get("postcode") == data.pin:
            try:
                return Coordinates(latitude=row["lat"], longitude=row["lon"])
            except (KeyError, ValidationError):
                continue
    return None


@router.post("/auth/signup", status_code=201)
def signup(data: Signup, session: DbSession, settings: AuthConfig) -> TokenResponse:
    statement = (
        insert(User)
        .values(email=data.email.lower(), password_hash=password_hasher.hash(data.password))
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    user_id = session.scalar(statement)
    if user_id is None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    profile = UserProfile(user_id=user_id)
    if data.profile is not None:
        save_delivery_profile(profile, data.profile)
    else:
        save_preferences(profile, FoodPreferences(city="Bengaluru", diet="nonveg", allergens=[], budget=500))
    session.add(profile)
    session.commit()
    return TokenResponse(token=issue_token(user_id, settings))


@router.post("/auth/login")
def login(data: Credentials, session: DbSession, settings: AuthConfig) -> TokenResponse:
    user = session.scalar(select(User).where(User.email == data.email.lower()))
    password_hash = user.password_hash if user else None
    if not password_matches(data.password, password_hash) or user is None:
        raise unauthorized("Invalid email or password")
    if password_hash and password_hasher.check_needs_rehash(password_hash):
        user.password_hash = password_hasher.hash(data.password)
        session.commit()
    return TokenResponse(token=issue_token(user.id, settings))


@router.post("/eval/token")
def evaluation_token(
    data: FoodPreferences, session: DbSession, settings: AuthConfig
) -> TokenResponse:
    user = User()
    session.add(user)
    session.flush()

    profile = UserProfile(user_id=user.id)
    save_preferences(profile, data)
    session.add(profile)
    token = issue_token(user.id, settings)
    session.commit()
    return TokenResponse(token=token)


@router.get("/profile")
def get_profile(profile: CurrentProfile) -> ProfileResponse:
    return ProfileResponse.from_record(profile)


@router.put("/profile")
def update_profile(
    data: DeliveryProfile, profile: CurrentProfile, session: DbSession
) -> ProfileResponse:
    save_delivery_profile(profile, data)
    response = ProfileResponse.from_record(profile)
    session.commit()
    return response
