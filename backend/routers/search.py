import logging
import psycopg2
from fastapi import APIRouter, Query, Depends, HTTPException
from ..database import get_db_cursor, get_telemetry_cursor
from ..schemas import SearchResponse, SearchResultItemClient, SearchResultItemMachine
from ..auth import get_current_user
from ..services.telemetry_service import fetch_machine_telemetry_snapshot, has_live_telemetry_tables

router = APIRouter(prefix="/api/search", tags=["Global Search"], dependencies=[Depends(get_current_user)])
logger = logging.getLogger(__name__)

def _enrich_search_machines(tel_cur, machines: list[SearchResultItemMachine]) -> None:
    tables = has_live_telemetry_tables(tel_cur)
    if not any(tables):
        return
    descriptors = [
        {
            "id": m.id,
            "machine_code": m.machine_code,
            "serial_number": m.serial_number,
            "company_name": m.company_name,
            "connectivity_status": m.connectivity_status,
            "operational_status": m.status,
        }
        for m in machines
    ]
    snaps, _ = fetch_machine_telemetry_snapshot(tel_cur, descriptors, tables=tables)
    for m in machines:
        snap = snaps.get(m.id)
        if not snap:
            continue
        m.connectivity_status = snap["connectivity_status"]
        m.status = snap["operational_status"]
        inside = (snap.get("telemetry") or {}).get("inside_temp")
        m.temp = f"{inside:g}°C" if isinstance(inside, (int, float)) else None


@router.get("", response_model=SearchResponse)
def search_entities(
    q: str = Query("", description="Search term for clients and machines"),
    current_user: dict = Depends(get_current_user)
):
    query = q.strip()
    if not query:
        return SearchResponse(clients=[], machines=[], sites=[], users=[])

    user_role = current_user.get("role")
    user_org_id = current_user.get("organization_id")
    search_pattern = f"%{query}%"

    with get_db_cursor() as cur:
        # 1. Search Clients (Organizations)
        clients = []
        if user_role == "OEM_MANAGER":
            cur.execute("""
                SELECT id, client_code, company_name, contact_poc, email, phone_number, status
                FROM organizations
                WHERE (is_deleted IS NOT TRUE)
                  AND (
                    company_name ILIKE %s
                    OR client_code ILIKE %s
                    OR COALESCE(contact_poc, '') ILIKE %s
                    OR COALESCE(email, '') ILIKE %s
                    OR COALESCE(phone_number, '') ILIKE %s
                    OR COALESCE(tax_id, '') ILIKE %s
                  )
                ORDER BY created_at DESC
                LIMIT 8;
            """, (search_pattern, search_pattern, search_pattern, search_pattern, search_pattern, search_pattern))
            for r in cur.fetchall():
                clients.append(SearchResultItemClient(
                    id=str(r[0]),
                    client_code=r[1] or "",
                    company_name=r[2] or "",
                    contact_poc=r[3],
                    email=r[4],
                    phone_number=r[5],
                    status=r[6] or "Active"
                ))
        elif user_role == "SITE_ADMIN" and user_org_id:
            cur.execute("""
                SELECT id, client_code, company_name, contact_poc, email, phone_number, status
                FROM organizations
                WHERE (is_deleted IS NOT TRUE)
                  AND id = %s
                  AND (
                    company_name ILIKE %s
                    OR client_code ILIKE %s
                    OR COALESCE(contact_poc, '') ILIKE %s
                    OR COALESCE(email, '') ILIKE %s
                    OR COALESCE(phone_number, '') ILIKE %s
                    OR COALESCE(tax_id, '') ILIKE %s
                  )
                LIMIT 1;
            """, (user_org_id, search_pattern, search_pattern, search_pattern, search_pattern, search_pattern, search_pattern))
            for r in cur.fetchall():
                clients.append(SearchResultItemClient(
                    id=str(r[0]),
                    client_code=r[1] or "",
                    company_name=r[2] or "",
                    contact_poc=r[3],
                    email=r[4],
                    phone_number=r[5],
                    status=r[6] or "Active"
                ))

        # 2. Search Machines
        machines = []
        if user_role == "OEM_MANAGER":
            cur.execute("""
                SELECT m.id, m.machine_code, m.serial_number, m.model,
                       COALESCE(m.location_label, '') AS location,
                       o.company_name,
                       m.operational_status, m.connectivity_status,
                       m.organization_id
                FROM machines m
                LEFT JOIN organizations o ON m.organization_id = o.id
                WHERE (m.is_deleted IS NOT TRUE)
                  AND (
                    m.machine_code ILIKE %s
                    OR m.serial_number ILIKE %s
                    OR m.model ILIKE %s
                    OR COALESCE(m.location_label, '') ILIKE %s
                    OR COALESCE(o.company_name, '') ILIKE %s
                  )
                ORDER BY m.created_at DESC
                LIMIT 8;
            """, (search_pattern, search_pattern, search_pattern, search_pattern, search_pattern))
            for r in cur.fetchall():
                status = r[6] or "Idle"
                machines.append(SearchResultItemMachine(
                    id=str(r[0]),
                    machine_code=r[1] or "",
                    serial_number=r[2] or "",
                    model=r[3] or "",
                    location=r[4] or "",
                    company_name=r[5] or "Unassigned",
                    status=status,
                    connectivity_status=r[7] or "Offline",
                    temp=None
                ))
        elif user_role == "OPERATOR" and user_org_id:
            cur.execute("""
                SELECT m.id, m.machine_code, m.serial_number, m.model,
                       COALESCE(ml.location_label, mato.location, '') AS location,
                       o.company_name,
                       m.operational_status, m.connectivity_status
                FROM machines m
                JOIN organizations o
                  ON m.organization_id = o.id
                 AND (o.is_deleted IS NOT TRUE)
                 AND COALESCE(o.is_active, TRUE) IS TRUE
                 AND LOWER(COALESCE(o.status, 'active')) NOT IN ('inactive', 'archived')
                JOIN machine_leases ml
                  ON m.id = ml.machine_id
                 AND ml.organization_id = m.organization_id
                 AND ml.lease_status = 'Active'
                JOIN machine_assign_to_operators mato 
                  ON m.id = mato.machine_id 
                 AND mato.organization_id = m.organization_id
                 AND mato.operator_id = %s 
                 AND mato.status = 'Active'
                WHERE (m.is_deleted IS NOT TRUE)
                  AND m.organization_id = %s
                  AND (
                    m.machine_code ILIKE %s
                    OR m.serial_number ILIKE %s
                    OR m.model ILIKE %s
                    OR COALESCE(ml.location_label, mato.location, '') ILIKE %s
                  )
                ORDER BY m.created_at DESC
                LIMIT 8;
            """, (current_user.get("id"), user_org_id, search_pattern, search_pattern, search_pattern, search_pattern))
            for r in cur.fetchall():
                machines.append(SearchResultItemMachine(
                    id=str(r[0]),
                    machine_code=r[1] or "",
                    serial_number=r[2] or "",
                    model=r[3] or "",
                    location=r[4] or "",
                    company_name=r[5] or "",
                    status=r[6] or "Idle",
                    connectivity_status=r[7] or "Offline",
                    temp=None
                ))
        elif user_org_id:
            cur.execute("""
                SELECT m.id, m.machine_code, m.serial_number, m.model,
                       COALESCE(ml.location_label, '') AS location,
                       o.company_name,
                       m.operational_status, m.connectivity_status
                FROM machines m
                LEFT JOIN machine_leases ml ON m.id = ml.machine_id AND ml.lease_status = 'Active'
                LEFT JOIN organizations o ON m.organization_id = o.id
                WHERE (m.is_deleted IS NOT TRUE)
                  AND m.organization_id = %s
                  AND (
                    m.machine_code ILIKE %s
                    OR m.serial_number ILIKE %s
                    OR m.model ILIKE %s
                    OR COALESCE(ml.location_label, '') ILIKE %s
                  )
                ORDER BY m.created_at DESC
                LIMIT 8;
            """, (user_org_id, search_pattern, search_pattern, search_pattern, search_pattern))
            for r in cur.fetchall():
                machines.append(SearchResultItemMachine(
                    id=str(r[0]),
                    machine_code=r[1] or "",
                    serial_number=r[2] or "",
                    model=r[3] or "",
                    location=r[4] or "",
                    company_name=r[5] or "",
                    status=r[6] or "Idle",
                    connectivity_status=r[7] or "Offline",
                    temp=None
                ))

    if machines:
        try:
            with get_telemetry_cursor() as tel_cur:
                _enrich_search_machines(tel_cur, machines)
        except (HTTPException, psycopg2.Error, OSError) as exc:
            logger.warning("Telemetry unavailable during search enrichment: %s", exc)

    return SearchResponse(
        clients=clients,
        machines=machines,
        sites=[],
        users=[]
    )
