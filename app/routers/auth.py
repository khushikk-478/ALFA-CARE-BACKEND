import hmac
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from app.core.config import settings_cfg
from app.core.database import get_db
from app.core.dependencies import (
    extract_session_from_cookies,
    require_active_user,
    require_role,
    validate_csrf_double_submit,
)
from app.core.security import generate_csrf_token, normalize_username, utc_now
from app.models.models import AuthAuditLog, AuthSession, Counter, User
from app.schemas.schemas import (
    AuthBootstrapAdminPayload,
    AuthRequestOtpPayload,
    AuthVerifyOtpPayload,
    UserCreatePayload,
    UserUpdatePayload,
)
from app.services.auth_service import (
    bootstrap_first_admin,
    record_auth_audit,
    request_otp_flow,
    revoke_session_by_id,
    rotate_refresh_session,
    serialize_user,
    verify_otp_and_create_session,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_meta(request: Request) -> tuple[str, str]:
    ip = request.client.host if request.client else ""
    ua = request.headers.get("User-Agent", "")
    return ip, ua


def _set_auth_cookies(response: Response, *, access_token: str, refresh_token: str, csrf_token: str) -> None:
    access_max_age = settings_cfg.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    refresh_max_age = settings_cfg.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=settings_cfg.COOKIE_SECURE,
        samesite=settings_cfg.COOKIE_SAMESITE,
        max_age=access_max_age,
        path="/api",
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=settings_cfg.COOKIE_SECURE,
        samesite=settings_cfg.COOKIE_SAMESITE,
        max_age=refresh_max_age,
        path="/api",
    )
    response.set_cookie(
        key="csrf_token",
        value=csrf_token,
        httponly=False,
        secure=settings_cfg.COOKIE_SECURE,
        samesite=settings_cfg.COOKIE_SAMESITE,
        max_age=refresh_max_age,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key="access_token", path="/api")
    response.delete_cookie(key="refresh_token", path="/api")
    response.delete_cookie(key="csrf_token", path="/")


@router.get("/bootstrap-status")
def get_bootstrap_status(db: Session = Depends(get_db)):
    user_exists = db.query(User.id).first() is not None
    return {
        "needs_bootstrap": not user_exists,
        "web_bootstrap_enabled": (not user_exists) and bool(settings_cfg.BOOTSTRAP_SECRET),
    }


@router.post("/bootstrap-admin", status_code=201)
def web_bootstrap_admin(
    payload: AuthBootstrapAdminPayload,
    request: Request,
    db: Session = Depends(get_db),
):
    if not settings_cfg.BOOTSTRAP_SECRET:
        raise HTTPException(
            status_code=403,
            detail="Web bootstrap is disabled. Use CLI: python -m app.cli.bootstrap_admin",
        )
    if not hmac.compare_digest(payload.bootstrap_secret, settings_cfg.BOOTSTRAP_SECRET):
        raise HTTPException(status_code=403, detail="Invalid bootstrap secret.")

    ip, ua = _client_meta(request)
    user = bootstrap_first_admin(
        db,
        username=payload.username,
        full_name=payload.full_name,
        ip_address=ip,
        user_agent=ua,
    )
    return {"status": "created", "user": serialize_user(user)}


@router.post("/request-otp")
async def request_otp(
    payload: AuthRequestOtpPayload,
    request: Request,
    db: Session = Depends(get_db),
):
    ip, ua = _client_meta(request)
    return await request_otp_flow(
        db,
        raw_username=payload.username,
        ip_address=ip,
        user_agent=ua,
    )


@router.post("/verify-otp")
def verify_otp(
    payload: AuthVerifyOtpPayload,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip, ua = _client_meta(request)
    result = verify_otp_and_create_session(
        db,
        challenge_id=payload.challenge_id,
        raw_username=payload.username,
        otp=payload.otp,
        ip_address=ip,
        user_agent=ua,
    )
    _set_auth_cookies(
        response,
        access_token=result["access_token"],
        refresh_token=result["refresh_token"],
        csrf_token=result["csrf_token"],
    )
    return {"status": "authenticated", "user": result["user"]}


@router.post("/refresh")
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    validate_csrf_double_submit(request)
    ip, ua = _client_meta(request)
    raw_refresh = request.cookies.get("refresh_token") or ""
    try:
        result = rotate_refresh_session(
            db,
            raw_refresh_token=raw_refresh,
            ip_address=ip,
            user_agent=ua,
        )
    except HTTPException:
        _clear_auth_cookies(response)
        raise

    _set_auth_cookies(
        response,
        access_token=result["access_token"],
        refresh_token=result["refresh_token"],
        csrf_token=result["csrf_token"],
    )
    return {"status": "refreshed", "user": result["user"]}


@router.post("/logout")
def logout_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    if request.cookies.get("access_token") or request.cookies.get("refresh_token"):
        validate_csrf_double_submit(request)
    ip, ua = _client_meta(request)
    sid = extract_session_from_cookies(request, db)
    if sid:
        revoke_session_by_id(
            db,
            session_id=sid,
            event_type="LOGOUT",
            ip_address=ip,
            user_agent=ua,
        )
    _clear_auth_cookies(response)
    return {"status": "logged_out"}


@router.get("/me")
def get_me(
    request: Request,
    response: Response,
    current_user: User = Depends(require_active_user),
):
    if not request.cookies.get("csrf_token"):
        response.set_cookie(
            key="csrf_token",
            value=generate_csrf_token(),
            httponly=False,
            secure=settings_cfg.COOKIE_SECURE,
            samesite=settings_cfg.COOKIE_SAMESITE,
            max_age=settings_cfg.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
            path="/",
        )
    return {"user": serialize_user(current_user)}


@router.get("/users")
def list_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    users = db.query(User).order_by(User.id.asc()).all()
    return {"items": [serialize_user(u) for u in users], "current_user_id": current_user.id}


@router.post("/users", status_code=201)
def create_user(
    payload: UserCreatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    norm_u = normalize_username(payload.username)
    if db.query(User).filter(User.username == norm_u).first():
        raise HTTPException(status_code=400, detail=f"Username '{norm_u}' already exists.")
    if payload.role == "Owner" and current_user.role != "Owner" and current_user.role != "Admin":
        raise HTTPException(status_code=403, detail="Unauthorized to assign Owner role.")

    if payload.assigned_counter_id is not None:
        c = db.query(Counter).filter(Counter.id == payload.assigned_counter_id, Counter.is_active.is_(True)).first()
        if not c:
            raise HTTPException(status_code=400, detail="Assigned counter not found or inactive.")

    ip, ua = _client_meta(request)
    new_u = User(
        username=norm_u,
        full_name=payload.full_name.strip(),
        role=payload.role,
        assigned_counter_id=payload.assigned_counter_id,
        is_active=payload.is_active,
        can_login=payload.can_login,
    )
    db.add(new_u)
    db.flush()
    record_auth_audit(
        db,
        user_id=current_user.id,
        event_type="USER_CREATE",
        event_status="SUCCESS",
        ip_address=ip,
        user_agent=ua,
        safe_metadata=f"created_user_id={new_u.id};username={norm_u};role={payload.role}",
    )
    db.commit()
    db.refresh(new_u)
    return serialize_user(new_u)


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == current_user.id and (payload.is_active is False or payload.can_login is False):
        raise HTTPException(status_code=400, detail="You cannot disable your own active account.")

    if payload.full_name is not None and payload.full_name.strip():
        target.full_name = payload.full_name.strip()
    if payload.role is not None:
        target.role = payload.role
    if payload.clear_assigned_counter:
        target.assigned_counter_id = None
    elif payload.assigned_counter_id is not None:
        c = db.query(Counter).filter(Counter.id == payload.assigned_counter_id, Counter.is_active.is_(True)).first()
        if not c:
            raise HTTPException(status_code=400, detail="Assigned counter not found or inactive.")
        target.assigned_counter_id = payload.assigned_counter_id
    if payload.is_active is not None:
        target.is_active = payload.is_active
    if payload.can_login is not None:
        target.can_login = payload.can_login

    now = utc_now()
    if not target.is_active or not target.can_login:
        # Immediately revoke active sessions of disabled user
        active_sessions = (
            db.query(AuthSession)
            .filter(AuthSession.user_id == target.id, AuthSession.revoked_at.is_(None))
            .all()
        )
        for s in active_sessions:
            revoke_session_by_id(
                db,
                session_id=s.id,
                actor_user_id=current_user.id,
                event_type="SESSION_REVOKE",
                ip_address=request.client.host if request.client else "",
                user_agent=request.headers.get("User-Agent", ""),
            )

    ip, ua = _client_meta(request)
    record_auth_audit(
        db,
        user_id=current_user.id,
        event_type="USER_UPDATE",
        event_status="SUCCESS",
        ip_address=ip,
        user_agent=ua,
        safe_metadata=f"target_user_id={target.id};active={target.is_active};role={target.role}",
    )
    target.updated_at = now
    db.commit()
    db.refresh(target)
    return serialize_user(target)


@router.get("/sessions")
def list_sessions(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    rows = db.query(AuthSession).order_by(AuthSession.created_at.desc()).limit(100).all()
    user_map = {u.id: u for u in db.query(User).all()}
    return {
        "items": [
            {
                "id": s.id,
                "user_id": s.user_id,
                "username": user_map[s.user_id].username if s.user_id in user_map else "",
                "role": user_map[s.user_id].role if s.user_id in user_map else "",
                "created_at": s.created_at.strftime("%d %b %Y, %I:%M %p") if s.created_at else "",
                "expires_at": s.expires_at.strftime("%d %b %Y, %I:%M %p") if s.expires_at else "",
                "revoked_at": s.revoked_at.strftime("%d %b %Y, %I:%M %p") if s.revoked_at else None,
                "ip_address": s.ip_address or "",
            }
            for s in rows
        ]
    }


@router.post("/sessions/{session_id}/revoke")
def admin_revoke_session(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    ip, ua = _client_meta(request)
    ok = revoke_session_by_id(
        db,
        session_id=session_id,
        actor_user_id=current_user.id,
        event_type="SESSION_REVOKE",
        ip_address=ip,
        user_agent=ua,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"status": "revoked", "session_id": session_id}


@router.get("/audit-logs")
def get_auth_audit_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    logs = db.query(AuthAuditLog).order_by(AuthAuditLog.id.desc()).limit(100).all()
    user_map = {u.id: u.username for u in db.query(User).all()}
    return {
        "items": [
            {
                "id": l.id,
                "username": user_map.get(l.user_id, "—") if l.user_id else "Unknown",
                "event_type": l.event_type,
                "event_status": l.event_status,
                "timestamp": l.timestamp.strftime("%d %b %Y, %I:%M:%S %p") if l.timestamp else "",
                "ip_address": l.ip_address or "",
                "safe_metadata": l.safe_metadata or "",
            }
            for l in logs
        ]
    }
