"""PuneSync shared configuration.

Loads environment variables cleanly and exposes helper flags used across the
backend microservices. All values fall back to sensible development defaults so
the application can run without any cloud credentials (Stage 1 in-memory mode).
"""

import os


def _get_env(key: str, default: str = "") -> str:
    """Read an environment variable, returning ``default`` when unset."""
    return os.environ.get(key, default)


# External service credentials / endpoints
GEMINI_API_KEY: str = _get_env("GEMINI_API_KEY", "")
FIREBASE_CREDENTIALS_PATH: str = _get_env("FIREBASE_CREDENTIALS_PATH", "")

# Server / runtime settings
PORT: int = int(_get_env("PORT", "8080") or "8080")
ENV: str = _get_env("ENV", "development")


def is_gemini_configured() -> bool:
    """Return True when a Gemini API key is present."""
    return bool(GEMINI_API_KEY)


def is_firebase_configured() -> bool:
    """Return True when a valid Firebase service account JSON path is set."""
    return bool(FIREBASE_CREDENTIALS_PATH) and os.path.isfile(FIREBASE_CREDENTIALS_PATH)


__all__ = [
    "GEMINI_API_KEY",
    "FIREBASE_CREDENTIALS_PATH",
    "PORT",
    "ENV",
    "is_gemini_configured",
    "is_firebase_configured",
]
