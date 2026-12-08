"""Личный кабинет (веб): вход через Telegram, срок подписки, оплата, ссылка подписки, история.

Все пути под префиксом /c/. На поддомене кабинета nginx отдаёт только их (location / -> /c/), поэтому наружу
остальное API не видно. Вход: браузер просит nonce, пользователь подтверждает его в боте (кнопка «Это я»), браузер
опрашивает статус и получает cookie-сессию. Из бота есть и прямая ссылка (кнопка «Личный кабинет»).
"""
import datetime
import hashlib
import logging
import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import delete, desc, select

from app.api_yookassa.pay_requests import create_pay
from app.db.database import AsyncSessionLocal
from app.db.models.cabinet import CabinetLogin, CabinetSession
from app.db.models.payment import Payment
from app.db.models.user import User
from app.tariffs import TARIFFS

logger = logging.getLogger(__name__)
cabinet_router = APIRouter(prefix="/c")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
BOT_USERNAME = "mirkaprotecbot"
CABINET_URL = "https://cabinet.mirkaprotected.ru"
SUBS_URL = "https://subs.mirkaprotected.ru"
COOKIE = "mk_session"
LOGIN_TTL = datetime.timedelta(minutes=10)
SESSION_TTL = datetime.timedelta(days=30)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def _need_xhr(request: Request):
    """Запросы, меняющие состояние, принимаем только из нашего JS (защита от подделки со стороны)."""
    if request.headers.get("x-requested-with") != "cabinet":
        raise HTTPException(status_code=400, detail="bad request")


def _tariffs() -> dict:
    return dict(TARIFFS)


async def new_login_nonce(tg_id: int | None, ip: str | None) -> str:
    nonce = secrets.token_urlsafe(24)
    async with AsyncSessionLocal() as session:
        session.add(CabinetLogin(nonce=nonce, tg_id=tg_id, ip=ip))
        await session.commit()
    return nonce


def _session_response(resp, token: str):
    resp.set_cookie(COOKIE, token, max_age=int(SESSION_TTL.total_seconds()), httponly=True, secure=True,
                    samesite="lax", path="/")
    return resp


async def _open_session(tg_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.datetime.utcnow()
    async with AsyncSessionLocal() as session:
        await session.execute(delete(CabinetSession).where(CabinetSession.expires_at < now))
        session.add(CabinetSession(token_hash=_hash(token), tg_id=tg_id, expires_at=now + SESSION_TTL))
        await session.commit()
    return token


async def _consume_login(nonce: str) -> int | None:
    """Подтверждённый и свежий nonce -> tg_id (и помечает использованным); иначе None."""
    now = datetime.datetime.utcnow()
    async with AsyncSessionLocal() as session:
        row = (await session.execute(select(CabinetLogin).where(CabinetLogin.nonce == nonce))).scalar_one_or_none()
        if not row or row.used or row.tg_id is None or now - row.created_at > LOGIN_TTL:
            return None
        row.used = True
        await session.commit()
        return row.tg_id


async def _current_user(request: Request) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail="not logged in")
    now = datetime.datetime.utcnow()
    async with AsyncSessionLocal() as session:
        sess = (await session.execute(select(CabinetSession).where(
            CabinetSession.token_hash == _hash(token)))).scalar_one_or_none()
        if not sess or sess.expires_at < now:
            raise HTTPException(status_code=401, detail="session expired")
        user = (await session.execute(select(User).where(User.tg_id == sess.tg_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="no account")
    return user


@cabinet_router.get("/", response_class=HTMLResponse)
async def page():
    return HTMLResponse((WEB_DIR / "cabinet.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                 "Referrer-Policy": "no-referrer"})


@cabinet_router.get("/app", response_class=HTMLResponse)
async def app_page():
    return HTMLResponse((WEB_DIR / "app.html").read_text(encoding="utf-8"))


@cabinet_router.get("/logo.png")
async def logo_png():
    return FileResponse(WEB_DIR / "static" / "mirka_mark.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@cabinet_router.get("/favicon.png")
async def favicon_png():
    return FileResponse(WEB_DIR / "static" / "mirka_favicon.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@cabinet_router.get("/download/mirka.apk")
async def download_apk():
    """APK лежит на сервере вне git: downloads/mirka.apk в папке проекта."""
    apk = WEB_DIR.parent.parent / "downloads" / "mirka.apk"
    if not apk.exists():
        raise HTTPException(status_code=404, detail="apk not published yet")
    return FileResponse(apk, media_type="application/vnd.android.package-archive", filename="MirkaVPN.apk")


@cabinet_router.get("/download/mirka-mac.zip")
async def download_mac():
    """Приложение для Mac (zip с MirkaVPN.app) лежит на сервере вне git: downloads/MirkaVPN-mac.zip."""
    z = WEB_DIR.parent.parent / "downloads" / "MirkaVPN-mac.zip"
    if not z.exists():
        raise HTTPException(status_code=404, detail="mac app not published yet")
    return FileResponse(z, media_type="application/zip", filename="MirkaVPN-mac.zip")


@cabinet_router.post("/api/login/start")
async def login_start(request: Request):
    _need_xhr(request)
    nonce = await new_login_nonce(None, _ip(request))
    return {"nonce": nonce, "bot_url": f"https://t.me/{BOT_USERNAME}?start=login_{nonce}"}


@cabinet_router.get("/api/login/poll/{nonce}")
async def login_poll(nonce: str, request: Request):
    tg_id = await _consume_login(nonce)
    if tg_id is None:
        return {"ok": False}
    return _session_response(JSONResponse({"ok": True}), await _open_session(tg_id))


@cabinet_router.get("/login/{nonce}")
async def login_link(nonce: str):
    """Прямая ссылка из бота (кнопка «Личный кабинет»): одноразовая, 10 минут."""
    tg_id = await _consume_login(nonce)
    if tg_id is None:
        return RedirectResponse("/?e=link", status_code=302)
    return _session_response(RedirectResponse("/", status_code=302), await _open_session(tg_id))


@cabinet_router.post("/api/logout")
async def logout(request: Request):
    _need_xhr(request)
    token = request.cookies.get(COOKIE)
    if token:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(CabinetSession).where(CabinetSession.token_hash == _hash(token)))
            await session.commit()
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@cabinet_router.get("/api/me")
async def me(request: Request):
    user = await _current_user(request)
    now = datetime.datetime.utcnow()
    ends = user.ends_at
    active = bool(ends and ends > now)
    days = ((ends - now).days + 1) if active else 0
    async with AsyncSessionLocal() as session:
        pays = (await session.execute(select(Payment).where(Payment.user_id == user.tg_id)
                                      .order_by(desc(Payment.create_payment)).limit(10))).scalars().all()
    return JSONResponse({
        "active": active, "ends_at": ends.isoformat() if ends else None, "days_left": days,
        "sub_url": f"{SUBS_URL}/subs/{user.token}", "auto_url": f"{SUBS_URL}/subs-auto/{user.token}",
        "ref_url": f"https://t.me/{BOT_USERNAME}?start={user.tg_id}",
        "tariffs": [{"days": d, "price": p} for d, p in sorted(_tariffs().items())],
        "payments": [{"date": p.create_payment.strftime("%d.%m.%Y"), "days": p.days, "amount": p.amount,
                      "currency": p.currency, "status": p.status} for p in pays],
    }, headers={"Cache-Control": "no-store"})


@cabinet_router.post("/api/pay")
async def pay(request: Request):
    _need_xhr(request)
    user = await _current_user(request)
    body = await request.json()
    days = int(body.get("days", 0))
    amount = _tariffs().get(days)
    if not amount:
        raise HTTPException(status_code=400, detail="bad tariff")
    url, payment_id = create_pay(amount, user.tg_id, None, days, return_url=f"{CABINET_URL}/?paid=1")
    async with AsyncSessionLocal() as session:
        session.add(Payment(user_id=user.tg_id, amount=amount, days=days, currency="RUB", provider="YooKassaApi",
                            status="pending", payment_id=payment_id, create_payment=datetime.datetime.utcnow()))
        await session.commit()
    return {"url": url}
