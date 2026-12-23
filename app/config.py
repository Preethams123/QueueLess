"""Application configuration for QueueLess."""

import os


class Config:
    """Default configuration loaded from environment variables."""

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
    DATABASE_URL = os.getenv(
        "DATABASE_URL",
        "postgresql://queueless:queueless@localhost:5432/queueless",
    )
    SQLITE_PATH = os.getenv("SQLITE_PATH", os.path.join("instance", "queueless.db"))
    # Staff actions stay disabled while this is empty unless a staff user logs in.
    STAFF_PASSWORD = os.getenv("STAFF_PASSWORD", "")
    STAFF_REGISTRATION_CODE = os.getenv("STAFF_REGISTRATION_CODE", "")
    SEED_DEMO_ACCOUNTS = os.getenv(
        "SEED_DEMO_ACCOUNTS",
        "false" if os.getenv("APP_ENV", "development").lower() == "production" else "true",
    ).lower() == "true"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    MAX_CONTENT_LENGTH = 64 * 1024
    APP_ENV = os.getenv("APP_ENV", "development")
    AUTO_INIT_DB = os.getenv("AUTO_INIT_DB", "true").lower() == "true"
