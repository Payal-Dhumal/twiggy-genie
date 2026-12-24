from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv_if_present() -> None:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv_if_present()


class Settings(BaseModel):
    env: str = Field(default_factory=lambda: os.getenv("ENV", "development"))
    database_url: str = Field(
        default_factory=lambda: os.getenv("DATABASE_URL", f"sqlite:///{(ROOT_DIR / 'twiggy.db').as_posix()}")
    )
    session_secret: str = Field(
        default_factory=lambda: os.getenv("SESSION_SECRET", "dev-insecure-secret-change-in-production")
    )
    token_ttl_days: int = Field(default_factory=lambda: int(os.getenv("TOKEN_TTL_DAYS", "30")))
    session_ttl_days: int = Field(default_factory=lambda: int(os.getenv("SESSION_TTL_DAYS", "7")))
    public_base_url: str = Field(
        default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
    )
    allowed_hosts_raw: str = Field(
        default_factory=lambda: os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
    )
    sim_speed: float = Field(default_factory=lambda: float(os.getenv("SIM_SPEED", "1.0")))
    llm_base_url: str = Field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    )
    llm_model: str = Field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o-mini"))
    llm_api_key: str = Field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_input_cost_per_1m: float = Field(default_factory=lambda: float(os.getenv("LLM_INPUT_COST_PER_1M", "0.15")))
    llm_output_cost_per_1m: float = Field(default_factory=lambda: float(os.getenv("LLM_OUTPUT_COST_PER_1M", "0.60")))
    fixed_clock_iso: str = Field(default_factory=lambda: os.getenv("FIXED_CLOCK_ISO", ""))
    voice_enabled: bool = Field(
        default_factory=lambda: os.getenv("VOICE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
    )
    stt_provider: str = Field(default_factory=lambda: os.getenv("STT_PROVIDER", "local"))
    data_dir: Path = ROOT_DIR / "data" / "twiggy_genie_v1"

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @property
    def allowed_hosts(self) -> list[str]:
        hosts = [h.strip() for h in self.allowed_hosts_raw.split(",") if h.strip()]
        parsed = urlparse(self.public_base_url)
        if parsed.hostname and parsed.hostname not in hosts:
            hosts.append(parsed.hostname)
        # Ensure mcp transport security accepts both bare hostname and host:* patterns
        expanded: list[str] = []
        for h in hosts:
            if h not in expanded:
                expanded.append(h)
            if ":" not in h and f"{h}:*" not in expanded:
                expanded.append(f"{h}:*")
        return expanded


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
