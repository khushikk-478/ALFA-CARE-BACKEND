import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
import jwt
from app.core.config import settings_cfg


def utc_now() -> datetime:
    """Return timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize SQLite naive UTC datetimes to timezone-aware UTC for safe comparison."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_username(username: str) -> str:
    return (username or "").strip().lstrip("@").lower()


def _require_pepper() -> bytes:
    pepper = settings_cfg.OTP_PEPPER
    if not pepper:
        raise RuntimeError("OTP_PEPPER environment variable is not configured.")
    return pepper.encode("utf-8")


def _require_jwt_secret() -> str:
    secret = settings_cfg.JWT_SECRET_KEY
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY environment variable is not configured.")
    return secret


def generate_otp() -> str:
    """Generate a cryptographically random 6-digit OTP using secrets."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(challenge_id: str, otp: str) -> str:
    """Compute HMAC-SHA256 digest bound to challenge_id + otp using server OTP_PEPPER."""
    msg = f"{challenge_id}:{otp}".encode("utf-8")
    return hmac.new(_require_pepper(), msg, hashlib.sha256).hexdigest()


def verify_otp_hash(challenge_id: str, otp: str, stored_hash: str) -> bool:
    """Verify OTP digest using constant-time hmac.compare_digest."""
    if not stored_hash:
        return False
    expected = hash_otp(challenge_id, otp)
    return hmac.compare_digest(expected, stored_hash)


def generate_refresh_token() -> str:
    """Generate a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Hash refresh token via HMAC-SHA256 keyed by JWT_SECRET_KEY."""
    secret = _require_jwt_secret().encode("utf-8")
    return hmac.new(secret, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def create_access_token(*, user_id: int, session_id: str) -> tuple[str, str]:
    """
    Issue a short-lived HS256 JWT access token with minimal safe claims only.
    Returns (encoded_jwt, jti).
    """
    now = utc_now()
    jti = str(uuid.uuid4())
    exp = now + timedelta(minutes=settings_cfg.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "sid": session_id,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": settings_cfg.JWT_ISSUER,
        "aud": settings_cfg.JWT_AUDIENCE,
    }
    token = jwt.encode(payload, _require_jwt_secret(), algorithm=settings_cfg.JWT_ALGORITHM)
    return token, jti


def decode_access_token(token: str) -> dict:
    """Decode & strictly validate signature, expiry, issuer, and audience claims."""
    return jwt.decode(
        token,
        _require_jwt_secret(),
        algorithms=[settings_cfg.JWT_ALGORITHM],
        issuer=settings_cfg.JWT_ISSUER,
        audience=settings_cfg.JWT_AUDIENCE,
        options={"require": ["sub", "sid", "jti", "iat", "exp", "iss", "aud"]},
    )
