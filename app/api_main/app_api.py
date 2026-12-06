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
from urllib.parse import parse_qsl, unquote, urlsplit

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from app.api_main.auto_sub import _user_links, order_links
from app.api_main.routing_profile import DIRECT_DOMAINS
from app.apiux.servers import SUB_HIDE
from app.db.database import AsyncSessionLocal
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
             "interval": "3m", "tolerance": 50, "idle_timeout": "30m"},
            {"type": "selector", "tag": "proxy", "outbounds": ["auto", *tags], "default": "auto"},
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


@app_router.get("/app/v1/me/{token}")
async def app_me(token: str):
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(User).where(User.token == token))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    now = datetime.datetime.utcnow()
    ends = user.ends_at
    days = max(0, (ends - now).days + (1 if ends and ends > now else 0)) if ends else 0
    return JSONResponse({"active": bool(ends and ends > now), "ends_at": ends.isoformat() if ends else None,
                         "days_left": days}, headers={"Cache-Control": "no-store"})
