"""Model choices and other non-secret settings edited in the UI, with .env as the fallback."""

import re

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AppSetting

MODELS_KEY = "llm_models"
PROVIDERS = ("anthropic", "openai", "lm_studio")
MAX_MODELS = 12
_MODEL_RE = re.compile(
    r"^(?:(?:anthropic|openai)/[A-Za-z0-9._:\-]{1,100}"
    # lm_studio/<server id>/<model id>; LM Studio model ids may contain "/" and "@".
    r"|lm_studio/[a-z0-9][a-z0-9-]{0,31}/[A-Za-z0-9._:@\-][A-Za-z0-9._:@/\-]{0,159})$"
)


def _get(session: Session, key: str) -> object | None:
    row = session.get(AppSetting, key, populate_existing=True)
    return row.value if row else None


def _put(session: Session, key: str, value: object) -> None:
    stmt = insert(AppSetting).values(key=key, value=value)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    )


def enabled_models(session: Session) -> list[str]:
    """UI-managed list if set, else LLM_MODELS from .env. The first entry is the default.
    Entries for providers the app no longer has (e.g. the old Ollama ones) are dropped."""
    stored = _get(session, MODELS_KEY)
    if isinstance(stored, list):
        kept = [str(m) for m in stored if _MODEL_RE.match(str(m))]
        if kept:
            return kept
    kept = [m for m in get_settings().llm_models if _MODEL_RE.match(m)]
    return kept or ["anthropic/claude-sonnet-5-5"]


def validate_models(models: list[str]) -> list[str]:
    cleaned = list(dict.fromkeys(m.strip() for m in models))
    if not cleaned:
        raise ValueError("Enable at least one model.")
    if len(cleaned) > MAX_MODELS:
        raise ValueError(f"Enable at most {MAX_MODELS} models.")
    bad = [m for m in cleaned if not _MODEL_RE.match(m)]
    if bad:
        raise ValueError(
            f"Use provider/model, with provider one of {', '.join(PROVIDERS)}: {', '.join(bad)}"
        )
    return cleaned


def set_models(session: Session, models: list[str]) -> list[str]:
    cleaned = validate_models(models)
    _put(session, MODELS_KEY, cleaned)
    return cleaned


def drop_server_models(session: Session, server_ids: list[str]) -> None:
    """Forget the enabled models of LM Studio servers that were removed. If none are left, the
    stored list is cleared and the .env default applies again."""
    if not server_ids:
        return
    prefixes = tuple(f"lm_studio/{sid}/" for sid in server_ids)
    stored = _get(session, MODELS_KEY)
    if not isinstance(stored, list):
        return
    _put(session, MODELS_KEY, [m for m in stored if not str(m).startswith(prefixes)])
