"""Flask application factory for QueueLess."""

from __future__ import annotations

import os
from typing import Any

from flask import Flask, jsonify, request

from app.config import Config
from app.db import PostgresQueueStore, QueueStoreError, SQLiteQueueStore, psycopg
from app.routes import bp


def _sqlite_path_from_url(database_url: str, default_path: str) -> str:
    if database_url.startswith("sqlite:///"):
        return database_url[len("sqlite:///"):] or default_path
    if database_url.startswith("sqlite://"):
        return database_url[len("sqlite://"):] or default_path
    return default_path


def create_app(
    config_override: dict[str, Any] | None = None,
    queue_store: Any | None = None,
) -> Flask:
    """Create and configure the QueueLess Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if config_override:
        app.config.update(config_override)

    app.json.sort_keys = False

    database_url = app.config["DATABASE_URL"]
    seed_demo = app.config.get("SEED_DEMO_ACCOUNTS", True)
    app.extensions["db_needs_init"] = False

    if queue_store is not None:
        store = queue_store
    elif database_url.startswith("sqlite:"):
        store = SQLiteQueueStore(_sqlite_path_from_url(database_url, app.config["SQLITE_PATH"]))
        if app.config.get("AUTO_INIT_DB", True):
            store.init_schema(seed_demo_accounts=seed_demo)
    else:
        store = PostgresQueueStore(database_url)
        if app.config.get("AUTO_INIT_DB", True):
            try:
                store.init_schema(seed_demo_accounts=seed_demo)
            except Exception as exc:
                # If running locally without an explicit DATABASE_URL in env and local Postgres
                # is not running, fall back to a local SQLite store so desks and logins work.
                explicit_pg = "DATABASE_URL" in os.environ or (
                    config_override and "DATABASE_URL" in config_override
                )
                is_prod = str(app.config.get("APP_ENV", "development")).lower() == "production"
                if not explicit_pg and not is_prod:
                    sqlite_store = SQLiteQueueStore(app.config["SQLITE_PATH"])
                    sqlite_store.init_schema(seed_demo_accounts=seed_demo)
                    store = sqlite_store
                    app.logger.info(
                        "Local PostgreSQL unavailable (%s); using SQLite at %s",
                        exc,
                        app.config["SQLITE_PATH"],
                    )
                else:
                    # In Docker/K8s, keep Postgres and retry schema initialization once reachable.
                    app.extensions["db_needs_init"] = True
                    app.logger.warning("Deferred database initialization: %s", exc)

    app.extensions["queue_store"] = store

    @app.before_request
    def ensure_database_initialized():
        if not app.extensions.get("db_needs_init"):
            return None
        if request.path.startswith("/static/") or request.path == "/health":
            return None
        try:
            app.extensions["queue_store"].init_schema(seed_demo_accounts=seed_demo)
            app.extensions["db_needs_init"] = False
        except Exception as exc:
            app.logger.warning("Database still unavailable during deferred init: %s", exc)
            if request.path.startswith("/api/"):
                return jsonify({"error": "Database is currently unavailable"}), 503
        return None

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.errorhandler(QueueStoreError)
    def handle_store_error(exc: QueueStoreError):
        return jsonify({"error": exc.message}), exc.status_code

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(413)
    def handle_http_error(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": exc.description or "Request error"}), exc.code or 400
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        if psycopg is not None and isinstance(exc, psycopg.OperationalError):
            app.logger.warning("PostgreSQL connection error: %s", exc)
            if request.path.startswith("/api/"):
                return jsonify({"error": "Database is currently unavailable"}), 503
        app.logger.exception("Unhandled application error: %s", exc)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error"}), 500
        return "Internal server error", 500

    app.register_blueprint(bp)
    return app
