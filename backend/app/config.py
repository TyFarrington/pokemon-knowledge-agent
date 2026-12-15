import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
# The desktop app (which sets DESKTOP_API_TOKEN) never reads a .env file: its keys live only in the
# OS credential store, and a .env that ended up next to an installed copy must not be picked up.
ENV_FILE = None if os.environ.get("DESKTOP_API_TOKEN") else REPO_ROOT / ".env"
# Dev and tests keep both SQLite files here (gitignored); the desktop app points elsewhere.
DATA_DIR = REPO_ROOT / "backend" / ".data"

# Provider API keys (ANTHROPIC_API_KEY, OPENAI_API_KEY, …) are read by LiteLLM straight from the
# process environment, so make .env visible there too. Real environment variables still win.
if ENV_FILE is not None:
    load_dotenv(ENV_FILE, override=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # reference.db: the Pokémon facts and semantic index, built by `python -m app.ingest` and only
    # ever read by the app. user.db: this person's chats and settings (Alembic migrations).
    reference_db: Path = DATA_DIR / "reference.db"
    user_db: Path = DATA_DIR / "user.db"
    frontend_origin: str = "http://localhost:3000"
    # Set only by the desktop app: every request must then carry it (app/desktop_auth.py).
    desktop_api_token: SecretStr | None = None

    # LiteLLM model strings: "<provider>/<model>". The first is the default; the chat UI may only
    # choose from this list, so arbitrary providers can't be invoked through the API.
    llm_models: list[str] = ["anthropic/claude-sonnet-5-5"]
    agent_max_steps: int = 8
    # Operational limits on model calls (PR A, app/agent/limits.py). They bound one request
    # or one run; they aren't spending limits. LM Studio ("local") gets longer: slow local models.
    llm_timeout_cloud_s: float = Field(default=120, gt=0, le=3600)
    llm_timeout_local_s: float = Field(default=300, gt=0, le=3600)
    llm_max_tokens: int = Field(default=2048, ge=1, le=128_000)
    llm_retries: int = Field(default=2, ge=0, le=5)  # only before the first streamed token
    llm_concurrency_cloud: int = Field(default=2, ge=1, le=16)  # across cloud providers
    llm_concurrency_local: int = Field(default=1, ge=1, le=16)  # per LM Studio server
    llm_requests_per_minute: int = Field(default=30, ge=1, le=600)
    # Evaluator trace capture, in bytes of compact JSON. Production defaults stay until
    # the capture-budget benchmark (tools/trace_budget_benchmark.py) has been reviewed.
    trace_tool_result_bytes: int = Field(default=256_000, ge=1_000, le=16_000_000)
    trace_turn_evidence_bytes: int = Field(default=1_000_000, ge=1_000, le=64_000_000)


@lru_cache
def get_settings() -> Settings:
    return Settings()
