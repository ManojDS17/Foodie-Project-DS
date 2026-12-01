from datetime import datetime
from typing import Optional
from fastapi import APIRouter, HTTPException, status, Depends
from ..database import get_db_cursor
from ..schemas import SettingsUpdate, SettingsResponse, EffectiveTimeoutResponse
from ..auth import (
    get_current_user,
    get_current_user_passive,
    invalidate_user_auth_cache,
    resolve_effective_timeout,
)

router = APIRouter(prefix="/api/settings", tags=["Settings"])


@router.get("", response_model=SettingsResponse)
def get_settings(current_user: dict = Depends(get_current_user)):
    role = current_user.get("role")
    if role not in ("OEM_MANAGER", "SITE_ADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Only OEM Managers and Site Administrators can view settings."
        )

    with get_db_cursor() as cur:
        effective_timeout = resolve_effective_timeout(cur, current_user)

        if role == "OEM_MANAGER":
            cur.execute("""
                SELECT id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes,
                       created_at, updated_at
                FROM settings
                WHERE organization_id IS NULL AND is_deleted IS NOT TRUE
                LIMIT 1;
            """)
            row = cur.fetchone()
            if row:
                return SettingsResponse(
                    id=str(row[0]),
                    organization_id=None,
                    session_timeout_minutes=row[2],
                    fallback_session_timeout_minutes=row[3],
                    effective_timeout_minutes=effective_timeout,
                    created_at=row[4],
                    updated_at=row[5]
                )
            return SettingsResponse(
                id=None,
                organization_id=None,
                session_timeout_minutes=None,
                fallback_session_timeout_minutes=None,
                effective_timeout_minutes=effective_timeout
            )
        else:
            org_id = current_user.get("organization_id")
            if not org_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Site Administrator account is not associated with any client organization."
                )
            cur.execute("""
                SELECT id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes,
                       created_at, updated_at
                FROM settings
                WHERE organization_id = %s AND is_deleted IS NOT TRUE
                LIMIT 1;
            """, (org_id,))
            row = cur.fetchone()
            if row:
                return SettingsResponse(
                    id=str(row[0]),
                    organization_id=str(row[1]),
                    session_timeout_minutes=row[2],
                    fallback_session_timeout_minutes=None,
                    effective_timeout_minutes=effective_timeout,
                    created_at=row[4],
                    updated_at=row[5]
                )
            return SettingsResponse(
                id=None,
                organization_id=str(org_id),
                session_timeout_minutes=None,
                fallback_session_timeout_minutes=None,
                effective_timeout_minutes=effective_timeout
            )


@router.put("", response_model=SettingsResponse)
def update_settings(payload: SettingsUpdate, current_user: dict = Depends(get_current_user)):
    role = current_user.get("role")
    user_id = current_user.get("id")

    if role not in ("OEM_MANAGER", "SITE_ADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Only OEM Managers and Site Administrators can update settings."
        )

    if role == "SITE_ADMIN" and payload.fallback_session_timeout_minutes is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Site Administrators cannot configure the global fallback timeout. This setting is reserved for OEM Managers."
        )

    cache_org_id: Optional[str] = None
    settings_resp: Optional[SettingsResponse] = None

    with get_db_cursor(commit=True) as cur:
        if role == "OEM_MANAGER":
            cur.execute("""
                UPDATE settings
                SET session_timeout_minutes = %s,
                    fallback_session_timeout_minutes = %s,
                    updated_by = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE organization_id IS NULL AND is_deleted IS NOT TRUE
                RETURNING id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes, created_at, updated_at;
            """, (payload.session_timeout_minutes, payload.fallback_session_timeout_minutes, user_id))
            row = cur.fetchone()
            if not row:
                cur.execute("""
                    INSERT INTO settings (
                        organization_id, session_timeout_minutes, fallback_session_timeout_minutes,
                        created_by, updated_by
                    ) VALUES (NULL, %s, %s, %s, %s)
                    ON CONFLICT ((COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid))) WHERE (is_deleted IS NOT TRUE)
                    DO UPDATE SET
                        session_timeout_minutes = EXCLUDED.session_timeout_minutes,
                        fallback_session_timeout_minutes = EXCLUDED.fallback_session_timeout_minutes,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes, created_at, updated_at;
                """, (payload.session_timeout_minutes, payload.fallback_session_timeout_minutes, user_id, user_id))
                row = cur.fetchone()

            effective_timeout = resolve_effective_timeout(cur, current_user)
            settings_resp = SettingsResponse(
                id=str(row[0]),
                organization_id=None,
                session_timeout_minutes=row[2],
                fallback_session_timeout_minutes=row[3],
                effective_timeout_minutes=effective_timeout,
                created_at=row[4],
                updated_at=row[5]
            )
        else:
            org_id = current_user.get("organization_id")
            if not org_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Site Administrator account is not associated with any client organization."
                )

            cur.execute("""
                UPDATE settings
                SET session_timeout_minutes = %s,
                    updated_by = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE organization_id = %s AND is_deleted IS NOT TRUE
                RETURNING id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes, created_at, updated_at;
            """, (payload.session_timeout_minutes, user_id, org_id))
            row = cur.fetchone()
            if not row:
                cur.execute("""
                    INSERT INTO settings (
                        organization_id, session_timeout_minutes, fallback_session_timeout_minutes,
                        created_by, updated_by
                    ) VALUES (%s, %s, NULL, %s, %s)
                    ON CONFLICT ((COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid))) WHERE (is_deleted IS NOT TRUE)
                    DO UPDATE SET
                        session_timeout_minutes = EXCLUDED.session_timeout_minutes,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, organization_id, session_timeout_minutes, fallback_session_timeout_minutes, created_at, updated_at;
                """, (org_id, payload.session_timeout_minutes, user_id, user_id))
                row = cur.fetchone()

            effective_timeout = resolve_effective_timeout(cur, current_user)
            cache_org_id = str(org_id)
            settings_resp = SettingsResponse(
                id=str(row[0]),
                organization_id=str(row[1]),
                session_timeout_minutes=row[2],
                fallback_session_timeout_minutes=None,
                effective_timeout_minutes=effective_timeout,
                created_at=row[4],
                updated_at=row[5]
            )

    if cache_org_id:
        invalidate_user_auth_cache(organization_id=cache_org_id)
    else:
        invalidate_user_auth_cache()
    return settings_resp


@router.get("/effective-timeout", response_model=EffectiveTimeoutResponse)
def get_effective_timeout(current_user: dict = Depends(get_current_user_passive)):
    with get_db_cursor() as cur:
        effective_timeout = resolve_effective_timeout(cur, current_user)
        return EffectiveTimeoutResponse(effective_timeout_minutes=effective_timeout)

