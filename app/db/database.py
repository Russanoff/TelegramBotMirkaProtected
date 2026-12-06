import os

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models.user import User
from app.db.models.payment import Payment
from app.db.models.vpn_clients import Subscription
from app.db.models.web_trial import WebTrial
from app.db.models.cabinet import AppCode, CabinetLogin, CabinetSession  # noqa: F401  (таблицы создаются через create_all)

DATABASE_URL = "sqlite+aiosqlite:///./database.db"

# SQL в журнал только для отладки (SQL_ECHO=1): иначе каждый запрос раздувает журнал и нагружает диск
engine = create_async_engine(DATABASE_URL, echo=os.getenv("SQL_ECHO") == "1")

AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


def _add_missing_columns(sync_conn):
    # create_all() не добавляет колонки в уже существующие таблицы,
    # поэтому новые поля на уже развёрнутой БД нужно доливать вручную.
    inspector = inspect(sync_conn)
    tables = inspector.get_table_names()
    if "web_trials" in tables:
        trial_cols = {col["name"] for col in inspector.get_columns("web_trials")}
        if "referrer_id" not in trial_cols:
            sync_conn.execute(text("ALTER TABLE web_trials ADD COLUMN referrer_id BIGINT"))
    if "users" not in tables:
        return
    existing = {col["name"] for col in inspector.get_columns("users")}
    if "referrer_id" not in existing:
        sync_conn.execute(text("ALTER TABLE users ADD COLUMN referrer_id INTEGER"))
    if "referral_bonus_granted" not in existing:
        sync_conn.execute(text("ALTER TABLE users ADD COLUMN referral_bonus_granted BOOLEAN DEFAULT 0"))
    if "last_winback_at" not in existing:
        sync_conn.execute(text("ALTER TABLE users ADD COLUMN last_winback_at DATETIME"))
    if "last_reminder" not in existing:
        sync_conn.execute(text("ALTER TABLE users ADD COLUMN last_reminder VARCHAR(24)"))


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)