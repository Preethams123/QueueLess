"""Unit tests for PostgresQueueStore SQL interactions using mocked psycopg connections."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from app.db import PostgresQueueStore, QueueStoreError


def _mock_psycopg(fetchone_values=None, fetchall_values=None):
    cur = MagicMock()
    if fetchone_values is not None:
        cur.fetchone.side_effect = list(fetchone_values)
    if fetchall_values is not None:
        cur.fetchall.side_effect = list(fetchall_values)

    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cur

    fake_psycopg = MagicMock()
    fake_psycopg.connect.return_value = conn
    return fake_psycopg, conn, cur


class PostgresQueueStoreTests(unittest.TestCase):
    """Verify SQL flow and error handling in PostgresQueueStore."""

    def setUp(self) -> None:
        self.store = PostgresQueueStore("postgresql://user:pass@localhost:5432/queueless")

    def test_postgres_health_check(self) -> None:
        fake_psycopg, _, _ = _mock_psycopg(fetchone_values=[{"ok": 1}])
        with patch("app.db.psycopg", fake_psycopg):
            self.assertTrue(self.store.health_check())

    def test_postgres_create_ticket_raises_for_unknown_service(self) -> None:
        fake_psycopg, _, _ = _mock_psycopg(fetchone_values=[None])
        with patch("app.db.psycopg", fake_psycopg):
            with self.assertRaises(QueueStoreError) as ctx:
                self.store.create_ticket(service_code="NOPE", customer_name="Sam")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_postgres_create_ticket_formats_token(self) -> None:
        now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        fake_psycopg, conn, cur = _mock_psycopg(
            fetchone_values=[
                {
                    "id": 1,
                    "code": "GEN",
                    "name": "General Inquiries",
                    "prefix": "A",
                    "avg_service_minutes": 5,
                },
                {"count_today": 3},
                {
                    "id": 10,
                    "token_number": "A-004",
                    "customer_name": "Sam",
                    "contact": "",
                    "notes": "",
                    "status": "waiting",
                    "counter_label": "",
                    "created_at": now,
                    "called_at": None,
                },
                {"ahead": 2},
            ]
        )
        with patch("app.db.psycopg", fake_psycopg):
            ticket = self.store.create_ticket(service_code="gen", customer_name="Sam")

        self.assertEqual(ticket["token_number"], "A-004")
        self.assertEqual(ticket["position"], 2)
        self.assertEqual(ticket["estimated_wait_minutes"], 10)
        conn.commit.assert_called_once()
        self.assertEqual(cur.execute.call_count, 5)
        self.assertIn("pg_advisory_xact_lock", cur.execute.call_args_list[1].args[0])

    def test_postgres_snapshot_computes_per_service_positions(self) -> None:
        now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        fake_psycopg, _, _ = _mock_psycopg(
            fetchall_values=[
                [
                    {
                        "id": 1,
                        "token_number": "A-001",
                        "customer_name": "Asha",
                        "contact": "",
                        "notes": "",
                        "status": "waiting",
                        "counter_label": "",
                        "created_at": now,
                        "called_at": None,
                        "service_code": "GEN",
                        "service_name": "General Inquiries",
                        "avg_service_minutes": 5,
                    },
                    {
                        "id": 2,
                        "token_number": "T-001",
                        "customer_name": "Ravi",
                        "contact": "",
                        "notes": "",
                        "status": "waiting",
                        "counter_label": "",
                        "created_at": now,
                        "called_at": None,
                        "service_code": "SUP",
                        "service_name": "Technical Support",
                        "avg_service_minutes": 10,
                    },
                ]
            ],
            fetchone_values=[{"total_waiting": 2, "total_serving": 0, "completed_today": 1}],
        )
        with patch("app.db.psycopg", fake_psycopg):
            snapshot = self.store.get_queue_snapshot()

        self.assertEqual(snapshot["tickets"][0]["position"], 1)
        self.assertEqual(snapshot["tickets"][0]["estimated_wait_minutes"], 5)
        self.assertEqual(snapshot["tickets"][1]["position"], 1)
        self.assertEqual(snapshot["tickets"][1]["estimated_wait_minutes"], 10)
        self.assertEqual(
            snapshot["stats"],
            {"total_waiting": 2, "total_serving": 0, "completed_today": 1},
        )

    def test_postgres_update_ticket_rejects_terminal_conflict(self) -> None:
        fake_psycopg, _, _ = _mock_psycopg(
            fetchone_values=[{"id": 7, "status": "completed", "service_id": 1}]
        )
        with patch("app.db.psycopg", fake_psycopg):
            with self.assertRaises(QueueStoreError) as ctx:
                self.store.update_ticket_status(ticket_id=7, new_status="cancelled")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_postgres_delete_ticket_returns_removed_ticket(self) -> None:
        now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        fake_psycopg, conn, _ = _mock_psycopg(
            fetchone_values=[
                {
                    "id": 3,
                    "token_number": "A-003",
                    "customer_name": "Meera",
                    "contact": "",
                    "notes": "",
                    "status": "serving",
                    "counter_label": "Counter 1",
                    "created_at": now,
                    "called_at": now,
                    "completed_at": None,
                    "service_code": "GEN",
                    "service_name": "General Inquiries",
                    "avg_service_minutes": 5,
                }
            ]
        )
        with patch("app.db.psycopg", fake_psycopg):
            deleted = self.store.delete_ticket(3)

        self.assertEqual(deleted["token_number"], "A-003")
        conn.commit.assert_called_once()

    def test_postgres_create_and_authenticate_staff_user(self) -> None:
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        from werkzeug.security import generate_password_hash

        fake_psycopg, conn, _ = _mock_psycopg(
            fetchone_values=[
                None,
                {
                    "id": 1,
                    "username": "dr.rao",
                    "full_name": "Dr. Rao",
                    "role": "doctor",
                    "default_counter": "Consultation 2",
                    "is_active": True,
                    "created_at": now,
                },
                {
                    "id": 1,
                    "username": "dr.rao",
                    "full_name": "Dr. Rao",
                    "role": "doctor",
                    "default_counter": "Consultation 2",
                    "password_hash": generate_password_hash("clinicpass"),
                    "is_active": True,
                    "created_at": now,
                },
            ]
        )
        with patch("app.db.psycopg", fake_psycopg):
            created = self.store.create_staff_user(
                username="dr.rao",
                full_name="Dr. Rao",
                role="doctor",
                password="clinicpass",
                default_counter="Consultation 2",
            )
            authed = self.store.authenticate_staff_user("dr.rao", "clinicpass")

        self.assertEqual(created["role_label"], "Doctor")
        self.assertIsNotNone(authed)
        self.assertEqual(authed["username"], "dr.rao")
        self.assertNotIn("password_hash", authed)
        conn.commit.assert_called_once()
