import base64
import hashlib
import io
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
import pyotp
import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth import (
    ACCESS_TOKEN_EXPIRE_HOURS,
    AUTH_COOKIE_NAME,
    DUMMY_PASSWORD_HASH,
    JWT_ALGORITHM,
    JWT_SECRET,
    create_access_token,
    get_client_ip,
    get_current_user,
    get_password_hash,
    hash_reset_token,
    hash_user_agent,
    invalidate_user_auth_cache,
    issue_session_token_with_expiry,
    resolve_effective_timeout,
    revoke_all_user_sessions,
    revoke_user_session,
    verify_password,
)
from ..database import get_db_cursor
from ..email_service import send_password_reset_email
from ..schemas import (
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    ResetPasswordRequest,
    SetInitialPasswordRequest,
    TwoFactorLoginVerifyRequest,
    TwoFactorSetupResponse,
    TwoFactorVerifySetupRequest,
    UserResponse,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
logger = logging.getLogger(__name__)

MAX_FAILED_LOGINS_PER_IP = 5
MAX_FAILED_LOGINS_PER_EMAIL = 15
LOCKOUT_WINDOW_SECONDS = 900

MAX_FORGOT_PER_EMAIL_IP = 3
MAX_FORGOT_PER_IP = 10
FORGOT_WINDOW_SECONDS = 600

MAX_OTP_ATTEMPTS = 5
OTP_WINDOW_SECONDS = 600


def _is_secure_cookie(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    if request.url.scheme == "https" or forwarded_proto == "https":
        return True
    env_name = os.getenv("ENVIRONMENT", "").strip().lower()
    if env_name in ("production", "prod"):
        return True
    hostname = (request.url.hostname or "").lower()
    if env_name in ("development", "dev", "local") and hostname in ("localhost", "127.0.0.1"):
        return False
    return os.getenv("DB_NAME", "").strip().lower() in ("foodie_prod", "prod", "production")


def _set_auth_cookie(response: Response, request: Request, token: str, remember_me: bool = True) -> None:
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=_is_secure_cookie(request),
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRE_HOURS * 3600 if remember_me else None,
        path="/api",
    )


def _clear_auth_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path="/api",
        httponly=True,
        samesite="lax",
        secure=_is_secure_cookie(request),
    )


def _normalize_expiry(expires_at: Optional[datetime]) -> Optional[datetime]:
    if expires_at is None:
        return None
    if expires_at.tzinfo is None:
        return expires_at.replace(tzinfo=timezone.utc)
    return expires_at


def _is_org_suspended(
    role: Optional[str],
    organization_id,
    org_is_active: Optional[bool],
    org_is_deleted: Optional[bool],
    org_status: Optional[str],
) -> bool:
    if role == "OEM_MANAGER" or not organization_id:
        return False
    return (
        org_is_active is False
        or org_is_deleted is True
        or str(org_status or "").strip().lower() in ("inactive", "archived")
    )


def _rate_key_hash(raw_key: str) -> str:
    """Store a fixed 64-char SHA-256 hex digest so arbitrarily long email+IP keys never truncate or overflow."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _lock_rate_keys(cur, *raw_keys: str) -> None:
    """Acquire transaction-scoped advisory locks in sorted order to serialize rate-limit checks and writes."""
    for hashed in sorted({_rate_key_hash(k) for k in raw_keys}):
        lock_id = int.from_bytes(bytes.fromhex(hashed[:16]), "big", signed=True)
        cur.execute("SELECT pg_advisory_xact_lock(%s);", (lock_id,))


def _count_rate_events(cur, rate_key: str, window_seconds: int) -> int:
    key_hash = _rate_key_hash(rate_key)
    cur.execute(
        "DELETE FROM rate_limit_events WHERE rate_key = %s AND created_at < CURRENT_TIMESTAMP - (%s * INTERVAL '1 second');",
        (key_hash, window_seconds),
    )
    cur.execute("SELECT COUNT(*) FROM rate_limit_events WHERE rate_key = %s;", (key_hash,))
    return int(cur.fetchone()[0])


def _record_rate_event(cur, rate_key: str) -> None:
    cur.execute("INSERT INTO rate_limit_events (rate_key) VALUES (%s);", (_rate_key_hash(rate_key),))


def _clear_rate_events(cur, *rate_keys: str) -> None:
    if not rate_keys:
        return
    hashed_keys = [_rate_key_hash(k) for k in rate_keys]
    cur.execute("DELETE FROM rate_limit_events WHERE rate_key = ANY(%s);", (hashed_keys,))


def _is_login_rate_limited(cur, email: str, client_ip: str) -> bool:
    pair_key = f"login:{email}:{client_ip}"
    email_key = f"login_email:{email}"
    _lock_rate_keys(cur, pair_key, email_key)
    per_ip_count = _count_rate_events(cur, pair_key, LOCKOUT_WINDOW_SECONDS)
    if per_ip_count >= MAX_FAILED_LOGINS_PER_IP:
        return True
    per_email_count = _count_rate_events(cur, email_key, LOCKOUT_WINDOW_SECONDS)
    return per_email_count >= MAX_FAILED_LOGINS_PER_EMAIL


def _is_forgot_rate_limited(cur, email: str, client_ip: str) -> bool:
    pair_key = f"forgot:{email}:{client_ip}"
    ip_key = f"forgot_ip:{client_ip}"
    _lock_rate_keys(cur, pair_key, ip_key)
    per_pair = _count_rate_events(cur, pair_key, FORGOT_WINDOW_SECONDS)
    if per_pair >= MAX_FORGOT_PER_EMAIL_IP:
        return True
    per_ip = _count_rate_events(cur, ip_key, FORGOT_WINDOW_SECONDS)
    return per_ip >= MAX_FORGOT_PER_IP


def _is_otp_rate_limited(cur, user_id: str) -> bool:
    otp_key = f"otp:{user_id}"
    _lock_rate_keys(cur, otp_key)
    return _count_rate_events(cur, otp_key, OTP_WINDOW_SECONDS) >= MAX_OTP_ATTEMPTS


def _otp_remaining_attempts(cur, user_id: str) -> int:
    used = _count_rate_events(cur, f"otp:{user_id}", OTP_WINDOW_SECONDS)
    return max(0, MAX_OTP_ATTEMPTS - used)


def _record_completed_login(cur, user_dict: dict, client_ip: str, user_agent: str) -> None:
    """Record a completed authentication event and advance last_login_at atomically."""
    is_first_login = user_dict.get("last_login_at") is None
    cur.execute(
        """
        INSERT INTO login_audit_logs (
            user_id, email, role, organization_id, invited_by_user_id, invited_by_org_id,
            is_first_login, ip_address, user_agent, login_timestamp
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP);
        """,
        (
            user_dict["id"],
            user_dict["email"],
            user_dict["role"],
            user_dict.get("organization_id"),
            user_dict.get("created_by"),
            user_dict.get("organization_id"),
            is_first_login,
            client_ip,
            user_agent,
        ),
    )
    cur.execute("UPDATE users SET last_login_at = CURRENT_TIMESTAMP WHERE id = %s;", (user_dict["id"],))


def find_matching_totp_counter(secret_key: str, code: str, valid_window: int = 1) -> Optional[int]:
    """Find the exact counter step that generated the code within the valid window to prevent replay."""
    totp = pyotp.TOTP(secret_key)
    now = datetime.now(timezone.utc)
    base = totp.timecode(now)
    offsets = [0] + [off for off in range(-valid_window, valid_window + 1) if off != 0]
    for off in offsets:
        if pyotp.utils.strings_equal(str(code), str(totp.at(now, off))):
            return base + off
    return None


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request, response: Response):
    email = payload.email.strip().lower()
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    err_status = None
    err_detail = None
    response_obj = None
    issued_cookie_token: Optional[str] = None
    clear_cookie = False

    with get_db_cursor(commit=True) as cur:
        if _is_login_rate_limited(cur, email, client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. For security reasons, please wait 15 minutes or reset your password."
            )

        cur.execute("SELECT * FROM users WHERE LOWER(email) = %s AND (is_deleted IS NOT TRUE);", (email,))
        row = cur.fetchone()
        if not row:
            verify_password(payload.password, DUMMY_PASSWORD_HASH)
            _record_rate_event(cur, f"login:{email}:{client_ip}")
            _record_rate_event(cur, f"login_email:{email}")
            err_status = status.HTTP_401_UNAUTHORIZED
            err_detail = "Invalid email or password."
        else:
            cols = [desc[0] for desc in cur.description]
            user_dict = dict(zip(cols, row))

            password_ok = verify_password(payload.password, user_dict.get("password_hash", ""))
            if not password_ok or not user_dict.get("is_active"):
                _record_rate_event(cur, f"login:{email}:{client_ip}")
                _record_rate_event(cur, f"login_email:{email}")
                err_status = status.HTTP_401_UNAUTHORIZED
                err_detail = "Invalid email or password."
            else:
                _clear_rate_events(cur, f"login:{email}:{client_ip}", f"login_email:{email}")

                if user_dict.get("role") == "OPERATOR" and user_dict.get("organization_id"):
                    cur.execute("""
                        SELECT count(*) FROM users
                        WHERE organization_id = %s AND role = 'SITE_ADMIN' AND is_active IS TRUE AND (is_deleted IS NOT TRUE);
                    """, (user_dict["organization_id"],))
                    if cur.fetchone()[0] == 0:
                        err_status = status.HTTP_403_FORBIDDEN
                        err_detail = "Client administrator account is inactive or removed. Operator access is temporarily suspended."

                if not err_status:
                    user_dict["company_name"] = None
                    user_dict["client_code"] = None
                    if user_dict.get("organization_id"):
                        cur.execute(
                            "SELECT company_name, client_code, is_active, status FROM organizations WHERE id = %s AND (is_deleted IS NOT TRUE);",
                            (user_dict["organization_id"],),
                        )
                        org_row = cur.fetchone()
                        if not org_row or org_row[2] is False or str(org_row[3]).lower() in ("inactive", "archived"):
                            err_status = status.HTTP_403_FORBIDDEN
                            err_detail = "Your company account is inactive. Please contact your administrator."
                        else:
                            user_dict["company_name"] = org_row[0]
                            user_dict["client_code"] = org_row[1]

                if not err_status:
                    must_change = bool(user_dict.get("must_change_password"))
                    two_fa_enabled = bool(user_dict.get("two_factor_enabled"))
                    two_fa_setup_required = bool(user_dict.get("two_factor_setup_required"))

                    if must_change:
                        issued_cookie_token, expire_dt = issue_session_token_with_expiry(
                            cur,
                            user_dict,
                            request,
                            must_change_password=True,
                            remember_me=payload.remember_me,
                        )
                        user_dict.pop("password_hash", None)
                        user_dict["id"] = str(user_dict["id"])
                        if user_dict.get("organization_id"):
                            user_dict["organization_id"] = str(user_dict["organization_id"])
                        response_obj = LoginResponse(
                            token=None,
                            user=UserResponse(**user_dict),
                            expires_at=expire_dt.isoformat(),
                            must_change_password=True,
                            requires_2fa=False,
                            requires_2fa_setup=False,
                            temp_token=None,
                        )
                    elif two_fa_setup_required and not two_fa_enabled:
                        issued_cookie_token, expire_dt = issue_session_token_with_expiry(
                            cur,
                            user_dict,
                            request,
                            remember_me=payload.remember_me,
                        )
                        user_dict.pop("password_hash", None)
                        user_dict["id"] = str(user_dict["id"])
                        if user_dict.get("organization_id"):
                            user_dict["organization_id"] = str(user_dict["organization_id"])
                        response_obj = LoginResponse(
                            token=None,
                            user=UserResponse(**user_dict),
                            expires_at=expire_dt.isoformat(),
                            must_change_password=False,
                            requires_2fa=False,
                            requires_2fa_setup=True,
                            temp_token=None,
                        )
                    else:
                        is_device_trusted = False
                        if two_fa_enabled and payload.trust_device_token:
                            try:
                                dt_payload = jwt.decode(payload.trust_device_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
                                expected_ua = hash_user_agent(user_agent)
                                token_ua = dt_payload.get("ua_hash")
                                if (
                                    dt_payload.get("type") == "trusted_device"
                                    and str(dt_payload.get("user_id")) == str(user_dict["id"])
                                    and int(dt_payload.get("token_version", 1)) == int(user_dict.get("token_version") or 1)
                                    and (not token_ua or token_ua == expected_ua)
                                ):
                                    is_device_trusted = True
                            except jwt.PyJWTError:
                                is_device_trusted = False

                        if two_fa_enabled and not is_device_trusted:
                            clear_cookie = True
                            temp_token = create_access_token(
                                {
                                    "id": str(user_dict["id"]),
                                    "email": user_dict["email"],
                                    "type": "2fa_challenge",
                                    "token_version": user_dict.get("token_version", 1),
                                    "remember_me": bool(payload.remember_me),
                                },
                                expires_delta=timedelta(minutes=10),
                            )
                            response_obj = LoginResponse(
                                token=None,
                                user=None,
                                expires_at=None,
                                must_change_password=False,
                                requires_2fa=True,
                                requires_2fa_setup=False,
                                temp_token=temp_token,
                            )
                        else:
                            _record_completed_login(cur, user_dict, client_ip, user_agent)
                            issued_cookie_token, expire_dt = issue_session_token_with_expiry(
                                cur,
                                user_dict,
                                request,
                                remember_me=payload.remember_me,
                            )
                            user_dict.pop("password_hash", None)
                            user_dict["id"] = str(user_dict["id"])
                            if user_dict.get("organization_id"):
                                user_dict["organization_id"] = str(user_dict["organization_id"])
                            response_obj = LoginResponse(
                                token=None,
                                user=UserResponse(**user_dict),
                                expires_at=expire_dt.isoformat(),
                                must_change_password=False,
                                requires_2fa=False,
                                requires_2fa_setup=False,
                                temp_token=None,
                            )

    if err_status:
        raise HTTPException(status_code=err_status, detail=err_detail)
    if issued_cookie_token:
        _set_auth_cookie(response, request, issued_cookie_token, remember_me=payload.remember_me)
    elif clear_cookie:
        _clear_auth_cookie(response, request)
    return response_obj


@router.get("/me")
def get_me(current_user: dict = Depends(get_current_user)):
    user_dict = current_user.copy()
    token_expires_at = user_dict.pop("token_expires_at", None)
    user_dict["id"] = str(user_dict["id"])
    user_dict["company_name"] = None
    user_dict["client_code"] = None
    if user_dict.get("organization_id"):
        user_dict["organization_id"] = str(user_dict["organization_id"])
        with get_db_cursor() as cur:
            cur.execute("SELECT company_name, client_code FROM organizations WHERE id = %s;", (user_dict["organization_id"],))
            org_row = cur.fetchone()
            if org_row:
                user_dict["company_name"] = org_row[0]
                user_dict["client_code"] = org_row[1]
    payload = UserResponse(**user_dict).model_dump(mode="json")
    payload["expires_at"] = token_expires_at
    return payload


@router.post("/heartbeat")
def session_heartbeat(current_user: dict = Depends(get_current_user)):
    """Record active session activity and return the user's current effective timeout."""
    with get_db_cursor(commit=True) as cur:
        session_id = current_user.get("session_id")
        if session_id:
            cur.execute("UPDATE user_sessions SET last_activity_at = CURRENT_TIMESTAMP WHERE id = %s;", (str(session_id),))
        effective_timeout = resolve_effective_timeout(cur, current_user)
    invalidate_user_auth_cache(session_id=str(current_user.get("session_id")))
    return {"ok": True, "effective_timeout_minutes": effective_timeout}


@router.post("/logout")
def logout(request: Request, response: Response, current_user: dict = Depends(get_current_user)):
    """Revoke only the active session while keeping other devices and 30-day device trust intact."""
    session_id = current_user.get("session_id")
    if session_id:
        with get_db_cursor(commit=True) as cur:
            revoke_user_session(cur, session_id)
        invalidate_user_auth_cache(session_id=session_id)
    _clear_auth_cookie(response, request)
    return {"message": "Successfully logged out. Session invalidated."}


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, request: Request):
    email = payload.email.strip().lower()
    client_ip = get_client_ip(request)
    generic_response = {
        "success": True,
        "message": "If an active account is associated with this email address, a password reset link has been sent.",
        "expires_in_minutes": 30,
    }

    user_row = None
    raw_token: Optional[str] = None

    with get_db_cursor(commit=True) as cur:
        if _is_forgot_rate_limited(cur, email, client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many password reset requests. Please wait 10 minutes before requesting another reset email."
            )

        _record_rate_event(cur, f"forgot:{email}:{client_ip}")
        _record_rate_event(cur, f"forgot_ip:{client_ip}")

        cur.execute(
            """
            SELECT u.id, u.first_name, u.last_name, u.is_active, u.role, u.organization_id,
                   o.is_active, o.is_deleted, o.status
            FROM users u
            LEFT JOIN organizations o ON u.organization_id = o.id
            WHERE LOWER(u.email) = %s AND (u.is_deleted IS NOT TRUE);
            """,
            (email,),
        )
        user_row = cur.fetchone()
        if (
            not user_row
            or not user_row[3]
            or _is_org_suspended(user_row[4], user_row[5], user_row[6], user_row[7], user_row[8])
        ):
            return generic_response

        user_id, first_name, last_name = user_row[0], user_row[1], user_row[2]
        raw_token = secrets.token_urlsafe(32)
        hashed_token = hash_reset_token(raw_token)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)

        cur.execute(
            """
            UPDATE users
            SET reset_token = %s, reset_token_expires_at = %s
            WHERE id = %s;
            """,
            (hashed_token, expires_at, user_id),
        )

    recipient_name = f"{first_name} {last_name}".strip()
    email_result = send_password_reset_email(to_email=email, token=raw_token, recipient_name=recipient_name)
    if not email_result.get("sent"):
        logger.error("SMTP reset delivery failed for user_id=%s: %s", user_id, email_result.get("error", "unknown SMTP error"))
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                UPDATE users
                SET reset_token = NULL, reset_token_expires_at = NULL
                WHERE id = %s AND reset_token = %s;
                """,
                (user_id, hashed_token),
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to process password reset email at this time. Please try again later."
        )

    return generic_response


@router.post("/verify-reset-token")
def verify_reset_token(payload: dict):
    token = (payload.get("token") or "").strip() if isinstance(payload, dict) else ""
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Token is required.")

    hashed_token = hash_reset_token(token)
    with get_db_cursor(commit=False) as cur:
        cur.execute(
            """
            SELECT u.id, u.email, u.reset_token_expires_at, u.role, u.organization_id,
                   o.is_active, o.is_deleted, o.status
            FROM users u
            LEFT JOIN organizations o ON u.organization_id = o.id
            WHERE u.reset_token = %s AND (u.is_deleted IS NOT TRUE) AND u.is_active IS TRUE;
            """,
            (hashed_token,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired password reset link.")

        _, email, expires_at, role, org_id, org_active, org_deleted, org_status = row
        if _is_org_suspended(role, org_id, org_active, org_deleted, org_status):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client organization account has been suspended or deactivated.")
        norm_expires = _normalize_expiry(expires_at)
        if not norm_expires or norm_expires < datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This link has expired. Please request a new one or contact your administrator."
            )

        return {"valid": True, "email": email}


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, request: Request):
    hashed_token = hash_reset_token(payload.token.strip())
    client_ip = get_client_ip(request)

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT u.id, u.email, u.reset_token_expires_at, u.password_hash, u.is_active,
                   u.must_change_password, u.two_factor_enabled,
                   u.role, u.organization_id, o.is_active, o.is_deleted, o.status
            FROM users u
            LEFT JOIN organizations o ON u.organization_id = o.id
            WHERE u.reset_token = %s AND (u.is_deleted IS NOT TRUE)
            FOR UPDATE OF u;
            """,
            (hashed_token,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token.")

        (
            user_id, email, expires_at, current_hash, is_active,
            must_change, two_fa_enabled, role, org_id, org_active, org_deleted, org_status
        ) = row

        if not is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated.")
        if _is_org_suspended(role, org_id, org_active, org_deleted, org_status):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client organization account has been suspended or deactivated.")

        norm_expires = _normalize_expiry(expires_at)
        if not norm_expires or norm_expires < datetime.now(timezone.utc):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link has expired. Please request a new one.")

        if verify_password(payload.new_password, current_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="New password cannot be the same as your current password. Please choose a different password."
            )

        new_hash = get_password_hash(payload.new_password)
        require_2fa_setup = bool(must_change) and not bool(two_fa_enabled)

        cur.execute(
            """
            UPDATE users
            SET password_hash = %s,
                must_change_password = FALSE,
                two_factor_setup_required = CASE WHEN %s THEN TRUE ELSE two_factor_setup_required END,
                token_version = token_version + 1,
                reset_token = NULL,
                reset_token_expires_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
              AND reset_token = %s
              AND (is_deleted IS NOT TRUE)
              AND is_active IS TRUE
              AND reset_token_expires_at IS NOT NULL
              AND reset_token_expires_at >= CURRENT_TIMESTAMP
            RETURNING id;
            """,
            (new_hash, require_2fa_setup, user_id, hashed_token),
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token.")

        revoke_all_user_sessions(cur, str(user_id))
        _clear_rate_events(cur, f"login:{email.strip().lower()}:{client_ip}", f"login_email:{email.strip().lower()}")

    invalidate_user_auth_cache(user_id=str(user_id))
    return {"success": True, "message": "Password has been updated successfully."}


@router.post("/set-initial-password")
def set_initial_password(
    payload: SetInitialPasswordRequest,
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
):
    new_pwd = payload.new_password.strip()
    confirm_pwd = payload.confirm_password.strip()

    if new_pwd != confirm_pwd:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Passwords do not match.")

    response_payload = None
    issued_cookie_token: Optional[str] = None
    clear_cookie = False
    remember_me = bool(current_user.get("remember_me", False))
    expected_token_version = int(current_user.get("token_version") or 1)

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT password_hash, two_factor_enabled, must_change_password, token_version
            FROM users
            WHERE id = %s FOR UPDATE;
            """,
            (current_user["id"],),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

        current_hash, already_has_2fa, must_change_flag, db_token_version = (
            row[0],
            bool(row[1]),
            bool(row[2]),
            int(row[3] or 1),
        )
        if not must_change_flag or db_token_version != expected_token_version:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Initial password setup is not required or has already been completed.",
            )

        if verify_password(new_pwd, current_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="New password cannot be the same as your temporary password. Please choose a different password."
            )

        new_hash = get_password_hash(new_pwd)

        cur.execute(
            """
            UPDATE users
            SET password_hash = %s,
                must_change_password = FALSE,
                two_factor_setup_required = %s,
                token_version = token_version + 1,
                reset_token = NULL,
                reset_token_expires_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
              AND must_change_password IS TRUE
              AND token_version = %s
            RETURNING token_version;
            """,
            (new_hash, not already_has_2fa, current_user["id"], expected_token_version),
        )
        updated_row = cur.fetchone()
        if not updated_row:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Initial password setup has already been completed.",
            )
        new_token_version = updated_row[0]
        revoke_all_user_sessions(cur, str(current_user["id"]))

        if already_has_2fa:
            clear_cookie = True
            temp_token = create_access_token(
                {
                    "id": str(current_user["id"]),
                    "email": current_user["email"],
                    "type": "2fa_challenge",
                    "token_version": new_token_version,
                    "remember_me": remember_me,
                },
                expires_delta=timedelta(minutes=10),
            )
            response_payload = {
                "success": True,
                "token": None,
                "requires_2fa": True,
                "requires_2fa_setup": False,
                "temp_token": temp_token,
                "message": "Password updated. Please enter your two-factor verification code to complete sign in.",
            }
        else:
            user_session_info = current_user.copy()
            user_session_info["token_version"] = new_token_version
            user_session_info["company_name"] = None
            user_session_info["client_code"] = None
            if user_session_info.get("organization_id"):
                cur.execute("SELECT company_name, client_code FROM organizations WHERE id = %s;", (user_session_info["organization_id"],))
                org_row = cur.fetchone()
                if org_row:
                    user_session_info["company_name"] = org_row[0]
                    user_session_info["client_code"] = org_row[1]

            issued_cookie_token, expire_dt = issue_session_token_with_expiry(
                cur,
                user_session_info,
                request,
                remember_me=remember_me,
            )
            response_payload = {
                "success": True,
                "token": None,
                "expires_at": expire_dt.isoformat(),
                "requires_2fa": False,
                "requires_2fa_setup": True,
                "message": "Password updated successfully.",
            }

    invalidate_user_auth_cache(user_id=str(current_user["id"]))
    if issued_cookie_token:
        _set_auth_cookie(response, request, issued_cookie_token, remember_me=remember_me)
    elif clear_cookie:
        _clear_auth_cookie(response, request)
    return response_payload


@router.get("/2fa/setup", response_model=TwoFactorSetupResponse)
def get_2fa_setup(current_user: dict = Depends(get_current_user)):
    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT secret_key, is_enabled FROM user_two_factor WHERE user_id = %s;", (current_user["id"],))
        row = cur.fetchone()
        if row and row[1]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Two-factor authentication is already active and verified for this account."
            )
        if row:
            secret_key = row[0]
        else:
            secret_key = pyotp.random_base32()
            cur.execute(
                """
                INSERT INTO user_two_factor (user_id, secret_key, is_enabled)
                VALUES (%s, %s, FALSE)
                ON CONFLICT (user_id) DO NOTHING;
                """,
                (current_user["id"], secret_key),
            )
            cur.execute("SELECT secret_key FROM user_two_factor WHERE user_id = %s;", (current_user["id"],))
            secret_key = cur.fetchone()[0]

    totp = pyotp.TOTP(secret_key)
    uri = totp.provisioning_uri(name=current_user["email"], issuer_name="Foodie Composter")

    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")

    clean_secret = secret_key.replace(" ", "").upper()
    formatted_secret = " ".join([clean_secret[i:i+4] for i in range(0, len(clean_secret), 4)])

    return TwoFactorSetupResponse(secret_key=formatted_secret, qr_code=data_uri)


@router.post("/2fa/verify-setup")
def verify_2fa_setup(
    payload: TwoFactorVerifySetupRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    clean_code = re.sub(r"\D", "", payload.code)
    if len(clean_code) != 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification code must be exactly 6 digits.")

    user_id_str = str(current_user["id"])
    err_status = None
    err_detail = None
    device_trust_token = None

    with get_db_cursor(commit=True) as cur:
        if _is_otp_rate_limited(cur, user_id_str):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid verification attempts. Please wait 10 minutes before trying again."
            )

        cur.execute("SELECT secret_key, is_enabled, last_verified_counter FROM user_two_factor WHERE user_id = %s;", (current_user["id"],))
        row = cur.fetchone()
        if not row:
            err_status = status.HTTP_400_BAD_REQUEST
            err_detail = "2FA setup session not found. Please reload setup."
        else:
            secret_key, is_enabled, last_counter = row[0], row[1], row[2]
            if is_enabled:
                err_status = status.HTTP_400_BAD_REQUEST
                err_detail = "Two-factor authentication is already active for this account."
            else:
                matched_counter = find_matching_totp_counter(secret_key, clean_code, valid_window=1)
                if matched_counter is not None and last_counter is not None and matched_counter <= last_counter:
                    err_status = status.HTTP_400_BAD_REQUEST
                    err_detail = "This verification code has already been used. Please wait for the next 30-second code."
                elif matched_counter is None:
                    _record_rate_event(cur, f"otp:{user_id_str}")
                    remaining = _otp_remaining_attempts(cur, user_id_str)
                    detail_msg = "Invalid verification code. Please check your authenticator app and try again."
                    if 0 < remaining <= 2:
                        detail_msg += f" ({remaining} attempt(s) remaining before lock)."
                    err_status = status.HTTP_400_BAD_REQUEST
                    err_detail = detail_msg
                else:
                    _clear_rate_events(cur, f"otp:{user_id_str}")
                    cur.execute(
                        """
                        UPDATE user_two_factor
                        SET is_enabled = TRUE,
                            enabled_at = CURRENT_TIMESTAMP,
                            last_verified_at = CURRENT_TIMESTAMP,
                            last_verified_counter = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE user_id = %s
                          AND (last_verified_counter IS NULL OR last_verified_counter < %s)
                        RETURNING id;
                        """,
                        (matched_counter, current_user["id"], matched_counter),
                    )
                    if not cur.fetchone():
                        err_status = status.HTTP_400_BAD_REQUEST
                        err_detail = "This verification code has already been consumed. Please wait for the next 30-second code."
                    else:
                        cur.execute(
                            """
                            UPDATE users
                            SET two_factor_enabled = TRUE,
                                two_factor_setup_required = FALSE,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = %s;
                            """,
                            (current_user["id"],),
                        )
                        _record_completed_login(
                            cur,
                            current_user,
                            get_client_ip(request),
                            request.headers.get("user-agent", ""),
                        )

                        user_agent = request.headers.get("user-agent", "")
                        device_trust_token = create_access_token(
                            {
                                "user_id": user_id_str,
                                "type": "trusted_device",
                                "token_version": int(current_user.get("token_version") or 1),
                                "ua_hash": hash_user_agent(user_agent),
                            },
                            expires_delta=timedelta(days=30),
                        )

    if err_status:
        raise HTTPException(status_code=err_status, detail=err_detail)

    invalidate_user_auth_cache(user_id=user_id_str)
    return {
        "success": True,
        "message": "Two-factor authentication verified and enabled successfully.",
        "device_trust_token": device_trust_token,
    }


@router.post("/2fa/verify-login", response_model=LoginResponse)
def verify_2fa_login(payload: TwoFactorLoginVerifyRequest, request: Request, response: Response):
    try:
        token_payload = jwt.decode(payload.temp_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if token_payload.get("type") != "2fa_challenge":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid token challenge type.")
        user_id = token_payload.get("id")
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification session has expired. Please sign in again.")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid authentication challenge token.")

    clean_code = re.sub(r"\D", "", payload.code)
    if len(clean_code) != 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification code must be exactly 6 digits.")

    remember_me = bool(token_payload.get("remember_me", False))
    err_status = None
    err_detail = None
    response_obj = None
    issued_cookie_token: Optional[str] = None

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT u.id, u.organization_id, u.email, u.first_name, u.last_name, u.role,
                   u.phone_number, u.is_active, u.is_deleted, u.last_login_at, u.token_version, u.must_change_password,
                   u.two_factor_enabled, u.two_factor_setup_required, u.created_by,
                   o.is_active AS org_is_active, o.is_deleted AS org_is_deleted, o.status AS org_status,
                   o.company_name, o.client_code,
                   utf.secret_key, utf.is_enabled, utf.last_verified_counter
            FROM users u
            LEFT JOIN organizations o ON u.organization_id = o.id
            LEFT JOIN user_two_factor utf ON u.id = utf.user_id
            WHERE u.id::text = %s;
            """,
            (str(user_id),),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

        cols = [desc[0] for desc in cur.description]
        user_dict = dict(zip(cols, row))

        raw_token_version = token_payload.get("token_version")
        challenge_version = int(raw_token_version) if raw_token_version is not None else 1
        db_version = int(user_dict.get("token_version") or 1)

        if user_dict.get("is_deleted") or not user_dict.get("is_active"):
            err_status = status.HTTP_401_UNAUTHORIZED
            err_detail = "User account is inactive or unavailable."
        elif _is_org_suspended(
            user_dict.get("role"),
            user_dict.get("organization_id"),
            user_dict.get("org_is_active"),
            user_dict.get("org_is_deleted"),
            user_dict.get("org_status"),
        ):
            err_status = status.HTTP_403_FORBIDDEN
            err_detail = "Your company account is inactive. Please contact your administrator."
        elif challenge_version != db_version:
            err_status = status.HTTP_401_UNAUTHORIZED
            err_detail = "Authentication challenge has been invalidated or session revoked. Please sign in again."
        elif _is_otp_rate_limited(cur, str(user_id)):
            err_status = status.HTTP_429_TOO_MANY_REQUESTS
            err_detail = "Too many invalid verification attempts. For security reasons, this challenge session is locked. Please wait 10 minutes or sign in again."
        elif not user_dict.get("is_enabled") or not user_dict.get("secret_key"):
            err_status = status.HTTP_400_BAD_REQUEST
            err_detail = "Two-factor authentication is not active for this account."
        else:
            if user_dict.get("role") == "OPERATOR" and user_dict.get("organization_id"):
                cur.execute(
                    """
                    SELECT count(*) FROM users
                    WHERE organization_id = %s AND role = 'SITE_ADMIN' AND is_active IS TRUE AND (is_deleted IS NOT TRUE);
                    """,
                    (user_dict["organization_id"],),
                )
                if cur.fetchone()[0] == 0:
                    err_status = status.HTTP_403_FORBIDDEN
                    err_detail = "Client administrator account is inactive or removed. Operator access is temporarily suspended."

        if not err_status:
            matched_counter = find_matching_totp_counter(user_dict["secret_key"], clean_code, valid_window=1)
            last_counter = user_dict.get("last_verified_counter")
            if matched_counter is not None and last_counter is not None and matched_counter <= last_counter:
                err_status = status.HTTP_400_BAD_REQUEST
                err_detail = "This verification code has already been used. Please wait for the next 30-second code from your authenticator app."
            elif matched_counter is None:
                _record_rate_event(cur, f"otp:{str(user_id)}")
                remaining = _otp_remaining_attempts(cur, str(user_id))
                detail_msg = "Invalid verification code. Please check your authenticator app and try again."
                if 0 < remaining <= 2:
                    detail_msg += f" ({remaining} attempt(s) remaining before session lock)."
                err_status = status.HTTP_400_BAD_REQUEST
                err_detail = detail_msg
            else:
                _clear_rate_events(cur, f"otp:{str(user_id)}")
                cur.execute(
                    """
                    UPDATE user_two_factor
                    SET last_verified_at = CURRENT_TIMESTAMP,
                        last_verified_counter = %s
                    WHERE user_id = %s
                      AND (last_verified_counter IS NULL OR last_verified_counter < %s)
                    RETURNING id;
                    """,
                    (matched_counter, user_id, matched_counter),
                )
                if not cur.fetchone():
                    err_status = status.HTTP_400_BAD_REQUEST
                    err_detail = "This verification code has already been consumed. Please wait for the next 30-second code from your authenticator app."
                else:
                    client_ip = get_client_ip(request)
                    user_agent = request.headers.get("user-agent", "")
                    _record_completed_login(cur, user_dict, client_ip, user_agent)

                    issued_cookie_token, expire_dt = issue_session_token_with_expiry(
                        cur,
                        user_dict,
                        request,
                        remember_me=remember_me,
                    )

                    device_trust_token = None
                    if payload.trust_device:
                        device_trust_token = create_access_token(
                            {
                                "user_id": str(user_dict["id"]),
                                "type": "trusted_device",
                                "token_version": db_version,
                                "ua_hash": hash_user_agent(user_agent),
                            },
                            expires_delta=timedelta(days=30),
                        )

                    user_dict.pop("password_hash", None)
                    user_dict.pop("secret_key", None)
                    user_dict["id"] = str(user_dict["id"])
                    if user_dict.get("organization_id"):
                        user_dict["organization_id"] = str(user_dict["organization_id"])

                    response_obj = LoginResponse(
                        token=None,
                        user=UserResponse(**user_dict),
                        expires_at=expire_dt.isoformat(),
                        must_change_password=False,
                        requires_2fa=False,
                        requires_2fa_setup=False,
                        temp_token=None,
                        device_trust_token=device_trust_token,
                    )

    if err_status:
        raise HTTPException(status_code=err_status, detail=err_detail)
    if issued_cookie_token:
        _set_auth_cookie(response, request, issued_cookie_token, remember_me=remember_me)
    return response_obj
