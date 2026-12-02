import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ONLINE_WINDOW_SECONDS = 300
STALE_THRESHOLD_SECONDS = 1800

_SCHEMA_CACHE_TTL_SECONDS = 60.0
_schema_cache_lock = threading.Lock()
_schema_cache: Dict[Tuple[str, str, Any], Tuple[float, Any]] = {}

_TZ_NAME_RE = re.compile(r"^[A-Za-z0-9_+/\-]{1,64}$")

_PLC_FAULT_FIELDS: Tuple[Tuple[str, str], ...] = (
    ("alarm_emg_on", "Emergency Stop Triggered"),
    ("ip_emg_switch_trip", "Emergency Switch Tripped"),
    ("alarm_overheat", "Overheat Alarm"),
    ("alarm_main_trip", "Main Motor Trip"),
    ("ip_gear_motor_trip", "Gear Motor Trip"),
    ("alarm_blower_trip", "Blower Trip"),
    ("ip_blower_motor_trip", "Blower Motor Trip"),
    ("alarm_door_open", "Door Open"),
)

_PLC_HALT_TRIP_KEYS = {
    "alarm_emg_on",
    "ip_emg_switch_trip",
    "alarm_overheat",
    "alarm_main_trip",
    "ip_gear_motor_trip",
    "alarm_blower_trip",
    "ip_blower_motor_trip",
}


def build_telemetry_scope(
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    client_org_id: Optional[str],
    with_org_join: bool = False,
) -> Tuple[str, str, tuple, bool]:
    """Return SQL JOIN/WHERE fragments and params scoped to the caller's role."""
    if user_role == "OPERATOR":
        if not client_org_id or not user_id:
            return "", "", (), False
        org_join = (
            """
            JOIN organizations o
              ON m.organization_id = o.id
             AND (o.is_deleted IS NOT TRUE)
             AND COALESCE(o.is_active, TRUE) IS TRUE
             AND LOWER(COALESCE(o.status, 'active')) NOT IN ('inactive', 'archived')
            """
            if with_org_join
            else ""
        )
        scope_joins = f"""
            {org_join}
            JOIN machine_assign_to_operators mato
              ON m.id = mato.machine_id
             AND mato.organization_id = m.organization_id
             AND mato.operator_id = %s
             AND mato.status = 'Active'
        """
        scope_where = """(m.is_deleted IS NOT TRUE) AND m.organization_id = %s
            AND EXISTS (
                SELECT 1 FROM machine_leases ml
                WHERE ml.machine_id = m.id
                  AND ml.organization_id = m.organization_id
                  AND ml.lease_status = 'Active'
            )"""
        return scope_joins, scope_where, (user_id, client_org_id), True

    org_join = "LEFT JOIN organizations o ON m.organization_id = o.id" if with_org_join else ""
    if user_role != "OEM_MANAGER" and bool(client_org_id):
        return org_join, "(m.is_deleted IS NOT TRUE) AND m.organization_id = %s", (client_org_id,), True

    if user_role == "OEM_MANAGER":
        return org_join, "(m.is_deleted IS NOT TRUE)", (), True

    return "", "", (), False


def _is_real_pg_cursor(cur) -> bool:
    conn = getattr(cur, "connection", None)
    return (
        conn is not None
        and type(cur).__module__.startswith("psycopg2.")
        and bool(getattr(conn, "dsn", None))
    )


def _cached_schema_lookup(cur, kind: str, key: Any, loader):
    if not _is_real_pg_cursor(cur):
        return loader()
    dsn = getattr(cur.connection, "dsn", "")
    cache_key = (dsn, kind, key)
    now = time.monotonic()
    with _schema_cache_lock:
        entry = _schema_cache.get(cache_key)
        if entry is not None and (now - entry[0]) < _SCHEMA_CACHE_TTL_SECONDS:
            return entry[1]
    value = loader()
    with _schema_cache_lock:
        _schema_cache[cache_key] = (time.monotonic(), value)
    return value


def _table_exists(cur, qualified_name: str) -> bool:
    def _load() -> bool:
        cur.execute("SELECT to_regclass(%s);", (qualified_name,))
        row = cur.fetchone()
        return bool(row and row[0])

    return _cached_schema_lookup(cur, "table", qualified_name, _load)


def _column_exists(cur, table_name: str, column_name: str) -> bool:
    def _load() -> bool:
        cur.execute(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s AND column_name = %s;
            """,
            (table_name, column_name),
        )
        return bool(cur.fetchone())

    return _cached_schema_lookup(cur, "column", (table_name, column_name), _load)


def _safe_tz_name(tz_name: Optional[str]) -> str:
    if not tz_name or not isinstance(tz_name, str):
        return "UTC"
    cleaned = tz_name.strip()
    if not cleaned or not _TZ_NAME_RE.match(cleaned):
        return "UTC"
    try:
        ZoneInfo(cleaned)
        return cleaned
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


def _get_zoneinfo(tz_name: str):
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _ensure_utc(dt: Any) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        text = dt.strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_last_updated(dt: Optional[datetime], tz_name: str) -> Optional[str]:
    utc_dt = _ensure_utc(dt)
    if utc_dt is None:
        return None
    zone = _get_zoneinfo(tz_name)
    local_dt = utc_dt.astimezone(zone)
    tz_label = local_dt.tzname() or "UTC"
    return f"Updated: {local_dt.strftime('%d %b %Y, %I:%M %p')} ({tz_label})"


def has_live_telemetry_tables(cur) -> Tuple[bool, bool, bool]:
    def _load() -> Tuple[bool, bool, bool]:
        cur.execute(
            "SELECT to_regclass('public.plc_telemetry'), to_regclass('public.energy_telemetry'), to_regclass('public.device_health');"
        )
        row = cur.fetchone()
        if not row or len(row) < 3:
            return False, False, False
        return bool(row[0]), bool(row[1]), bool(row[2])

    return _cached_schema_lookup(cur, "live_telemetry_tables", "all", _load)


def fetch_scoped_machines(
    app_cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    client_org_id: Optional[str],
) -> List[Dict[str, Any]]:
    """Return minimal machine descriptors authorized for the caller."""
    scope_joins, scope_where, scope_params, valid = build_telemetry_scope(
        user_role=user_role,
        user_id=user_id,
        client_org_id=client_org_id,
        with_org_join=True,
    )
    if not valid:
        return []

    has_org_tz = _column_exists(app_cur, "organizations", "timezone")
    tz_expr = "o.timezone" if has_org_tz else "NULL::text"

    app_cur.execute(
        f"""
        SELECT
            m.id::text,
            m.machine_code,
            m.serial_number,
            m.organization_id::text,
            COALESCE(o.company_name, 'PowerTech Fleet') AS company_name,
            {tz_expr} AS org_timezone,
            COALESCE(m.connectivity_status, 'Offline') AS connectivity_status,
            COALESCE(m.operational_status, 'Idle') AS operational_status
        FROM machines m
        {scope_joins}
        WHERE {scope_where}
        ORDER BY m.machine_code ASC;
        """,
        scope_params,
    )
    return [
        {
            "id": r[0],
            "machine_code": r[1] or "",
            "serial_number": r[2] or "",
            "organization_id": r[3],
            "company_name": r[4],
            "org_timezone": r[5],
            "connectivity_status": r[6],
            "operational_status": r[7],
        }
        for r in app_cur.fetchall()
    ]


def _collect_machine_keys(machines: Sequence[Dict[str, Any]]) -> Tuple[List[str], Dict[str, List[str]]]:
    identifiers: List[str] = []
    seen = set()
    candidates_by_id: Dict[str, List[str]] = {}

    for m in machines:
        mid = str(m.get("id") or "")
        keys: List[str] = []
        for raw in (m.get("machine_code"), m.get("serial_number")):
            if raw and str(raw).strip():
                norm = str(raw).strip().upper()
                if norm not in keys:
                    keys.append(norm)
                if norm not in seen:
                    seen.add(norm)
                    identifiers.append(norm)
        if mid:
            candidates_by_id[mid] = keys
    return identifiers, candidates_by_id


def _sortable_tie_id(raw_id: Any) -> Tuple[int, int, str]:
    if raw_id is None:
        return (0, 0, "")
    if isinstance(raw_id, int):
        return (1, raw_id, "")
    raw_str = str(raw_id).strip()
    try:
        return (1, int(raw_str), raw_str)
    except ValueError:
        return (0, 0, raw_str)


def _pick_row_for_machine(rows_by_key: Dict[str, Dict[str, Any]], keys: Sequence[str]) -> Optional[Dict[str, Any]]:
    best_row: Optional[Dict[str, Any]] = None
    best_rank: Optional[Tuple[datetime, Tuple[int, int, str]]] = None
    epoch_min = datetime.min.replace(tzinfo=timezone.utc)
    for key in keys:
        row = rows_by_key.get(key)
        if not row:
            continue
        ts = _ensure_utc(row.get("ts_utc")) or epoch_min
        raw_id = row.get("source_id") if row.get("source_id") is not None else row.get("id")
        rank = (ts, _sortable_tie_id(raw_id))
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_row = row
    return best_row


def _fetch_site_timezones(tel_cur, site_ids: Sequence[str]) -> Dict[str, str]:
    clean_sites = sorted({s.strip().upper() for s in site_ids if s and s.strip()})
    if not clean_sites:
        return {}
    if not (
        _table_exists(tel_cur, "public.organizations")
        and _column_exists(tel_cur, "organizations", "timezone")
    ):
        return {}
    has_is_deleted = _column_exists(tel_cur, "organizations", "is_deleted")
    deleted_filter = " AND (is_deleted IS NOT TRUE)" if has_is_deleted else ""
    tel_cur.execute(
        f"""
        SELECT UPPER(client_code), timezone
        FROM public.organizations
        WHERE UPPER(client_code) = ANY(%s)
          {deleted_filter}
          AND timezone IS NOT NULL;
        """,
        (clean_sites,),
    )
    return {r[0]: _safe_tz_name(r[1]) for r in tel_cur.fetchall() if r[0] and r[1]}


def _decode_json_rows(raw: Any) -> List[Dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, str):
        raw = json.loads(raw)
    return list(raw) if isinstance(raw, list) else []


def _fetch_snapshot_rows_single_cte(
    tel_cur,
    identifiers: List[str],
    include_org_tz: bool,
    org_has_is_deleted: bool = True,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, str]]:
    deleted_filter = " AND (o.is_deleted IS NOT TRUE)" if org_has_is_deleted else ""
    site_tz_cte = (
        f"""
        , site_tz AS (
            SELECT DISTINCT UPPER(o.client_code) AS site_key, o.timezone
            FROM public.organizations o
            WHERE UPPER(o.client_code) IN (
                SELECT UPPER(site_id) FROM latest_plc WHERE site_id IS NOT NULL
                UNION
                SELECT UPPER(site_id) FROM latest_energy WHERE site_id IS NOT NULL
                UNION
                SELECT UPPER(site_id) FROM latest_health WHERE site_id IS NOT NULL
            )
              {deleted_filter}
              AND o.timezone IS NOT NULL
        )
        """
        if include_org_tz
        else ""
    )
    site_tz_select = (
        "COALESCE((SELECT json_agg(row_to_json(site_tz)) FROM site_tz), '[]'::json)"
        if include_org_tz
        else "'[]'::json"
    )
    tel_cur.execute(
        f"""
        WITH latest_plc AS (
            SELECT DISTINCT ON (UPPER(machine_id))
                UPPER(machine_id) AS machine_key,
                source_id,
                ts_utc,
                site_id,
                tank_inside_temp_c,
                tank_outside_temp_c,
                ip_humidity_sensor,
                alarm_door_open,
                gear_fwd,
                gear_rev,
                blower_on,
                heater_bank_on,
                auto_manual_status,
                alarm_main_trip,
                alarm_blower_trip,
                alarm_overheat,
                alarm_emg_on,
                ip_gear_motor_trip,
                ip_blower_motor_trip,
                ip_emg_switch_trip
            FROM public.plc_telemetry
            WHERE UPPER(machine_id) = ANY(%s)
            ORDER BY UPPER(machine_id), ts_utc DESC NULLS LAST, source_id DESC NULLS LAST
        ),
        latest_energy AS (
            SELECT DISTINCT ON (UPPER(machine_id))
                UPPER(machine_id) AS machine_key,
                source_id,
                ts_utc,
                site_id,
                kwh_today,
                kwh_pos_tot,
                w_dmd_peak,
                w_sys
            FROM public.energy_telemetry
            WHERE UPPER(machine_id) = ANY(%s)
            ORDER BY UPPER(machine_id), ts_utc DESC NULLS LAST, source_id DESC NULLS LAST
        ),
        latest_health AS (
            SELECT DISTINCT ON (UPPER(machine_id))
                UPPER(machine_id) AS machine_key,
                id,
                ts_utc,
                received_at,
                site_id,
                status,
                cpu_temp_c
            FROM public.device_health
            WHERE UPPER(machine_id) = ANY(%s)
            ORDER BY UPPER(machine_id), ts_utc DESC NULLS LAST, id DESC NULLS LAST
        )
        {site_tz_cte}
        SELECT
            COALESCE((SELECT json_agg(row_to_json(latest_plc)) FROM latest_plc), '[]'::json),
            COALESCE((SELECT json_agg(row_to_json(latest_energy)) FROM latest_energy), '[]'::json),
            COALESCE((SELECT json_agg(row_to_json(latest_health)) FROM latest_health), '[]'::json),
            {site_tz_select};
        """,
        (identifiers, identifiers, identifiers),
    )
    row = tel_cur.fetchone() or ([], [], [], [])
    plc_by_key = {
        rec["machine_key"]: rec
        for rec in _decode_json_rows(row[0])
        if rec.get("machine_key")
    }
    energy_by_key = {
        rec["machine_key"]: rec
        for rec in _decode_json_rows(row[1])
        if rec.get("machine_key")
    }
    health_by_key = {
        rec["machine_key"]: rec
        for rec in _decode_json_rows(row[2])
        if rec.get("machine_key")
    }
    site_tz_map = {
        rec["site_key"]: _safe_tz_name(rec["timezone"])
        for rec in _decode_json_rows(row[3])
        if rec.get("site_key") and rec.get("timezone")
    }
    return plc_by_key, energy_by_key, health_by_key, site_tz_map


def fetch_machine_telemetry_snapshot(
    tel_cur,
    machines: Sequence[Dict[str, Any]],
    *,
    now_utc: Optional[datetime] = None,
    tables: Optional[Tuple[bool, bool, bool]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """Batch-fetch latest PLC, energy, and gateway health telemetry for the given machines."""
    has_plc, has_energy, has_health = tables if tables is not None else has_live_telemetry_tables(tel_cur)
    if not (has_plc or has_energy or has_health) or not machines:
        return {}, False

    identifiers, candidates_by_id = _collect_machine_keys(machines)
    if not identifiers:
        return {}, False

    plc_by_key: Dict[str, Dict[str, Any]] = {}
    energy_by_key: Dict[str, Dict[str, Any]] = {}
    health_by_key: Dict[str, Dict[str, Any]] = {}
    site_tz_map: Dict[str, str]

    if _is_real_pg_cursor(tel_cur) and has_plc and has_energy and has_health:
        include_org_tz = (
            _table_exists(tel_cur, "public.organizations")
            and _column_exists(tel_cur, "organizations", "timezone")
        )
        org_has_is_deleted = (
            _column_exists(tel_cur, "organizations", "is_deleted")
            if include_org_tz
            else False
        )
        plc_by_key, energy_by_key, health_by_key, site_tz_map = _fetch_snapshot_rows_single_cte(
            tel_cur,
            identifiers,
            include_org_tz,
            org_has_is_deleted,
        )
    else:
        is_real_pg = _is_real_pg_cursor(tel_cur)
        plc_source_col = "source_id,\n                    " if is_real_pg else ""
        energy_source_col = "source_id,\n                    " if is_real_pg else ""
        health_id_col = "id,\n                    " if is_real_pg else ""
        nulls_last = " NULLS LAST" if is_real_pg else ""

        if has_plc:
            tel_cur.execute(
                f"""
                SELECT DISTINCT ON (UPPER(machine_id))
                    UPPER(machine_id) AS machine_key,
                    {plc_source_col}ts_utc,
                    site_id,
                    tank_inside_temp_c,
                    tank_outside_temp_c,
                    ip_humidity_sensor,
                    alarm_door_open,
                    gear_fwd,
                    gear_rev,
                    blower_on,
                    heater_bank_on,
                    auto_manual_status,
                    alarm_main_trip,
                    alarm_blower_trip,
                    alarm_overheat,
                    alarm_emg_on,
                    ip_gear_motor_trip,
                    ip_blower_motor_trip,
                    ip_emg_switch_trip
                FROM public.plc_telemetry
                WHERE UPPER(machine_id) = ANY(%s)
                ORDER BY UPPER(machine_id), ts_utc DESC{nulls_last}, source_id DESC{nulls_last};
                """,
                (identifiers,),
            )
            cols = [d[0] for d in tel_cur.description]
            for row in tel_cur.fetchall():
                rec = dict(zip(cols, row))
                plc_by_key[rec["machine_key"]] = rec

        if has_energy:
            tel_cur.execute(
                f"""
                SELECT DISTINCT ON (UPPER(machine_id))
                    UPPER(machine_id) AS machine_key,
                    {energy_source_col}ts_utc,
                    site_id,
                    kwh_today,
                    kwh_pos_tot,
                    w_dmd_peak,
                    w_sys
                FROM public.energy_telemetry
                WHERE UPPER(machine_id) = ANY(%s)
                ORDER BY UPPER(machine_id), ts_utc DESC{nulls_last}, source_id DESC{nulls_last};
                """,
                (identifiers,),
            )
            cols = [d[0] for d in tel_cur.description]
            for row in tel_cur.fetchall():
                rec = dict(zip(cols, row))
                energy_by_key[rec["machine_key"]] = rec

        if has_health:
            tel_cur.execute(
                f"""
                SELECT DISTINCT ON (UPPER(machine_id))
                    UPPER(machine_id) AS machine_key,
                    {health_id_col}ts_utc,
                    received_at,
                    site_id,
                    status,
                    cpu_temp_c
                FROM public.device_health
                WHERE UPPER(machine_id) = ANY(%s)
                ORDER BY UPPER(machine_id), ts_utc DESC{nulls_last}, id DESC{nulls_last};
                """,
                (identifiers,),
            )
            cols = [d[0] for d in tel_cur.description]
            for row in tel_cur.fetchall():
                rec = dict(zip(cols, row))
                health_by_key[rec["machine_key"]] = rec

        site_ids_needed = [
            rec.get("site_id")
            for mapping in (plc_by_key, energy_by_key, health_by_key)
            for rec in mapping.values()
            if rec.get("site_id")
        ]
        site_tz_map = _fetch_site_timezones(tel_cur, site_ids_needed)

    ref_now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    snapshots: Dict[str, Dict[str, Any]] = {}

    for m in machines:
        mid = str(m.get("id") or "")
        keys = candidates_by_id.get(mid, [])
        plc = _pick_row_for_machine(plc_by_key, keys)
        energy = _pick_row_for_machine(energy_by_key, keys)
        health = _pick_row_for_machine(health_by_key, keys)

        timestamps = [
            ts
            for ts in (
                _ensure_utc(plc.get("ts_utc")) if plc else None,
                _ensure_utc(energy.get("ts_utc")) if energy else None,
                _ensure_utc(health.get("ts_utc")) if health else None,
            )
            if ts is not None
        ]
        latest_ts = max(timestamps) if timestamps else None
        has_any_telemetry = latest_ts is not None

        raw_org_tz = m.get("org_timezone")
        site_id = (
            (energy or {}).get("site_id")
            or (plc or {}).get("site_id")
            or (health or {}).get("site_id")
        )
        effective_tz = _safe_tz_name(
            raw_org_tz or (site_tz_map.get(str(site_id).strip().upper()) if site_id else None)
        )

        if latest_ts is not None:
            age_seconds = max((ref_now - latest_ts).total_seconds(), 0.0)
            if age_seconds <= ONLINE_WINDOW_SECONDS:
                connectivity = "Online"
            elif age_seconds <= STALE_THRESHOLD_SECONDS:
                connectivity = "Stale"
            else:
                connectivity = "Offline"
        else:
            connectivity = "Offline"

        plc_ts = _ensure_utc(plc.get("ts_utc")) if plc else None
        plc_is_fresh = (
            plc_ts is not None
            and max((ref_now - plc_ts).total_seconds(), 0.0) <= STALE_THRESHOLD_SECONDS
        )
        plc_current = plc if plc_is_fresh else None

        fault_labels: List[str] = []
        open_faults: Optional[int] = None
        has_halt_trip = False

        if plc_current is not None:
            has_any_fault_bit = any(plc_current.get(f) is not None for f, _ in _PLC_FAULT_FIELDS)
            if has_any_fault_bit:
                fault_count = 0
                for field_name, label in _PLC_FAULT_FIELDS:
                    if plc_current.get(field_name) == 1:
                        fault_count += 1
                        if label not in fault_labels:
                            fault_labels.append(label)
                        if field_name in _PLC_HALT_TRIP_KEYS:
                            has_halt_trip = True
                open_faults = fault_count

        static_op = m.get("operational_status") or "Idle"
        if str(static_op).lower() == "maintenance":
            operational = "Maintenance"
        elif plc_current is not None:
            if has_halt_trip:
                operational = "Halted"
            elif any(
                plc_current.get(k) == 1
                for k in ("gear_fwd", "gear_rev", "blower_on", "heater_bank_on")
            ):
                operational = "Running"
            else:
                operational = "Idle"
        else:
            operational = static_op

        inside_temp = (
            float(plc_current["tank_inside_temp_c"])
            if plc_current and plc_current.get("tank_inside_temp_c") is not None
            else None
        )
        outside_temp = (
            float(plc_current["tank_outside_temp_c"])
            if plc_current and plc_current.get("tank_outside_temp_c") is not None
            else None
        )
        humidity = (
            float(plc_current["ip_humidity_sensor"])
            if plc_current and plc_current.get("ip_humidity_sensor") is not None
            else None
        )
        door_status = (
            ("Open" if plc_current["alarm_door_open"] == 1 else "Closed")
            if plc_current and plc_current.get("alarm_door_open") is not None
            else None
        )
        motor_on = (
            bool(plc_current.get("gear_fwd") or plc_current.get("gear_rev"))
            if plc_current and (plc_current.get("gear_fwd") is not None or plc_current.get("gear_rev") is not None)
            else None
        )
        blower_on = (
            bool(plc_current["blower_on"])
            if plc_current and plc_current.get("blower_on") is not None
            else None
        )
        heater_on = (
            bool(plc_current["heater_bank_on"])
            if plc_current and plc_current.get("heater_bank_on") is not None
            else None
        )

        auto_mode: Optional[bool] = None
        manual_mode: Optional[bool] = None
        if plc_current and plc_current.get("auto_manual_status") is not None:
            is_auto = plc_current["auto_manual_status"] == 1
            auto_mode = is_auto
            manual_mode = not is_auto

        health_ts = _ensure_utc(health.get("ts_utc")) if health else None
        health_is_fresh = (
            health_ts is not None
            and max((ref_now - health_ts).total_seconds(), 0.0) <= STALE_THRESHOLD_SECONDS
        )
        health_current = health if health_is_fresh else None

        system_healthy: Optional[bool] = None
        if open_faults is not None:
            health_ok = True
            if health_current and health_current.get("status"):
                health_ok = str(health_current["status"]).strip().lower() == "healthy"
            system_healthy = open_faults == 0 and health_ok
        elif health_current and health_current.get("status"):
            system_healthy = str(health_current["status"]).strip().lower() == "healthy"

        energy_today: Optional[float] = None
        energy_today_raw: Optional[float] = None
        peak_demand_kw: Optional[float] = None
        if energy is not None:
            zone = _get_zoneinfo(effective_tz)
            energy_ts = _ensure_utc(energy.get("ts_utc"))
            is_energy_today = (
                energy_ts is not None
                and energy_ts.astimezone(zone).date() == ref_now.astimezone(zone).date()
            )
            if is_energy_today and energy.get("kwh_today") is not None:
                energy_today_raw = float(energy["kwh_today"])
                energy_today = round(energy_today_raw, 2)
            if is_energy_today and energy.get("w_dmd_peak") is not None:
                peak_demand_kw = round(float(energy["w_dmd_peak"]) / 1000.0, 2)

        telemetry_payload: Optional[Dict[str, Any]] = None
        if has_any_telemetry:
            telemetry_payload = {
                "inside_temp": inside_temp,
                "outside_temp": outside_temp,
                "humidity": humidity,
                "door_status": door_status,
                "open_faults": open_faults,
                "motor_on": motor_on,
                "auto_mode": auto_mode,
                "manual_mode": manual_mode,
                "blower_on": blower_on,
                "heater_on": heater_on,
                "system_healthy": system_healthy,
                "energy_used_today": energy_today,
                "peak_demand": peak_demand_kw,
                "operating_hours": None,
                "output_produced_kg": None,
                "waste_intake_kg": None,
                "energy_consumed_kwh": energy_today,
                "running_time_str": None,
                "compost_produced_kg": None,
                "last_updated_label": _format_last_updated(latest_ts, effective_tz),
            }

        attention: Optional[Dict[str, str]] = None
        if connectivity == "Offline":
            attention = {
                "id": mid,
                "machine_code": m.get("machine_code") or "",
                "client": m.get("company_name") or "PowerTech Fleet",
                "issue": "Machine Offline — No Telemetry Ping",
                "status": "Offline",
                "variant": "offline",
            }
        elif open_faults and open_faults > 0:
            attention = {
                "id": mid,
                "machine_code": m.get("machine_code") or "",
                "client": m.get("company_name") or "PowerTech Fleet",
                "issue": " · ".join(fault_labels[:2]),
                "status": "Halted" if operational == "Halted" else "Fault",
                "variant": "danger",
            }
        elif connectivity == "Stale":
            attention = {
                "id": mid,
                "machine_code": m.get("machine_code") or "",
                "client": m.get("company_name") or "PowerTech Fleet",
                "issue": "Stale Telemetry — Data Delayed",
                "status": "Stale",
                "variant": "warning",
            }

        snapshots[mid] = {
            "has_telemetry": has_any_telemetry,
            "connectivity_status": connectivity,
            "operational_status": operational,
            "telemetry": telemetry_payload,
            "energy_today_raw": energy_today_raw,
            "effective_timezone": effective_tz,
            "open_faults": open_faults or 0,
            "attention": attention,
        }

    return snapshots, True


def enrich_machine_records(
    tel_cur,
    machine_dicts: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Attach live telemetry, connectivity, and operational status to machine dicts."""
    if not machine_dicts:
        return machine_dicts

    descriptors = [
        {
            "id": str(d.get("id") or ""),
            "machine_code": d.get("machine_code") or "",
            "serial_number": d.get("serial_number") or "",
            "company_name": d.get("company_name") or "PowerTech Fleet",
            "org_timezone": d.pop("org_timezone", None),
            "connectivity_status": d.get("connectivity_status") or "Offline",
            "operational_status": d.get("operational_status") or "Idle",
        }
        for d in machine_dicts
    ]
    snapshots, active = fetch_machine_telemetry_snapshot(tel_cur, descriptors)
    if not active:
        return machine_dicts

    for d in machine_dicts:
        snap = snapshots.get(str(d.get("id") or ""))
        if not snap:
            continue
        d["connectivity_status"] = snap["connectivity_status"]
        d["operational_status"] = snap["operational_status"]
        d["telemetry"] = snap["telemetry"]
    return machine_dicts


def build_live_dashboard_overlays(
    scoped_machines: Sequence[Dict[str, Any]],
    snapshots: Dict[str, Dict[str, Any]],
) -> Tuple[int, int, List[Dict[str, str]], int, int]:
    """Compute live online/offline counts, attention items, and active PLC fault alert totals."""
    online_count = 0
    offline_count = 0
    attention_items: List[Dict[str, str]] = []
    fault_machine_count = 0
    fault_org_ids = set()

    for m in scoped_machines:
        mid = str(m.get("id") or "")
        snap = snapshots.get(mid)
        conn_status = (snap or {}).get("connectivity_status") or m.get("connectivity_status") or "Offline"
        if str(conn_status).lower() == "online":
            online_count += 1
        else:
            offline_count += 1

        if snap and snap.get("open_faults", 0) > 0:
            fault_machine_count += 1
            if m.get("organization_id"):
                fault_org_ids.add(str(m["organization_id"]))

        if snap and snap.get("attention"):
            attention_items.append(snap["attention"])

    severity_rank = {"danger": 0, "warning": 1, "offline": 2}
    attention_items.sort(
        key=lambda item: (severity_rank.get(item.get("variant", "offline"), 3), item.get("machine_code", ""))
    )
    return (
        online_count,
        offline_count,
        attention_items[:5],
        fault_machine_count,
        len(fault_org_ids),
    )


def _fetch_energy_history_14d(
    tel_cur,
    scoped_machines: Sequence[Dict[str, Any]],
    snapshots: Dict[str, Dict[str, Any]],
    *,
    has_energy: Optional[bool] = None,
    now_utc: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    energy_available = has_energy if has_energy is not None else _table_exists(tel_cur, "public.energy_telemetry")
    if not energy_available:
        return []

    ref_now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    scope_triples: List[Tuple[str, str, str]] = []
    seen_pairs = set()
    for m in scoped_machines:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        tz_name = _safe_tz_name((snapshots.get(mid) or {}).get("effective_timezone") or m.get("org_timezone"))
        for raw in (m.get("machine_code"), m.get("serial_number")):
            if raw and str(raw).strip():
                key = str(raw).strip().upper()
                if (mid, key) not in seen_pairs:
                    seen_pairs.add((mid, key))
                    scope_triples.append((mid, key, tz_name))

    if not scope_triples:
        return []

    values_sql = ", ".join(["(%s, %s, %s)"] * len(scope_triples))
    flat_params: List[Any] = []
    for mid, key, tz_name in scope_triples:
        flat_params.extend([mid, key, tz_name])
    flat_params.extend([ref_now, ref_now, ref_now])

    tel_cur.execute(
        f"""
        WITH scope(machine_uuid, machine_key, tz_name) AS (
            VALUES {values_sql}
        ),
        ranked AS (
            SELECT
                s.machine_uuid,
                (t.ts_utc AT TIME ZONE s.tz_name)::date AS local_date,
                t.kwh_today,
                ROW_NUMBER() OVER (
                    PARTITION BY s.machine_uuid, (t.ts_utc AT TIME ZONE s.tz_name)::date
                    ORDER BY t.ts_utc DESC NULLS LAST, t.source_id DESC NULLS LAST
                ) AS rn
            FROM public.energy_telemetry t
            JOIN scope s ON UPPER(t.machine_id) = s.machine_key
            WHERE t.ts_utc >= %s::timestamptz - INTERVAL '16 days'
              AND (t.ts_utc AT TIME ZONE s.tz_name)::date >= (%s::timestamptz AT TIME ZONE s.tz_name)::date - 13
              AND (t.ts_utc AT TIME ZONE s.tz_name)::date <= (%s::timestamptz AT TIME ZONE s.tz_name)::date
        )
        SELECT
            local_date::text AS date_iso,
            TO_CHAR(local_date, 'FMDD Mon') AS display_date,
            TO_CHAR(local_date, 'FMDD Mon YYYY') AS full_date,
            SUM(kwh_today) AS total_kwh
        FROM ranked
        WHERE rn = 1
          AND kwh_today IS NOT NULL
        GROUP BY local_date
        ORDER BY local_date ASC;
        """,
        tuple(flat_params),
    )
    return [
        {
            "date": r[0],
            "displayDate": r[1],
            "fullDate": r[2],
            "kwh": round(float(r[3]), 2),
        }
        for r in tel_cur.fetchall()
    ]


def _fetch_legacy_daily_telemetry(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    client_org_id: Optional[str],
) -> Tuple[bool, Optional[float], Optional[float], Optional[float], list[dict[str, Any]]]:
    telemetry_connected = False
    energy_today: Optional[float] = None
    waste_today: Optional[float] = None
    compost_today: Optional[float] = None
    energy_history: list[dict[str, Any]] = []

    cur.execute("SELECT to_regclass('public.machine_telemetry_daily');")
    row = cur.fetchone()
    if not (row and row[0]):
        return telemetry_connected, energy_today, waste_today, compost_today, energy_history

    scope_joins, scope_where, scope_params, has_valid_scope = build_telemetry_scope(
        user_role=user_role,
        user_id=user_id,
        client_org_id=client_org_id,
    )
    if not has_valid_scope:
        return telemetry_connected, energy_today, waste_today, compost_today, energy_history

    cur.execute(
        f"""
        SELECT EXISTS (
            SELECT 1
            FROM machine_telemetry_daily t
            JOIN machines m ON t.machine_id = m.id
            {scope_joins}
            WHERE {scope_where}
        );
        """,
        scope_params,
    )
    telemetry_connected = bool((cur.fetchone() or [False])[0])
    if not telemetry_connected:
        return telemetry_connected, energy_today, waste_today, compost_today, energy_history

    cur.execute(
        f"""
        SELECT
            SUM(t.energy_kwh),
            SUM(t.waste_intake_kg),
            SUM(t.compost_produced_kg)
        FROM machine_telemetry_daily t
        JOIN machines m ON t.machine_id = m.id
        {scope_joins}
        WHERE t.date = CURRENT_DATE
          AND {scope_where};
        """,
        scope_params,
    )
    row = cur.fetchone()
    if row:
        energy_today = float(row[0]) if row[0] is not None else None
        waste_today = float(row[1]) if row[1] is not None else None
        compost_today = float(row[2]) if row[2] is not None else None

    cur.execute(
        f"""
        SELECT
            t.date::text,
            TO_CHAR(t.date, 'FMDD Mon') AS display_date,
            TO_CHAR(t.date, 'FMDD Mon YYYY') AS full_date,
            SUM(t.energy_kwh) AS total_kwh
        FROM machine_telemetry_daily t
        JOIN machines m ON t.machine_id = m.id
        {scope_joins}
        WHERE t.date >= CURRENT_DATE - 13
          AND t.date <= CURRENT_DATE
          AND {scope_where}
        GROUP BY t.date
        HAVING SUM(t.energy_kwh) IS NOT NULL
        ORDER BY t.date ASC;
        """,
        scope_params,
    )
    energy_history = [
        {
            "date": r[0],
            "displayDate": r[1],
            "fullDate": r[2],
            "kwh": float(r[3]),
        }
        for r in cur.fetchall()
    ]
    return telemetry_connected, energy_today, waste_today, compost_today, energy_history


def fetch_dashboard_telemetry(
    cur,
    *,
    user_role: Optional[str],
    user_id: Optional[str],
    client_org_id: Optional[str],
    tel_cur=None,
    scoped_machines: Optional[Sequence[Dict[str, Any]]] = None,
    snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
    tables: Optional[Tuple[bool, bool, bool]] = None,
    now_utc: Optional[datetime] = None,
) -> Tuple[bool, Optional[float], Optional[float], Optional[float], list[dict[str, Any]]]:
    """Fetch scoped telemetry totals and 14-day energy history without fabricating missing readings."""
    read_cur = tel_cur if tel_cur is not None else cur
    has_plc, has_energy, has_health = tables if tables is not None else has_live_telemetry_tables(read_cur)

    if not (has_plc or has_energy or has_health):
        return _fetch_legacy_daily_telemetry(
            cur,
            user_role=user_role,
            user_id=user_id,
            client_org_id=client_org_id,
        )

    ref_now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    machines = (
        list(scoped_machines)
        if scoped_machines is not None
        else fetch_scoped_machines(
            cur,
            user_role=user_role,
            user_id=user_id,
            client_org_id=client_org_id,
        )
    )
    if not machines:
        return False, None, None, None, []

    resolved_snaps = snapshots
    if resolved_snaps is None:
        resolved_snaps, _ = fetch_machine_telemetry_snapshot(
            read_cur,
            machines,
            now_utc=ref_now,
            tables=(has_plc, has_energy, has_health),
        )

    telemetry_connected = any(
        bool((resolved_snaps.get(str(m.get("id") or "")) or {}).get("has_telemetry"))
        for m in machines
    )
    if not telemetry_connected:
        return False, None, None, None, []

    today_vals = [
        raw_val
        for m in machines
        for snap in [resolved_snaps.get(str(m.get("id") or ""))]
        if snap and snap.get("telemetry")
        for raw_val in [
            snap["energy_today_raw"]
            if snap.get("energy_today_raw") is not None
            else snap["telemetry"].get("energy_used_today")
        ]
        if raw_val is not None
    ]
    energy_today = round(sum(today_vals), 2) if today_vals else None
    energy_history = _fetch_energy_history_14d(
        read_cur,
        machines,
        resolved_snaps,
        has_energy=has_energy,
        now_utc=ref_now,
    )

    return telemetry_connected, energy_today, None, None, energy_history
