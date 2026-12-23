"""PostgreSQL data access layer for QueueLess."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any

from werkzeug.security import check_password_hash, generate_password_hash

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - allows unit tests without psycopg installed
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS services (
    id SERIAL PRIMARY KEY,
    code VARCHAR(10) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL,
    prefix VARCHAR(4) NOT NULL,
    avg_service_minutes INTEGER NOT NULL DEFAULT 5,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tickets (
    id SERIAL PRIMARY KEY,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    token_number VARCHAR(20) NOT NULL,
    customer_name VARCHAR(120) NOT NULL,
    contact VARCHAR(60) DEFAULT '',
    notes VARCHAR(255) DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'serving', 'completed', 'cancelled')),
    priority VARCHAR(20) NOT NULL DEFAULT 'routine'
        CHECK (priority IN ('routine', 'priority', 'urgent')),
    patient_age VARCHAR(20) DEFAULT '',
    counter_label VARCHAR(40) DEFAULT '',
    handled_by VARCHAR(80) DEFAULT '',
    handled_role VARCHAR(20) DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    called_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_tickets_status_created
    ON tickets (status, created_at);

CREATE INDEX IF NOT EXISTS idx_tickets_service_status
    ON tickets (service_id, status);

CREATE INDEX IF NOT EXISTS idx_tickets_completed_at
    ON tickets (completed_at)
    WHERE completed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS staff_users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(40) NOT NULL UNIQUE,
    full_name VARCHAR(80) NOT NULL,
    email VARCHAR(120) DEFAULT '',
    department VARCHAR(60) DEFAULT '',
    role VARCHAR(20) NOT NULL
        CHECK (role IN ('doctor', 'nurse', 'reception')),
    default_counter VARCHAR(40) NOT NULL DEFAULT 'Counter 1',
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

DEFAULT_SERVICES = [
    ("GEN", "General Medicine (OPD)", "A", 5),
    ("BIL", "Billing & Insurance", "B", 7),
    ("SUP", "Nursing Triage & Lab", "T", 10),
]

LEGACY_SERVICE_RENAMES = {
    "GEN": ("General Inquiries", "General Medicine (OPD)"),
    "BIL": ("Billing & Payments", "Billing & Insurance"),
    "SUP": ("Technical Support", "Nursing Triage & Lab"),
}

TICKET_PRIORITIES = {
    "routine": "Routine",
    "priority": "Priority",
    "urgent": "Urgent",
}

PRIORITY_ORDER = {
    "urgent": 0,
    "priority": 1,
    "routine": 2,
}

STAFF_ROLES = {
    "doctor": "Doctor",
    "nurse": "Nurse",
    "reception": "Reception",
}

DEFAULT_COUNTER_BY_ROLE = {
    "doctor": "Consultation 1",
    "nurse": "Triage 1",
    "reception": "Front Desk",
}


def default_staff_accounts() -> list[tuple[str, str, str, str, str, str, str]]:
    """Return built-in starter staff credentials for Doctor, Nurse, and Reception."""
    return [
        (
            "doctor",
            "Dr. Maya Lin",
            "doctor",
            "Consultation 1",
            "maya.lin@clinic.local",
            "General Medicine",
            os.getenv("DOCTOR_PASSWORD", "doctor123"),
        ),
        (
            "nurse",
            "Nurse Samira Patel",
            "nurse",
            "Triage 1",
            "samira.patel@clinic.local",
            "Triage & Nursing",
            os.getenv("NURSE_PASSWORD", "nurse123"),
        ),
        (
            "reception",
            "Alex Rivera",
            "reception",
            "Front Desk",
            "alex.rivera@clinic.local",
            "Patient Intake",
            os.getenv("RECEPTION_PASSWORD", "reception123"),
        ),
    ]


def _parse_iso_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _enrich_ticket_durations(ticket: dict[str, Any]) -> dict[str, Any]:
    """Attach wait_minutes, service_minutes, and default handled/priority fields on a ticket dict."""
    enriched = dict(ticket)
    enriched.setdefault("handled_by", "")
    enriched.setdefault("handled_role", "")
    enriched.setdefault("priority", "routine")
    enriched.setdefault("patient_age", "")

    created = _parse_iso_dt(enriched.get("created_at"))
    called = _parse_iso_dt(enriched.get("called_at"))
    completed = _parse_iso_dt(enriched.get("completed_at"))

    wait_end = called or completed
    if created and wait_end and wait_end >= created:
        enriched["wait_minutes"] = max(0, round((wait_end - created).total_seconds() / 60))
    else:
        enriched["wait_minutes"] = None

    if called and completed and completed >= called:
        enriched["service_minutes"] = max(0, round((completed - called).total_seconds() / 60))
    else:
        enriched["service_minutes"] = None

    return enriched


@dataclass
class QueueStoreError(Exception):
    """Domain-level error raised by queue store operations."""

    message: str
    status_code: int = 400


class PostgresQueueStore:
    """PostgreSQL-backed repository for QueueLess services and tickets."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def _connect(self) -> Any:
        if psycopg is None:
            raise RuntimeError("psycopg is required to connect to PostgreSQL")
        return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5)

    def init_schema(self, seed_demo_accounts: bool = True) -> None:
        """Create tables if missing and seed default service desks and role accounts."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL)
                cur.execute("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS handled_by VARCHAR(80) DEFAULT ''")
                cur.execute("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS handled_role VARCHAR(20) DEFAULT ''")
                cur.execute("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS priority VARCHAR(20) NOT NULL DEFAULT 'routine'")
                cur.execute("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS patient_age VARCHAR(20) DEFAULT ''")
                cur.execute("ALTER TABLE staff_users ADD COLUMN IF NOT EXISTS email VARCHAR(120) DEFAULT ''")
                cur.execute("ALTER TABLE staff_users ADD COLUMN IF NOT EXISTS department VARCHAR(60) DEFAULT ''")
                for code, name, prefix, avg_minutes in DEFAULT_SERVICES:
                    cur.execute(
                        """
                        INSERT INTO services (code, name, prefix, avg_service_minutes)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (code) DO NOTHING
                        """,
                        (code, name, prefix, avg_minutes),
                    )
                for code, (legacy_name, hospital_name) in LEGACY_SERVICE_RENAMES.items():
                    cur.execute(
                        "UPDATE services SET name = %s WHERE code = %s AND name = %s",
                        (hospital_name, code, legacy_name),
                    )
                if seed_demo_accounts:
                    for username, full_name, role, default_counter, email, department, raw_password in default_staff_accounts():
                        if not raw_password:
                            continue
                        cur.execute(
                            """
                            INSERT INTO staff_users
                                (username, full_name, email, department, role, default_counter, password_hash)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (username) DO NOTHING
                            """,
                            (
                                username,
                                full_name,
                                email,
                                department,
                                role,
                                default_counter,
                                generate_password_hash(raw_password),
                            ),
                        )
            conn.commit()

    def health_check(self) -> bool:
        """Verify PostgreSQL connectivity with a lightweight query."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                row = cur.fetchone()
                return bool(row and row.get("ok") == 1)

    def list_services(self) -> list[dict[str, Any]]:
        """Return all services along with current waiting and serving counts."""
        query = """
            SELECT
                s.id,
                s.code,
                s.name,
                s.prefix,
                s.avg_service_minutes,
                COUNT(t.id) FILTER (WHERE t.status = 'waiting') AS waiting_count,
                COUNT(t.id) FILTER (WHERE t.status = 'serving') AS serving_count
            FROM services s
            LEFT JOIN tickets t ON t.service_id = s.id
            GROUP BY s.id
            ORDER BY s.id ASC
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query)
                rows = []
                for row in cur.fetchall():
                    item = dict(row)
                    item["waiting_count"] = int(item.get("waiting_count", 0))
                    item["serving_count"] = int(item.get("serving_count", 0))
                    rows.append(item)
                return rows

    def create_service(
        self,
        code: str,
        name: str,
        prefix: str,
        avg_service_minutes: int = 5,
    ) -> dict[str, Any]:
        """Create a new service desk."""
        normalized_code = code.strip().upper()
        normalized_prefix = prefix.strip().upper()
        clean_name = name.strip()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM services WHERE code = %s",
                    (normalized_code,),
                )
                if cur.fetchone():
                    raise QueueStoreError(f"Service code '{normalized_code}' already exists", 409)

                cur.execute(
                    """
                    INSERT INTO services (code, name, prefix, avg_service_minutes)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, code, name, prefix, avg_service_minutes
                    """,
                    (normalized_code, clean_name, normalized_prefix, avg_service_minutes),
                )
                service = dict(cur.fetchone())
            conn.commit()
        service["waiting_count"] = 0
        service["serving_count"] = 0
        return service

    def get_queue_snapshot(self, service_code: str | None = None) -> dict[str, Any]:
        """Return active waiting/serving tickets and summary metrics."""
        where_clause = "WHERE t.status IN ('waiting', 'serving')"
        params: list[Any] = []
        if service_code:
            where_clause += " AND s.code = %s"
            params.append(service_code.strip().upper())

        tickets_query = f"""
            SELECT
                t.id,
                t.token_number,
                t.customer_name,
                t.contact,
                t.notes,
                t.status,
                t.priority,
                t.patient_age,
                t.counter_label,
                t.handled_by,
                t.handled_role,
                t.created_at,
                t.called_at,
                s.code AS service_code,
                s.name AS service_name,
                s.avg_service_minutes
            FROM tickets t
            JOIN services s ON s.id = t.service_id
            {where_clause}
            ORDER BY
                CASE WHEN t.status = 'serving' THEN 0 ELSE 1 END,
                CASE t.priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                t.created_at ASC,
                t.id ASC
        """
        stats_query = """
            SELECT
                COUNT(*) FILTER (WHERE status = 'waiting') AS total_waiting,
                COUNT(*) FILTER (WHERE status = 'serving') AS total_serving,
                COUNT(*) FILTER (
                    WHERE status = 'completed'
                    AND completed_at >= CURRENT_DATE
                ) AS completed_today
            FROM tickets
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(tickets_query, params)
                tickets = [self._serialize_ticket(row) for row in cur.fetchall()]
                cur.execute(stats_query)
                stats = dict(cur.fetchone() or {})

        positions_by_service: dict[str, int] = {}
        for ticket in tickets:
            if ticket["status"] == "waiting":
                svc_code = ticket["service_code"]
                pos = positions_by_service.get(svc_code, 0) + 1
                positions_by_service[svc_code] = pos
                ticket["position"] = pos
                ticket["estimated_wait_minutes"] = pos * ticket["avg_service_minutes"]
            else:
                ticket["position"] = 0
                ticket["estimated_wait_minutes"] = 0

        return {
            "tickets": tickets,
            "stats": {
                "total_waiting": int(stats.get("total_waiting", 0)),
                "total_serving": int(stats.get("total_serving", 0)),
                "completed_today": int(stats.get("completed_today", 0)),
            },
        }

    def create_ticket(
        self,
        service_code: str,
        customer_name: str,
        contact: str = "",
        notes: str = "",
        priority: str = "routine",
        patient_age: str = "",
    ) -> dict[str, Any]:
        """Issue a new queue token for the requested service."""
        normalized_code = service_code.strip().upper()
        normalized_priority = (priority or "routine").strip().lower()
        if normalized_priority not in TICKET_PRIORITIES:
            raise QueueStoreError(
                f"Invalid priority '{normalized_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                400,
            )

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, code, name, prefix, avg_service_minutes FROM services WHERE code = %s",
                    (normalized_code,),
                )
                service = cur.fetchone()
                if not service:
                    raise QueueStoreError(f"Unknown service code '{normalized_code}'", 404)

                # One ticket at a time per service; released at commit/rollback.
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (service["id"],))
                cur.execute(
                    """
                    SELECT COUNT(*) AS count_today
                    FROM tickets
                    WHERE service_id = %s AND created_at >= CURRENT_DATE
                    """,
                    (service["id"],),
                )
                count_today = int((cur.fetchone() or {}).get("count_today", 0))
                token_number = f"{service['prefix']}-{count_today + 1:03d}"

                cur.execute(
                    """
                    INSERT INTO tickets (service_id, token_number, customer_name, contact, notes, priority, patient_age)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, token_number, customer_name, contact, notes, status,
                              priority, patient_age, counter_label, created_at, called_at
                    """,
                    (
                        service["id"],
                        token_number,
                        customer_name.strip(),
                        contact.strip(),
                        notes.strip(),
                        normalized_priority,
                        patient_age.strip(),
                    ),
                )
                ticket = dict(cur.fetchone())
                cur.execute(
                    """
                    SELECT COUNT(*) AS ahead
                    FROM tickets
                    WHERE service_id = %s AND status = 'waiting'
                      AND (
                        (CASE priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END) < %s
                        OR (
                          (CASE priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END) = %s
                          AND id <= %s
                        )
                      )
                    """,
                    (
                        service["id"],
                        PRIORITY_ORDER[normalized_priority],
                        PRIORITY_ORDER[normalized_priority],
                        ticket["id"],
                    ),
                )
                position = int((cur.fetchone() or {}).get("ahead", 1))
            conn.commit()

        ticket["service_code"] = service["code"]
        ticket["service_name"] = service["name"]
        ticket["avg_service_minutes"] = service["avg_service_minutes"]
        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * service["avg_service_minutes"]
        return self._serialize_ticket(ticket)

    def call_next(
        self,
        service_code: str | None = None,
        counter_label: str = "Counter 1",
        handled_by: str = "",
        handled_role: str = "",
    ) -> dict[str, Any] | None:
        """Promote the oldest waiting ticket to 'serving'."""
        filter_sql = ""
        params: list[Any] = []
        normalized_code = service_code.strip().upper() if service_code else None
        if normalized_code:
            filter_sql = "AND s.code = %s"
            params.append(normalized_code)

        with self._connect() as conn:
            with conn.cursor() as cur:
                if normalized_code:
                    cur.execute(
                        "SELECT id FROM services WHERE code = %s",
                        (normalized_code,),
                    )
                    if not cur.fetchone():
                        raise QueueStoreError(f"Unknown service code '{normalized_code}'", 404)

                cur.execute(
                    f"""
                    SELECT t.id, s.code AS service_code, s.name AS service_name,
                           s.avg_service_minutes
                    FROM tickets t
                    JOIN services s ON s.id = t.service_id
                    WHERE t.status = 'waiting' {filter_sql}
                    ORDER BY
                        CASE t.priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                        t.created_at ASC,
                        t.id ASC
                    FOR UPDATE OF t SKIP LOCKED
                    LIMIT 1
                    """,
                    params,
                )
                candidate = cur.fetchone()
                if not candidate:
                    return None

                cur.execute(
                    """
                    UPDATE tickets
                    SET status = 'serving',
                        counter_label = %s,
                        handled_by = %s,
                        handled_role = %s,
                        called_at = NOW()
                    WHERE id = %s
                    RETURNING id, token_number, customer_name, contact, notes, status,
                              priority, patient_age, counter_label, handled_by, handled_role,
                              created_at, called_at
                    """,
                    (
                        counter_label.strip() or "Counter 1",
                        handled_by.strip(),
                        handled_role.strip(),
                        candidate["id"],
                    ),
                )
                updated = dict(cur.fetchone())
            conn.commit()

        updated["service_code"] = candidate["service_code"]
        updated["service_name"] = candidate["service_name"]
        updated["avg_service_minutes"] = candidate["avg_service_minutes"]
        updated["position"] = 0
        updated["estimated_wait_minutes"] = 0
        return self._serialize_ticket(updated)

    def update_ticket_status(
        self,
        ticket_id: int,
        new_status: str,
        counter_label: str | None = None,
        handled_by: str = "",
        handled_role: str = "",
        priority: str | None = None,
    ) -> dict[str, Any]:
        """Update ticket status across waiting, serving, completed, or cancelled."""
        allowed = {"waiting", "serving", "completed", "cancelled"}
        if new_status not in allowed:
            raise QueueStoreError(
                f"Invalid status '{new_status}'. Expected one of {sorted(allowed)}",
                400,
            )
        if priority is not None:
            norm_priority = priority.strip().lower()
            if norm_priority not in TICKET_PRIORITIES:
                raise QueueStoreError(
                    f"Invalid priority '{norm_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                    400,
                )
        else:
            norm_priority = None

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, status, service_id FROM tickets WHERE id = %s FOR UPDATE",
                    (ticket_id,),
                )
                existing = cur.fetchone()
                if not existing:
                    raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)

                current_status = existing["status"]
                if current_status in {"completed", "cancelled"} and new_status in {"completed", "cancelled"}:
                    raise QueueStoreError(
                        f"Ticket #{ticket_id} is already {current_status}",
                        409,
                    )

                set_clauses = ["status = %s"]
                params: list[Any] = [new_status]

                if norm_priority is not None:
                    set_clauses.append("priority = %s")
                    params.append(norm_priority)

                if new_status in {"completed", "cancelled"}:
                    set_clauses.append("completed_at = NOW()")
                    if handled_by.strip():
                        set_clauses.append("handled_by = COALESCE(NULLIF(handled_by, ''), %s)")
                        params.append(handled_by.strip())
                    if handled_role.strip():
                        set_clauses.append("handled_role = COALESCE(NULLIF(handled_role, ''), %s)")
                        params.append(handled_role.strip())
                elif new_status == "serving":
                    set_clauses.append("called_at = COALESCE(called_at, NOW())")
                    set_clauses.append("completed_at = NULL")
                    if counter_label is not None:
                        set_clauses.append("counter_label = %s")
                        params.append(counter_label.strip() or "Counter 1")
                    if handled_by.strip():
                        set_clauses.append("handled_by = %s")
                        params.append(handled_by.strip())
                    if handled_role.strip():
                        set_clauses.append("handled_role = %s")
                        params.append(handled_role.strip())
                elif new_status == "waiting":
                    set_clauses.append("called_at = NULL")
                    set_clauses.append("completed_at = NULL")
                    set_clauses.append("counter_label = ''")
                    set_clauses.append("handled_by = ''")
                    set_clauses.append("handled_role = ''")

                params.append(ticket_id)
                cur.execute(
                    f"""
                    UPDATE tickets t
                    SET {', '.join(set_clauses)}
                    FROM services s
                    WHERE t.id = %s AND s.id = t.service_id
                    RETURNING t.id, t.token_number, t.customer_name, t.contact, t.notes,
                              t.status, t.priority, t.patient_age, t.counter_label,
                              t.handled_by, t.handled_role, t.created_at, t.called_at,
                              t.completed_at, s.code AS service_code, s.name AS service_name,
                              s.avg_service_minutes
                    """,
                    params,
                )
                row = cur.fetchone()
                if not row:
                    raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)

                ticket = dict(row)
                if new_status == "waiting":
                    cur.execute(
                        """
                        SELECT COUNT(*) AS ahead
                        FROM tickets
                        WHERE service_id = %s AND status = 'waiting' AND id <= %s
                        """,
                        (existing["service_id"], ticket_id),
                    )
                    position = int((cur.fetchone() or {}).get("ahead", 1))
                else:
                    position = 0
            conn.commit()

        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * ticket["avg_service_minutes"]
        return self._serialize_ticket(ticket)

    def delete_ticket(self, ticket_id: int) -> dict[str, Any]:
        """Permanently remove a ticket from the queue or activity log."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM tickets t
                    USING services s
                    WHERE t.id = %s AND s.id = t.service_id
                    RETURNING t.id, t.token_number, t.customer_name, t.contact, t.notes,
                              t.status, t.counter_label, t.created_at, t.called_at,
                              t.completed_at, s.code AS service_code,
                              s.name AS service_name, s.avg_service_minutes
                    """,
                    (ticket_id,),
                )
                row = cur.fetchone()
                if not row:
                    raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)
            conn.commit()

        ticket = dict(row)
        ticket["position"] = 0
        ticket["estimated_wait_minutes"] = 0
        return self._serialize_ticket(ticket)

    def clear_history(self, service_code: str | None = None) -> int:
        """Remove closed (completed/cancelled) tickets from today's activity log."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                if service_code:
                    cur.execute(
                        """
                        DELETE FROM tickets t
                        USING services s
                        WHERE t.service_id = s.id
                          AND s.code = %s
                          AND t.status IN ('completed', 'cancelled')
                          AND COALESCE(t.completed_at, t.created_at) >= CURRENT_DATE
                        """,
                        (service_code.strip().upper(),),
                    )
                else:
                    cur.execute(
                        """
                        DELETE FROM tickets
                        WHERE status IN ('completed', 'cancelled')
                          AND COALESCE(completed_at, created_at) >= CURRENT_DATE
                        """
                    )
                deleted_count = cur.rowcount or 0
            conn.commit()
        return int(deleted_count)

    def get_ticket_status(
        self,
        ticket_id: int | None = None,
        token_number: str | None = None,
    ) -> dict[str, Any]:
        """Look up a single ticket by ID or latest token number and compute its live position."""
        if ticket_id is None and not token_number:
            raise QueueStoreError("ticket_id or token_number is required", 400)

        if ticket_id is not None:
            where_sql = "t.id = %s"
            param: Any = ticket_id
        else:
            where_sql = "UPPER(t.token_number) = %s"
            param = str(token_number).strip().upper()

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT t.id, t.service_id, t.token_number, t.customer_name, t.contact,
                           t.notes, t.status, t.counter_label, t.created_at,
                           t.called_at, t.completed_at, s.code AS service_code,
                           s.name AS service_name, s.avg_service_minutes
                    FROM tickets t
                    JOIN services s ON s.id = t.service_id
                    WHERE {where_sql}
                    ORDER BY t.created_at DESC, t.id DESC
                    LIMIT 1
                    """,
                    (param,),
                )
                row = cur.fetchone()
                if not row:
                    label = f"#{ticket_id}" if ticket_id is not None else param
                    raise QueueStoreError(f"Ticket {label} not found", 404)

                ticket = dict(row)
                service_id = ticket.pop("service_id")
                if ticket["status"] == "waiting":
                    cur.execute(
                        """
                        SELECT COUNT(*) AS ahead
                        FROM tickets
                        WHERE service_id = %s AND status = 'waiting'
                          AND (created_at < %s OR (created_at = %s AND id <= %s))
                        """,
                        (service_id, ticket["created_at"], ticket["created_at"], ticket["id"]),
                    )
                    position = int((cur.fetchone() or {}).get("ahead", 1))
                else:
                    position = 0

        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * ticket["avg_service_minutes"]
        return self._serialize_ticket(ticket)

    def get_queue_history(
        self,
        limit: int = 25,
        service_code: str | None = None,
        status: str | None = None,
        search: str | None = None,
        scope: str = "today",
    ) -> list[dict[str, Any]]:
        """Return completed and cancelled patient visits with optional filters."""
        bounded_limit = max(1, min(int(limit), 100))
        conditions = []
        params: list[Any] = []

        if status in {"completed", "cancelled"}:
            conditions.append("t.status = %s")
            params.append(status)
        else:
            conditions.append("t.status IN ('completed', 'cancelled')")

        if scope != "all":
            conditions.append("COALESCE(t.completed_at, t.created_at) >= CURRENT_DATE")

        if service_code:
            conditions.append("s.code = %s")
            params.append(service_code.strip().upper())

        if search and search.strip():
            like = f"%{search.strip()}%"
            conditions.append(
                "(t.token_number ILIKE %s OR t.customer_name ILIKE %s OR t.contact ILIKE %s "
                "OR t.notes ILIKE %s OR t.counter_label ILIKE %s OR t.handled_by ILIKE %s)"
            )
            params.extend([like, like, like, like, like, like])

        where_clause = "WHERE " + " AND ".join(conditions)
        params.append(bounded_limit)

        query = f"""
            SELECT
                t.id,
                t.token_number,
                t.customer_name,
                t.contact,
                t.notes,
                t.status,
                t.priority,
                t.patient_age,
                t.counter_label,
                t.handled_by,
                t.handled_role,
                t.created_at,
                t.called_at,
                t.completed_at,
                s.code AS service_code,
                s.name AS service_name,
                s.avg_service_minutes
            FROM tickets t
            JOIN services s ON s.id = t.service_id
            {where_clause}
            ORDER BY COALESCE(t.completed_at, t.created_at) DESC, t.id DESC
            LIMIT %s
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                rows = []
                for row in cur.fetchall():
                    serialized = self._serialize_ticket(row)
                    serialized["position"] = 0
                    serialized["estimated_wait_minutes"] = 0
                    rows.append(serialized)
                return rows

    def create_staff_user(
        self,
        username: str,
        full_name: str,
        role: str,
        password: str,
        default_counter: str = "",
        email: str = "",
        department: str = "",
    ) -> dict[str, Any]:
        """Register a new doctor, nurse, or reception staff account."""
        normalized_username = username.strip().lower()
        normalized_role = role.strip().lower()
        if normalized_role not in STAFF_ROLES:
            raise QueueStoreError(
                f"Invalid role '{normalized_role}'. Expected one of {sorted(STAFF_ROLES)}",
                400,
            )
        counter = default_counter.strip() or DEFAULT_COUNTER_BY_ROLE[normalized_role]
        password_hash = generate_password_hash(password)

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM staff_users WHERE username = %s",
                    (normalized_username,),
                )
                if cur.fetchone():
                    raise QueueStoreError(f"Username '{normalized_username}' is already taken", 409)

                cur.execute(
                    """
                    INSERT INTO staff_users
                        (username, full_name, email, department, role, default_counter, password_hash)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, username, full_name, email, department, role,
                              default_counter, is_active, created_at
                    """,
                    (
                        normalized_username,
                        full_name.strip(),
                        email.strip(),
                        department.strip(),
                        normalized_role,
                        counter,
                        password_hash,
                    ),
                )
                row = dict(cur.fetchone())
            conn.commit()
        return self._serialize_staff_user(row)

    def authenticate_staff_user(self, username: str, password: str) -> dict[str, Any] | None:
        """Verify username/password credentials and return safe user profile if valid."""
        normalized_username = username.strip().lower()
        if not normalized_username or not password:
            return None

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, username, full_name, email, department, role,
                           default_counter, password_hash, is_active, created_at
                    FROM staff_users
                    WHERE username = %s
                    """,
                    (normalized_username,),
                )
                row = cur.fetchone()

        if not row or not row.get("is_active"):
            return None
        if not check_password_hash(row["password_hash"], password):
            return None
        return self._serialize_staff_user(row)

    def list_staff_users(self) -> list[dict[str, Any]]:
        """List all active staff accounts without password hashes."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, username, full_name, email, department, role,
                           default_counter, is_active, created_at
                    FROM staff_users
                    WHERE is_active = TRUE
                    ORDER BY role ASC, full_name ASC
                    """
                )
                return [self._serialize_staff_user(row) for row in cur.fetchall()]

    @staticmethod
    def _serialize_staff_user(row: dict[str, Any]) -> dict[str, Any]:
        created = row.get("created_at")
        return {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "email": row.get("email") or "",
            "department": row.get("department") or "",
            "role": row["role"],
            "role_label": STAFF_ROLES.get(row["role"], row["role"].title()),
            "default_counter": row["default_counter"],
            "is_active": bool(row.get("is_active", True)),
            "created_at": created.isoformat() if created is not None and hasattr(created, "isoformat") else created,
        }

    @staticmethod
    def _serialize_ticket(row: dict[str, Any]) -> dict[str, Any]:
        serialized = dict(row)
        for key in ("created_at", "called_at", "completed_at"):
            val = serialized.get(key)
            if val is not None and hasattr(val, "isoformat"):
                serialized[key] = val.isoformat()
        return _enrich_ticket_durations(serialized)


SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    avg_service_minutes INTEGER NOT NULL DEFAULT 5,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    token_number TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    contact TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'serving', 'completed', 'cancelled')),
    priority TEXT NOT NULL DEFAULT 'routine'
        CHECK (priority IN ('routine', 'priority', 'urgent')),
    patient_age TEXT DEFAULT '',
    counter_label TEXT DEFAULT '',
    handled_by TEXT DEFAULT '',
    handled_role TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    called_at TEXT,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tickets_status_created
    ON tickets (status, created_at);

CREATE INDEX IF NOT EXISTS idx_tickets_service_status
    ON tickets (service_id, status);

CREATE TABLE IF NOT EXISTS staff_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    email TEXT DEFAULT '',
    department TEXT DEFAULT '',
    role TEXT NOT NULL
        CHECK (role IN ('doctor', 'nurse', 'reception')),
    default_counter TEXT NOT NULL DEFAULT 'Counter 1',
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""


class SQLiteQueueStore:
    """SQLite-backed repository for local development when PostgreSQL is not running."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._memory_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", timeout=5.0, check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
            self._memory_conn.execute("PRAGMA foreign_keys = ON")

    @contextmanager
    def _connect(self):
        if self._memory_conn is not None:
            try:
                yield self._memory_conn
                self._memory_conn.commit()
            except Exception:
                self._memory_conn.rollback()
                raise
            return

        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def init_schema(self, seed_demo_accounts: bool = True) -> None:
        """Create SQLite tables if missing and seed default service desks and role accounts."""
        with self._lock, self._connect() as conn:
            conn.executescript(SQLITE_SCHEMA_SQL)
            self._ensure_column(conn, "tickets", "handled_by", "TEXT DEFAULT ''")
            self._ensure_column(conn, "tickets", "handled_role", "TEXT DEFAULT ''")
            self._ensure_column(conn, "tickets", "priority", "TEXT NOT NULL DEFAULT 'routine'")
            self._ensure_column(conn, "tickets", "patient_age", "TEXT DEFAULT ''")
            self._ensure_column(conn, "staff_users", "email", "TEXT DEFAULT ''")
            self._ensure_column(conn, "staff_users", "department", "TEXT DEFAULT ''")
            for code, name, prefix, avg_minutes in DEFAULT_SERVICES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO services (code, name, prefix, avg_service_minutes)
                    VALUES (?, ?, ?, ?)
                    """,
                    (code, name, prefix, avg_minutes),
                )
            for code, (legacy_name, hospital_name) in LEGACY_SERVICE_RENAMES.items():
                conn.execute(
                    "UPDATE services SET name = ? WHERE code = ? AND name = ?",
                    (hospital_name, code, legacy_name),
                )
            if seed_demo_accounts:
                for username, full_name, role, default_counter, email, department, raw_password in default_staff_accounts():
                    if not raw_password:
                        continue
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO staff_users
                            (username, full_name, email, department, role, default_counter, password_hash)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            username,
                            full_name,
                            email,
                            department,
                            role,
                            default_counter,
                            generate_password_hash(raw_password),
                        ),
                    )
            conn.commit()

    def health_check(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

    def list_services(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                s.id,
                s.code,
                s.name,
                s.prefix,
                s.avg_service_minutes,
                SUM(CASE WHEN t.status = 'waiting' THEN 1 ELSE 0 END) AS waiting_count,
                SUM(CASE WHEN t.status = 'serving' THEN 1 ELSE 0 END) AS serving_count
            FROM services s
            LEFT JOIN tickets t ON t.service_id = s.id
            GROUP BY s.id
            ORDER BY s.id ASC
        """
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["waiting_count"] = int(item.get("waiting_count") or 0)
                item["serving_count"] = int(item.get("serving_count") or 0)
                result.append(item)
            return result

    def create_service(
        self,
        code: str,
        name: str,
        prefix: str,
        avg_service_minutes: int = 5,
    ) -> dict[str, Any]:
        normalized_code = code.strip().upper()
        normalized_prefix = prefix.strip().upper()
        clean_name = name.strip()
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT id FROM services WHERE code = ?", (normalized_code,)).fetchone():
                raise QueueStoreError(f"Service code '{normalized_code}' already exists", 409)
            cur = conn.execute(
                """
                INSERT INTO services (code, name, prefix, avg_service_minutes)
                VALUES (?, ?, ?, ?)
                """,
                (normalized_code, clean_name, normalized_prefix, avg_service_minutes),
            )
            row = conn.execute(
                "SELECT id, code, name, prefix, avg_service_minutes FROM services WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            conn.commit()
        service = dict(row)
        service["waiting_count"] = 0
        service["serving_count"] = 0
        return service

    def get_queue_snapshot(self, service_code: str | None = None) -> dict[str, Any]:
        where_clause = "WHERE t.status IN ('waiting', 'serving')"
        params: list[Any] = []
        if service_code:
            where_clause += " AND s.code = ?"
            params.append(service_code.strip().upper())

        tickets_query = f"""
            SELECT
                t.id,
                t.token_number,
                t.customer_name,
                t.contact,
                t.notes,
                t.status,
                t.priority,
                t.patient_age,
                t.counter_label,
                t.handled_by,
                t.handled_role,
                t.created_at,
                t.called_at,
                s.code AS service_code,
                s.name AS service_name,
                s.avg_service_minutes
            FROM tickets t
            JOIN services s ON s.id = t.service_id
            {where_clause}
            ORDER BY
                CASE WHEN t.status = 'serving' THEN 0 ELSE 1 END,
                CASE t.priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                t.created_at ASC,
                t.id ASC
        """
        stats_query = """
            SELECT
                SUM(CASE WHEN status = 'waiting' THEN 1 ELSE 0 END) AS total_waiting,
                SUM(CASE WHEN status = 'serving' THEN 1 ELSE 0 END) AS total_serving,
                SUM(CASE WHEN status = 'completed' AND substr(completed_at, 1, 10) = date('now') THEN 1 ELSE 0 END) AS completed_today
            FROM tickets
        """
        with self._connect() as conn:
            tickets = [dict(row) for row in conn.execute(tickets_query, params).fetchall()]
            stats = dict(conn.execute(stats_query).fetchone() or {})

        positions_by_service: dict[str, int] = {}
        for ticket in tickets:
            if ticket["status"] == "waiting":
                svc_code = ticket["service_code"]
                pos = positions_by_service.get(svc_code, 0) + 1
                positions_by_service[svc_code] = pos
                ticket["position"] = pos
                ticket["estimated_wait_minutes"] = pos * ticket["avg_service_minutes"]
            else:
                ticket["position"] = 0
                ticket["estimated_wait_minutes"] = 0

        return {
            "tickets": tickets,
            "stats": {
                "total_waiting": int(stats.get("total_waiting") or 0),
                "total_serving": int(stats.get("total_serving") or 0),
                "completed_today": int(stats.get("completed_today") or 0),
            },
        }

    def create_ticket(
        self,
        service_code: str,
        customer_name: str,
        contact: str = "",
        notes: str = "",
        priority: str = "routine",
        patient_age: str = "",
    ) -> dict[str, Any]:
        normalized_code = service_code.strip().upper()
        normalized_priority = (priority or "routine").strip().lower()
        if normalized_priority not in TICKET_PRIORITIES:
            raise QueueStoreError(
                f"Invalid priority '{normalized_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                400,
            )

        with self._lock, self._connect() as conn:
            service = conn.execute(
                "SELECT id, code, name, prefix, avg_service_minutes FROM services WHERE code = ?",
                (normalized_code,),
            ).fetchone()
            if not service:
                raise QueueStoreError(f"Unknown service code '{normalized_code}'", 404)

            count_row = conn.execute(
                """
                SELECT COUNT(*) AS count_today
                FROM tickets
                WHERE service_id = ? AND substr(created_at, 1, 10) = date('now')
                """,
                (service["id"],),
            ).fetchone()
            count_today = int(count_row["count_today"] or 0)
            token_number = f"{service['prefix']}-{count_today + 1:03d}"

            cur = conn.execute(
                """
                INSERT INTO tickets (service_id, token_number, customer_name, contact, notes, priority, patient_age)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    service["id"],
                    token_number,
                    customer_name.strip(),
                    contact.strip(),
                    notes.strip(),
                    normalized_priority,
                    patient_age.strip(),
                ),
            )
            ticket_id = cur.lastrowid
            ticket = dict(
                conn.execute(
                    """
                    SELECT id, token_number, customer_name, contact, notes, status,
                           priority, patient_age, counter_label, created_at, called_at
                    FROM tickets
                    WHERE id = ?
                    """,
                    (ticket_id,),
                ).fetchone()
            )
            ahead_row = conn.execute(
                """
                SELECT COUNT(*) AS ahead
                FROM tickets
                WHERE service_id = ? AND status = 'waiting'
                  AND (
                    (CASE priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END) < ?
                    OR (
                      (CASE priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END) = ?
                      AND id <= ?
                    )
                  )
                """,
                (
                    service["id"],
                    PRIORITY_ORDER[normalized_priority],
                    PRIORITY_ORDER[normalized_priority],
                    ticket_id,
                ),
            ).fetchone()
            position = int(ahead_row["ahead"] or 1)
            conn.commit()

        ticket["service_code"] = service["code"]
        ticket["service_name"] = service["name"]
        ticket["avg_service_minutes"] = service["avg_service_minutes"]
        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * service["avg_service_minutes"]
        return _enrich_ticket_durations(ticket)

    def call_next(
        self,
        service_code: str | None = None,
        counter_label: str = "Counter 1",
        handled_by: str = "",
        handled_role: str = "",
    ) -> dict[str, Any] | None:
        normalized_code = service_code.strip().upper() if service_code else None
        filter_sql = "AND s.code = ?" if normalized_code else ""
        params: list[Any] = [normalized_code] if normalized_code else []

        with self._lock, self._connect() as conn:
            if normalized_code:
                if not conn.execute("SELECT id FROM services WHERE code = ?", (normalized_code,)).fetchone():
                    raise QueueStoreError(f"Unknown service code '{normalized_code}'", 404)

            candidate = conn.execute(
                f"""
                SELECT t.id, s.code AS service_code, s.name AS service_name, s.avg_service_minutes
                FROM tickets t
                JOIN services s ON s.id = t.service_id
                WHERE t.status = 'waiting' {filter_sql}
                ORDER BY
                    CASE t.priority WHEN 'urgent' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                    t.created_at ASC,
                    t.id ASC
                LIMIT 1
                """,
                params,
            ).fetchone()
            if not candidate:
                return None

            conn.execute(
                """
                UPDATE tickets
                SET status = 'serving',
                    counter_label = ?,
                    handled_by = ?,
                    handled_role = ?,
                    called_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                WHERE id = ?
                """,
                (
                    counter_label.strip() or "Counter 1",
                    handled_by.strip(),
                    handled_role.strip(),
                    candidate["id"],
                ),
            )
            updated = dict(
                conn.execute(
                    """
                    SELECT id, token_number, customer_name, contact, notes, status,
                           priority, patient_age, counter_label, handled_by, handled_role,
                           created_at, called_at
                    FROM tickets
                    WHERE id = ?
                    """,
                    (candidate["id"],),
                ).fetchone()
            )
            conn.commit()

        updated["service_code"] = candidate["service_code"]
        updated["service_name"] = candidate["service_name"]
        updated["avg_service_minutes"] = candidate["avg_service_minutes"]
        updated["position"] = 0
        updated["estimated_wait_minutes"] = 0
        return _enrich_ticket_durations(updated)

    def update_ticket_status(
        self,
        ticket_id: int,
        new_status: str,
        counter_label: str | None = None,
        handled_by: str = "",
        handled_role: str = "",
        priority: str | None = None,
    ) -> dict[str, Any]:
        allowed = {"waiting", "serving", "completed", "cancelled"}
        if new_status not in allowed:
            raise QueueStoreError(
                f"Invalid status '{new_status}'. Expected one of {sorted(allowed)}",
                400,
            )
        if priority is not None:
            norm_priority = priority.strip().lower()
            if norm_priority not in TICKET_PRIORITIES:
                raise QueueStoreError(
                    f"Invalid priority '{norm_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                    400,
                )
        else:
            norm_priority = None

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id, status, service_id FROM tickets WHERE id = ?",
                (ticket_id,),
            ).fetchone()
            if not existing:
                raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)

            current_status = existing["status"]
            if current_status in {"completed", "cancelled"} and new_status in {"completed", "cancelled"}:
                raise QueueStoreError(f"Ticket #{ticket_id} is already {current_status}", 409)

            set_clauses = ["status = ?"]
            params: list[Any] = [new_status]
            if norm_priority is not None:
                set_clauses.append("priority = ?")
                params.append(norm_priority)
            if new_status in {"completed", "cancelled"}:
                set_clauses.append("completed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')")
                if handled_by.strip():
                    set_clauses.append("handled_by = COALESCE(NULLIF(handled_by, ''), ?)")
                    params.append(handled_by.strip())
                if handled_role.strip():
                    set_clauses.append("handled_role = COALESCE(NULLIF(handled_role, ''), ?)")
                    params.append(handled_role.strip())
            elif new_status == "serving":
                set_clauses.append("called_at = COALESCE(called_at, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))")
                set_clauses.append("completed_at = NULL")
                if counter_label is not None:
                    set_clauses.append("counter_label = ?")
                    params.append(counter_label.strip() or "Counter 1")
                if handled_by.strip():
                    set_clauses.append("handled_by = ?")
                    params.append(handled_by.strip())
                if handled_role.strip():
                    set_clauses.append("handled_role = ?")
                    params.append(handled_role.strip())
            elif new_status == "waiting":
                set_clauses.append("called_at = NULL")
                set_clauses.append("completed_at = NULL")
                set_clauses.append("counter_label = ''")
                set_clauses.append("handled_by = ''")
                set_clauses.append("handled_role = ''")

            params.append(ticket_id)
            conn.execute(f"UPDATE tickets SET {', '.join(set_clauses)} WHERE id = ?", params)
            row = conn.execute(
                """
                SELECT t.id, t.token_number, t.customer_name, t.contact, t.notes,
                       t.status, t.priority, t.patient_age, t.counter_label,
                       t.handled_by, t.handled_role, t.created_at, t.called_at,
                       t.completed_at, s.code AS service_code,
                       s.name AS service_name, s.avg_service_minutes
                FROM tickets t
                JOIN services s ON s.id = t.service_id
                WHERE t.id = ?
                """,
                (ticket_id,),
            ).fetchone()
            ticket = dict(row)
            if new_status == "waiting":
                ahead = conn.execute(
                    """
                    SELECT COUNT(*) AS ahead
                    FROM tickets
                    WHERE service_id = ? AND status = 'waiting' AND id <= ?
                    """,
                    (existing["service_id"], ticket_id),
                ).fetchone()
                position = int(ahead["ahead"] or 1)
            else:
                position = 0
            conn.commit()

        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * ticket["avg_service_minutes"]
        return _enrich_ticket_durations(ticket)

    def delete_ticket(self, ticket_id: int) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT t.id, t.token_number, t.customer_name, t.contact, t.notes,
                       t.status, t.counter_label, t.created_at, t.called_at,
                       t.completed_at, s.code AS service_code,
                       s.name AS service_name, s.avg_service_minutes
                FROM tickets t
                JOIN services s ON s.id = t.service_id
                WHERE t.id = ?
                """,
                (ticket_id,),
            ).fetchone()
            if not row:
                raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)
            conn.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))
            conn.commit()
        ticket = dict(row)
        ticket["position"] = 0
        ticket["estimated_wait_minutes"] = 0
        return ticket

    def clear_history(self, service_code: str | None = None) -> int:
        with self._lock, self._connect() as conn:
            if service_code:
                svc = conn.execute(
                    "SELECT id FROM services WHERE code = ?",
                    (service_code.strip().upper(),),
                ).fetchone()
                if not svc:
                    return 0
                cur = conn.execute(
                    """
                    DELETE FROM tickets
                    WHERE service_id = ?
                      AND status IN ('completed', 'cancelled')
                      AND substr(COALESCE(completed_at, created_at), 1, 10) = date('now')
                    """,
                    (svc["id"],),
                )
            else:
                cur = conn.execute(
                    """
                    DELETE FROM tickets
                    WHERE status IN ('completed', 'cancelled')
                      AND substr(COALESCE(completed_at, created_at), 1, 10) = date('now')
                    """
                )
            conn.commit()
            return int(cur.rowcount or 0)

    def get_ticket_status(
        self,
        ticket_id: int | None = None,
        token_number: str | None = None,
    ) -> dict[str, Any]:
        if ticket_id is None and not token_number:
            raise QueueStoreError("ticket_id or token_number is required", 400)

        if ticket_id is not None:
            where_sql = "t.id = ?"
            param: Any = ticket_id
        else:
            where_sql = "UPPER(t.token_number) = ?"
            param = str(token_number).strip().upper()

        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT t.id, t.service_id, t.token_number, t.customer_name, t.contact,
                       t.notes, t.status, t.counter_label, t.created_at,
                       t.called_at, t.completed_at, s.code AS service_code,
                       s.name AS service_name, s.avg_service_minutes
                FROM tickets t
                JOIN services s ON s.id = t.service_id
                WHERE {where_sql}
                ORDER BY t.created_at DESC, t.id DESC
                LIMIT 1
                """,
                (param,),
            ).fetchone()
            if not row:
                label = f"#{ticket_id}" if ticket_id is not None else param
                raise QueueStoreError(f"Ticket {label} not found", 404)

            ticket = dict(row)
            service_id = ticket.pop("service_id")
            if ticket["status"] == "waiting":
                ahead = conn.execute(
                    """
                    SELECT COUNT(*) AS ahead
                    FROM tickets
                    WHERE service_id = ? AND status = 'waiting'
                      AND (created_at < ? OR (created_at = ? AND id <= ?))
                    """,
                    (service_id, ticket["created_at"], ticket["created_at"], ticket["id"]),
                ).fetchone()
                position = int(ahead["ahead"] or 1)
            else:
                position = 0

        ticket["position"] = position
        ticket["estimated_wait_minutes"] = position * ticket["avg_service_minutes"]
        return ticket

    def get_queue_history(
        self,
        limit: int = 25,
        service_code: str | None = None,
        status: str | None = None,
        search: str | None = None,
        scope: str = "today",
    ) -> list[dict[str, Any]]:
        bounded_limit = max(1, min(int(limit), 100))
        conditions = []
        params: list[Any] = []

        if status in {"completed", "cancelled"}:
            conditions.append("t.status = ?")
            params.append(status)
        else:
            conditions.append("t.status IN ('completed', 'cancelled')")

        if scope != "all":
            conditions.append("substr(COALESCE(t.completed_at, t.created_at), 1, 10) = date('now')")

        if service_code:
            conditions.append("s.code = ?")
            params.append(service_code.strip().upper())

        if search and search.strip():
            like = f"%{search.strip()}%"
            conditions.append(
                "(t.token_number LIKE ? OR t.customer_name LIKE ? OR t.contact LIKE ? "
                "OR t.notes LIKE ? OR t.counter_label LIKE ? OR t.handled_by LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        where_clause = "WHERE " + " AND ".join(conditions)
        params.append(bounded_limit)

        query = f"""
            SELECT
                t.id, t.token_number, t.customer_name, t.contact, t.notes,
                t.status, t.priority, t.patient_age, t.counter_label,
                t.handled_by, t.handled_role, t.created_at, t.called_at, t.completed_at,
                s.code AS service_code, s.name AS service_name, s.avg_service_minutes
            FROM tickets t
            JOIN services s ON s.id = t.service_id
            {where_clause}
            ORDER BY COALESCE(t.completed_at, t.created_at) DESC, t.id DESC
            LIMIT ?
        """
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["position"] = 0
                item["estimated_wait_minutes"] = 0
                result.append(_enrich_ticket_durations(item))
            return result

    def create_staff_user(
        self,
        username: str,
        full_name: str,
        role: str,
        password: str,
        default_counter: str = "",
        email: str = "",
        department: str = "",
    ) -> dict[str, Any]:
        normalized_username = username.strip().lower()
        normalized_role = role.strip().lower()
        if normalized_role not in STAFF_ROLES:
            raise QueueStoreError(
                f"Invalid role '{normalized_role}'. Expected one of {sorted(STAFF_ROLES)}",
                400,
            )
        counter = default_counter.strip() or DEFAULT_COUNTER_BY_ROLE[normalized_role]
        password_hash = generate_password_hash(password)

        with self._lock, self._connect() as conn:
            if conn.execute(
                "SELECT id FROM staff_users WHERE username = ?",
                (normalized_username,),
            ).fetchone():
                raise QueueStoreError(f"Username '{normalized_username}' is already taken", 409)
            cur = conn.execute(
                """
                INSERT INTO staff_users
                    (username, full_name, email, department, role, default_counter, password_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_username,
                    full_name.strip(),
                    email.strip(),
                    department.strip(),
                    normalized_role,
                    counter,
                    password_hash,
                ),
            )
            row = conn.execute(
                """
                SELECT id, username, full_name, email, department, role,
                       default_counter, is_active, created_at
                FROM staff_users
                WHERE id = ?
                """,
                (cur.lastrowid,),
            ).fetchone()
            conn.commit()
        return PostgresQueueStore._serialize_staff_user(dict(row))

    def authenticate_staff_user(self, username: str, password: str) -> dict[str, Any] | None:
        normalized_username = username.strip().lower()
        if not normalized_username or not password:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, username, full_name, email, department, role,
                       default_counter, password_hash, is_active, created_at
                FROM staff_users
                WHERE username = ?
                """,
                (normalized_username,),
            ).fetchone()
        if not row or not row["is_active"]:
            return None
        if not check_password_hash(row["password_hash"], password):
            return None
        return PostgresQueueStore._serialize_staff_user(dict(row))

    def list_staff_users(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, username, full_name, email, department, role,
                       default_counter, is_active, created_at
                FROM staff_users
                WHERE is_active = 1
                ORDER BY role ASC, full_name ASC
                """
            ).fetchall()
            return [PostgresQueueStore._serialize_staff_user(dict(row)) for row in rows]
