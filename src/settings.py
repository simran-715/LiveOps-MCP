import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "outputs" / "cache"
CACHE_PATH = CACHE_DIR / "statuspage.json"

DEFAULT_PAGES = [
    {"id": "github", "name": "GitHub", "base_url": "https://www.githubstatus.com"},
    {"id": "cloudflare", "name": "Cloudflare", "base_url": "https://www.cloudflarestatus.com"},
    {"id": "openai", "name": "OpenAI", "base_url": "https://status.openai.com"},
    {"id": "stripe", "name": "Stripe", "base_url": "https://www.stripestatus.com"},
    {"id": "discord", "name": "Discord", "base_url": "https://discordstatus.com"},
    {"id": "datadog", "name": "Datadog", "base_url": "https://status.datadoghq.com"},
    {"id": "dropbox", "name": "Dropbox", "base_url": "https://status.dropbox.com"},
    {"id": "zoom", "name": "Zoom", "base_url": "https://status.zoom.us"},
]

GROQ_HELP = (
    "GROQ_API_KEY is required for natural-language questions. "
    "The live board does not need it."
)


def load_env() -> None:
    load_dotenv()


def groq_configured() -> bool:
    load_env()
    return bool(os.getenv("GROQ_API_KEY"))


def groq_model() -> str:
    load_env()
    return os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")


def cache_ttl() -> int:
    load_env()
    raw = os.getenv("STATUS_CACHE_TTL", "60")
    try:
        return max(5, int(raw))
    except ValueError:
        return 60


def status_pages() -> list[dict]:
    load_env()
    raw = (os.getenv("STATUS_PAGES") or "").strip()
    if not raw:
        return [dict(page) for page in DEFAULT_PAGES]

    pages = []
    for part in raw.split(","):
        piece = part.strip()
        if not piece or "|" not in piece:
            continue
        name, url = piece.split("|", 1)
        name = name.strip()
        url = url.strip().rstrip("/")
        if not name or not url.startswith("https://"):
            continue
        slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")
        pages.append({"id": slug or name.lower(), "name": name, "base_url": url})
    return pages or [dict(page) for page in DEFAULT_PAGES]
