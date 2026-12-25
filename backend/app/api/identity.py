from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.api.dependencies import AuthConfig, CurrentProfile, DbSession, unauthorized
from backend.app.auth import issue_token, password_hasher, password_matches
from backend.app.models import User, UserProfile
from backend.app.profiles import (
    DeliveryProfile,
    FoodPreferences,
    ProfileResponse,
    save_delivery_profile,
    save_preferences,
)

router = APIRouter(prefix="/api", tags=["identity"])


class Credentials(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class Signup(Credentials):
    password: str = Field(min_length=8, max_length=128)
    profile: DeliveryProfile


class TokenResponse(BaseModel):
    token: str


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
    save_delivery_profile(profile, data.profile)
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
