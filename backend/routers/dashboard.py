from datetime import datetime, timezone
import logging
from typing import List, Optional
import psycopg2
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from ..auth import get_current_user
from ..database import get_db_cursor, get_telemetry_cursor, has_separate_telemetry_db
from ..services.dashboard_queries import (
    fetch_attention_machines,
    fetch_client_overview,
    fetch_fleet_machine_counts,
    fetch_open_alerts_summary,
    fetch_upcoming_maintenance,
)
from ..services.telemetry_service import (
    build_live_dashboard_overlays,
    fetch_dashboard_telemetry,
    fetch_machine_telemetry_snapshot,
    fetch_scoped_machines,
    has_live_telemetry_tables,
)

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"], dependencies=[Depends(get_current_user)])
logger = logging.getLogger(__name__)


class EnergyHistoryPoint(BaseModel):
    date: str
    displayDate: str
    fullDate: str
    kwh: float


class AttentionMachine(BaseModel):
    id: str
    machine_code: str
    client: str
    issue: str
    status: str
    variant: str


class UpcomingMaintenance(BaseModel):
    id: str
    machine_code: str
    client: str
    task: str
    date: str


class RecentClient(BaseModel):
    id: str
    client_code: str
    company_name: str
    onboard_date: str
    machines_count: int
    status: str


class DashboardStatsResponse(BaseModel):
    total_clients: int
    clients_onboarded_this_month: int
    total_machines: int
    online_machines: int
    offline_machines: int
    telemetry_connected: bool = False
    energy_consumed_today_kwh: Optional[float] = None
    waste_intake_today_kg: Optional[float] = None
    compost_produced_today_kg: Optional[float] = None
    open_alerts_count: int
    alert_clients_count: int
    energy_history_14d: List[EnergyHistoryPoint]
    attention_machines: List[AttentionMachine]
    upcoming_maintenance: List[UpcomingMaintenance]
    recent_clients: List[RecentClient]


def _fetch_fallback_dashboard_bundle(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    is_client: bool,
    client_org_id: Optional[str],
):
    total_machines, online_machines, offline_machines = fetch_fleet_machine_counts(
        cur,
        user_role=user_role,
        user_id=user_id,
        is_client=is_client,
        client_org_id=client_org_id,
    )
    attention_rows = fetch_attention_machines(
        cur,
        user_role=user_role,
        user_id=user_id,
        is_client=is_client,
        client_org_id=client_org_id,
    )
    tel_tuple = fetch_dashboard_telemetry(
        cur,
        user_role=user_role,
        user_id=user_id,
        client_org_id=client_org_id,
        tables=(False, False, False),
    )
    return total_machines, online_machines, offline_machines, attention_rows, tel_tuple


@router.get("/stats", response_model=DashboardStatsResponse)
def get_dashboard_stats(current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    user_id = current_user.get("id")
    is_client = user_role != "OEM_MANAGER"
    client_org_id = current_user.get("organization_id") if is_client else None

    if has_separate_telemetry_db():
        tables = (False, False, False)
        telemetry_unavailable = False
        try:
            with get_telemetry_cursor() as tel_cur:
                tables = has_live_telemetry_tables(tel_cur)
        except (HTTPException, psycopg2.Error, OSError) as exc:
            logger.warning("Telemetry DB unavailable during dashboard probe: %s", exc)
            telemetry_unavailable = True

        use_live_tables = any(tables) and not telemetry_unavailable

        with get_db_cursor() as cur:
            total_clients, clients_this_month, recent_client_rows = fetch_client_overview(
                cur, is_client=is_client
            )
            open_alerts, alert_clients = fetch_open_alerts_summary(
                cur,
                is_client=is_client,
                client_org_id=client_org_id,
            )
            maintenance_rows = fetch_upcoming_maintenance(
                cur,
                user_role=user_role,
                user_id=user_id,
                is_client=is_client,
                client_org_id=client_org_id,
            )
            if use_live_tables:
                scoped_machines = fetch_scoped_machines(
                    cur,
                    user_role=user_role,
                    user_id=user_id,
                    client_org_id=client_org_id,
                )
                fallback_counts = (0, 0, 0)
                fallback_attention = []
            else:
                scoped_machines = []
                fallback_counts = fetch_fleet_machine_counts(
                    cur,
                    user_role=user_role,
                    user_id=user_id,
                    is_client=is_client,
                    client_org_id=client_org_id,
                )
                fallback_attention = fetch_attention_machines(
                    cur,
                    user_role=user_role,
                    user_id=user_id,
                    is_client=is_client,
                    client_org_id=client_org_id,
                )
                (
                    telemetry_connected,
                    energy_today,
                    waste_today,
                    compost_today,
                    energy_history_rows,
                ) = fetch_dashboard_telemetry(
                    cur,
                    user_role=user_role,
                    user_id=user_id,
                    client_org_id=client_org_id,
                    tables=(False, False, False),
                )

        if use_live_tables:
            ref_now = datetime.now(timezone.utc)
            live_fault_alerts = 0
            live_fault_clients = 0
            telemetry_ok = False
            try:
                with get_telemetry_cursor() as tel_cur:
                    snapshots, _ = fetch_machine_telemetry_snapshot(
                        tel_cur,
                        scoped_machines,
                        now_utc=ref_now,
                        tables=tables,
                    )
                    total_machines = len(scoped_machines)
                    (
                        online_machines,
                        offline_machines,
                        attention_rows,
                        live_fault_alerts,
                        live_fault_clients,
                    ) = build_live_dashboard_overlays(scoped_machines, snapshots)
                    (
                        telemetry_connected,
                        energy_today,
                        waste_today,
                        compost_today,
                        energy_history_rows,
                    ) = fetch_dashboard_telemetry(
                        tel_cur,
                        user_role=user_role,
                        user_id=user_id,
                        client_org_id=client_org_id,
                        tel_cur=tel_cur,
                        scoped_machines=scoped_machines,
                        snapshots=snapshots,
                        tables=tables,
                        now_utc=ref_now,
                    )
                telemetry_ok = True
            except (HTTPException, psycopg2.Error, OSError) as exc:
                logger.warning("Telemetry DB unavailable during dashboard telemetry read: %s", exc)
                with get_db_cursor() as cur:
                    (
                        total_machines,
                        online_machines,
                        offline_machines,
                        attention_rows,
                        (
                            telemetry_connected,
                            energy_today,
                            waste_today,
                            compost_today,
                            energy_history_rows,
                        ),
                    ) = _fetch_fallback_dashboard_bundle(
                        cur,
                        user_role=user_role,
                        user_id=user_id,
                        is_client=is_client,
                        client_org_id=client_org_id,
                    )

            if telemetry_ok and open_alerts == 0 and live_fault_alerts > 0:
                open_alerts = live_fault_alerts
                alert_clients = 1 if is_client else live_fault_clients
        else:
            total_machines, online_machines, offline_machines = fallback_counts
            attention_rows = fallback_attention

        return DashboardStatsResponse(
            total_clients=total_clients,
            clients_onboarded_this_month=clients_this_month,
            total_machines=total_machines,
            online_machines=online_machines,
            offline_machines=offline_machines,
            telemetry_connected=telemetry_connected,
            energy_consumed_today_kwh=round(energy_today, 1) if energy_today is not None else None,
            waste_intake_today_kg=round(waste_today, 1) if waste_today is not None else None,
            compost_produced_today_kg=round(compost_today, 1) if compost_today is not None else None,
            open_alerts_count=open_alerts,
            alert_clients_count=alert_clients,
            energy_history_14d=[EnergyHistoryPoint(**pt) for pt in energy_history_rows],
            attention_machines=[AttentionMachine(**item) for item in attention_rows],
            upcoming_maintenance=[UpcomingMaintenance(**item) for item in maintenance_rows],
            recent_clients=[RecentClient(**item) for item in recent_client_rows],
        )

    try:
        with get_db_cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;")
            try:
                total_clients, clients_this_month, recent_client_rows = fetch_client_overview(
                    cur, is_client=is_client
                )
                tables = has_live_telemetry_tables(cur)
                use_live_tables = any(tables)

                scoped_machines = None
                snapshots = None
                ref_now = datetime.now(timezone.utc)
                if use_live_tables:
                    scoped_machines = fetch_scoped_machines(
                        cur,
                        user_role=user_role,
                        user_id=user_id,
                        client_org_id=client_org_id,
                    )
                    snapshots, _ = fetch_machine_telemetry_snapshot(
                        cur,
                        scoped_machines,
                        now_utc=ref_now,
                        tables=tables,
                    )
                    total_machines = len(scoped_machines)
                    (
                        online_machines,
                        offline_machines,
                        attention_rows,
                        fault_alerts,
                        fault_clients,
                    ) = build_live_dashboard_overlays(scoped_machines, snapshots)
                    (
                        telemetry_connected,
                        energy_today,
                        waste_today,
                        compost_today,
                        energy_history_rows,
                    ) = fetch_dashboard_telemetry(
                        cur,
                        user_role=user_role,
                        user_id=user_id,
                        client_org_id=client_org_id,
                        tel_cur=cur,
                        scoped_machines=scoped_machines,
                        snapshots=snapshots,
                        tables=tables,
                        now_utc=ref_now,
                    )
                else:
                    (
                        total_machines,
                        online_machines,
                        offline_machines,
                        attention_rows,
                        (
                            telemetry_connected,
                            energy_today,
                            waste_today,
                            compost_today,
                            energy_history_rows,
                        ),
                    ) = _fetch_fallback_dashboard_bundle(
                        cur,
                        user_role=user_role,
                        user_id=user_id,
                        is_client=is_client,
                        client_org_id=client_org_id,
                    )
                    fault_alerts, fault_clients = 0, 0

                open_alerts, alert_clients = fetch_open_alerts_summary(
                    cur,
                    is_client=is_client,
                    client_org_id=client_org_id,
                )
                if use_live_tables and open_alerts == 0 and fault_alerts > 0:
                    open_alerts = fault_alerts
                    alert_clients = 1 if is_client else fault_clients

                maintenance_rows = fetch_upcoming_maintenance(
                    cur,
                    user_role=user_role,
                    user_id=user_id,
                    is_client=is_client,
                    client_org_id=client_org_id,
                )

                return DashboardStatsResponse(
                    total_clients=total_clients,
                    clients_onboarded_this_month=clients_this_month,
                    total_machines=total_machines,
                    online_machines=online_machines,
                    offline_machines=offline_machines,
                    telemetry_connected=telemetry_connected,
                    energy_consumed_today_kwh=round(energy_today, 1) if energy_today is not None else None,
                    waste_intake_today_kg=round(waste_today, 1) if waste_today is not None else None,
                    compost_produced_today_kg=round(compost_today, 1) if compost_today is not None else None,
                    open_alerts_count=open_alerts,
                    alert_clients_count=alert_clients,
                    energy_history_14d=[EnergyHistoryPoint(**pt) for pt in energy_history_rows],
                    attention_machines=[AttentionMachine(**item) for item in attention_rows],
                    upcoming_maintenance=[UpcomingMaintenance(**item) for item in maintenance_rows],
                    recent_clients=[RecentClient(**item) for item in recent_client_rows],
                )
            finally:
                conn = getattr(cur, "connection", None)
                if conn is not None and not conn.closed:
                    conn.rollback()
    except (HTTPException, psycopg2.Error, OSError) as exc:
        logger.warning("Optional telemetry failed in unified dashboard mode; retrying primary fallback: %s", exc)
        with get_db_cursor() as fallback_cur:
            total_clients, clients_this_month, recent_client_rows = fetch_client_overview(
                fallback_cur, is_client=is_client
            )
            (
                total_machines,
                online_machines,
                offline_machines,
                attention_rows,
                (
                    telemetry_connected,
                    energy_today,
                    waste_today,
                    compost_today,
                    energy_history_rows,
                ),
            ) = _fetch_fallback_dashboard_bundle(
                fallback_cur,
                user_role=user_role,
                user_id=user_id,
                is_client=is_client,
                client_org_id=client_org_id,
            )
            open_alerts, alert_clients = fetch_open_alerts_summary(
                fallback_cur,
                is_client=is_client,
                client_org_id=client_org_id,
            )
            maintenance_rows = fetch_upcoming_maintenance(
                fallback_cur,
                user_role=user_role,
                user_id=user_id,
                is_client=is_client,
                client_org_id=client_org_id,
            )
            return DashboardStatsResponse(
                total_clients=total_clients,
                clients_onboarded_this_month=clients_this_month,
                total_machines=total_machines,
                online_machines=online_machines,
                offline_machines=offline_machines,
                telemetry_connected=telemetry_connected,
                energy_consumed_today_kwh=round(energy_today, 1) if energy_today is not None else None,
                waste_intake_today_kg=round(waste_today, 1) if waste_today is not None else None,
                compost_produced_today_kg=round(compost_today, 1) if compost_today is not None else None,
                open_alerts_count=open_alerts,
                alert_clients_count=alert_clients,
                energy_history_14d=[EnergyHistoryPoint(**pt) for pt in energy_history_rows],
                attention_machines=[AttentionMachine(**item) for item in attention_rows],
                upcoming_maintenance=[UpcomingMaintenance(**item) for item in maintenance_rows],
                recent_clients=[RecentClient(**item) for item in recent_client_rows],
            )
