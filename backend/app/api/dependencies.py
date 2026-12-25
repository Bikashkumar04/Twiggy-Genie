from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.auth import read_token_subject
from backend.app.config import AuthSettings
from backend.app.models import UserProfile

bearer = HTTPBearer(auto_error=False)


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.database) as session:
        yield session


def get_auth_settings(request: Request) -> AuthSettings:
    return request.app.state.auth_settings


DbSession = Annotated[Session, Depends(get_session)]
AuthConfig = Annotated[AuthSettings, Depends(get_auth_settings)]


def unauthorized(detail: str = "Invalid or missing bearer token") -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def get_current_profile(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: AuthConfig,
    session: DbSession,
) -> UserProfile:
    if credentials is None:
        raise unauthorized()
    user_id = read_token_subject(credentials.credentials, settings)
    if user_id is None:
        raise unauthorized()
    profile = session.get(UserProfile, user_id)
    if profile is None:
        raise unauthorized()
    return profile


CurrentProfile = Annotated[UserProfile, Depends(get_current_profile)]
