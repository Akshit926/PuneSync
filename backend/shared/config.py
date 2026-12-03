"""PuneSync shared configuration.

Loads environment variables cleanly and exposes helper flags used across the
backend microservices. All values fall back to sensible development defaults so
the application can run without any cloud credentials (Stage 1 in-memory mode).
"""

import os
from pathlib import Path

# Load .env from the repository root so os.getenv picks it up regardless of
# how Uvicorn is launched (CLI, Docker, Cloud Run, etc.).
try:
    from dotenv import load_dotenv

    _ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
    if _ENV_PATH.is_file():
        load_dotenv(dotenv_path=_ENV_PATH, override=False)
except Exception:
    # python-dotenv may not be installed; os.environ still works for vars
    # injected by the shell / Docker / Cloud Run.
    pass


def _get_env(key: str, default: str = "") -> str:
    """Read an environment variable, returning ``default`` when unset."""
    return os.environ.get(key, default)


def _get_env_int(key: str, default: int) -> int:
    """Read an environment variable as int, returning ``default`` when unset or invalid."""
    try:
        return int(_get_env(key, str(default)) or str(default))
    except (ValueError, TypeError):
        return default


def _get_env_list(key: str, default: list) -> list:
    """Read a comma-separated environment variable as a list."""
    val = _get_env(key, "")
    if not val:
        return list(default)
    return [v.strip() for v in val.split(",") if v.strip()]


# External service credentials / endpoints
GEMINI_API_KEY: str = _get_env("GEMINI_API_KEY", "")
FIREBASE_CREDENTIALS_PATH: str = _get_env("FIREBASE_CREDENTIALS_PATH", "")

# Server / runtime settings
PORT: int = _get_env_int("PORT", 8080)
ENV: str = _get_env("ENV", "development")

# --- Stage 5B: Time-decay consensus & ML retrain tuning ---
# Exponential decay weight for rider pulse consensus: weight = exp(-DECAY * age_mins)
PULSE_DECAY_CONSTANT: float = float(_get_env("PULSE_DECAY_CONSTANT", "0.1") or "0.1")
PULSE_TTL_MINS: int = _get_env_int("PULSE_TTL_MINS", 30)
PULSE_CONFIDENCE_HIGH: float = float(_get_env("PULSE_CONFIDENCE_HIGH", "0.7") or "0.7")
PULSE_CONFIDENCE_MED: float = float(_get_env("PULSE_CONFIDENCE_MED", "0.4") or "0.4")

# Departure optimization candidate offsets (minutes)
DEPARTURE_OFFSETS: list = _get_env_list("DEPARTURE_OFFSETS", [-25, -15, 0, 15])

# --- Stage 5B: Production middleware / rate limiting ---
RATE_LIMIT_CAPACITY: int = _get_env_int("RATE_LIMIT_CAPACITY", 10)
RATE_LIMIT_REFILL_RATE: float = float(_get_env("RATE_LIMIT_REFILL_RATE", "1.0") or "1.0")
CORS_ORIGINS: list = _get_env_list("CORS_ORIGINS", ["*"])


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
    "PULSE_DECAY_CONSTANT",
    "PULSE_TTL_MINS",
    "PULSE_CONFIDENCE_HIGH",
    "PULSE_CONFIDENCE_MED",
    "DEPARTURE_OFFSETS",
    "RATE_LIMIT_CAPACITY",
    "RATE_LIMIT_REFILL_RATE",
    "CORS_ORIGINS",
]
