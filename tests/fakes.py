"""Shared test doubles for QueueLess unit tests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from werkzeug.security import check_password_hash, generate_password_hash

from app.db import (
    DEFAULT_COUNTER_BY_ROLE,
    DEFAULT_SERVICES,
    PRIORITY_ORDER,
    STAFF_ROLES,
    TICKET_PRIORITIES,
    QueueStoreError,
    _enrich_ticket_durations,
    default_staff_accounts,
)


class InMemoryQueueStore:
    """In-memory QueueStore implementation for fast, deterministic unit tests."""

    def __init__(self, healthy: bool = True) -> None:
        self.healthy = healthy
        self._services = [
            {
                "id": idx + 1,
                "code": code,
                "name": name,
                "prefix": prefix,
                "avg_service_minutes": avg_minutes,
            }
            for idx, (code, name, prefix, avg_minutes) in enumerate(DEFAULT_SERVICES)
        ]
        self._tickets: list[dict[str, Any]] = []
        self._next_id = 1
        self._staff_users: list[dict[str, Any]] = []
        self._next_user_id = 1
        for username, full_name, role, default_counter, email, department, raw_password in default_staff_accounts():
            if raw_password:
                self.create_staff_user(
                    username=username,
                    full_name=full_name,
                    role=role,
                    password=raw_password,
                    default_counter=default_counter,
                    email=email,
                    department=department,
                )

    def health_check(self) -> bool:
        return self.healthy

    def list_services(self) -> list[dict[str, Any]]:
        result = []
        for svc in self._services:
            waiting_count = sum(
                1 for t in self._tickets if t["service_code"] == svc["code"] and t["status"] == "waiting"
            )
            serving_count = sum(
                1 for t in self._tickets if t["service_code"] == svc["code"] and t["status"] == "serving"
            )
            result.append({**svc, "waiting_count": waiting_count, "serving_count": serving_count})
        return result

    def create_service(
        self,
        code: str,
        name: str,
        prefix: str,
        avg_service_minutes: int = 5,
    ) -> dict[str, Any]:
        normalized_code = code.strip().upper()
        if any(s["code"] == normalized_code for s in self._services):
            raise QueueStoreError(f"Service code '{normalized_code}' already exists", 409)
        svc = {
            "id": len(self._services) + 1,
            "code": normalized_code,
            "name": name.strip(),
            "prefix": prefix.strip().upper(),
            "avg_service_minutes": avg_service_minutes,
        }
        self._services.append(svc)
        return {**svc, "waiting_count": 0, "serving_count": 0}

    def get_queue_snapshot(self, service_code: str | None = None) -> dict[str, Any]:
        normalized = service_code.strip().upper() if service_code else None
        active = [
            dict(t)
            for t in self._tickets
            if t["status"] in {"waiting", "serving"}
            and (not normalized or t["service_code"] == normalized)
        ]
        active.sort(
            key=lambda t: (
                0 if t["status"] == "serving" else 1,
                PRIORITY_ORDER.get(t.get("priority", "routine"), 2) if t["status"] == "waiting" else 0,
                t["id"],
            )
        )

        positions_by_service: dict[str, int] = {}
        for ticket in active:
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
            "tickets": active,
            "stats": {
                "total_waiting": sum(1 for t in self._tickets if t["status"] == "waiting"),
                "total_serving": sum(1 for t in self._tickets if t["status"] == "serving"),
                "completed_today": sum(1 for t in self._tickets if t["status"] == "completed"),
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
        normalized = service_code.strip().upper()
        service = next((s for s in self._services if s["code"] == normalized), None)
        if not service:
            raise QueueStoreError(f"Unknown service code '{normalized}'", 404)

        normalized_priority = (priority or "routine").strip().lower()
        if normalized_priority not in TICKET_PRIORITIES:
            raise QueueStoreError(
                f"Invalid priority '{normalized_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                400,
            )

        issued_for_service = sum(1 for t in self._tickets if t["service_code"] == normalized)
        token_number = f"{service['prefix']}-{issued_for_service + 1:03d}"
        ticket = {
            "id": self._next_id,
            "token_number": token_number,
            "customer_name": customer_name.strip(),
            "contact": contact.strip(),
            "notes": notes.strip(),
            "status": "waiting",
            "priority": normalized_priority,
            "patient_age": patient_age.strip(),
            "counter_label": "",
            "handled_by": "",
            "handled_role": "",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "called_at": None,
            "completed_at": None,
            "service_code": service["code"],
            "service_name": service["name"],
            "avg_service_minutes": service["avg_service_minutes"],
        }
        self._next_id += 1
        self._tickets.append(ticket)

        waiting_same_service = sorted(
            [t for t in self._tickets if t["service_code"] == normalized and t["status"] == "waiting"],
            key=lambda t: (PRIORITY_ORDER.get(t.get("priority", "routine"), 2), t["id"]),
        )
        position = next(
            (idx + 1 for idx, t in enumerate(waiting_same_service) if t["id"] == ticket["id"]),
            len(waiting_same_service),
        )
        return _enrich_ticket_durations(
            {
                **ticket,
                "position": position,
                "estimated_wait_minutes": position * service["avg_service_minutes"],
            }
        )

    def call_next(
        self,
        service_code: str | None = None,
        counter_label: str = "Counter 1",
        handled_by: str = "",
        handled_role: str = "",
    ) -> dict[str, Any] | None:
        normalized = service_code.strip().upper() if service_code else None
        if normalized and not any(s["code"] == normalized for s in self._services):
            raise QueueStoreError(f"Unknown service code '{normalized}'", 404)

        waiting_candidates = [
            t
            for t in self._tickets
            if t["status"] == "waiting" and (not normalized or t["service_code"] == normalized)
        ]
        waiting_candidates.sort(key=lambda t: (PRIORITY_ORDER.get(t.get("priority", "routine"), 2), t["id"]))
        candidate = waiting_candidates[0] if waiting_candidates else None
        if not candidate:
            return None

        candidate["status"] = "serving"
        candidate["counter_label"] = counter_label.strip() or "Counter 1"
        candidate["called_at"] = datetime.now(timezone.utc).isoformat()
        if handled_by:
            candidate["handled_by"] = handled_by.strip()
        if handled_role:
            candidate["handled_role"] = handled_role.strip()
        return _enrich_ticket_durations({**candidate, "position": 0, "estimated_wait_minutes": 0})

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
        ticket = next((t for t in self._tickets if t["id"] == ticket_id), None)
        if not ticket:
            raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)

        if ticket["status"] in {"completed", "cancelled"} and new_status in {"completed", "cancelled"}:
            raise QueueStoreError(f"Ticket #{ticket_id} is already {ticket['status']}", 409)

        if priority is not None:
            norm_priority = priority.strip().lower()
            if norm_priority not in TICKET_PRIORITIES:
                raise QueueStoreError(
                    f"Invalid priority '{norm_priority}'. Expected one of {sorted(TICKET_PRIORITIES)}",
                    400,
                )
            ticket["priority"] = norm_priority

        ticket["status"] = new_status
        now = datetime.now(timezone.utc).isoformat()
        if new_status in {"completed", "cancelled"}:
            ticket["completed_at"] = now
            if handled_by and not ticket.get("handled_by"):
                ticket["handled_by"] = handled_by.strip()
            if handled_role and not ticket.get("handled_role"):
                ticket["handled_role"] = handled_role.strip()
        elif new_status == "serving":
            ticket["called_at"] = ticket["called_at"] or now
            ticket["completed_at"] = None
            if counter_label is not None:
                ticket["counter_label"] = counter_label.strip() or "Counter 1"
            if handled_by:
                ticket["handled_by"] = handled_by.strip()
            if handled_role:
                ticket["handled_role"] = handled_role.strip()
        elif new_status == "waiting":
            ticket["called_at"] = None
            ticket["completed_at"] = None
            ticket["counter_label"] = ""
            ticket["handled_by"] = ""
            ticket["handled_role"] = ""

        position = (
            sum(
                1
                for t in self._tickets
                if t["service_code"] == ticket["service_code"]
                and t["status"] == "waiting"
                and t["id"] <= ticket["id"]
            )
            if new_status == "waiting"
            else 0
        )
        return _enrich_ticket_durations(
            {
                **ticket,
                "position": position,
                "estimated_wait_minutes": position * ticket["avg_service_minutes"],
            }
        )

    def delete_ticket(self, ticket_id: int) -> dict[str, Any]:
        index = next((idx for idx, t in enumerate(self._tickets) if t["id"] == ticket_id), None)
        if index is None:
            raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)
        removed = self._tickets.pop(index)
        return {**removed, "position": 0, "estimated_wait_minutes": 0}

    def clear_history(self, service_code: str | None = None) -> int:
        normalized = service_code.strip().upper() if service_code else None
        before = len(self._tickets)
        self._tickets = [
            t
            for t in self._tickets
            if not (
                t["status"] in {"completed", "cancelled"}
                and (not normalized or t["service_code"] == normalized)
            )
        ]
        return before - len(self._tickets)

    def get_ticket_status(
        self,
        ticket_id: int | None = None,
        token_number: str | None = None,
    ) -> dict[str, Any]:
        if ticket_id is None and not token_number:
            raise QueueStoreError("ticket_id or token_number is required", 400)

        if ticket_id is not None:
            ticket = next((t for t in self._tickets if t["id"] == ticket_id), None)
            if not ticket:
                raise QueueStoreError(f"Ticket #{ticket_id} not found", 404)
        else:
            target = str(token_number).strip().upper()
            ticket = next(
                (t for t in reversed(self._tickets) if t["token_number"].upper() == target),
                None,
            )
            if not ticket:
                raise QueueStoreError(f"Ticket {target} not found", 404)

        position = (
            sum(
                1
                for t in self._tickets
                if t["service_code"] == ticket["service_code"]
                and t["status"] == "waiting"
                and t["id"] <= ticket["id"]
            )
            if ticket["status"] == "waiting"
            else 0
        )
        return {
            **ticket,
            "position": position,
            "estimated_wait_minutes": position * ticket["avg_service_minutes"],
        }

    def get_queue_history(
        self,
        limit: int = 25,
        service_code: str | None = None,
        status: str | None = None,
        search: str | None = None,
        scope: str = "today",
    ) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 100))
        normalized = service_code.strip().upper() if service_code else None
        target_statuses = {status.strip().lower()} if status in {"completed", "cancelled"} else {"completed", "cancelled"}
        needle = search.strip().lower() if search else ""

        history = []
        for t in reversed(self._tickets):
            if t["status"] not in target_statuses:
                continue
            if normalized and t["service_code"] != normalized:
                continue
            if needle:
                haystack = " ".join(
                    str(t.get(k) or "")
                    for k in ("token_number", "customer_name", "contact", "notes", "counter_label", "handled_by")
                ).lower()
                if needle not in haystack:
                    continue
            history.append(_enrich_ticket_durations({**t, "position": 0, "estimated_wait_minutes": 0}))
        return history[:bounded]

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
        if any(u["username"] == normalized_username for u in self._staff_users):
            raise QueueStoreError(f"Username '{normalized_username}' is already taken", 409)

        counter = default_counter.strip() or DEFAULT_COUNTER_BY_ROLE[normalized_role]
        user = {
            "id": self._next_user_id,
            "username": normalized_username,
            "full_name": full_name.strip(),
            "email": email.strip(),
            "department": department.strip(),
            "role": normalized_role,
            "role_label": STAFF_ROLES[normalized_role],
            "default_counter": counter,
            "password_hash": generate_password_hash(password),
            "is_active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._next_user_id += 1
        self._staff_users.append(user)
        return {k: v for k, v in user.items() if k != "password_hash"}

    def authenticate_staff_user(self, username: str, password: str) -> dict[str, Any] | None:
        normalized_username = username.strip().lower()
        user = next((u for u in self._staff_users if u["username"] == normalized_username), None)
        if not user or not user["is_active"]:
            return None
        if not check_password_hash(user["password_hash"], password):
            return None
        return {k: v for k, v in user.items() if k != "password_hash"}

    def list_staff_users(self) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in u.items() if k != "password_hash"}
            for u in self._staff_users
            if u["is_active"]
        ]
