"""Column types SQLite needs help with."""

from datetime import UTC, datetime

import numpy as np
from sqlalchemy import DateTime, LargeBinary
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC timestamps. SQLite stores datetimes as text without an offset, so values
    are written as UTC and read back marked as UTC (never mistaken for local time)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("UtcDateTime needs a timezone-aware datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class Embedding(TypeDecorator[list[float]]):
    """A fixed-length float32 vector stored as raw bytes (4 bytes per dimension)."""

    impl = LargeBinary
    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        super().__init__()
        self.dimensions = dimensions

    def process_bind_param(self, value: list[float] | None, dialect: Dialect) -> bytes | None:
        if value is None:
            return None
        array = np.asarray(value, dtype="<f4")
        if array.shape != (self.dimensions,):
            raise ValueError(f"Expected {self.dimensions} dimensions, got {array.shape}")
        return array.tobytes()

    def process_result_value(self, value: bytes | None, dialect: Dialect) -> list[float] | None:
        return np.frombuffer(value, dtype="<f4").tolist() if value is not None else None
