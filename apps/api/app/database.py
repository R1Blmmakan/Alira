from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Integer,
    Numeric,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import get_settings

JSONBCompat = JSON().with_variant(JSONB(), "postgresql")
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")


class UTCDateTime(TypeDecorator[datetime]):
    """Stores UTC timestamps and always returns timezone-aware UTC datetimes."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class ExactDecimal(TypeDecorator[Decimal]):
    """Native NUMERIC on PostgreSQL; warning-free quantized Decimal on SQLite."""

    impl = Numeric
    cache_ok = True

    def __init__(self, precision: int, scale: int) -> None:
        super().__init__()
        self.precision = precision
        self.scale = scale
        self._quantizer = Decimal(10) ** -scale

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "sqlite":
            return dialect.type_descriptor(Numeric(self.precision, self.scale, asdecimal=False))
        return dialect.type_descriptor(Numeric(self.precision, self.scale))

    def process_bind_param(
        self, value: Decimal | int | float | str | None, dialect: Dialect
    ) -> Decimal | float | None:
        if value is None:
            return None
        quantized = Decimal(str(value)).quantize(self._quantizer)
        if dialect.name == "sqlite":
            return float(quantized)
        return quantized

    def process_result_value(
        self, value: Decimal | int | float | str | None, dialect: Dialect
    ) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value.quantize(self._quantizer)
        if isinstance(value, float):
            return Decimal(f"{value:.{self.scale}f}").quantize(self._quantizer)
        return Decimal(str(value)).quantize(self._quantizer)


class Base(DeclarativeBase):
    pass


def _enable_sqlite_foreign_keys(dbapi_connection: Any, connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _normalize_async_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs (e.g., Neon/Railway copy-paste) for SQLAlchemy + asyncpg."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    if not url.startswith("postgresql+asyncpg://"):
        return url

    parts = urlsplit(url)
    raw_params = parse_qsl(parts.query, keep_blank_values=True)
    cleaned: list[tuple[str, str]] = []
    has_ssl = any(k.lower() == "ssl" for k, _ in raw_params)

    for key, value in raw_params:
        lower = key.lower()
        if lower == "channel_binding":
            # asyncpg does not accept libpq's channel_binding keyword argument.
            continue
        if lower == "sslmode":
            if not has_ssl:
                mode = value.strip().lower()
                cleaned.append(("ssl", "disable" if mode == "disable" else "require"))
                has_ssl = True
            continue
        cleaned.append((key, value))

    return urlunsplit(parts._replace(query=urlencode(cleaned)))


def create_engine_and_sessionmaker(
    database_url: str | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    url = _normalize_async_database_url(database_url or get_settings().database_url)
    engine = create_async_engine(url, future=True, pool_pre_ping=True)
    if url.startswith("sqlite"):
        event.listen(engine.sync_engine, "connect", _enable_sqlite_foreign_keys)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    # Import models so all 8 tables are registered on Base.metadata before create_all.
    import app.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


_default_engine: AsyncEngine | None = None
_default_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_default_engine_and_sessionmaker() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    global _default_engine, _default_sessionmaker
    if _default_engine is None or _default_sessionmaker is None:
        _default_engine, _default_sessionmaker = create_engine_and_sessionmaker()
    return _default_engine, _default_sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    _, session_factory = get_default_engine_and_sessionmaker()
    async with session_factory() as session:
        yield session
