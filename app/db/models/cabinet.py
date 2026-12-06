from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CabinetLogin(Base):
    """Запрос на вход в кабинет. Браузер создаёт nonce, пользователь подтверждает его в боте (или бот сам создаёт
    уже подтверждённый nonce по кнопке «Личный кабинет»). Одноразовый, живёт 10 минут."""

    __tablename__ = "cabinet_logins"

    id: Mapped[int] = mapped_column(primary_key=True)
    nonce: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, nullable=True)   # заполняется при подтверждении
    ip: Mapped[str] = mapped_column(String(64), nullable=True)      # откуда запросили вход (показываем в боте)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class CabinetSession(Base):
    """Сессия кабинета: в базе только хэш токена, сам токен лежит в cookie браузера."""

    __tablename__ = "cabinet_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class AppCode(Base):
    """Одноразовый код входа в мобильное приложение (его выдаёт бот, приложение меняет на токен). Живёт 10 минут."""

    __tablename__ = "app_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    tg_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
