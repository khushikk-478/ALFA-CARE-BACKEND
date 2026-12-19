from datetime import datetime
import httpx
from app.core.config import settings_cfg


class TelegramDeliveryError(Exception):
    """Raised when Telegram configuration, bot permission, or API delivery fails."""


def build_telegram_otp_message(
    *,
    username: str,
    otp: str,
    generated_at: datetime,
    expires_at: datetime,
) -> str:
    gen_str = generated_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    exp_str = expires_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    return (
        "ALFA CARE – LOGIN VERIFICATION\n\n"
        f"Username: {username}\n\n"
        f"OTP: {otp}\n\n"
        f"Generated At: {gen_str}\n\n"
        f"Expires At: {exp_str}\n\n"
        "This OTP is valid for 5 minutes.\n\n"
        "Do not share this OTP outside the authorized login process."
    )


async def send_otp_to_telegram_group(
    *,
    username: str,
    otp: str,
    generated_at: datetime,
    expires_at: datetime,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """
    Verify bot membership & posting permissions in the single configured private Telegram group,
    then send the OTP message asynchronously with strict timeouts.
    Never logs OTP or bot token values.
    """
    bot_token = settings_cfg.TELEGRAM_BOT_TOKEN
    chat_id = settings_cfg.TELEGRAM_CHAT_ID
    if not bot_token or not chat_id:
        raise TelegramDeliveryError("Telegram Bot Token or Chat ID is not configured on the server.")

    if ":" not in bot_token:
        raise TelegramDeliveryError("Invalid Telegram Bot Token format.")
    bot_user_id = bot_token.split(":", 1)[0]
    base_url = f"https://api.telegram.org/bot{bot_token}"

    text = build_telegram_otp_message(
        username=username,
        otp=otp,
        generated_at=generated_at,
        expires_at=expires_at,
    )

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0))
    try:
        # 1. Verify bot is a member of the private group and permitted to send messages
        member_resp = await client.get(
            f"{base_url}/getChatMember",
            params={"chat_id": chat_id, "user_id": bot_user_id},
        )
        if member_resp.status_code != 200:
            raise TelegramDeliveryError(f"Telegram chat membership check failed (HTTP {member_resp.status_code}).")
        member_json = member_resp.json()
        if not member_json.get("ok"):
            raise TelegramDeliveryError("Telegram bot is not authorized for the configured group.")

        member_info = member_json.get("result") or {}
        status = (member_info.get("status") or "").lower()
        if status in ("left", "kicked", ""):
            raise TelegramDeliveryError("Telegram bot is not a member of the configured group.")
        if status == "restricted" and member_info.get("can_send_messages") is False:
            raise TelegramDeliveryError("Telegram bot lacks permission to send messages in the configured group.")
        if status == "administrator" and member_info.get("can_post_messages") is False:
            raise TelegramDeliveryError("Telegram bot administrator lacks message posting permission.")

        # 2. Send OTP message once without auto-retrying into duplicate challenges
        send_resp = await client.post(
            f"{base_url}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "disable_notification": False,
            },
        )
        if send_resp.status_code != 200:
            raise TelegramDeliveryError(f"Telegram sendMessage failed (HTTP {send_resp.status_code}).")
        send_json = send_resp.json()
        if not send_json.get("ok"):
            raise TelegramDeliveryError("Telegram API rejected OTP delivery.")

        return "SENT"
    except httpx.TimeoutException as exc:
        raise TelegramDeliveryError("Telegram API request timed out.") from exc
    except httpx.RequestError as exc:
        raise TelegramDeliveryError("Network error while reaching Telegram API.") from exc
    finally:
        if owns_client:
            await client.aclose()
