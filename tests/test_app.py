"""API and UI route tests for QueueLess."""

from __future__ import annotations

import unittest

from app import create_app
from tests.fakes import InMemoryQueueStore


class QueueLessApiTests(unittest.TestCase):
    """End-to-end Flask test client tests using InMemoryQueueStore."""

    def setUp(self) -> None:
        self.store = InMemoryQueueStore()
        self.app = create_app({"TESTING": True, "STAFF_PASSWORD": "test-pass"}, queue_store=self.store)
        self.client = self.app.test_client()

    def login(self, password="test-pass"):
        return self.client.post("/staff/login", data={"password": password})

    def test_staff_protection(self) -> None:
        self.client.post("/api/queue", json={"service_code": "GEN", "customer_name": "Asha"})
        self.assertEqual(self.client.post("/api/queue/call-next", json={}).status_code, 401)
        self.assertEqual(self.client.patch("/api/queue/1", json={"status": "cancelled"}).status_code, 401)
        self.assertEqual(self.client.delete("/api/queue/1").status_code, 401)
        self.assertEqual(self.client.get("/api/queue/history").status_code, 401)
        self.assertEqual(self.client.delete("/api/queue/history").status_code, 401)
        self.assertEqual(
            self.client.post("/api/services", json={"code": "VIP", "name": "Priority", "prefix": "V"}).status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/staff/users").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/staff/users",
                json={"username": "doc2", "full_name": "Dr. Two", "role": "doctor", "password": "secret123"},
            ).status_code,
            401,
        )
        public = self.client.get("/api/queue").get_json()["tickets"][0]
        self.assertNotIn("customer_name", public)
        self.assertEqual(self.login("wrong").status_code, 401)
        self.assertEqual(self.login().status_code, 302)
        private = self.client.get("/api/queue").get_json()["tickets"][0]
        self.assertEqual(private["customer_name"], "Asha")

    def test_index_and_login_render_html_with_security_headers(self) -> None:
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"QueueLess", res.data)
        self.assertIn(b"Join a Virtual Queue", res.data)
        self.assertIn(b"Track a token", res.data)
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "SAMEORIGIN")

        login_res = self.client.get("/staff/login")
        self.assertEqual(login_res.status_code, 200)
        self.assertIn(b"Staff login", login_res.data)

        self.login()
        already_logged_in = self.client.get("/staff/login")
        self.assertEqual(already_logged_in.status_code, 302)

    def test_health_endpoint_healthy_and_unhealthy(self) -> None:
        ok_res = self.client.get("/health")
        self.assertEqual(ok_res.status_code, 200)
        self.assertEqual(ok_res.get_json(), {"status": "healthy", "database": "connected"})

        self.store.healthy = False
        down_res = self.client.get("/health")
        self.assertEqual(down_res.status_code, 503)
        self.assertEqual(down_res.get_json()["status"], "unhealthy")

    def test_list_services(self) -> None:
        res = self.client.get("/api/services")
        self.assertEqual(res.status_code, 200)
        services = res.get_json()["services"]
        self.assertEqual([s["code"] for s in services], ["GEN", "BIL", "SUP"])

    def test_join_queue_validation_and_malformed_json(self) -> None:
        missing_name = self.client.post("/api/queue", json={"service_code": "GEN"})
        self.assertEqual(missing_name.status_code, 400)

        non_object = self.client.post("/api/queue", json=["not", "an", "object"])
        self.assertEqual(non_object.status_code, 400)

        long_contact = self.client.post(
            "/api/queue",
            json={"service_code": "GEN", "customer_name": "Alex", "contact": "x" * 61},
        )
        self.assertEqual(long_contact.status_code, 400)

        long_notes = self.client.post(
            "/api/queue",
            json={"service_code": "GEN", "customer_name": "Alex", "notes": "n" * 256},
        )
        self.assertEqual(long_notes.status_code, 400)

        unknown_service = self.client.post(
            "/api/queue",
            json={"service_code": "XYZ", "customer_name": "Alex"},
        )
        self.assertEqual(unknown_service.status_code, 404)

    def test_per_service_positions_and_wait_estimates(self) -> None:
        t_gen = self.client.post("/api/queue", json={"service_code": "GEN", "customer_name": "Asha"}).get_json()["ticket"]
        t_sup = self.client.post("/api/queue", json={"service_code": "SUP", "customer_name": "Ravi"}).get_json()["ticket"]
        self.assertEqual(t_gen["position"], 1)
        self.assertEqual(t_sup["position"], 1)
        self.assertEqual(t_sup["estimated_wait_minutes"], 10)

        snapshot = self.client.get("/api/queue").get_json()
        by_token = {t["token_number"]: t for t in snapshot["tickets"]}
        self.assertEqual(by_token["A-001"]["position"], 1)
        self.assertEqual(by_token["T-001"]["position"], 1)
        self.assertEqual(by_token["T-001"]["estimated_wait_minutes"], 10)

    def test_visitor_ticket_lookup_and_self_cancel(self) -> None:
        created = self.client.post(
            "/api/queue",
            json={"service_code": "BIL", "customer_name": "Meera", "notes": "Invoice question"},
        ).get_json()
        ticket = created["ticket"]
        receipt_token = created["receipt_token"]

        # Public token lookup omits PII
        public_lookup = self.client.get(f"/api/tickets/by-token/{ticket['token_number']}")
        self.assertEqual(public_lookup.status_code, 200)
        self.assertNotIn("customer_name", public_lookup.get_json()["ticket"])
        self.assertEqual(public_lookup.get_json()["ticket"]["position"], 1)

        # Lookup with valid receipt_token includes own details
        owner_lookup = self.client.get(f"/api/tickets/{ticket['id']}?receipt_token={receipt_token}")
        self.assertEqual(owner_lookup.status_code, 200)
        self.assertEqual(owner_lookup.get_json()["ticket"]["customer_name"], "Meera")

        # Cancel without valid receipt_token is rejected
        bad_cancel = self.client.post(
            f"/api/tickets/{ticket['id']}/cancel",
            json={"receipt_token": "invalid"},
        )
        self.assertEqual(bad_cancel.status_code, 401)

        # Cancel with valid receipt_token succeeds
        ok_cancel = self.client.post(
            f"/api/tickets/{ticket['id']}/cancel",
            json={"receipt_token": receipt_token},
        )
        self.assertEqual(ok_cancel.status_code, 200)
        self.assertEqual(ok_cancel.get_json()["ticket"]["status"], "cancelled")

    def test_full_queue_lifecycle(self) -> None:
        self.login()
        t1 = self.client.post(
            "/api/queue",
            json={"service_code": "GEN", "customer_name": "Asha", "contact": "555-1000"},
        )
        self.assertEqual(t1.status_code, 201)
        ticket1 = t1.get_json()["ticket"]
        self.assertEqual(ticket1["token_number"], "A-001")
        self.assertEqual(ticket1["position"], 1)

        t2 = self.client.post(
            "/api/queue",
            json={"service_code": "GEN", "customer_name": "Rohan"},
        )
        self.assertEqual(t2.status_code, 201)
        ticket2 = t2.get_json()["ticket"]
        self.assertEqual(ticket2["token_number"], "A-002")
        self.assertEqual(ticket2["position"], 2)

        call_res = self.client.post(
            "/api/queue/call-next",
            json={"service_code": "GEN", "counter_label": "Counter 2"},
        )
        self.assertEqual(call_res.status_code, 200)
        served = call_res.get_json()["ticket"]
        self.assertEqual(served["token_number"], "A-001")
        self.assertEqual(served["status"], "serving")
        self.assertEqual(served["counter_label"], "Counter 2")

        # Return to waiting and call again
        requeue_res = self.client.patch(
            f"/api/queue/{served['id']}",
            json={"status": "waiting"},
        )
        self.assertEqual(requeue_res.status_code, 200)
        self.assertEqual(requeue_res.get_json()["ticket"]["status"], "waiting")

        call_again = self.client.post(
            "/api/queue/call-next",
            json={"service_code": "GEN", "counter_label": "Counter 2"},
        )
        self.assertEqual(call_again.status_code, 200)
        self.assertEqual(call_again.get_json()["ticket"]["token_number"], "A-001")

        complete_res = self.client.patch(
            f"/api/queue/{served['id']}",
            json={"status": "completed"},
        )
        self.assertEqual(complete_res.status_code, 200)
        self.assertEqual(complete_res.get_json()["ticket"]["status"], "completed")

        # Double-completing returns 409 Conflict
        dup_complete = self.client.patch(
            f"/api/queue/{served['id']}",
            json={"status": "completed"},
        )
        self.assertEqual(dup_complete.status_code, 409)

        cancel_res = self.client.patch(
            f"/api/queue/{ticket2['id']}",
            json={"status": "cancelled"},
        )
        self.assertEqual(cancel_res.status_code, 200)
        self.assertEqual(cancel_res.get_json()["ticket"]["status"], "cancelled")

        snapshot = self.client.get("/api/queue").get_json()
        self.assertEqual(snapshot["tickets"], [])
        self.assertEqual(
            snapshot["stats"],
            {"total_waiting": 0, "total_serving": 0, "completed_today": 1},
        )

        history = self.client.get("/api/queue/history?limit=10").get_json()["tickets"]
        self.assertEqual([h["token_number"] for h in history], ["A-002", "A-001"])

    def test_call_next_when_empty(self) -> None:
        self.login()
        res = self.client.post("/api/queue/call-next", json={})
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.get_json()["ticket"])

        bad_service = self.client.post("/api/queue/call-next", json={"service_code": "NOPE"})
        self.assertEqual(bad_service.status_code, 404)

    def test_remove_served_ticket_and_clear_history(self) -> None:
        self.login()
        t1 = self.client.post("/api/queue", json={"service_code": "GEN", "customer_name": "Asha"}).get_json()["ticket"]
        t2 = self.client.post("/api/queue", json={"service_code": "GEN", "customer_name": "Ravi"}).get_json()["ticket"]

        # Call t1 so it is actively serving, then remove it directly
        self.client.post("/api/queue/call-next", json={"service_code": "GEN", "counter_label": "Counter 1"})
        del_serving = self.client.delete(f"/api/queue/{t1['id']}")
        self.assertEqual(del_serving.status_code, 200)
        self.assertTrue(del_serving.get_json()["deleted"])
        self.assertEqual(del_serving.get_json()["ticket"]["token_number"], "A-001")

        # Deleting again yields 404
        self.assertEqual(self.client.delete(f"/api/queue/{t1['id']}").status_code, 404)

        # Call & complete t2, then clear closed history
        self.client.post("/api/queue/call-next", json={"service_code": "GEN", "counter_label": "Counter 1"})
        self.client.patch(f"/api/queue/{t2['id']}", json={"status": "completed"})
        self.assertEqual(len(self.client.get("/api/queue/history").get_json()["tickets"]), 1)

        clear_res = self.client.delete("/api/queue/history")
        self.assertEqual(clear_res.status_code, 200)
        self.assertEqual(clear_res.get_json()["deleted_count"], 1)
        self.assertEqual(self.client.get("/api/queue/history").get_json()["tickets"], [])

    def test_create_service_desk_and_deferred_init(self) -> None:
        self.login()
        created = self.client.post(
            "/api/services",
            json={"code": "VIP", "name": "Priority Desk", "prefix": "V", "avg_service_minutes": 4},
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.get_json()["service"]["code"], "VIP")

        dup = self.client.post(
            "/api/services",
            json={"code": "VIP", "name": "Duplicate", "prefix": "V"},
        )
        self.assertEqual(dup.status_code, 409)

        # Simulate deferred DB initialization recovering on first API request
        calls = {"init": 0}
        self.store.init_schema = lambda **kwargs: calls.__setitem__("init", calls["init"] + 1)
        self.app.extensions["db_needs_init"] = True
        svc_res = self.client.get("/api/services")
        self.assertEqual(svc_res.status_code, 200)
        self.assertEqual(calls["init"], 1)
        self.assertFalse(self.app.extensions["db_needs_init"])

    def test_doctor_nurse_reception_logins_and_account_creation(self) -> None:
        # Built-in role accounts can sign in and pre-fill role badge + default counter
        doc_login = self.client.post(
            "/staff/login",
            data={"username": "doctor", "password": "doctor123"},
        )
        self.assertEqual(doc_login.status_code, 302)
        home_doc = self.client.get("/")
        self.assertIn(b"Doctor", home_doc.data)
        self.assertIn(b"Dr. Maya Lin", home_doc.data)
        self.assertIn(b"Consultation 1", home_doc.data)

        self.client.post("/staff/logout")
        nurse_login = self.client.post(
            "/staff/login",
            data={"username": "nurse", "password": "nurse123"},
        )
        self.assertEqual(nurse_login.status_code, 302)
        home_nurse = self.client.get("/")
        self.assertIn(b"Nurse", home_nurse.data)
        self.assertIn(b"Triage 1", home_nurse.data)

        # Register a new Doctor account via /staff/register
        self.client.post("/staff/logout")
        reg_page = self.client.get("/staff/register")
        self.assertEqual(reg_page.status_code, 200)
        self.assertIn(b"Create staff account", reg_page.data)

        mismatch = self.client.post(
            "/staff/register",
            data={
                "role": "doctor",
                "full_name": "Dr. Arjun Mehta",
                "username": "arjun.mehta",
                "default_counter": "Room 3",
                "password": "password123",
                "confirm_password": "password456",
            },
        )
        self.assertEqual(mismatch.status_code, 400)
        self.assertIn(b"Passwords do not match", mismatch.data)

        created = self.client.post(
            "/staff/register",
            data={
                "role": "doctor",
                "full_name": "Dr. Arjun Mehta",
                "username": "arjun.mehta",
                "email": "arjun@clinic.org",
                "department": "Cardiology",
                "default_counter": "Room 3",
                "password": "password123",
                "confirm_password": "password123",
            },
        )
        self.assertEqual(created.status_code, 302)
        home_new = self.client.get("/")
        self.assertIn(b"Dr. Arjun Mehta", home_new.data)
        self.assertIn(b"Room 3", home_new.data)
        self.assertIn(b"Patient history", home_new.data)

        # Duplicate username fails with 409
        dup_user = self.client.post(
            "/staff/register",
            data={
                "role": "nurse",
                "full_name": "Another User",
                "username": "arjun.mehta",
                "password": "password123",
                "confirm_password": "password123",
            },
        )
        self.assertEqual(dup_user.status_code, 409)

        # Signed-in staff can list & create staff accounts via JSON API
        users_res = self.client.get("/api/staff/users")
        self.assertEqual(users_res.status_code, 200)
        usernames = [u["username"] for u in users_res.get_json()["users"]]
        self.assertIn("doctor", usernames)
        self.assertIn("nurse", usernames)
        self.assertIn("reception", usernames)
        self.assertIn("arjun.mehta", usernames)
        for user in users_res.get_json()["users"]:
            self.assertNotIn("password_hash", user)

        api_create = self.client.post(
            "/api/staff/users",
            json={
                "username": "nurse.priya",
                "full_name": "Nurse Priya Nair",
                "role": "nurse",
                "default_counter": "Triage 2",
                "password": "nursepass99",
            },
        )
        self.assertEqual(api_create.status_code, 201)
        self.assertEqual(api_create.get_json()["user"]["default_counter"], "Triage 2")

    def test_sqlite_store_end_to_end_services_tickets_and_roles(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "SEED_DEMO_ACCOUNTS": True,
            }
        )
        client = app.test_client()

        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json(), {"status": "healthy", "database": "connected"})

        services = client.get("/api/services").get_json()["services"]
        self.assertEqual([s["code"] for s in services], ["GEN", "BIL", "SUP"])

        home = client.get("/")
        self.assertIn(b"General Medicine (OPD)", home.data)
        self.assertIn(b"Billing &amp; Insurance", home.data)
        self.assertIn(b"Nursing Triage &amp; Lab", home.data)

        login = client.post("/staff/login", data={"username": "doctor", "password": "doctor123"})
        self.assertEqual(login.status_code, 302)
        staff_home = client.get("/")
        self.assertIn(b"On-duty clinical team", staff_home.data)
        self.assertIn(b"Add clinic department", staff_home.data)

        t = client.post("/api/queue", json={"service_code": "GEN", "customer_name": "Kiran"}).get_json()["ticket"]
        self.assertEqual(t["token_number"], "A-001")
        served = client.post("/api/queue/call-next", json={"counter_label": "Consultation 1"}).get_json()["ticket"]
        self.assertEqual(served["status"], "serving")
        removed = client.delete(f"/api/queue/{served['id']}")
        self.assertEqual(removed.status_code, 200)

    def test_patient_history_filters_summary_and_clinician_tracking(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "SEED_DEMO_ACCOUNTS": True,
            }
        )
        client = app.test_client()
        client.post("/staff/login", data={"username": "doctor", "password": "doctor123"})

        t1 = client.post(
            "/api/queue",
            json={"service_code": "GEN", "customer_name": "Asha Verma", "notes": "Annual checkup"},
        ).get_json()["ticket"]
        t2 = client.post(
            "/api/queue",
            json={"service_code": "BIL", "customer_name": "Rohan Kapoor", "notes": "Insurance claim"},
        ).get_json()["ticket"]

        called = client.post(
            "/api/queue/call-next",
            json={"service_code": "GEN", "counter_label": "Consultation 1"},
        ).get_json()["ticket"]
        self.assertEqual(called["handled_by"], "Dr. Maya Lin")
        self.assertEqual(called["handled_role"], "Doctor")

        client.patch(f"/api/queue/{t1['id']}", json={"status": "completed"})
        client.patch(f"/api/queue/{t2['id']}", json={"status": "cancelled"})

        hist_all = client.get("/api/queue/history?scope=all").get_json()
        self.assertEqual(len(hist_all["tickets"]), 2)
        self.assertEqual(hist_all["summary"]["total_completed"], 1)
        self.assertEqual(hist_all["summary"]["total_cancelled"], 1)

        hist_completed = client.get("/api/queue/history?status=completed").get_json()
        self.assertEqual([t["customer_name"] for t in hist_completed["tickets"]], ["Asha Verma"])
        self.assertEqual(hist_completed["tickets"][0]["handled_by"], "Dr. Maya Lin")

        hist_search = client.get("/api/queue/history?q=rohan").get_json()
        self.assertEqual([t["customer_name"] for t in hist_search["tickets"]], ["Rohan Kapoor"])

        # Restore cancelled patient back to waiting queue
        restored = client.patch(f"/api/queue/{t2['id']}", json={"status": "waiting"})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.get_json()["ticket"]["status"], "waiting")

    def test_hospital_triage_priority_and_escalation(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "SEED_DEMO_ACCOUNTS": True,
            }
        )
        client = app.test_client()

        routine = client.post(
            "/api/queue",
            json={
                "service_code": "GEN",
                "customer_name": "Sunita Rao",
                "patient_age": "34 yrs",
                "priority": "routine",
                "notes": "Routine checkup",
            },
        ).get_json()["ticket"]
        urgent = client.post(
            "/api/queue",
            json={
                "service_code": "GEN",
                "customer_name": "Vikram Sen",
                "patient_age": "68 yrs",
                "priority": "urgent",
                "notes": "Chest tightness",
            },
        ).get_json()["ticket"]

        self.assertEqual(routine["token_number"], "A-001")
        self.assertEqual(urgent["token_number"], "A-002")
        self.assertEqual(urgent["position"], 1)

        # Public snapshot redacts patient_age and name
        public_snap = client.get("/api/queue").get_json()["tickets"]
        self.assertNotIn("patient_age", public_snap[0])
        self.assertEqual(public_snap[0]["token_number"], "A-002")

        # Staff call-next serves Urgent patient before Routine patient
        client.post("/staff/login", data={"username": "doctor", "password": "doctor123"})
        first_called = client.post(
            "/api/queue/call-next",
            json={"service_code": "GEN", "counter_label": "Consultation 1"},
        ).get_json()["ticket"]
        self.assertEqual(first_called["token_number"], "A-002")
        self.assertEqual(first_called["patient_age"], "68 yrs")

        # Escalate remaining routine patient to urgent
        escalated = client.patch(
            f"/api/queue/{routine['id']}",
            json={"status": "waiting", "priority": "urgent"},
        ).get_json()["ticket"]
        self.assertEqual(escalated["priority"], "urgent")
