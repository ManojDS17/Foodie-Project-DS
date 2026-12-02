import hashlib
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from dotenv import load_dotenv
import jwt
import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

load_dotenv()
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

_WEAK_JWT_SECRETS = {
    "PTE_FOODIE_DEV_SECRET_KEY",
    "your_jwt_secret_key_here",
    "foodie_super_secret_jwt_key_2026_operations_platform",
    "changeme",
    "secret",
}


def _load_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError(
            "JWT_SECRET environment variable is required and cannot be empty. "
            "Set a cryptographically random secret (>= 32 bytes) in the environment or backend/.env."
        )
    if secret in _WEAK_JWT_SECRETS or len(secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "JWT_SECRET is too short or uses an insecure default/placeholder value. "
            "Configure a random secret of at least 32 bytes."
        )
    return secret


JWT_SECRET = _load_jwt_secret()
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24
CODEBASE_DEFAULT_TIMEOUT_MINUTES = 15

# Precomputed bcrypt hash used for constant-time verification when an account does not exist
DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"foodie_timing_padding_secret", bcrypt.gensalt(12)).decode("utf-8")

from .database import get_db_cursor

AUTH_COOKIE_NAME = "foodie_access_token"
security = HTTPBearer(auto_error=False)


def hash_reset_token(token: str) -> str:
    """Return a SHA-256 hex digest so raw reset/setup tokens are never persisted in DB."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()



def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify candidate password against stored bcrypt hash."""
    if not plain_password or not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    """Hash password using bcrypt with 12 salt rounds."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(12)).decode("utf-8")


def hash_user_agent(user_agent: str) -> str:
    """Return short SHA-256 fingerprint of browser User-Agent for device trust binding."""
    return hashlib.sha256((user_agent or "").strip().encode("utf-8")).hexdigest()[:32]


def get_client_ip(request: Request) -> str:
    """Resolve client IP safely, honoring X-Forwarded-For only from configured or loopback proxies."""
    peer_ip = request.client.host if request.client else "127.0.0.1"
    trust_proxy = os.getenv("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")
    if trust_proxy or peer_ip in ("127.0.0.1", "::1"):
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded[:100]
    return peer_ip[:100]


def resolve_effective_timeout(cur, user: dict) -> int:
    """Resolve effective session inactivity timeout (minutes) via the 3-tier hierarchy."""
    role = user.get("role")
    org_id = user.get("organization_id")

    cur.execute("""
        SELECT session_timeout_minutes, fallback_session_timeout_minutes
        FROM settings
        WHERE organization_id IS NULL AND is_deleted IS NOT TRUE
        LIMIT 1;
    """)
    oem_row = cur.fetchone()
    oem_self_timeout = oem_row[0] if oem_row and oem_row[0] is not None and oem_row[0] > 0 else None
    oem_fallback_timeout = oem_row[1] if oem_row and oem_row[1] is not None and oem_row[1] > 0 else None

    if role == "OEM_MANAGER":
        if oem_self_timeout is not None:
            return oem_self_timeout
        if oem_fallback_timeout is not None:
            return oem_fallback_timeout
        return CODEBASE_DEFAULT_TIMEOUT_MINUTES

    if not org_id and role == "OPERATOR" and user.get("id"):
        cur.execute("""
            SELECT organization_id
            FROM machine_assign_to_operators
            WHERE operator_id = %s AND status = 'Active'
            ORDER BY updated_at DESC NULLS LAST, created_at DESC
            LIMIT 1;
        """, (str(user.get("id")),))
        assign_row = cur.fetchone()
        if assign_row and assign_row[0]:
            org_id = assign_row[0]

    if org_id:
        cur.execute("""
            SELECT session_timeout_minutes
            FROM settings
            WHERE organization_id = %s AND is_deleted IS NOT TRUE
            LIMIT 1;
        """, (org_id,))
        org_row = cur.fetchone()
        if org_row and org_row[0] is not None and org_row[0] > 0:
            return org_row[0]

    if oem_fallback_timeout is not None:
        return oem_fallback_timeout

    return CODEBASE_DEFAULT_TIMEOUT_MINUTES


def create_access_token_with_expiry(
    data: dict, expires_delta: Optional[timedelta] = None
) -> Tuple[str, datetime]:
    to_encode = data.copy()
    if "type" not in to_encode:
        to_encode["type"] = "access"
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM), expire


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    token, _ = create_access_token_with_expiry(data, expires_delta=expires_delta)
    return token


_USER_CACHE_TTL_SECONDS = 15.0
_USER_CACHE_MAX_ENTRIES = 2048
_user_cache: dict[str, Tuple[float, dict, int, datetime]] = {}
_user_cache_gen = 0
_user_cache_lock = threading.Lock()


def invalidate_user_auth_cache(
    user_id: Optional[str] = None,
    organization_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> None:
    """Evict cached user records by session, user ID, organization ID, or entirely."""
    global _user_cache_gen
    with _user_cache_lock:
        _user_cache_gen += 1
        if session_id is not None:
            sid_suffix = f":{session_id}"
            for key in [k for k in _user_cache if k.endswith(sid_suffix)]:
                _user_cache.pop(key, None)
        if user_id is not None:
            uid_prefix = f"{user_id}:"
            for key in [k for k in _user_cache if k == str(user_id) or k.startswith(uid_prefix)]:
                _user_cache.pop(key, None)
        if organization_id is not None:
            org_str = str(organization_id)
            for key in [
                k for k, (_, cached, _, _) in _user_cache.items()
                if str(cached.get("organization_id") or "") == org_str
            ]:
                _user_cache.pop(key, None)
        if user_id is None and organization_id is None and session_id is None:
            _user_cache.clear()


def create_user_session(
    cur,
    user_id: str,
    token_version: int,
    ip_address: str,
    user_agent: str,
    max_hours: int = ACCESS_TOKEN_EXPIRE_HOURS,
) -> str:
    """Persist a tracked server-side session row and return its UUID."""
    expires_at = datetime.now(timezone.utc) + timedelta(hours=max_hours)
    cur.execute("""
        INSERT INTO user_sessions (user_id, token_version, last_activity_at, expires_at, ip_address, user_agent)
        VALUES (%s, %s, CURRENT_TIMESTAMP, %s, %s, %s)
        RETURNING id;
    """, (user_id, token_version, expires_at, ip_address[:100], (user_agent or "")[:500]))
    return str(cur.fetchone()[0])


def revoke_user_session(cur, session_id: str) -> None:
    cur.execute("UPDATE user_sessions SET is_revoked = TRUE WHERE id = %s;", (session_id,))


def revoke_all_user_sessions(cur, user_id: str) -> None:
    cur.execute("UPDATE user_sessions SET is_revoked = TRUE WHERE user_id = %s AND is_revoked IS NOT TRUE;", (user_id,))


def revoke_org_sessions(cur, org_id: str) -> None:
    cur.execute("""
        UPDATE user_sessions s
        SET is_revoked = TRUE
        FROM users u
        WHERE s.user_id = u.id AND u.organization_id = %s AND s.is_revoked IS NOT TRUE;
    """, (org_id,))


def issue_session_token_with_expiry(
    cur,
    user_dict: dict,
    request: Request,
    must_change_password: bool = False,
    remember_me: bool = True,
) -> Tuple[str, datetime]:
    """Create a DB-backed session and sign a matching access JWT with expiry."""
    token_version = int(user_dict.get("token_version") or 1)
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    session_id = create_user_session(cur, str(user_dict["id"]), token_version, client_ip, user_agent)

    token_data = {
        "id": str(user_dict["id"]),
        "sid": session_id,
        "type": "access",
        "email": user_dict["email"],
        "role": user_dict["role"],
        "first_name": user_dict["first_name"],
        "last_name": user_dict["last_name"],
        "organization_id": str(user_dict["organization_id"]) if user_dict.get("organization_id") else None,
        "company_name": user_dict.get("company_name"),
        "client_code": user_dict.get("client_code"),
        "assigned_site_id": None,
        "token_version": token_version,
        "remember_me": bool(remember_me),
    }
    if must_change_password:
        token_data["must_change_password"] = True
    return create_access_token_with_expiry(token_data)


def issue_session_token(
    cur,
    user_dict: dict,
    request: Request,
    must_change_password: bool = False,
    remember_me: bool = True,
) -> str:
    """Create a DB-backed session and sign a matching access JWT."""
    token, _ = issue_session_token_with_expiry(
        cur,
        user_dict,
        request,
        must_change_password=must_change_password,
        remember_me=remember_me,
    )
    return token


def _authenticate_request(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials],
    touch_activity: bool = True,
) -> dict:
    token = request.cookies.get(AUTH_COOKIE_NAME) or (credentials.credentials if credentials else None)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
        )
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token type. Access token required."
            )
        user_id_raw = payload.get("id")
        session_id_raw = payload.get("sid")
        if not user_id_raw or not session_id_raw:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload.")
        try:
            user_id = str(uuid.UUID(str(user_id_raw)))
            session_id = str(uuid.UUID(str(session_id_raw)))
        except ValueError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload.")
    except HTTPException:
        raise
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token.")

    req_path = request.url.path.rstrip("/")
    raw_token_version = payload.get("token_version")
    token_version = int(raw_token_version) if raw_token_version is not None else 1
    exp_ts = payload.get("exp")
    cache_key = f"{user_id}:{session_id}"
    now_utc = datetime.now(timezone.utc)
    bypass_cache = (not touch_activity) or (req_path == "/api/auth/me")

    if not bypass_cache:
        with _user_cache_lock:
            entry = _user_cache.get(cache_key)
            if entry is not None:
                cached_at, cached_user, cached_timeout_min, cached_last_active = entry
                idle_sec = (now_utc - cached_last_active).total_seconds()
                if (
                    (time.monotonic() - cached_at) < _USER_CACHE_TTL_SECONDS
                    and idle_sec < min(15.0, cached_timeout_min * 60.0)
                ):
                    db_token_version = int(cached_user.get("token_version") or 1)
                    if token_version != db_token_version:
                        raise HTTPException(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Token has been revoked or invalidated. Please sign in again.",
                        )
                    cached_expires_at = cached_user.get("expires_at")
                    if cached_expires_at and cached_expires_at <= now_utc:
                        raise HTTPException(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Session has expired or been revoked. Please sign in again.",
                        )
                    user_copy = cached_user.copy()
                    if exp_ts is not None:
                        user_copy["token_expires_at"] = datetime.fromtimestamp(float(exp_ts), tz=timezone.utc).isoformat()
                    return user_copy
                _user_cache.pop(cache_key, None)

    with _user_cache_lock:
        read_gen = _user_cache_gen

    auth_error_status = None
    auth_error_detail = None
    user_dict = None
    effective_timeout_minutes = CODEBASE_DEFAULT_TIMEOUT_MINUTES
    cached_activity_at = now_utc

    with get_db_cursor(commit=True) as cur:
        db_now_utc = datetime.now(timezone.utc)
        cur.execute("""
            SELECT u.id, u.organization_id, u.email, u.first_name, u.last_name, u.role,
                   u.phone_number, u.is_active, u.is_deleted, u.last_login_at, u.created_at, u.updated_at,
                   u.token_version, u.must_change_password, u.two_factor_enabled, u.two_factor_setup_required,
                   o.is_active AS org_is_active, o.is_deleted AS org_is_deleted,
                   o.status AS org_status,
                   s.id AS session_id, s.token_version AS session_token_version,
                   s.last_activity_at, s.expires_at, s.is_revoked
            FROM users u
            JOIN user_sessions s ON s.user_id = u.id AND s.id = %s::uuid
            LEFT JOIN organizations o ON u.organization_id = o.id
            WHERE u.id = %s::uuid;
        """, (session_id, user_id))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session not found or invalidated. Please sign in again.")

        cols = [desc[0] for desc in cur.description]
        user_dict = dict(zip(cols, row))

        if user_dict.get("is_deleted"):
            auth_error_status = status.HTTP_401_UNAUTHORIZED
            auth_error_detail = "User account has been deleted."
        elif not user_dict.get("is_active"):
            auth_error_status = status.HTTP_401_UNAUTHORIZED
            auth_error_detail = "User account is deactivated."
        elif user_dict.get("role") != "OEM_MANAGER" and user_dict.get("organization_id"):
            org_status = str(user_dict.get("org_status") or "").lower()
            if user_dict.get("org_is_active") is False or user_dict.get("org_is_deleted") is True or org_status in ("inactive", "archived"):
                auth_error_status = status.HTTP_401_UNAUTHORIZED
                auth_error_detail = "Client organization account has been suspended or deactivated."

        if not auth_error_detail:
            db_token_version = int(user_dict.get("token_version") or 1)
            session_token_version = int(user_dict.get("session_token_version") or 1)
            expires_at = user_dict.get("expires_at")
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
                user_dict["expires_at"] = expires_at

            if user_dict.get("is_revoked") or (expires_at and expires_at <= db_now_utc):
                auth_error_status = status.HTTP_401_UNAUTHORIZED
                auth_error_detail = "Session has expired or been revoked. Please sign in again."
            elif token_version != db_token_version or session_token_version != db_token_version:
                auth_error_status = status.HTTP_401_UNAUTHORIZED
                auth_error_detail = "Token has been revoked or invalidated. Please sign in again."
            else:
                effective_timeout_minutes = resolve_effective_timeout(cur, user_dict)
                raw_last_active = user_dict.get("last_activity_at")
                last_active = raw_last_active
                if last_active is not None:
                    if last_active.tzinfo is None:
                        last_active = last_active.replace(tzinfo=timezone.utc)
                    cached_activity_at = last_active
                    idle_seconds = (db_now_utc - last_active).total_seconds()
                    if idle_seconds >= effective_timeout_minutes * 60:
                        # Conditional revocation avoids revoking a session rescued by a concurrent heartbeat
                        cur.execute(
                            """
                            UPDATE user_sessions
                            SET is_revoked = TRUE
                            WHERE id = %s::uuid
                              AND is_revoked = FALSE
                              AND last_activity_at = %s
                            RETURNING id;
                            """,
                            (session_id, raw_last_active),
                        )
                        revoked_row = cur.fetchone()
                        if revoked_row:
                            auth_error_status = status.HTTP_401_UNAUTHORIZED
                            auth_error_detail = "Session expired due to inactivity. Please sign in again."
                        else:
                            cur.execute(
                                "SELECT last_activity_at, is_revoked, expires_at FROM user_sessions WHERE id = %s::uuid;",
                                (session_id,),
                            )
                            fresh_sess = cur.fetchone()
                            fresh_check_now = datetime.now(timezone.utc)
                            if not fresh_sess or fresh_sess[1]:
                                auth_error_status = status.HTTP_401_UNAUTHORIZED
                                auth_error_detail = "Session has expired or been revoked. Please sign in again."
                            else:
                                fresh_last, _, fresh_exp = fresh_sess
                                if fresh_last and fresh_last.tzinfo is None:
                                    fresh_last = fresh_last.replace(tzinfo=timezone.utc)
                                if fresh_exp and fresh_exp.tzinfo is None:
                                    fresh_exp = fresh_exp.replace(tzinfo=timezone.utc)
                                if (fresh_exp and fresh_exp <= fresh_check_now) or (
                                    fresh_last is not None
                                    and (fresh_check_now - fresh_last).total_seconds() >= effective_timeout_minutes * 60
                                ):
                                    revoke_user_session(cur, session_id)
                                    auth_error_status = status.HTTP_401_UNAUTHORIZED
                                    auth_error_detail = "Session expired due to inactivity. Please sign in again."
                                elif fresh_last is not None:
                                    cached_activity_at = fresh_last
                    elif touch_activity and idle_seconds >= 15:
                        cur.execute(
                            "UPDATE user_sessions SET last_activity_at = %s WHERE id = %s::uuid;",
                            (db_now_utc, session_id),
                        )
                        cached_activity_at = db_now_utc

    if auth_error_status:
        invalidate_user_auth_cache(session_id=str(session_id))
        raise HTTPException(status_code=auth_error_status, detail=auth_error_detail)

    if user_dict.get("must_change_password"):
        allowed_paths = (
            "/api/auth/set-initial-password",
            "/api/auth/logout",
            "/api/auth/me",
        )
        if req_path not in allowed_paths:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password change required. You must change your temporary password before accessing the system."
            )
    elif user_dict.get("two_factor_setup_required") and not user_dict.get("two_factor_enabled"):
        allowed_paths = (
            "/api/auth/2fa/setup",
            "/api/auth/2fa/verify-setup",
            "/api/auth/logout",
            "/api/auth/me",
        )
        if req_path not in allowed_paths:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Two-factor authentication setup is required before accessing the dashboard."
            )
    elif touch_activity:
        with _user_cache_lock:
            if read_gen == _user_cache_gen:
                if len(_user_cache) >= _USER_CACHE_MAX_ENTRIES:
                    _user_cache.clear()
                _user_cache[cache_key] = (
                    time.monotonic(),
                    user_dict.copy(),
                    effective_timeout_minutes,
                    cached_activity_at,
                )

    user_dict["session_id"] = str(session_id)
    user_dict["remember_me"] = bool(payload.get("remember_me", True))
    if exp_ts is not None:
        user_dict["token_expires_at"] = datetime.fromtimestamp(float(exp_ts), tz=timezone.utc).isoformat()
    return user_dict


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    return _authenticate_request(request, credentials, touch_activity=True)


def get_current_user_passive(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    """Authenticate and check inactivity without extending last_activity_at (for background policy checks)."""
    return _authenticate_request(request, credentials, touch_activity=False)
