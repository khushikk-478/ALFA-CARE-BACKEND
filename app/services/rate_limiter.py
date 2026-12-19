from datetime import timedelta
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.core.security import utc_now
from app.models.models import AuthRateLimitEvent


def check_and_record_rate_limit(
    db: Session,
    *,
    bucket_key: str,
    limit: int,
    window_seconds: int,
    detail: str,
    record_on_allow: bool = True,
) -> None:
    """
    Persistent SQLite/SQL sliding-window rate limiter stored in auth_rate_limits.
    Shared safely across worker processes without relying solely on in-memory dictionaries.
    """
    now = utc_now()
    cutoff = now - timedelta(seconds=window_seconds)

    # Prune expired rows in this bucket periodically
    db.query(AuthRateLimitEvent).filter(
        AuthRateLimitEvent.bucket_key == bucket_key,
        AuthRateLimitEvent.created_at < cutoff,
    ).delete(synchronize_session=False)

    current_count = (
        db.query(AuthRateLimitEvent)
        .filter(
            AuthRateLimitEvent.bucket_key == bucket_key,
            AuthRateLimitEvent.created_at >= cutoff,
        )
        .count()
    )
    if current_count >= limit:
        db.commit()
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(window_seconds)},
        )

    if record_on_allow:
        db.add(AuthRateLimitEvent(bucket_key=bucket_key, created_at=now))
        db.commit()
