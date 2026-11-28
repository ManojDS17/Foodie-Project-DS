import secrets
from datetime import datetime, timedelta, timezone
from typing import List
from fastapi import APIRouter, HTTPException, status, Depends
from ..database import get_db_cursor
from ..schemas import UserCreate, UserUpdate, UserResponse
from ..auth import get_password_hash, get_current_user, hash_token, revoke_all_user_sessions
from ..email_service import send_operator_welcome_email, send_password_reset_email

router = APIRouter(prefix="/api/users", tags=["Users"], dependencies=[Depends(get_current_user)])

def compute_user_status(is_active: bool, last_login_at) -> str:
    if not is_active:
        return "Inactive"
    if not last_login_at:
        return "Pending"
    return "Active"

@router.get("", response_model=List[UserResponse])
def get_all_users(current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role == "OPERATOR":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Users are hidden for operators."
        )

    with get_db_cursor() as cur:
        if user_role == "OEM_MANAGER":
            cur.execute("""
                SELECT u.id, u.organization_id, u.email, u.first_name, u.last_name, u.role, u.phone_number,
                       u.is_active, u.two_factor_enabled, u.last_login_at, u.created_at, u.updated_at, u.created_by, u.updated_by, u.deleted_by,
                       o.company_name, o.client_code,
                       TRIM(CONCAT(cb.first_name, ' ', COALESCE(cb.last_name, ''))) as created_by_name
                FROM users u
                LEFT JOIN organizations o ON u.organization_id = o.id
                LEFT JOIN users cb ON u.created_by = cb.id
                WHERE u.is_deleted IS NOT TRUE
                ORDER BY u.first_name ASC;
            """)
        else:
            user_org_id = current_user.get("organization_id")
            if not user_org_id:
                return []
            cur.execute("""
                SELECT u.id, u.organization_id, u.email, u.first_name, u.last_name, u.role, u.phone_number,
                       u.is_active, u.two_factor_enabled, u.last_login_at, u.created_at, u.updated_at, u.created_by, u.updated_by, u.deleted_by,
                       o.company_name, o.client_code,
                       TRIM(CONCAT(cb.first_name, ' ', COALESCE(cb.last_name, ''))) as created_by_name
                FROM users u
                LEFT JOIN organizations o ON u.organization_id = o.id
                LEFT JOIN users cb ON u.created_by = cb.id
                WHERE u.is_deleted IS NOT TRUE AND u.organization_id = %s
                ORDER BY u.first_name ASC;
            """, (user_org_id,))

        rows = cur.fetchall()
        cols = [desc[0] for desc in cur.description]
        results = []
        for r in rows:
            d = dict(zip(cols, r))
            d["id"] = str(d["id"])
            if d.get("organization_id"):
                d["organization_id"] = str(d["organization_id"])
            if d.get("created_by"):
                d["created_by"] = str(d["created_by"])
            if d.get("updated_by"):
                d["updated_by"] = str(d["updated_by"])
            if d.get("deleted_by"):
                d["deleted_by"] = str(d["deleted_by"])
            if not d.get("created_by_name"):
                d["created_by_name"] = None
            d["status"] = compute_user_status(d.get("is_active", True), d.get("last_login_at"))
            results.append(UserResponse(**d))
        return results

@router.get("/{user_id}", response_model=UserResponse)
def get_user_by_id(user_id: str, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role == "OPERATOR" and str(current_user.get("id")) != str(user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Operators can only view their own profile.")
    with get_db_cursor() as cur:
        cur.execute("""
            SELECT u.id, u.organization_id, u.email, u.first_name, u.last_name, u.role, u.phone_number,
                   u.is_active, u.two_factor_enabled, u.last_login_at, u.created_at, u.updated_at, u.created_by, u.updated_by, u.deleted_by,
                   o.company_name, o.client_code,
                   TRIM(CONCAT(cb.first_name, ' ', COALESCE(cb.last_name, ''))) as created_by_name
            FROM users u
            LEFT JOIN organizations o ON u.organization_id = o.id
            LEFT JOIN users cb ON u.created_by = cb.id
            WHERE u.id = %s AND (u.is_deleted IS NOT TRUE);
        """, (user_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        cols = [desc[0] for desc in cur.description]
        d = dict(zip(cols, row))
        d["id"] = str(d["id"])
        if d.get("organization_id"):
            d["organization_id"] = str(d["organization_id"])
        if d.get("created_by"):
            d["created_by"] = str(d["created_by"])
        if d.get("updated_by"):
            d["updated_by"] = str(d["updated_by"])
        if d.get("deleted_by"):
            d["deleted_by"] = str(d["deleted_by"])
        if not d.get("created_by_name"):
            d["created_by_name"] = None

        if user_role != "OEM_MANAGER":
            user_org_id = str(current_user.get("organization_id") or "")
            target_org_id = str(d.get("organization_id") or "")
            if not user_org_id or target_org_id != user_org_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

        d["status"] = compute_user_status(d.get("is_active", True), d.get("last_login_at"))
        return UserResponse(**d)

@router.post("/{user_id}/resend-invite")
def resend_invite(user_id: str, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role not in ("OEM_MANAGER", "SITE_ADMIN"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT id, organization_id, email, first_name, last_name, role FROM users WHERE id = %s AND (is_deleted IS NOT TRUE);", (user_id,))
        u = cur.fetchone()
        if not u:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        if user_role == "SITE_ADMIN":
            if str(current_user.get("organization_id")) != str(u[1]):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

        welcome_token = secrets.token_urlsafe(32)
        hashed_welcome_token = hash_token(welcome_token)
        welcome_token_expires = datetime.now(timezone.utc) + timedelta(days=7)

        cur.execute("""
            UPDATE users
            SET reset_token = %s,
                reset_token_expires_at = %s,
                updated_at = CURRENT_TIMESTAMP,
                updated_by = %s
            WHERE id = %s;
        """, (hashed_welcome_token, welcome_token_expires, current_user.get("id"), user_id))

        try:
            cur.execute("SELECT company_name, client_code FROM organizations WHERE id = %s;", (u[1],))
            org_info = cur.fetchone()
            c_name = org_info[0] if org_info else "PowerTech Client"
            c_code = org_info[1] if org_info else ""
            send_operator_welcome_email(
                to_email=u[2],
                raw_password=None,
                company_name=c_name,
                client_code=c_code,
                recipient_name=f"{u[3]} {u[4] or ''}".strip(),
                reset_token=welcome_token
            )
        except Exception as e:
            print(f"[Resend Invite Notice] Failed to dispatch email: {e}")

        return {"message": f"Invitation link successfully resent to {u[2]}."}

@router.post("/{user_id}/reset-password")
def trigger_password_reset(user_id: str, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role not in ("OEM_MANAGER", "SITE_ADMIN"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT id, organization_id, email, first_name, last_name FROM users WHERE id = %s AND (is_deleted IS NOT TRUE);", (user_id,))
        u = cur.fetchone()
        if not u:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        if user_role == "SITE_ADMIN":
            if str(current_user.get("organization_id")) != str(u[1]):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

        reset_token = secrets.token_urlsafe(32)
        hashed_reset_token = hash_token(reset_token)
        reset_token_expires = datetime.now(timezone.utc) + timedelta(hours=24)

        cur.execute("""
            UPDATE users
            SET reset_token = %s,
                reset_token_expires_at = %s,
                updated_at = CURRENT_TIMESTAMP,
                updated_by = %s
            WHERE id = %s;
        """, (hashed_reset_token, reset_token_expires, current_user.get("id"), user_id))

        try:
            send_password_reset_email(
                to_email=u[2],
                token=reset_token,
                recipient_name=f"{u[3]} {u[4] or ''}".strip()
            )
        except Exception as e:
            print(f"[Password Reset Notice] Failed to dispatch email: {e}")

        return {"message": f"Password reset instructions generated for {u[2]}."}

@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role not in ("OEM_MANAGER", "SITE_ADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Only OEM Managers and Site Admins can provision users."
        )

    if payload.role == "OEM_MANAGER" and user_role != "OEM_MANAGER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Only OEM Managers can provision OEM Manager accounts."
        )

    if payload.role == "OPERATOR" and user_role == "OEM_MANAGER" and not payload.organization_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please select a client organization to assign the operator."
        )

    normalized_email = payload.email.strip().lower()

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT id FROM users WHERE LOWER(email) = %s AND (is_deleted IS NOT TRUE);", (normalized_email,))
        if cur.fetchone():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'An account with email "{normalized_email}" is already registered. Email must be unique.'
            )

        cur.execute("SELECT id, client_code, company_name FROM organizations WHERE LOWER(email) = %s AND (is_deleted IS NOT TRUE);", (normalized_email,))
        dup_org = cur.fetchone()
        if dup_org:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email address is already registered to another client organization."
            )

        raw_password = (payload.password or "").strip()
        if not raw_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password is required and must meet complexity requirements."
            )
        pw_hash = get_password_hash(raw_password)

        if user_role != "OEM_MANAGER":
            org_id = current_user.get("organization_id")
        else:
            org_id = None if payload.role == "OEM_MANAGER" else payload.organization_id

        company_name = None
        client_code = None
        if org_id:
            cur.execute("SELECT company_name, client_code FROM organizations WHERE id = %s AND is_active = TRUE AND (is_deleted IS NOT TRUE);", (org_id,))
            org_row = cur.fetchone()
            if not org_row:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected client organization was not found or is currently suspended/inactive."
                )
            company_name = org_row[0]
            client_code = org_row[1]

        welcome_token = secrets.token_urlsafe(32)
        hashed_welcome_token = hash_token(welcome_token)
        welcome_token_expires = datetime.now(timezone.utc) + timedelta(days=7)

        cur.execute("""
            INSERT INTO users (
                organization_id, email, password_hash, first_name, last_name, role, phone_number, is_active,
                must_change_password, reset_token, reset_token_expires_at, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, true, true, %s, %s, %s)
            RETURNING id, organization_id, email, first_name, last_name, role, phone_number, is_active, must_change_password, two_factor_enabled, two_factor_setup_required, last_login_at, created_at, updated_at, created_by, updated_by, deleted_by;
        """, (
            org_id,
            normalized_email,
            pw_hash,
            payload.first_name.strip(),
            (payload.last_name or "").strip(),
            payload.role,
            payload.phone_number.strip() if payload.phone_number else None,
            hashed_welcome_token,
            welcome_token_expires,
            current_user.get("id")
        ))
        row = cur.fetchone()
        cols = [desc[0] for desc in cur.description]
        d = dict(zip(cols, row))
        d["id"] = str(d["id"])
        if d.get("organization_id"):
            d["organization_id"] = str(d["organization_id"])
        if d.get("created_by"):
            d["created_by"] = str(d["created_by"])
        if d.get("updated_by"):
            d["updated_by"] = str(d["updated_by"])
        if d.get("deleted_by"):
            d["deleted_by"] = str(d["deleted_by"])
        d["company_name"] = company_name
        d["client_code"] = client_code

        if payload.role == "OPERATOR" and org_id:
            cur.execute("""
                SELECT m.id, ml.location_label, ml.lease_start_date, ml.lease_end_date
                FROM machines m
                JOIN machine_leases ml ON m.id = ml.machine_id AND ml.lease_status = 'Active'
                WHERE m.organization_id = %s 
                  AND (m.is_deleted IS NOT TRUE);
            """, (org_id,))
            org_leased_machines = cur.fetchall()
            for lm in org_leased_machines:
                mach_id, loc, s_dt, e_dt = lm[0], lm[1], lm[2], lm[3]
                cur.execute("""
                    INSERT INTO machine_assign_to_operators (
                        organization_id, operator_id, machine_id,
                        start_date, end_date, location, created_by, assigned_by, status
                    ) VALUES (
                        %s, %s, %s,
                        %s, %s, %s, %s, %s, 'Active'
                    ) ON CONFLICT (operator_id, machine_id) WHERE status = 'Active' DO UPDATE
                    SET status = 'Active',
                        start_date = EXCLUDED.start_date,
                        end_date = EXCLUDED.end_date,
                        location = COALESCE(EXCLUDED.location, machine_assign_to_operators.location),
                        revoked_at = NULL,
                        revoked_by = NULL,
                        updated_by = EXCLUDED.assigned_by,
                        updated_at = CURRENT_TIMESTAMP;
                """, (org_id, d["id"], mach_id, s_dt, e_dt, loc, current_user.get("id"), current_user.get("id")))

        if payload.role == "OPERATOR":
            poc_name = f"{payload.first_name.strip()} {(payload.last_name or '').strip()}".strip()
            try:
                send_operator_welcome_email(
                    to_email=normalized_email,
                    raw_password=raw_password,
                    company_name=company_name or "Assigned Client",
                    client_code=client_code or "",
                    recipient_name=poc_name,
                    reset_token=welcome_token
                )
            except Exception as e:
                print(f"[Operator Welcome Email Notice] Failed to dispatch welcome email: {e}")

        d["status"] = compute_user_status(d.get("is_active", True), d.get("last_login_at"))
        return UserResponse(**d)

@router.put("/{user_id}", response_model=UserResponse)
def update_user(user_id: str, payload: UserUpdate, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")

    if user_role == "OPERATOR":
        if str(current_user.get("id")) != str(user_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Operators can only modify their own profile."
            )
        if payload.role is not None and payload.role != "OPERATOR":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Operators cannot change user roles."
            )
        if payload.is_active is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Operators cannot change account activation status."
            )
        if payload.email is not None and payload.email.strip().lower() != current_user.get("email", "").lower():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Operators cannot modify their email address."
            )

    if payload.role == "OEM_MANAGER" and user_role != "OEM_MANAGER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Cannot elevate permissions to OEM_MANAGER."
        )

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT organization_id, email, role FROM users WHERE id = %s AND is_deleted IS NOT TRUE;", (user_id,))
        target_row = cur.fetchone()
        if not target_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        target_org_id = str(target_row[0] or "") if target_row[0] else None
        target_current_email = str(target_row[1] or "").lower()
        target_role = str(target_row[2] or "")

        if current_user.get("role") != "OEM_MANAGER":
            user_org_id = str(current_user.get("organization_id") or "")
            if not user_org_id or target_org_id != user_org_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: Cannot modify users of another organization."
                )
            if payload.role is not None and payload.role != target_role:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: Only OEM Managers can modify user roles."
                )
            if str(current_user.get("id")) == str(user_id) and payload.email and payload.email.strip().lower() != target_current_email:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: Site Administrators cannot modify their own email address."
                )

        if payload.is_active is False and str(current_user.get("id")) == str(user_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Operation rejected: You cannot deactivate your currently active account."
            )

        clean_email = None
        if payload.email:
            clean_email = payload.email.strip().lower()
            cur.execute("""
                SELECT id FROM users
                WHERE LOWER(email) = %s AND id != %s AND (is_deleted IS NOT TRUE);
            """, (clean_email, user_id))
            if cur.fetchone():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f'An account with email "{clean_email}" is already registered. Email must be unique.'
                )

            cur.execute("SELECT id, client_code, company_name FROM organizations WHERE LOWER(email) = %s AND (is_deleted IS NOT TRUE);", (clean_email,))
            dup_org = cur.fetchone()
            if dup_org:
                is_same_org = target_org_id and str(dup_org[0]) == str(target_org_id)
                if not (is_same_org and target_role == "SITE_ADMIN"):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="This email address is already registered to another client organization."
                    )
                if is_same_org and clean_email != target_current_email:
                    cur.execute("UPDATE organizations SET email = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (clean_email, target_org_id))

        has_phone_update = "phone_number" in payload.model_fields_set
        phone_val = payload.phone_number.strip() if payload.phone_number and payload.phone_number.strip() else None
        should_revoke_tokens = (
            payload.is_active is False
            or (clean_email is not None and clean_email != target_current_email)
            or (payload.role is not None and payload.role != target_role)
        )

        cur.execute("""
            UPDATE users
            SET first_name = COALESCE(%s, first_name),
                last_name = COALESCE(%s, last_name),
                email = COALESCE(%s, email),
                role = COALESCE(%s, role),
                phone_number = CASE WHEN %s IS TRUE THEN %s ELSE phone_number END,
                is_active = COALESCE(%s, is_active),
                token_version = CASE WHEN %s IS TRUE THEN token_version + 1 ELSE token_version END,
                updated_by = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            RETURNING id, organization_id, email, first_name, last_name, role, phone_number, is_active, two_factor_enabled, two_factor_setup_required, last_login_at, created_at, updated_at, created_by, updated_by, deleted_by;
        """, (
            payload.first_name.strip() if payload.first_name else None,
            payload.last_name.strip() if payload.last_name else None,
            clean_email,
            payload.role,
            has_phone_update,
            phone_val,
            payload.is_active,
            should_revoke_tokens,
            current_user.get("id"),
            user_id
        ))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        if should_revoke_tokens:
            revoke_all_user_sessions(cur, str(user_id))

        cols = [desc[0] for desc in cur.description]
        d = dict(zip(cols, row))
        d["id"] = str(d["id"])
        if d.get("organization_id"):
            d["organization_id"] = str(d["organization_id"])
        if d.get("created_by"):
            d["created_by"] = str(d["created_by"])
            cur.execute("SELECT TRIM(CONCAT(first_name, ' ', COALESCE(last_name, ''))) FROM users WHERE id = %s;", (d["created_by"],))
            cb_row = cur.fetchone()
            d["created_by_name"] = cb_row[0] if cb_row and cb_row[0] else None
        if d.get("updated_by"):
            d["updated_by"] = str(d["updated_by"])
        if d.get("deleted_by"):
            d["deleted_by"] = str(d["deleted_by"])

        if payload.is_active is False and d.get("role") == "SITE_ADMIN" and d.get("organization_id"):
            cur.execute("""
                UPDATE users
                SET is_active = FALSE,
                    token_version = token_version + 1,
                    updated_at = CURRENT_TIMESTAMP,
                    updated_by = %s
                WHERE organization_id = %s AND role = 'OPERATOR' AND (is_deleted IS NOT TRUE)
                RETURNING id;
            """, (current_user.get("id"), d["organization_id"]))
            for op_row in cur.fetchall():
                revoke_all_user_sessions(cur, str(op_row[0]))

        d["status"] = compute_user_status(d.get("is_active", True), d.get("last_login_at"))
        return UserResponse(**d)

@router.delete("/{user_id}")
def delete_user(user_id: str, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    if user_role not in ["OEM_MANAGER", "SITE_ADMIN"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Only OEM Managers and Site Admins can remove team members."
        )

    if str(current_user.get("id")) == str(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Operation rejected: You cannot remove your currently active account."
        )

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT id, organization_id, role, first_name, last_name, email FROM users WHERE id = %s AND (is_deleted IS NOT TRUE);", (user_id,))
        target_user = cur.fetchone()
        if not target_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        if target_user[2] == "SITE_ADMIN":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Site Admin accounts cannot be deleted as they manage client operations."
            )

        if user_role == "SITE_ADMIN":
            site_admin_org = str(current_user.get("organization_id") or "")
            target_org = str(target_user[1] or "")
            if not site_admin_org or site_admin_org != target_org:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Cannot remove team members outside your organization.")
            if target_user[2] == "OEM_MANAGER":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Cannot remove OEM Managers.")

        cur.execute("""
            UPDATE users
            SET is_deleted = TRUE,
                deleted_at = CURRENT_TIMESTAMP,
                deleted_by = %s,
                is_active = FALSE,
                token_version = token_version + 1
            WHERE id = %s AND is_deleted IS NOT TRUE
            RETURNING id, email, first_name, last_name;
        """, (current_user.get("id"), user_id))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        cur.execute("""
            UPDATE machine_assign_to_operators
            SET status = 'Revoked',
                revoked_at = CURRENT_TIMESTAMP,
                revoked_by = %s,
                updated_by = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE operator_id = %s AND status = 'Active';
        """, (current_user.get("id"), current_user.get("id"), user_id))
        revoke_all_user_sessions(cur, str(user_id))

        return {"message": "User removed successfully.", "id": str(row[0]), "email": row[1]}
