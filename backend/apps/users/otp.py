"""Short-lived email OTP challenges stored in the shared Redis/Valkey cache."""

import hashlib
import hmac
import json
import logging
import secrets
import smtplib
from typing import cast
from uuid import uuid4

from django.conf import settings
from django.core.mail import send_mail
from django.utils.html import escape
from redis.exceptions import RedisError

from apps.common.api_cache import get_redis_client

logger = logging.getLogger(__name__)

OTP_TTL_SECONDS = 600
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5


class OtpError(Exception):
    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _digest(value: str) -> str:
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _cache_prefix() -> str:
    return f"{getattr(settings, 'REDIS_KEY_PREFIX', 'rooista')}:otp:v2"


def _owner_cache_tag(owner: str) -> str:
    return f"{{{_digest(owner)}}}"


def _challenge_key(purpose: str, owner: str) -> str:
    return f"{_cache_prefix()}:{_owner_cache_tag(owner)}:challenge:{purpose}"


def _attempts_key(purpose: str, owner: str) -> str:
    return f"{_cache_prefix()}:{_owner_cache_tag(owner)}:attempts:{purpose}"


def _cooldown_key(purpose: str, owner: str) -> str:
    return f"{_cache_prefix()}:{_owner_cache_tag(owner)}:cooldown:{purpose}"


def _parse_challenge(serialized: str) -> tuple[str, str, str, dict[str, str]]:
    raw_payload: object = json.loads(serialized)
    if not isinstance(raw_payload, dict):
        raise ValueError("OTP challenge must be an object.")
    payload = cast(dict[str, object], raw_payload)

    challenge_id = payload.get("challenge_id")
    purpose = payload.get("purpose")
    context_digest = payload.get("context_digest")
    raw_code_digests = payload.get("code_digests")
    if (
        not isinstance(challenge_id, str)
        or not isinstance(purpose, str)
        or not isinstance(context_digest, str)
        or not isinstance(raw_code_digests, dict)
    ):
        raise ValueError("OTP challenge is missing required fields.")

    code_digests: dict[str, str] = {}
    for channel, digest in cast(dict[object, object], raw_code_digests).items():
        if not isinstance(channel, str) or not isinstance(digest, str):
            raise ValueError("OTP challenge contains invalid code data.")
        code_digests[channel] = digest
    return challenge_id, purpose, context_digest, code_digests


_REPLACE_CHALLENGE_SCRIPT = """
redis.call("set", KEYS[1], ARGV[1], "EX", ARGV[2])
redis.call("del", KEYS[2])
return 1
"""

_RECORD_FAILED_ATTEMPT_SCRIPT = """
if redis.call("get", KEYS[1]) ~= ARGV[1] then
    return -1
end
local attempts = redis.call("incr", KEYS[2])
if attempts == 1 then
    redis.call("expire", KEYS[2], ARGV[2])
end
if attempts >= tonumber(ARGV[3]) then
    redis.call("del", KEYS[1], KEYS[2])
end
return attempts
"""

_CONSUME_CHALLENGE_SCRIPT = """
if redis.call("get", KEYS[1]) ~= ARGV[1] then
    return 0
end
redis.call("del", KEYS[1], KEYS[2])
return 1
"""

_CLEANUP_ISSUE_SCRIPT = """
if ARGV[1] ~= "" and redis.call("get", KEYS[1]) == ARGV[1] then
    redis.call("del", KEYS[1], KEYS[2])
end
if redis.call("get", KEYS[3]) == ARGV[2] then
    redis.call("del", KEYS[3])
end
return 1
"""


def issue_otp_challenge(
    purpose: str,
    owner: str,
    context: dict[str, str | int],
    destinations: dict[str, str],
) -> str:
    """Create a bound challenge and email its codes without storing them in plaintext."""
    if settings.EMAIL_BACKEND.endswith(".console.EmailBackend"):
        raise OtpError(
            "Email verification is not configured on this server.",
            503,
        )
    if (
        settings.EMAIL_HOST.lower() == "smtp.gmail.com"
        and settings.EMAIL_BACKEND.endswith(".smtp.EmailBackend")
        and not (settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD)
    ):
        raise OtpError(
            "Gmail email delivery is not configured. Set EMAIL_HOST_USER "
            "to the sending Gmail address and EMAIL_HOST_PASSWORD to its "
            "Google App Password.",
            503,
        )

    redis = None
    cooldown_key = _cooldown_key(purpose, owner)
    challenge_id = uuid4().hex
    challenge_key = _challenge_key(purpose, owner)
    attempts_key = _attempts_key(purpose, owner)
    serialized_payload: str | None = None

    try:
        redis = get_redis_client()
        if not redis.set(
            cooldown_key,
            challenge_id,
            ex=OTP_RESEND_COOLDOWN_SECONDS,
            nx=True,
        ):
            raise OtpError(
                "A verification code was just sent. Please wait one minute before requesting another.",
                429,
            )

        codes = {
            channel: f"{secrets.randbelow(1_000_000):06d}"
            for channel in destinations
        }
        payload: dict[str, object] = {
            "challenge_id": challenge_id,
            "purpose": purpose,
            "context_digest": _digest(json.dumps(context, sort_keys=True)),
            "code_digests": {
                channel: _digest(f"{challenge_id}:{purpose}:{channel}:{code}")
                for channel, code in codes.items()
            },
        }
        serialized_payload = json.dumps(payload, separators=(",", ":"))
        if not redis.eval(
            _REPLACE_CHALLENGE_SCRIPT,
            2,
            challenge_key,
            attempts_key,
            serialized_payload,
            OTP_TTL_SECONDS,
        ):
            raise OtpError(
                "The verification service is temporarily unavailable.",
                503,
            )

        purpose_text = {
            "registration": "create your Rooista account",
            "contact_change": "change your registered contact details",
        }.get(purpose, "verify your account")
        for channel, recipient in destinations.items():
            code = codes[channel]
            subject = "Your Rooista email verification code"
            message = (
                "ROOISTA | Verify your email\n\n"
                f"Use this 6-digit code to {purpose_text}:\n\n"
                f"{code}\n\n"
                "This code expires in 10 minutes and can be used once. "
                "If you did not request it, you can ignore this email."
            )
            html_message = f"""\
<!doctype html>
<html lang="en">
  <body style="margin:0;padding:24px;background:#f3f5f9;font-family:Arial,Helvetica,sans-serif;color:#172033;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e4e8f0;border-radius:12px;">
      <tr>
        <td style="padding:24px 28px;background:#172033;border-radius:12px 12px 0 0;">
          <div style="font-size:24px;font-weight:700;letter-spacing:1px;color:#ffffff;">ROOISTA</div>
          <div style="margin-top:6px;font-size:13px;color:#d9e1ef;">Room booking, made simpler</div>
        </td>
      </tr>
      <tr>
        <td style="padding:30px 28px;">
          <h1 style="margin:0 0 14px;font-size:22px;line-height:1.3;color:#172033;">Verify your email address</h1>
          <p style="margin:0 0 20px;font-size:15px;line-height:1.6;color:#465267;">
            Use the verification code below to {escape(purpose_text)}.
          </p>
          <div style="padding:18px;text-align:center;background:#f5f7fb;border:1px solid #e4e8f0;border-radius:8px;">
            <div style="font-size:12px;font-weight:700;letter-spacing:1.5px;color:#68758a;">YOUR 6-DIGIT CODE</div>
            <div style="margin-top:8px;font-size:34px;font-weight:700;letter-spacing:8px;color:#172033;">{code}</div>
          </div>
          <p style="margin:20px 0 0;font-size:14px;line-height:1.6;color:#465267;">
            This code expires in <strong>10 minutes</strong> and can only be used once.
          </p>
          <p style="margin:14px 0 0;font-size:13px;line-height:1.6;color:#68758a;">
            If you did not request this code, you can safely ignore this email. Never share your code with anyone.
          </p>
        </td>
      </tr>
      <tr>
        <td style="padding:16px 28px;border-top:1px solid #e4e8f0;font-size:12px;color:#68758a;">
          Rooista Account Security
        </td>
      </tr>
    </table>
  </body>
</html>"""
            sent_count = send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [recipient],
                fail_silently=False,
                html_message=html_message,
            )
            if sent_count != 1:
                raise OtpDeliveryError("The verification email was not accepted.")
    except OtpError:
        raise
    except RedisError as error:
        if redis is not None:
            try:
                redis.eval(
                    _CLEANUP_ISSUE_SCRIPT,
                    3,
                    challenge_key,
                    attempts_key,
                    cooldown_key,
                    serialized_payload or "",
                    challenge_id,
                )
            except RedisError as cleanup_error:
                logger.error(
                    "Could not clean up OTP challenge state (%s)",
                    type(cleanup_error).__name__,
                )
        logger.error(
            "Could not store an OTP challenge for %s (%s)",
            purpose,
            type(error).__name__,
        )
        raise OtpError(
            "The verification service is unavailable, so no email was sent. Please try again later.",
            503,
        ) from error
    except (OSError, smtplib.SMTPException, ValueError, OtpDeliveryError) as error:
        if redis is not None:
            try:
                redis.eval(
                    _CLEANUP_ISSUE_SCRIPT,
                    3,
                    challenge_key,
                    attempts_key,
                    cooldown_key,
                    serialized_payload or "",
                    challenge_id,
                )
            except RedisError as cleanup_error:
                logger.error(
                    "Could not clean up OTP challenge state (%s)",
                    type(cleanup_error).__name__,
                )
        logger.error(
            "Could not deliver an OTP email for %s (%s)",
            purpose,
            type(error).__name__,
        )
        raise OtpError(
            "The verification email could not be confirmed as delivered. Check the address and try again later.",
            503,
        ) from error

    return challenge_id


class OtpDeliveryError(Exception):
    """Raised when an email backend reports that it accepted no message."""


def verify_otp_challenge(
    challenge_id: str,
    purpose: str,
    owner: str,
    context: dict[str, str | int],
    codes: dict[str, str],
) -> None:
    """Verify the owner's current challenge and atomically consume it once."""
    challenge_key = _challenge_key(purpose, owner)
    attempts_key = _attempts_key(purpose, owner)

    try:
        redis = get_redis_client()
        serialized = redis.get(challenge_key)
        if not serialized:
            raise OtpError("The verification code is invalid or has expired.")
        if isinstance(serialized, bytes):
            try:
                serialized = serialized.decode("utf-8")
            except UnicodeDecodeError as error:
                redis.delete(challenge_key, attempts_key)
                raise OtpError(
                    "The verification service is temporarily unavailable.",
                    503,
                ) from error

        try:
            stored_challenge_id, challenge_purpose, context_digest, expected_codes = (
                _parse_challenge(serialized)
            )
        except (TypeError, ValueError):
            logger.error("Malformed OTP challenge data")
            redis.delete(challenge_key, attempts_key)
            raise OtpError(
                "The verification service is temporarily unavailable.",
                503,
            )

        if stored_challenge_id != challenge_id:
            raise OtpError("The verification code is invalid or has expired.")

        valid = (
            challenge_purpose == purpose
            and hmac.compare_digest(
                context_digest,
                _digest(json.dumps(context, sort_keys=True)),
            )
            and set(codes) == set(expected_codes)
        )
        if valid:
            for channel, code in codes.items():
                supplied_digest = _digest(
                    f"{challenge_id}:{purpose}:{channel}:{code}"
                )
                if not hmac.compare_digest(
                    supplied_digest,
                    str(expected_codes.get(channel, "")),
                ):
                    valid = False
                    break

        if not valid:
            attempts = redis.eval(
                _RECORD_FAILED_ATTEMPT_SCRIPT,
                2,
                challenge_key,
                attempts_key,
                serialized,
                OTP_TTL_SECONDS,
                OTP_MAX_ATTEMPTS,
            )
            if attempts == -1:
                raise OtpError("The verification code is invalid or has expired.")
            raise OtpError("The verification code is invalid or has expired.")

        consumed = redis.eval(
            _CONSUME_CHALLENGE_SCRIPT,
            2,
            challenge_key,
            attempts_key,
            serialized,
        )
        if not consumed:
            raise OtpError("The verification code is invalid or has expired.")
    except OtpError:
        raise
    except RedisError as error:
        logger.error(
            "Redis/Valkey OTP verification failed (%s)",
            type(error).__name__,
        )
        raise OtpError(
            "The verification service is temporarily unavailable.",
            503,
        ) from error


__all__ = [
    "OTP_TTL_SECONDS",
    "OtpError",
    "issue_otp_challenge",
    "verify_otp_challenge",
]
