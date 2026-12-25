from datetime import datetime, timedelta, timezone
from functools import lru_cache
from secrets import token_urlsafe
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from backend.app.config import AuthSettings

TOKEN_ALGORITHM = "HS256"
TOKEN_ISSUER = "twiggy-genie"
TOKEN_AUDIENCE = "twiggy-commerce"
TOKEN_LIFETIME = timedelta(hours=1)
password_hasher = PasswordHasher()


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    return password_hasher.hash(token_urlsafe())


def password_matches(password: str, stored_hash: str | None) -> bool:
    try:
        password_hasher.verify(stored_hash or dummy_password_hash(), password)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def issue_token(user_id: UUID, settings: AuthSettings) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "iat": now,
            "exp": now + TOKEN_LIFETIME,
        },
        settings.auth_secret.get_secret_value(),
        algorithm=TOKEN_ALGORITHM,
    )


def read_token_subject(token: str, settings: AuthSettings) -> UUID | None:
    try:
        claims = jwt.decode(
            token,
            settings.auth_secret.get_secret_value(),
            algorithms=[TOKEN_ALGORITHM],
            issuer=TOKEN_ISSUER,
            audience=TOKEN_AUDIENCE,
            options={"require": ["sub", "iss", "aud", "iat", "exp"]},
        )
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
