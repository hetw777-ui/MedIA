import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _data_dir() -> Path:
    raw = env("DATA_DIR", str(ROOT / "data"))
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


DATA = _data_dir()
SKILLS_DIR = ROOT / "skills"
STATIC_DIR = ROOT / "app" / "static"

APP_BASE_URL = env("APP_BASE_URL", "http://localhost:8080").rstrip("/")
LLM_API_KEY = env("LLM_API_KEY")
LLM_BASE_URL = env("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = env("LLM_MODEL", "gpt-6.2-sol")
TAVILY_API_KEY = env("TAVILY_API_KEY")
WEB_SEARCH = env("WEB_SEARCH", "auto").lower()
ELEVENLABS_API_KEY = env("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = env("ELEVENLABS_VOICE_ID", "dA8FBAV3PyQ1kS8tHqyE")
ELEVENLABS_MODEL = env("ELEVENLABS_MODEL", "eleven_multilingual_v2")
TIKTOK_CLIENT_KEY = env("TIKTOK_CLIENT_KEY")
TIKTOK_CLIENT_SECRET = env("TIKTOK_CLIENT_SECRET")
TIKTOK_APP_AUDITED = env("TIKTOK_APP_AUDITED", "false").lower() in {"1", "true", "yes", "on"}
WHISPER_MODEL = env("WHISPER_MODEL", "tiny")
WHISPER_ENABLED = env("WHISPER_ENABLED", "auto").lower()
RENDER_PRESET = env("RENDER_PRESET", "veryfast") or "veryfast"


def elevenlabs_keys() -> list[str]:
    """Ordre d'essai : ELEVENLABS_API_KEY, puis ELEVENLABS_API_KEYS. Sans doublon."""
    ordered: list[str] = []
    single = env("ELEVENLABS_API_KEY")
    if single:
        ordered.append(single)
    for part in env("ELEVENLABS_API_KEYS").split(","):
        key = part.strip()
        if key and key not in ordered:
            ordered.append(key)
    return ordered


def demo_mode() -> bool:
    return not LLM_API_KEY


def on_railway() -> bool:
    return bool(env("RAILWAY_ENVIRONMENT") or env("RAILWAY_PUBLIC_DOMAIN") or env("RAILWAY_PROJECT_ID"))


def app_password() -> str | None:
    """Mot de passe simple. En local, `studio` si la variable est vide.
    Sur Railway, l'absence de mot de passe verrouille l'application."""
    value = env("APP_PASSWORD")
    if value:
        return value
    if on_railway():
        return None
    return "studio"


def session_secret() -> str:
    explicit = env("SESSION_SECRET")
    if explicit:
        return explicit
    return (app_password() or "verrouille") + "|tiktok-studio"


def demo_delay_s() -> float:
    try:
        return max(0.0, int(env("DEMO_STREAM_DELAY_MS", "16"))) / 1000.0
    except ValueError:
        return 0.016
