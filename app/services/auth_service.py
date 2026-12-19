import uuid
from datetime import timedelta
from fastapi import HTTPException
import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.config import settings_cfg
from app.core.security import (
    ensure_utc,
    generate_csrf_token,
    generate_otp,
    generate_refresh_token,
    hash_otp,
    hash_refresh_token,
    create_access_token,
    normalize_username,
    utc_now,
    verify_otp_hash,
)
from app.models.models import AuthAuditLog, AuthOtpChallenge, AuthRefreshToken, AuthSession, User
from app.services.rate_limiter import check_and_record_rate_limit
from app.services.telegram_service import TelegramDeliveryError, send_otp_to_telegram_group


def _acquire_write_lock(db: Session) -> None:
    """Serialize write transactions across concurrent OTP verify / token rotation requests on SQLite."""
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "sqlite":
        if db.in_transaction():
            db.commit()
        db.execute(text("BEGIN IMMEDIATE"))


def record_auth_audit(
    db: Session,
    *,
    user_id: int | None,
    event_type: str,
    event_status: str,
    ip_address: str = "",
    user_agent: str = "",
    safe_metadata: str = "",
) -> None:
    """Append security audit record without storing OTPs, tokens, or credentials."""
    db.add(
        AuthAuditLog(
            user_id=user_id,
            event_type=event_type[:50],
            event_status=event_status[:40],
            timestamp=utc_now(),
            ip_address=(ip_address or "")[:64],
            user_agent=(user_agent or "")[:300],
            safe_metadata=safe_metadata[:500],
        )
    )


def serialize_user(u: User) -> dict:
    counter = getattr(u, "assigned_counter", None)
    active_counter = counter if counter and not bool(getattr(counter, "is_deleted", False)) else None
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "role": u.role,
        "assigned_counter_id": active_counter.id if active_counter else None,
        "assigned_counter_name": active_counter.name if active_counter else "",
        "assigned_counter_initials": active_counter.initials if active_counter else "",
        "is_active": bool(u.is_active),
        "can_login": bool(u.can_login),
        "created_at": u.created_at.isoformat() if u.created_at else "",
    }


def bootstrap_first_admin(
    db: Session,
    *,
    username: str,
    full_name: str,
    ip_address: str = "",
    user_agent: str = "",
) -> User:
    """Create the very first Admin user only when no user exists in the database."""
    _acquire_write_lock(db)
    existing_count = db.query(User).count()
    if existing_count > 0:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Initial admin bootstrap already completed. Ask an Admin to add additional users.",
        )

    norm_u = normalize_username(username)
    user = User(
        username=norm_u,
        full_name=full_name.strip(),
        role="Admin",
        is_active=True,
        can_login=True,
    )
    db.add(user)
    db.flush()
    record_auth_audit(
        db,
        user_id=user.id,
        event_type="ADMIN_BOOTSTRAP",
        event_status="SUCCESS",
        ip_address=ip_address,
        user_agent=user_agent,
        safe_metadata=f"Bootstrapped first Admin '{norm_u}'",
    )
    db.commit()
    db.refresh(user)
    return user


async def request_otp_flow(
    db: Session,
    *,
    raw_username: str,
    ip_address: str = "",
    user_agent: str = "",
    http_client: httpx.AsyncClient | None = None,
) -> dict:
    """
    Validate username, enforce IP/username rate limits & resend cooldown, invalidate previous active
    challenges, generate HMAC-hashed OTP, and send via Telegram Bot API.
    """
    username = normalize_username(raw_username)

    check_and_record_rate_limit(
        db,
        bucket_key=f"otp_ip:{ip_address or 'unknown'}",
        limit=10,
        window_seconds=900,
        detail="Too many OTP requests from this IP address. Try again in 15 minutes.",
    )
    check_and_record_rate_limit(
        db,
        bucket_key=f"otp_user:{username}",
        limit=3,
        window_seconds=900,
        detail="Too many OTP requests for this account. Try again in 15 minutes.",
    )

    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active or not user.can_login:
        reason = "UNKNOWN_USER" if not user else ("INACTIVE_USER" if not user.is_active else "LOGIN_DISABLED")
        record_auth_audit(
            db,
            user_id=user.id if user else None,
            event_type="OTP_REQUEST",
            event_status="DENIED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"reason={reason};username={username}",
        )
        db.commit()
        # Generic response prevents username/account status enumeration while denying any real challenge
        return {
            "status": "ok",
            "challenge_id": str(uuid.uuid4()),
            "expires_in_seconds": settings_cfg.OTP_EXPIRE_MINUTES * 60,
            "cooldown_seconds": settings_cfg.OTP_RESEND_COOLDOWN_SECONDS,
            "message": "If the account is active and eligible, a verification OTP has been sent to Telegram.",
        }

    now = utc_now()
    # Check 60-second resend cooldown against most recent active/delivered challenge
    latest = (
        db.query(AuthOtpChallenge)
        .filter(
            AuthOtpChallenge.user_id == user.id,
            AuthOtpChallenge.status.in_(["PENDING", "DELIVERED", "VERIFIED", "LOCKED"]),
        )
        .order_by(AuthOtpChallenge.created_at.desc())
        .first()
    )
    if latest and latest.created_at:
        elapsed = (now - ensure_utc(latest.created_at)).total_seconds()
        if elapsed < settings_cfg.OTP_RESEND_COOLDOWN_SECONDS and latest.status in ("PENDING", "DELIVERED"):
            remaining = int(settings_cfg.OTP_RESEND_COOLDOWN_SECONDS - elapsed) + 1
            record_auth_audit(
                db,
                user_id=user.id,
                event_type="OTP_REQUEST",
                event_status="COOLDOWN",
                ip_address=ip_address,
                user_agent=user_agent,
                safe_metadata=f"retry_after={remaining}s",
            )
            db.commit()
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {remaining} seconds before requesting another OTP.",
                headers={"Retry-After": str(remaining)},
            )

    # Atomically invalidate all previous unverified challenges for this user
    db.query(AuthOtpChallenge).filter(
        AuthOtpChallenge.user_id == user.id,
        AuthOtpChallenge.status.in_(["PENDING", "DELIVERED"]),
    ).update(
        {"status": "INVALIDATED", "invalidated_at": now},
        synchronize_session=False,
    )

    challenge_id = str(uuid.uuid4())
    otp_code = generate_otp()
    expires_at = now + timedelta(minutes=settings_cfg.OTP_EXPIRE_MINUTES)
    challenge = AuthOtpChallenge(
        id=challenge_id,
        user_id=user.id,
        otp_hash=hash_otp(challenge_id, otp_code),
        status="PENDING",
        attempts=0,
        expires_at=expires_at,
        created_at=now,
        delivery_status="PENDING",
    )
    db.add(challenge)
    db.commit()

    # Send OTP to configured Telegram group; invalidate immediately if delivery fails
    try:
        delivery = await send_otp_to_telegram_group(
            username=user.username,
            otp=otp_code,
            generated_at=now,
            expires_at=expires_at,
            http_client=http_client,
        )
    except TelegramDeliveryError as exc:
        challenge_row = db.query(AuthOtpChallenge).filter(AuthOtpChallenge.id == challenge_id).first()
        if challenge_row:
            challenge_row.status = "DELIVERY_FAILED"
            challenge_row.delivery_status = str(exc)[:120]
            challenge_row.invalidated_at = utc_now()
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_REQUEST",
            event_status="DELIVERY_FAILED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"challenge_id={challenge_id};error={str(exc)[:120]}",
        )
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="Unable to deliver OTP via Telegram right now. Please contact your clinic administrator.",
        )

    challenge_row = db.query(AuthOtpChallenge).filter(AuthOtpChallenge.id == challenge_id).first()
    if challenge_row:
        challenge_row.status = "DELIVERED"
        challenge_row.delivery_status = delivery
    record_auth_audit(
        db,
        user_id=user.id,
        event_type="OTP_REQUEST",
        event_status="SUCCESS",
        ip_address=ip_address,
        user_agent=user_agent,
        safe_metadata=f"challenge_id={challenge_id}",
    )
    db.commit()

    return {
        "status": "ok",
        "challenge_id": challenge_id,
        "expires_in_seconds": settings_cfg.OTP_EXPIRE_MINUTES * 60,
        "cooldown_seconds": settings_cfg.OTP_RESEND_COOLDOWN_SECONDS,
        "message": "Verification OTP has been sent to the authorized Telegram group.",
    }


def verify_otp_and_create_session(
    db: Session,
    *,
    challenge_id: str,
    raw_username: str,
    otp: str,
    ip_address: str = "",
    user_agent: str = "",
) -> dict:
    """
    Atomically verify challenge + constant-time OTP check inside an immediate write lock,
    mark challenge VERIFIED (single-use), and issue session + JWT + rotating refresh token.
    """
    username = normalize_username(raw_username)
    now = utc_now()
    generic_error = "Invalid or expired OTP. Please check the code or request a new one."

    _acquire_write_lock(db)
    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active or not user.can_login:
        record_auth_audit(
            db,
            user_id=user.id if user else None,
            event_type="OTP_VERIFY",
            event_status="DENIED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"reason=user_ineligible;username={username}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail=generic_error)

    ch_q = db.query(AuthOtpChallenge).filter(
        AuthOtpChallenge.id == challenge_id,
        AuthOtpChallenge.user_id == user.id,
    )
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        ch_q = ch_q.with_for_update()
    challenge = ch_q.first()

    if not challenge:
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_VERIFY",
            event_status="DENIED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"reason=challenge_mismatch;challenge_id={challenge_id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail=generic_error)

    if challenge.status != "DELIVERED":
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_VERIFY",
            event_status="DENIED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"reason=status_{challenge.status};challenge_id={challenge_id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail=generic_error)

    if ensure_utc(challenge.expires_at) <= now:
        challenge.status = "EXPIRED"
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_VERIFY",
            event_status="EXPIRED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"challenge_id={challenge_id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="OTP has expired. Please request a new code.")

    if challenge.attempts >= settings_cfg.OTP_MAX_ATTEMPTS:
        challenge.status = "LOCKED"
        challenge.invalidated_at = now
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_VERIFY",
            event_status="LOCKED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"challenge_id={challenge_id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Maximum OTP attempts exceeded. Please request a new code.")

    if not verify_otp_hash(challenge.id, otp, challenge.otp_hash):
        challenge.attempts += 1
        status_label = "DENIED"
        msg = generic_error
        if challenge.attempts >= settings_cfg.OTP_MAX_ATTEMPTS:
            challenge.status = "LOCKED"
            challenge.invalidated_at = now
            status_label = "LOCKED"
            msg = "Maximum OTP attempts exceeded. Please request a new code."
        record_auth_audit(
            db,
            user_id=user.id,
            event_type="OTP_VERIFY",
            event_status=status_label,
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"challenge_id={challenge_id};attempts={challenge.attempts}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail=msg)

    # Atomic single-use transition
    challenge.status = "VERIFIED"
    challenge.verified_at = now

    session_id = str(uuid.uuid4())
    refresh_expires = now + timedelta(days=settings_cfg.REFRESH_TOKEN_EXPIRE_DAYS)
    session = AuthSession(
        id=session_id,
        user_id=user.id,
        created_at=now,
        expires_at=refresh_expires,
        last_activity_at=now,
        user_agent=(user_agent or "")[:300],
        ip_address=(ip_address or "")[:64],
    )
    db.add(session)

    raw_refresh = generate_refresh_token()
    refresh_id = str(uuid.uuid4())
    db.add(
        AuthRefreshToken(
            id=refresh_id,
            session_id=session_id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=refresh_expires,
            created_at=now,
        )
    )

    access_jwt, _ = create_access_token(user_id=user.id, session_id=session_id)
    csrf_tok = generate_csrf_token()

    record_auth_audit(
        db,
        user_id=user.id,
        event_type="OTP_VERIFY",
        event_status="SUCCESS",
        ip_address=ip_address,
        user_agent=user_agent,
        safe_metadata=f"challenge_id={challenge_id};session_id={session_id}",
    )
    db.commit()

    return {
        "user": serialize_user(user),
        "access_token": access_jwt,
        "refresh_token": raw_refresh,
        "csrf_token": csrf_tok,
        "session_id": session_id,
    }


def rotate_refresh_session(
    db: Session,
    *,
    raw_refresh_token: str,
    ip_address: str = "",
    user_agent: str = "",
) -> dict:
    """
    Validate and rotate opaque refresh token inside an atomic transaction.
    Detects token replay/reuse and immediately revokes the affected session.
    """
    check_and_record_rate_limit(
        db,
        bucket_key=f"refresh_ip:{ip_address or 'unknown'}",
        limit=30,
        window_seconds=900,
        detail="Too many session refresh attempts. Please wait and try again.",
    )

    if not raw_refresh_token:
        raise HTTPException(status_code=401, detail="Refresh session missing.")

    now = utc_now()
    tok_hash = hash_refresh_token(raw_refresh_token)

    _acquire_write_lock(db)
    rt_q = db.query(AuthRefreshToken).filter(AuthRefreshToken.token_hash == tok_hash)
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        rt_q = rt_q.with_for_update()
    rt = rt_q.first()

    if not rt:
        record_auth_audit(
            db,
            user_id=None,
            event_type="TOKEN_REFRESH",
            event_status="DENIED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata="reason=unknown_refresh_token",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid or expired session.")

    session = db.query(AuthSession).filter(AuthSession.id == rt.session_id).first()
    if not session:
        db.commit()
        raise HTTPException(status_code=401, detail="Session not found.")

    # Replay / reuse detection!
    if rt.revoked_at is not None or rt.replaced_by_token_id is not None:
        session.revoked_at = session.revoked_at or now
        db.query(AuthRefreshToken).filter(
            AuthRefreshToken.session_id == session.id,
            AuthRefreshToken.revoked_at.is_(None),
        ).update({"revoked_at": now}, synchronize_session=False)
        record_auth_audit(
            db,
            user_id=session.user_id,
            event_type="TOKEN_REFRESH",
            event_status="REUSE_DETECTED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"session_id={session.id};token_id={rt.id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Session revoked due to token reuse detection.")

    if session.revoked_at is not None or ensure_utc(session.expires_at) <= now or ensure_utc(rt.expires_at) <= now:
        rt.revoked_at = now
        record_auth_audit(
            db,
            user_id=session.user_id,
            event_type="TOKEN_REFRESH",
            event_status="EXPIRED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"session_id={session.id}",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired. Please log in again.")

    user = db.query(User).filter(User.id == session.user_id).first()
    if not user or not user.is_active or not user.can_login:
        session.revoked_at = now
        rt.revoked_at = now
        record_auth_audit(
            db,
            user_id=session.user_id,
            event_type="TOKEN_REFRESH",
            event_status="USER_DISABLED",
            ip_address=ip_address,
            user_agent=user_agent,
            safe_metadata=f"session_id={session.id}",
        )
        db.commit()
        raise HTTPException(status_code=403, detail="User account is disabled.")

    new_raw = generate_refresh_token()
    new_id = str(uuid.uuid4())
    rt.revoked_at = now
    rt.replaced_by_token_id = new_id
    session.last_activity_at = now

    db.add(
        AuthRefreshToken(
            id=new_id,
            session_id=session.id,
            token_hash=hash_refresh_token(new_raw),
            expires_at=session.expires_at,
            created_at=now,
        )
    )

    access_jwt, _ = create_access_token(user_id=user.id, session_id=session.id)
    csrf_tok = generate_csrf_token()
    record_auth_audit(
        db,
        user_id=user.id,
        event_type="TOKEN_REFRESH",
        event_status="SUCCESS",
        ip_address=ip_address,
        user_agent=user_agent,
        safe_metadata=f"session_id={session.id}",
    )
    db.commit()

    return {
        "user": serialize_user(user),
        "access_token": access_jwt,
        "refresh_token": new_raw,
        "csrf_token": csrf_tok,
        "session_id": session.id,
    }


def revoke_session_by_id(
    db: Session,
    *,
    session_id: str,
    actor_user_id: int | None = None,
    event_type: str = "LOGOUT",
    ip_address: str = "",
    user_agent: str = "",
) -> bool:
    now = utc_now()
    _acquire_write_lock(db)
    session = db.query(AuthSession).filter(AuthSession.id == session_id).first()
    if not session:
        db.commit()
        return False

    if session.revoked_at is None:
        session.revoked_at = now
    db.query(AuthRefreshToken).filter(
        AuthRefreshToken.session_id == session.id,
        AuthRefreshToken.revoked_at.is_(None),
    ).update({"revoked_at": now}, synchronize_session=False)

    record_auth_audit(
        db,
        user_id=actor_user_id or session.user_id,
        event_type=event_type,
        event_status="SUCCESS",
        ip_address=ip_address,
        user_agent=user_agent,
        safe_metadata=f"session_id={session.id}",
    )
    db.commit()
    return True
