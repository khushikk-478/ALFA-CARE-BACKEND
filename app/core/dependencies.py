import hmac
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import decode_access_token, ensure_utc, hash_refresh_token, utc_now
from app.models.models import AuthRefreshToken, AuthSession, User

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def validate_csrf_double_submit(request: Request) -> None:
    """Enforce X-CSRF-Token header matches csrf_token cookie on state-changing requests."""
    if request.method.upper() not in UNSAFE_METHODS:
        return
    cookie_csrf = request.cookies.get("csrf_token") or ""
    header_csrf = request.headers.get("X-CSRF-Token") or ""
    if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(status_code=403, detail="CSRF verification failed.")


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """
    Validate HttpOnly JWT access_token cookie, verify session is active/unrevoked,
    verify user is active & permitted to log in, and enforce CSRF on mutating requests.
    """
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    validate_csrf_double_submit(request)

    try:
        claims = decode_access_token(token)
        user_id = int(claims["sub"])
        session_id = str(claims["sid"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired access token.")

    now = utc_now()
    session = db.query(AuthSession).filter(AuthSession.id == session_id, AuthSession.user_id == user_id).first()
    if not session or session.revoked_at is not None or ensure_utc(session.expires_at) <= now:
        raise HTTPException(status_code=401, detail="Session expired or revoked.")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="User account no longer exists.")
    if not user.is_active or not user.can_login:
        raise HTTPException(status_code=403, detail="User account is disabled.")

    request.state.auth_session_id = session_id
    request.state.current_user = user
    return user


def require_authenticated_user(current_user: User = Depends(get_current_user)) -> User:
    return current_user


def require_active_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_active or not current_user.can_login:
        raise HTTPException(status_code=403, detail="Account disabled.")
    return current_user


def require_role(*allowed_roles: str):
    allowed_set = {r.strip().upper() for r in allowed_roles}

    def _checker(current_user: User = Depends(require_active_user)) -> User:
        if (current_user.role or "").strip().upper() not in allowed_set:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{current_user.role}' is not authorized for this action.",
            )
        return current_user

    return _checker


def extract_session_from_cookies(request: Request, db: Session) -> str | None:
    """Safely extract session_id from either access_token or refresh_token cookie for logout."""
    access = request.cookies.get("access_token")
    if access:
        try:
            claims = decode_access_token(access)
            return str(claims.get("sid") or "")
        except Exception:
            pass
    raw_ref = request.cookies.get("refresh_token")
    if raw_ref:
        try:
            rt = db.query(AuthRefreshToken).filter(AuthRefreshToken.token_hash == hash_refresh_token(raw_ref)).first()
            if rt:
                return rt.session_id
        except Exception:
            pass
    return None
