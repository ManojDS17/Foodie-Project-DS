from typing import Any, Optional, Tuple
from .telemetry_service import _table_exists


_OPERATOR_MACHINE_SCOPE_JOIN = """
    JOIN machine_assign_to_operators mato
      ON m.id = mato.machine_id
     AND mato.organization_id = m.organization_id
     AND mato.operator_id = %s
     AND mato.status = 'Active'
    JOIN machine_leases ml
      ON m.id = ml.machine_id
     AND ml.organization_id = m.organization_id
     AND ml.lease_status = 'Active'
"""


def fetch_fleet_machine_counts(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    is_client: bool,
    client_org_id: Optional[str],
) -> Tuple[int, int, int]:
    """Return (total, online, offline) machine counts scoped to the current user."""
    if is_client:
        if user_role == "OPERATOR":
            cur.execute(
                f"""
                SELECT
                    COUNT(*),
                    COUNT(*) FILTER (WHERE LOWER(COALESCE(m.connectivity_status, 'offline')) = 'online')
                FROM machines m
                {_OPERATOR_MACHINE_SCOPE_JOIN}
                WHERE m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s;
                """,
                (user_id, client_org_id),
            )
        else:
            cur.execute(
                """
                SELECT
                    COUNT(*),
                    COUNT(*) FILTER (WHERE LOWER(COALESCE(connectivity_status, 'offline')) = 'online')
                FROM machines
                WHERE is_deleted IS NOT TRUE
                  AND organization_id = %s;
                """,
                (client_org_id,),
            )
    else:
        cur.execute(
            """
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE LOWER(COALESCE(connectivity_status, 'offline')) = 'online')
            FROM machines
            WHERE is_deleted IS NOT TRUE;
            """
        )

    row = cur.fetchone() or (0, 0)
    total_machines = int(row[0] or 0)
    online_machines = int(row[1] or 0)
    offline_machines = max(total_machines - online_machines, 0)
    return total_machines, online_machines, offline_machines


def fetch_open_alerts_summary(
    cur,
    *,
    is_client: bool,
    client_org_id: Optional[str],
) -> Tuple[int, int]:
    """Return active alert count and distinct affected clients count when alerts table exists."""
    if not _table_exists(cur, "public.alerts"):
        return 0, 0

    if is_client:
        cur.execute(
            """
            SELECT COUNT(*) FROM alerts a
            JOIN machines m ON a.machine_id = m.id
            WHERE a.status = 'Active' AND a.is_deleted IS NOT TRUE AND m.organization_id = %s;
            """,
            (client_org_id,),
        )
        open_alerts = int((cur.fetchone() or (0,))[0] or 0)
        return open_alerts, (1 if open_alerts > 0 else 0)

    cur.execute(
        """
        SELECT COUNT(*), COUNT(DISTINCT organization_id)
        FROM alerts
        WHERE status = 'Active' AND is_deleted IS NOT TRUE;
        """
    )
    row = cur.fetchone() or (0, 0)
    return int(row[0] or 0), int(row[1] or 0)


def fetch_attention_machines(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    is_client: bool,
    client_org_id: Optional[str],
) -> list[dict[str, Any]]:
    """Return top offline machines requiring attention within the caller's scope."""
    if is_client:
        if user_role == "OPERATOR":
            cur.execute(
                f"""
                SELECT
                    m.id::text,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    'Machine Offline — No Telemetry Ping' AS issue,
                    'Offline' AS status,
                    'offline' AS variant
                FROM machines m
                {_OPERATOR_MACHINE_SCOPE_JOIN}
                LEFT JOIN organizations o ON m.organization_id = o.id
                WHERE LOWER(COALESCE(m.connectivity_status, 'offline')) = 'offline'
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY m.machine_code ASC
                LIMIT 5;
                """,
                (user_id, client_org_id),
            )
        else:
            cur.execute(
                """
                SELECT
                    m.id::text,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    'Machine Offline — No Telemetry Ping' AS issue,
                    'Offline' AS status,
                    'offline' AS variant
                FROM machines m
                LEFT JOIN organizations o ON m.organization_id = o.id
                WHERE LOWER(COALESCE(m.connectivity_status, 'offline')) = 'offline'
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY m.machine_code ASC
                LIMIT 5;
                """,
                (client_org_id,),
            )
    else:
        cur.execute(
            """
            SELECT
                m.id::text,
                m.machine_code,
                COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                'Machine Offline — No Telemetry Ping' AS issue,
                'Offline' AS status,
                'offline' AS variant
            FROM machines m
            LEFT JOIN organizations o ON m.organization_id = o.id
            WHERE LOWER(COALESCE(m.connectivity_status, 'offline')) = 'offline'
              AND m.is_deleted IS NOT TRUE
            ORDER BY m.machine_code ASC
            LIMIT 5;
            """
        )

    return [
        {
            "id": r[0],
            "machine_code": r[1],
            "client": r[2],
            "issue": r[3],
            "status": r[4],
            "variant": r[5],
        }
        for r in cur.fetchall()
    ]


def fetch_upcoming_maintenance(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    is_client: bool,
    client_org_id: Optional[str],
) -> list[dict[str, Any]]:
    """Return scheduled upcoming maintenance tasks within the caller's scope."""
    if not _table_exists(cur, "public.maintenance_schedules"):
        return []

    if is_client:
        if user_role == "OPERATOR":
            cur.execute(
                f"""
                SELECT
                    m.id::text,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    ms.task_name AS task,
                    TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
                FROM maintenance_schedules ms
                JOIN machines m ON ms.machine_id = m.id
                {_OPERATOR_MACHINE_SCOPE_JOIN}
                LEFT JOIN organizations o ON ms.organization_id = o.id
                WHERE ms.status = 'Scheduled'
                  AND ms.is_deleted IS NOT TRUE
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY ms.scheduled_date ASC
                LIMIT 5;
                """,
                (user_id, client_org_id),
            )
        else:
            cur.execute(
                """
                SELECT
                    m.id::text,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    ms.task_name AS task,
                    TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
                FROM maintenance_schedules ms
                JOIN machines m ON ms.machine_id = m.id
                LEFT JOIN organizations o ON ms.organization_id = o.id
                WHERE ms.status = 'Scheduled'
                  AND ms.is_deleted IS NOT TRUE
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY ms.scheduled_date ASC
                LIMIT 5;
                """,
                (client_org_id,),
            )
    else:
        cur.execute(
            """
            SELECT
                m.id::text,
                m.machine_code,
                COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                ms.task_name AS task,
                TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
            FROM maintenance_schedules ms
            JOIN machines m ON ms.machine_id = m.id
            LEFT JOIN organizations o ON ms.organization_id = o.id
            WHERE ms.status = 'Scheduled'
              AND ms.is_deleted IS NOT TRUE
              AND m.is_deleted IS NOT TRUE
            ORDER BY ms.scheduled_date ASC
            LIMIT 5;
            """
        )

    return [
        {
            "id": r[0],
            "machine_code": r[1],
            "client": r[2],
            "task": r[3],
            "date": r[4],
        }
        for r in cur.fetchall()
    ]


def fetch_client_overview(cur, *, is_client: bool) -> Tuple[int, int, list[dict[str, Any]]]:
    """Return total clients, current-month onboarded count, and top 5 recent clients in one round-trip."""
    if is_client:
        return 1, 0, []

    cur.execute(
        """
        WITH metrics AS (
            SELECT
                COUNT(*) AS total_clients,
                COUNT(*) FILTER (
                    WHERE EXTRACT(MONTH FROM COALESCE(onboarding_date, created_at::DATE)) = EXTRACT(MONTH FROM CURRENT_DATE)
                      AND EXTRACT(YEAR FROM COALESCE(onboarding_date, created_at::DATE)) = EXTRACT(YEAR FROM CURRENT_DATE)
                ) AS clients_this_month
            FROM organizations
            WHERE is_deleted IS NOT TRUE
        ),
        recent AS (
            SELECT
                o.id::text AS id,
                o.client_code,
                o.company_name,
                TO_CHAR(COALESCE(o.onboarding_date, o.created_at::DATE), 'FMDD Mon YYYY') AS onboard_date,
                COUNT(m.id) AS machines_count,
                COALESCE(o.status, 'Active') AS status
            FROM organizations o
            LEFT JOIN machines m ON o.id = m.organization_id AND m.is_deleted IS NOT TRUE
            WHERE o.is_deleted IS NOT TRUE
            GROUP BY o.id, o.client_code, o.company_name, o.onboarding_date, o.created_at, o.status
            ORDER BY COALESCE(o.onboarding_date, o.created_at::DATE) DESC, o.client_code DESC
            LIMIT 5
        )
        SELECT
            (SELECT total_clients FROM metrics),
            (SELECT clients_this_month FROM metrics),
            COALESCE((SELECT json_agg(row_to_json(recent)) FROM recent), '[]'::json);
        """
    )
    row = cur.fetchone() or (0, 0, [])
    recent_raw = row[2] or []
    recent_rows = [
        {
            "id": r["id"],
            "client_code": r["client_code"],
            "company_name": r["company_name"],
            "onboard_date": r["onboard_date"],
            "machines_count": int(r["machines_count"] or 0),
            "status": r["status"],
        }
        for r in recent_raw
    ]
    return int(row[0] or 0), int(row[1] or 0), recent_rows


def fetch_dashboard_primary_summary(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    is_client: bool,
    client_org_id: Optional[str],
) -> Tuple[int, int, list[dict[str, Any]], int, int, list[dict[str, Any]]]:
    """Fetch client overview, open alerts summary, and upcoming maintenance in one SQL round-trip."""
    has_alerts = _table_exists(cur, "public.alerts")
    has_maintenance = _table_exists(cur, "public.maintenance_schedules")

    ctes: list[str] = []
    params: list[Any] = []

    if is_client:
        ctes.append(
            "client_overview AS (SELECT 1 AS total_clients, 0 AS clients_this_month, '[]'::json AS recent_clients)"
        )
    else:
        ctes.append(
            """
            metrics AS (
                SELECT
                    COUNT(*) AS total_clients,
                    COUNT(*) FILTER (
                        WHERE EXTRACT(MONTH FROM COALESCE(onboarding_date, created_at::DATE)) = EXTRACT(MONTH FROM CURRENT_DATE)
                          AND EXTRACT(YEAR FROM COALESCE(onboarding_date, created_at::DATE)) = EXTRACT(YEAR FROM CURRENT_DATE)
                    ) AS clients_this_month
                FROM organizations
                WHERE is_deleted IS NOT TRUE
            ),
            recent AS (
                SELECT
                    o.id::text AS id,
                    o.client_code,
                    o.company_name,
                    TO_CHAR(COALESCE(o.onboarding_date, o.created_at::DATE), 'FMDD Mon YYYY') AS onboard_date,
                    COUNT(m.id) AS machines_count,
                    COALESCE(o.status, 'Active') AS status
                FROM organizations o
                LEFT JOIN machines m ON o.id = m.organization_id AND m.is_deleted IS NOT TRUE
                WHERE o.is_deleted IS NOT TRUE
                GROUP BY o.id, o.client_code, o.company_name, o.onboarding_date, o.created_at, o.status
                ORDER BY COALESCE(o.onboarding_date, o.created_at::DATE) DESC, o.client_code DESC
                LIMIT 5
            ),
            client_overview AS (
                SELECT
                    (SELECT total_clients FROM metrics) AS total_clients,
                    (SELECT clients_this_month FROM metrics) AS clients_this_month,
                    COALESCE((SELECT json_agg(row_to_json(recent)) FROM recent), '[]'::json) AS recent_clients
            )
            """
        )

    if not has_alerts:
        ctes.append("alerts_summary AS (SELECT 0 AS open_alerts, 0 AS alert_clients)")
    elif is_client:
        ctes.append(
            """
            alerts_summary AS (
                SELECT
                    COUNT(*) AS open_alerts,
                    CASE WHEN COUNT(*) > 0 THEN 1 ELSE 0 END AS alert_clients
                FROM alerts a
                JOIN machines m ON a.machine_id = m.id
                WHERE a.status = 'Active' AND a.is_deleted IS NOT TRUE AND m.organization_id = %s
            )
            """
        )
        params.append(client_org_id)
    else:
        ctes.append(
            """
            alerts_summary AS (
                SELECT COUNT(*) AS open_alerts, COUNT(DISTINCT organization_id) AS alert_clients
                FROM alerts
                WHERE status = 'Active' AND is_deleted IS NOT TRUE
            )
            """
        )

    if not has_maintenance:
        ctes.append("maintenance_summary AS (SELECT '[]'::json AS rows)")
    elif is_client and user_role == "OPERATOR":
        ctes.append(
            f"""
            maint_rows AS (
                SELECT
                    m.id::text AS id,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    ms.task_name AS task,
                    TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
                FROM maintenance_schedules ms
                JOIN machines m ON ms.machine_id = m.id
                {_OPERATOR_MACHINE_SCOPE_JOIN}
                LEFT JOIN organizations o ON ms.organization_id = o.id
                WHERE ms.status = 'Scheduled'
                  AND ms.is_deleted IS NOT TRUE
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY ms.scheduled_date ASC
                LIMIT 5
            ),
            maintenance_summary AS (
                SELECT COALESCE((SELECT json_agg(row_to_json(maint_rows)) FROM maint_rows), '[]'::json) AS rows
            )
            """
        )
        params.extend((user_id, client_org_id))
    elif is_client:
        ctes.append(
            """
            maint_rows AS (
                SELECT
                    m.id::text AS id,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    ms.task_name AS task,
                    TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
                FROM maintenance_schedules ms
                JOIN machines m ON ms.machine_id = m.id
                LEFT JOIN organizations o ON ms.organization_id = o.id
                WHERE ms.status = 'Scheduled'
                  AND ms.is_deleted IS NOT TRUE
                  AND m.is_deleted IS NOT TRUE
                  AND m.organization_id = %s
                ORDER BY ms.scheduled_date ASC
                LIMIT 5
            ),
            maintenance_summary AS (
                SELECT COALESCE((SELECT json_agg(row_to_json(maint_rows)) FROM maint_rows), '[]'::json) AS rows
            )
            """
        )
        params.append(client_org_id)
    else:
        ctes.append(
            """
            maint_rows AS (
                SELECT
                    m.id::text AS id,
                    m.machine_code,
                    COALESCE(o.company_name, 'PowerTech Fleet') AS client,
                    ms.task_name AS task,
                    TO_CHAR(ms.scheduled_date, 'FMDD Mon YYYY') AS date
                FROM maintenance_schedules ms
                JOIN machines m ON ms.machine_id = m.id
                LEFT JOIN organizations o ON ms.organization_id = o.id
                WHERE ms.status = 'Scheduled'
                  AND ms.is_deleted IS NOT TRUE
                  AND m.is_deleted IS NOT TRUE
                ORDER BY ms.scheduled_date ASC
                LIMIT 5
            ),
            maintenance_summary AS (
                SELECT COALESCE((SELECT json_agg(row_to_json(maint_rows)) FROM maint_rows), '[]'::json) AS rows
            )
            """
        )

    sql = f"""
        WITH {", ".join(ctes)}
        SELECT
            co.total_clients,
            co.clients_this_month,
            co.recent_clients,
            als.open_alerts,
            als.alert_clients,
            ms.rows
        FROM client_overview co
        CROSS JOIN alerts_summary als
        CROSS JOIN maintenance_summary ms;
    """
    cur.execute(sql, tuple(params))
    row = cur.fetchone() or (0, 0, [], 0, 0, [])
    recent_rows = [
        {
            "id": r["id"],
            "client_code": r["client_code"],
            "company_name": r["company_name"],
            "onboard_date": r["onboard_date"],
            "machines_count": int(r["machines_count"] or 0),
            "status": r["status"],
        }
        for r in (row[2] or [])
    ]
    maintenance_rows = [
        {
            "id": r["id"],
            "machine_code": r["machine_code"],
            "client": r["client"],
            "task": r["task"],
            "date": r["date"],
        }
        for r in (row[5] or [])
    ]
    return (
        int(row[0] or 0),
        int(row[1] or 0),
        recent_rows,
        int(row[3] or 0),
        int(row[4] or 0),
        maintenance_rows,
    )

