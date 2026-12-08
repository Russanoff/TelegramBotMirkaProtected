"""API для собственного приложения (Android, позже Mac/iOS): одна кнопка «Подключить».

Приложение хранит только токен пользователя (тот же, что в подписке) и берёт с сервера:
  GET /app/v1/config/<токен>[?mode=tun|local]  - готовый конфиг ядра sing-box: все узлы (VLESS Reality gRPC/Vision и
        Hysteria2), группа «auto» по задержке (urltest) и выбор «proxy». mode=tun (по умолчанию) - для приложения,
        mode=local - локальный прокси 127.0.0.1:20809 для проверки на компьютере (sing-box run -c конфиг.json).
  GET /app/v1/me/<токен>                       - состояние подписки: активна ли, до какого числа, сколько дней.

Только чтение: клиентов на узлах этот модуль не создаёт (берутся ссылки тех, кто уже есть в основной подписке).
Конфиг рассчитан на sing-box 1.12 и новее.
"""
import datetime
import json
import logging
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from app.api_main.auto_sub import _user_links, order_links
from app.api_main.routing_profile import DIRECT_DOMAINS
from app.apiux.servers import SUB_HIDE
from app.db.database import AsyncSessionLocal
from app.db.models.cabinet import AppCode
from app.db.models.user import User

logger = logging.getLogger(__name__)
app_router = APIRouter()

PROBE_URL = "https://www.gstatic.com/generate_204"
LOCAL_PORT = 20809
DIRECT_SUFFIXES = sorted({*DIRECT_DOMAINS, "ru", "su", "xn--p1ai"})


def link_to_outbound(link: str) -> dict | None:
    """vless://... или hy2://... -> outbound sing-box (None, если ссылку не поняли)."""
    parts = urlsplit(link)
    q = dict(parse_qsl(parts.query, keep_blank_values=True))
    tag = unquote(link.rsplit("#", 1)[-1])
    base = {"tag": tag, "server": parts.hostname, "server_port": parts.port,
            "domain_resolver": "local"}  # адреса узлов - обычным DNS, не через туннель (иначе замкнётся)
    if parts.scheme == "hy2":
        return {"type": "hysteria2", **base, "password": unquote(parts.username or ""),
                "tls": {"enabled": True, "server_name": q.get("sni") or parts.hostname}}
    if parts.scheme != "vless":
        return None
    out = {"type": "vless", **base, "uuid": parts.username,
           "tls": {"enabled": True, "server_name": q.get("sni", ""),
                   "utls": {"enabled": True, "fingerprint": q.get("fp") or "chrome"},
                   "reality": {"enabled": True, "public_key": q.get("pbk", ""), "short_id": q.get("sid", "")}}}
    if q.get("flow"):
        out["flow"] = q["flow"]
    if q.get("type") == "grpc":
        out["transport"] = {"type": "grpc", "service_name": q.get("serviceName", "")}
    return out


def build_singbox_config(links: list[str], mode: str = "tun") -> dict:
    links = [l for l in order_links(links) if unquote(l.rsplit("#", 1)[-1]) not in SUB_HIDE]
    proxies = [o for o in (link_to_outbound(l) for l in links) if o]
    if not proxies:
        raise HTTPException(status_code=404, detail="No nodes")
    tags = [p["tag"] for p in proxies]
    if mode == "local":
        inbound = {"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": LOCAL_PORT}
    else:
        inbound = {"type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30"], "auto_route": True,
                   "strict_route": True, "stack": "mixed"}
    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": {
            "servers": [
                {"type": "https", "tag": "remote", "server": "1.1.1.1", "detour": "proxy"},
                {"type": "udp", "tag": "local", "server": "77.88.8.8"},
            ],
            "rules": [{"domain_suffix": DIRECT_SUFFIXES, "server": "local"}],
            "final": "remote",
            "strategy": "ipv4_only",
        },
        "inbounds": [inbound],
        "outbounds": [
            *proxies,
            {"type": "urltest", "tag": "auto", "outbounds": tags, "url": PROBE_URL,
             "interval": "3m", "tolerance": 100, "idle_timeout": "30m",
             "interrupt_exist_connections": True},  # сменился узел - рвём старые соединения, приложения переподключатся  # HY2 в списке первым: при близкой задержке остаётся он
            {"type": "selector", "tag": "proxy", "outbounds": ["auto", *tags], "default": "auto",
             "interrupt_exist_connections": True},
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": True, "outbound": "direct"},
                {"domain_suffix": DIRECT_SUFFIXES, "outbound": "direct"},
            ],
            "final": "proxy",
            "auto_detect_interface": True,
            "default_domain_resolver": "local",
        },
    }


@app_router.get("/app/v1/config/{token}")
async def app_config(token: str, mode: str = Query("tun", pattern="^(tun|local)$")):
    links, ends_at = await _user_links(token)
    cfg = build_singbox_config(links, mode)
    return Response(json.dumps(cfg, ensure_ascii=False), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


APK_DIR = Path(__file__).resolve().parents[2] / "downloads"
APK_URL = "https://cabinet.mirkaprotected.ru/download/mirka.apk"


@app_router.get("/app/v1/version")
async def app_version():
    """Последняя версия приложения для автообновления. Описание лежит рядом с APK (downloads/mirka.json), его пишет tools/publish_apk.sh."""
    meta, apk = APK_DIR / "mirka.json", APK_DIR / "mirka.apk"
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
        size = apk.stat().st_size
        return JSONResponse({"version_code": int(info["version_code"]), "version_name": str(info["version_name"]),
                             "sha256": str(info["sha256"]).lower(), "size": size, "notes": str(info.get("notes", ""))[:300],
                             "url": APK_URL}, headers={"Cache-Control": "no-store"})
    except (OSError, ValueError, KeyError):
        raise HTTPException(status_code=404, detail="No release")


async def _subscription_end(token: str):
    """Срок подписки по токену: пользователя бота или гостя с сайта trial (если гость принял условия в боте, берётся срок пользователя)."""
    from app.db.models.web_trial import WebTrial
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(User).where(User.token == token))).scalar_one_or_none()
        if user:
            return user.ends_at
        trial = (await session.execute(select(WebTrial).where(WebTrial.token == token))).scalar_one_or_none()
        if trial is None:
            raise HTTPException(status_code=404, detail="User not found")
        if trial.tg_id:
            linked = (await session.execute(select(User).where(User.tg_id == trial.tg_id))).scalar_one_or_none()
            if linked and linked.accepted_terms and linked.ends_at and linked.ends_at > trial.ends_at:
                return linked.ends_at
        return trial.ends_at


@app_router.get("/app/v1/me/{token}")
async def app_me(token: str):
    ends = await _subscription_end(token)
    now = datetime.datetime.utcnow()
    days = max(0, (ends - now).days + (1 if ends and ends > now else 0)) if ends else 0
    return JSONResponse({"active": bool(ends and ends > now), "ends_at": ends.isoformat() if ends else None,
                         "days_left": days}, headers={"Cache-Control": "no-store"})


# --- вход в приложение по коду из бота и ссылка в кабинет ---------------------------------------------------------

CODE_TTL = datetime.timedelta(minutes=10)
_attempts: dict[str, list[float]] = {}


def _rate_ok(ip: str, limit: int = 8, window: int = 60) -> bool:
    """Не больше `limit` попыток ввода кода в минуту с одного IP (перебор 8 цифр за 10 минут жизни кода невозможен)."""
    now = time.time()
    hits = [t for t in _attempts.get(ip, []) if now - t < window]
    if len(hits) >= limit:
        _attempts[ip] = hits
        return False
    hits.append(now)
    _attempts[ip] = hits
    if len(_attempts) > 5000:
        _attempts.clear()
    return True


async def new_app_code(tg_id: int) -> str:
    """Выдаёт код вида 1234-5678 (его показывает бот)."""
    async with AsyncSessionLocal() as session:
        for _ in range(5):
            raw = "".join(secrets.choice("0123456789") for _ in range(8))
            if not (await session.execute(select(AppCode).where(AppCode.code == raw))).scalar_one_or_none():
                session.add(AppCode(code=raw, tg_id=tg_id))
                await session.commit()
                return f"{raw[:4]}-{raw[4:]}"
    raise RuntimeError("cannot allocate code")


@app_router.post("/app/v1/login")
async def app_login(request: Request):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    if not _rate_ok(ip):
        raise HTTPException(status_code=429, detail="too many attempts")
    body = await request.json()
    code = "".join(ch for ch in str(body.get("code", "")) if ch.isdigit())
    if len(code) != 8:
        raise HTTPException(status_code=400, detail="bad code")
    now = datetime.datetime.utcnow()
    async with AsyncSessionLocal() as session:
        row = (await session.execute(select(AppCode).where(AppCode.code == code))).scalar_one_or_none()
        if not row or row.used or now - row.created_at > CODE_TTL:
            raise HTTPException(status_code=404, detail="code invalid or expired")
        user = (await session.execute(select(User).where(User.tg_id == row.tg_id))).scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="no account")
        row.used = True
        await session.commit()
    return JSONResponse({"token": user.token}, headers={"Cache-Control": "no-store"})


@app_router.post("/app/v1/cabinet-link/{token}")
async def app_cabinet_link(token: str):
    """Одноразовая ссылка в веб-кабинет для вошедшего в приложение пользователя (кнопка «Личный кабинет»)."""
    from app.api_main.cabinet import CABINET_URL, new_login_nonce
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(User).where(User.token == token))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    nonce = await new_login_nonce(user.tg_id, None)
    return JSONResponse({"url": f"{CABINET_URL}/login/{nonce}"}, headers={"Cache-Control": "no-store"})
