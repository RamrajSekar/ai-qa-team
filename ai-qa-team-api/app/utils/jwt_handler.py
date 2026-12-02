import jwt
from datetime import datetime, timedelta,timezone
from secrets import randbits
from app.config import settings

SECRET_KEY = settings.jwt_secret_key
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60
REFRESH_TOKEN_EXPIRE_DAYS = 7


def initial_session_version():
    # A replacement identity must not accept JWTs issued for the previous owner of its email.
    # Keep the counter within BSON's signed integer range for password reset increments.
    return (1 << 61) | randbits(61)


def session_matches(payload: dict, user: dict) -> bool:
    return payload.get("session_version", 0) == user.get("session_version", 0)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def create_refresh_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_token(token: str, expected_type: str = "access"):
    """Never accept a refresh credential as an API access credential."""
    payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "type", "email"]})
    if payload.get("type") != expected_type or not isinstance(payload.get("email"), str) or not payload["email"]:
        raise jwt.InvalidTokenError("Invalid token purpose or identity")
    return payload
