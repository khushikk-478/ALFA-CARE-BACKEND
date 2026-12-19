import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


def _as_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


class AuthConfig:
    APP_ENV: str = os.getenv("APP_ENV", "development").strip().lower() or "development"
    SERVE_FRONTEND_DIST: bool = _as_bool(os.getenv("SERVE_FRONTEND_DIST"), default=False)
    DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()

    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    OTP_PEPPER: str = os.getenv("OTP_PEPPER", "").strip()
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "").strip()
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256").strip() or "HS256"
    BOOTSTRAP_SECRET: str = os.getenv("BOOTSTRAP_SECRET", "").strip()

    JWT_ISSUER: str = os.getenv("JWT_ISSUER", "alfacare-api").strip()
    JWT_AUDIENCE: str = os.getenv("JWT_AUDIENCE", "alfacare-web").strip()

    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10"))
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

    OTP_EXPIRE_MINUTES: int = int(os.getenv("OTP_EXPIRE_MINUTES", "5"))
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
    OTP_RESEND_COOLDOWN_SECONDS: int = int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60"))

    COOKIE_SECURE: bool = _as_bool(os.getenv("COOKIE_SECURE"), default=False)
    COOKIE_SAMESITE: str = os.getenv("COOKIE_SAMESITE", "lax").strip().lower() or "lax"

    CORS_ORIGINS: list[str] = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173").split(",")
        if origin.strip()
    ]


settings_cfg = AuthConfig()
