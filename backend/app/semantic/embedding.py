"""Pinned local CPU embeddings. Only the rebuild command may download model files."""

import math
from functools import lru_cache

from fastembed import TextEmbedding
from huggingface_hub import snapshot_download

from app.config import REPO_ROOT

MODEL_NAME = "BAAI/bge-small-en-v1.5"
MODEL_REPOSITORY = "Qdrant/bge-small-en-v1.5-onnx-Q"
MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
MODEL_ID = f"{MODEL_NAME}@{MODEL_REVISION}"
DIMENSIONS = 384
CACHE_DIR = REPO_ROOT / "backend" / ".cache" / "embeddings"
REBUILD_COMMAND = "Run `uv run python -m app.embed` from backend/ to build the semantic index."


class SemanticUnavailable(RuntimeError):
    """An actionable setup/index problem, safe to return to the chat or HTTP client."""


@lru_cache(maxsize=2)
def _model(download: bool = False) -> TextEmbedding:
    try:
        path = snapshot_download(
            repo_id=MODEL_REPOSITORY,
            revision=MODEL_REVISION,
            cache_dir=str(CACHE_DIR),
            local_files_only=not download,
            allow_patterns=[
                "config.json",
                "model_optimized.onnx",
                "special_tokens_map.json",
                "tokenizer.json",
                "tokenizer_config.json",
                "vocab.txt",
            ],
        )
        return TextEmbedding(
            model_name=MODEL_NAME,
            specific_model_path=path,
            cache_dir=str(CACHE_DIR),
            local_files_only=True,
            providers=["CPUExecutionProvider"],
            threads=4,
        )
    except Exception as exc:
        raise SemanticUnavailable(
            f"Local embedding model is unavailable. {REBUILD_COMMAND}"
        ) from exc


def prepare_model() -> None:
    """Ensure the rebuild command repairs a missing cache even if all DB rows are current."""
    try:
        _model()
    except SemanticUnavailable:
        _model(download=True)


def validate_vector(values: list[float]) -> list[float]:
    if len(values) != DIMENSIONS or not all(math.isfinite(v) for v in values):
        raise SemanticUnavailable("Embedding model returned an invalid vector.")
    if not any(values):
        raise SemanticUnavailable("Embedding model returned a zero vector.")
    return values


def embed_documents(documents: list[str], *, download: bool = False) -> list[list[float]]:
    if not documents:
        return []
    model = _model(download)
    try:
        return [validate_vector(v.tolist()) for v in model.passage_embed(documents, batch_size=16)]
    except SemanticUnavailable:
        raise
    except Exception as exc:
        raise SemanticUnavailable(
            "Local document embedding failed; the index was not saved."
        ) from exc


def embed_query(query: str) -> list[float]:
    model = _model()
    try:
        return validate_vector(next(model.query_embed(query)).tolist())
    except SemanticUnavailable:
        raise
    except Exception as exc:
        raise SemanticUnavailable(
            "Local query embedding failed. Try rebuilding the index."
        ) from exc
