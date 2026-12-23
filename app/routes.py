"""HTTP routes and API endpoints for QueueLess."""

from __future__ import annotations

import hashlib
import hmac
import re
from functools import wraps
from typing import Any

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.db import DEFAULT_COUNTER_BY_ROLE, STAFF_ROLES, TICKET_PRIORITIES, QueueStoreError

bp = Blueprint("queueless", __name__)

PRIVATE_TICKET_FIELDS = ("customer_name", "contact", "notes", "patient_age")
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")


def _store():
    return current_app.extensions["queue_store"]


def _is_staff() -> bool:
    if session.get("staff") is not True:
        return False
    return bool(session.get("staff_user")) or bool(current_app.config["STAFF_PASSWORD"])


def _current_staff_user() -> dict[str, Any] | None:
    if not _is_staff():
        return None
    user = session.get("staff_user")
    if isinstance(user, dict) and user.get("username"):
        return user
    return {
        "username": "staff",
        "full_name": "Staff counter",
        "role": "staff",
        "role_label": "Staff",
        "default_counter": "Counter 1",
    }


def _json_payload() -> dict[str, Any]:
    """Parse JSON request body as a dictionary or raise a 400 QueueStoreError."""
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        return {}
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise QueueStoreError("Request body must be a JSON object", 400)
    return data


def _ticket_receipt_token(ticket: dict[str, Any]) -> str:
    """Create a stateless HMAC receipt token for visitor self-service lookup/cancel."""
    secret = str(current_app.config["SECRET_KEY"]).encode("utf-8")
    message = f"{ticket.get('id')}:{ticket.get('token_number')}:{ticket.get('created_at')}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()[:24]


def _redact_ticket(ticket: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ticket.items() if k not in PRIVATE_TICKET_FIELDS}


def _has_valid_receipt(ticket: dict[str, Any]) -> bool:
    provided = (
        request.headers.get("X-Receipt-Token")
        or request.args.get("receipt_token")
        or ((request.get_json(silent=True) or {}).get("receipt_token") if request.is_json else None)
    )
    if not isinstance(provided, str) or not provided.strip():
        return False
    expected = _ticket_receipt_token(ticket)
    return hmac.compare_digest(provided.strip(), expected)


def staff_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_staff():
            return jsonify({"error": "Staff login required"}), 401
        return view(*args, **kwargs)

    return wrapped


def _render_auth(mode: str = "login", error: str | None = None, status_code: int = 200, form_data: dict[str, Any] | None = None):
    return (
        render_template(
            "login.html",
            mode=mode,
            error=error,
            roles=STAFF_ROLES,
            default_counters=DEFAULT_COUNTER_BY_ROLE,
            show_demo_hint=bool(current_app.config.get("SEED_DEMO_ACCOUNTS", True)),
            requires_reg_code=bool(current_app.config.get("STAFF_REGISTRATION_CODE")),
            form_data=form_data or {},
        ),
        status_code,
    )


@bp.route("/staff/login", methods=["GET", "POST"])
def staff_login():
    if request.method == "GET" and _is_staff():
        return redirect(url_for("queueless.index"))

    error = None
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        given = request.form.get("password", "")

        if username:
            try:
                user = _store().authenticate_staff_user(username=username, password=given)
            except Exception:
                return _render_auth(
                    mode="login",
                    error="Database is currently unavailable",
                    status_code=503,
                    form_data={"username": username},
                )
            if user:
                session.clear()
                session["staff"] = True
                session["staff_user"] = user
                return redirect(url_for("queueless.index"))
            error = "Invalid username or password"
        else:
            expected = current_app.config["STAFF_PASSWORD"]
            if expected and hmac.compare_digest(given.encode(), expected.encode()):
                session.clear()
                session["staff"] = True
                session["staff_user"] = {
                    "username": "staff",
                    "full_name": "Staff counter",
                    "role": "staff",
                    "role_label": "Staff",
                    "default_counter": "Counter 1",
                }
                return redirect(url_for("queueless.index"))
            error = "Wrong password" if expected else "Enter your username and password"

    return _render_auth(
        mode="login",
        error=error,
        status_code=401 if error else 200,
        form_data={"username": username},
    )


@bp.route("/staff/register", methods=["GET", "POST"])
def staff_register():
    if request.method == "GET":
        return _render_auth(mode="register")

    full_name = request.form.get("full_name", "").strip()
    username = request.form.get("username", "").strip().lower()
    email = request.form.get("email", "").strip()
    department = request.form.get("department", "").strip()
    role = request.form.get("role", "doctor").strip().lower()
    default_counter = request.form.get("default_counter", "").strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    reg_code = request.form.get("registration_code", "").strip()

    form_data = {
        "full_name": full_name,
        "username": username,
        "email": email,
        "department": department,
        "role": role,
        "default_counter": default_counter,
    }

    expected_reg_code = current_app.config.get("STAFF_REGISTRATION_CODE", "")
    if expected_reg_code and not hmac.compare_digest(reg_code.encode(), expected_reg_code.encode()):
        return _render_auth(mode="register", error="Invalid registration code", status_code=403, form_data=form_data)
    if len(full_name) < 2 or len(full_name) > 80:
        return _render_auth(mode="register", error="Full name must be 2 to 80 characters", status_code=400, form_data=form_data)
    if not USERNAME_RE.match(username):
        return _render_auth(
            mode="register",
            error="Username must be 3-40 lowercase letters, numbers, dots, hyphens, or underscores",
            status_code=400,
            form_data=form_data,
        )
    if email and ("@" not in email or len(email) > 120):
        return _render_auth(mode="register", error="Enter a valid work email address", status_code=400, form_data=form_data)
    if len(department) > 60:
        return _render_auth(mode="register", error="Department must be 60 characters or fewer", status_code=400, form_data=form_data)
    if role not in STAFF_ROLES:
        return _render_auth(mode="register", error="Select Doctor, Nurse, or Reception", status_code=400, form_data=form_data)
    if len(default_counter) > 40:
        return _render_auth(mode="register", error="Counter or room must be 40 characters or fewer", status_code=400, form_data=form_data)
    if len(password) < 6 or len(password) > 128:
        return _render_auth(mode="register", error="Password must be at least 6 characters", status_code=400, form_data=form_data)
    if password != confirm_password:
        return _render_auth(mode="register", error="Passwords do not match", status_code=400, form_data=form_data)

    try:
        user = _store().create_staff_user(
            username=username,
            full_name=full_name,
            role=role,
            password=password,
            default_counter=default_counter,
            email=email,
            department=department,
        )
    except QueueStoreError as exc:
        return _render_auth(mode="register", error=exc.message, status_code=exc.status_code, form_data=form_data)
    except Exception:
        return _render_auth(mode="register", error="Database is currently unavailable", status_code=503, form_data=form_data)

    session.clear()
    session["staff"] = True
    session["staff_user"] = user
    return redirect(url_for("queueless.index"))


@bp.route("/staff/logout", methods=["POST"])
def staff_logout():
    session.clear()
    return redirect(url_for("queueless.index"))


@bp.route("/api/staff/users", methods=["GET"])
@staff_required
def list_staff_users():
    """Return active staff accounts for signed-in staff."""
    return jsonify({"users": _store().list_staff_users()}), 200


@bp.route("/api/staff/users", methods=["POST"])
@staff_required
def create_staff_user_api():
    """Create a new doctor, nurse, or reception account via JSON API."""
    payload = _json_payload()
    full_name = str(payload.get("full_name", "")).strip()
    username = str(payload.get("username", "")).strip().lower()
    email = str(payload.get("email", "")).strip()
    department = str(payload.get("department", "")).strip()
    role = str(payload.get("role", "")).strip().lower()
    default_counter = str(payload.get("default_counter", "")).strip()
    password = str(payload.get("password", ""))

    if len(full_name) < 2 or len(full_name) > 80:
        return jsonify({"error": "full_name must be 2 to 80 characters"}), 400
    if not USERNAME_RE.match(username):
        return jsonify({"error": "username must be 3-40 lowercase alphanumeric/._- characters"}), 400
    if email and ("@" not in email or len(email) > 120):
        return jsonify({"error": "email must be valid and 120 characters or fewer"}), 400
    if len(department) > 60:
        return jsonify({"error": "department must be 60 characters or fewer"}), 400
    if role not in STAFF_ROLES:
        return jsonify({"error": f"role must be one of {sorted(STAFF_ROLES)}"}), 400
    if len(default_counter) > 40:
        return jsonify({"error": "default_counter must be 40 characters or fewer"}), 400
    if len(password) < 6 or len(password) > 128:
        return jsonify({"error": "password must be 6 to 128 characters"}), 400

    user = _store().create_staff_user(
        username=username,
        full_name=full_name,
        role=role,
        password=password,
        default_counter=default_counter,
        email=email,
        department=department,
    )
    return jsonify({"user": user}), 201


@bp.route("/")
def index():
    """Render the QueueLess single-page web interface."""
    try:
        services = _store().list_services()
    except Exception:
        services = []
    staff_flag = _is_staff()
    staff_roster = []
    if staff_flag:
        try:
            staff_roster = _store().list_staff_users()
        except Exception:
            staff_roster = []
    return render_template(
        "index.html",
        staff=staff_flag,
        staff_user=_current_staff_user(),
        services=services,
        staff_roster=staff_roster,
    )


@bp.route("/health")
def health():
    """Application and database health check endpoint for K8s and Jenkins."""
    try:
        db_ok = _store().health_check()
    except Exception as exc:  # pragma: no cover - defensive fallback
        return (
            jsonify({"status": "unhealthy", "database": "unreachable", "detail": str(exc)}),
            503,
        )

    if not db_ok:
        return jsonify({"status": "unhealthy", "database": "down"}), 503

    return jsonify({"status": "healthy", "database": "connected"}), 200


@bp.route("/api/services", methods=["GET"])
def list_services():
    """Return available service desks and queue counts."""
    services = _store().list_services()
    return jsonify({"services": services}), 200


@bp.route("/api/services", methods=["POST"])
@staff_required
def create_service():
    """Create a new service desk."""
    payload = _json_payload()
    code = str(payload.get("code", "")).strip().upper()
    name = str(payload.get("name", "")).strip()
    prefix = str(payload.get("prefix", "")).strip().upper()
    raw_avg = payload.get("avg_service_minutes", 5)

    if not code or len(code) > 10 or not code.isalnum():
        return jsonify({"error": "code must be 1-10 alphanumeric characters"}), 400
    if not name or len(name) > 100:
        return jsonify({"error": "name must be 1-100 characters"}), 400
    if not prefix or len(prefix) > 4 or not prefix.isalnum():
        return jsonify({"error": "prefix must be 1-4 alphanumeric characters"}), 400
    try:
        avg_minutes = int(raw_avg)
    except (TypeError, ValueError):
        return jsonify({"error": "avg_service_minutes must be an integer"}), 400
    if avg_minutes < 1 or avg_minutes > 240:
        return jsonify({"error": "avg_service_minutes must be between 1 and 240"}), 400

    service = _store().create_service(
        code=code,
        name=name,
        prefix=prefix,
        avg_service_minutes=avg_minutes,
    )
    return jsonify({"service": service}), 201


@bp.route("/api/queue", methods=["GET"])
def get_queue():
    """Return active waiting and serving tickets."""
    service_code = request.args.get("service")
    normalized_service = service_code.strip() if service_code else None
    snapshot = _store().get_queue_snapshot(service_code=normalized_service)
    if not _is_staff():
        snapshot["tickets"] = [_redact_ticket(ticket) for ticket in snapshot["tickets"]]
    return jsonify(snapshot), 200


@bp.route("/api/queue", methods=["POST"])
def join_queue():
    """Create a new virtual queue ticket."""
    payload = _json_payload()
    customer_name = str(payload.get("customer_name", "")).strip()
    service_code = str(payload.get("service_code", "")).strip()
    contact = str(payload.get("contact", "")).strip()
    notes = str(payload.get("notes", "")).strip()
    priority = str(payload.get("priority", "routine")).strip().lower() or "routine"
    patient_age = str(payload.get("patient_age", "")).strip()

    if not customer_name:
        return jsonify({"error": "customer_name is required"}), 400
    if len(customer_name) > 120:
        return jsonify({"error": "customer_name must be 120 characters or fewer"}), 400
    if not service_code:
        return jsonify({"error": "service_code is required"}), 400
    if len(service_code) > 10:
        return jsonify({"error": "service_code must be 10 characters or fewer"}), 400
    if len(contact) > 60:
        return jsonify({"error": "contact must be 60 characters or fewer"}), 400
    if len(notes) > 255:
        return jsonify({"error": "notes must be 255 characters or fewer"}), 400
    if len(patient_age) > 20:
        return jsonify({"error": "patient_age must be 20 characters or fewer"}), 400
    if priority not in TICKET_PRIORITIES:
        return jsonify({"error": f"priority must be one of {sorted(TICKET_PRIORITIES)}"}), 400

    ticket = _store().create_ticket(
        service_code=service_code,
        customer_name=customer_name,
        contact=contact,
        notes=notes,
        priority=priority,
        patient_age=patient_age,
    )
    receipt_token = _ticket_receipt_token(ticket)
    return jsonify({"ticket": ticket, "receipt_token": receipt_token}), 201


@bp.route("/api/tickets/<int:ticket_id>", methods=["GET"])
def get_ticket_by_id(ticket_id: int):
    """Look up a single ticket's live status without leaking other visitors' PII."""
    ticket = _store().get_ticket_status(ticket_id=ticket_id)
    if not (_is_staff() or _has_valid_receipt(ticket)):
        ticket = _redact_ticket(ticket)
    return jsonify({"ticket": ticket}), 200


@bp.route("/api/tickets/by-token/<token_number>", methods=["GET"])
def get_ticket_by_token(token_number: str):
    """Look up the latest ticket matching a token number such as A-001."""
    cleaned = token_number.strip().upper()
    if not cleaned or len(cleaned) > 20:
        return jsonify({"error": "Valid token_number is required"}), 400
    ticket = _store().get_ticket_status(token_number=cleaned)
    if not (_is_staff() or _has_valid_receipt(ticket)):
        ticket = _redact_ticket(ticket)
    return jsonify({"ticket": ticket}), 200


@bp.route("/api/tickets/<int:ticket_id>/cancel", methods=["POST"])
def visitor_cancel_ticket(ticket_id: int):
    """Allow a visitor with their receipt_token (or staff) to cancel a waiting ticket."""
    ticket = _store().get_ticket_status(ticket_id=ticket_id)
    is_staff = _is_staff()
    if not is_staff and not _has_valid_receipt(ticket):
        return jsonify({"error": "Valid receipt_token or staff login required"}), 401
    if not is_staff and ticket["status"] != "waiting":
        return jsonify({"error": f"Only waiting tickets can be cancelled (current status: {ticket['status']})"}), 409

    updated = _store().update_ticket_status(ticket_id=ticket_id, new_status="cancelled")
    if not is_staff and not _has_valid_receipt(updated):
        updated = _redact_ticket(updated)
    return jsonify({"ticket": updated}), 200


@bp.route("/api/queue/call-next", methods=["POST"])
@staff_required
def call_next():
    """Advance the next waiting visitor to a counter."""
    payload = _json_payload()
    raw_service = payload.get("service_code")
    service_code = str(raw_service).strip() if raw_service else None
    if service_code and len(service_code) > 10:
        return jsonify({"error": "service_code must be 10 characters or fewer"}), 400

    counter_label = str(payload.get("counter_label", "Counter 1")).strip() or "Counter 1"
    if len(counter_label) > 40:
        return jsonify({"error": "counter_label must be 40 characters or fewer"}), 400

    staff_user = _current_staff_user() or {}
    ticket = _store().call_next(
        service_code=service_code,
        counter_label=counter_label,
        handled_by=staff_user.get("full_name", ""),
        handled_role=staff_user.get("role_label", ""),
    )
    if not ticket:
        return jsonify({"message": "No waiting tickets in queue", "ticket": None}), 200

    return jsonify({"ticket": ticket}), 200


@bp.route("/api/queue/<int:ticket_id>", methods=["PATCH"])
@staff_required
def update_ticket(ticket_id: int):
    """Update ticket status across waiting, serving, completed, or cancelled."""
    payload = _json_payload()
    status = str(payload.get("status", "")).strip().lower()
    if not status:
        return jsonify({"error": "status is required"}), 400

    raw_counter = payload.get("counter_label")
    counter_label: str | None = None
    if raw_counter is not None:
        counter_label = str(raw_counter).strip()
        if len(counter_label) > 40:
            return jsonify({"error": "counter_label must be 40 characters or fewer"}), 400

    raw_priority = payload.get("priority")
    priority: str | None = None
    if raw_priority is not None:
        priority = str(raw_priority).strip().lower()
        if priority not in TICKET_PRIORITIES:
            return jsonify({"error": f"priority must be one of {sorted(TICKET_PRIORITIES)}"}), 400

    staff_user = _current_staff_user() or {}
    ticket = _store().update_ticket_status(
        ticket_id=ticket_id,
        new_status=status,
        counter_label=counter_label,
        handled_by=staff_user.get("full_name", ""),
        handled_role=staff_user.get("role_label", ""),
        priority=priority,
    )
    return jsonify({"ticket": ticket}), 200


@bp.route("/api/queue/<int:ticket_id>", methods=["DELETE"])
@staff_required
def delete_ticket(ticket_id: int):
    """Permanently remove a ticket from the active board or activity log."""
    ticket = _store().delete_ticket(ticket_id=ticket_id)
    return jsonify({"deleted": True, "ticket": ticket}), 200


@bp.route("/api/queue/history", methods=["GET"])
@staff_required
def get_queue_history():
    """Return completed and cancelled patient visits with filters and summary stats."""
    raw_limit = request.args.get("limit", "25")
    try:
        limit = int(raw_limit)
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400

    service_code = request.args.get("service")
    normalized_service = service_code.strip() if service_code else None
    raw_status = (request.args.get("status") or "all").strip().lower()
    status_filter = raw_status if raw_status in {"completed", "cancelled"} else None
    search = (request.args.get("q") or "").strip() or None
    scope = (request.args.get("scope") or "today").strip().lower()
    if scope not in {"today", "all"}:
        scope = "today"

    tickets = _store().get_queue_history(
        limit=limit,
        service_code=normalized_service,
        status=status_filter,
        search=search,
        scope=scope,
    )
    waits = [t["wait_minutes"] for t in tickets if t.get("wait_minutes") is not None]
    services = [t["service_minutes"] for t in tickets if t.get("service_minutes") is not None]
    summary = {
        "total_completed": sum(1 for t in tickets if t["status"] == "completed"),
        "total_cancelled": sum(1 for t in tickets if t["status"] == "cancelled"),
        "avg_wait_minutes": round(sum(waits) / len(waits)) if waits else 0,
        "avg_service_minutes": round(sum(services) / len(services)) if services else 0,
    }
    return jsonify({"tickets": tickets, "summary": summary}), 200


@bp.route("/api/queue/history", methods=["DELETE"])
@staff_required
def clear_queue_history():
    """Remove today's closed (completed/cancelled) tickets from the activity log."""
    service_code = request.args.get("service")
    normalized_service = service_code.strip() if service_code else None
    deleted_count = _store().clear_history(service_code=normalized_service)
    return jsonify({"deleted_count": deleted_count}), 200
