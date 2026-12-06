"""Подписка «Авто» для Happ: один конфиг Xray со всеми узлами и балансировщиком по задержке.

Клиент нажимает одну кнопку, ядро само проверяет живость каждого узла (observatory) и ведёт трафик через
самый быстрый из рабочих. Узел, заблокированный по IP или не прошедший рукопожатие, из выбора выпадает сам.

Отдельный маршрут /subs-auto/<токен>, основной /subs/<токен> не затрагивается. Только чтение: клиентов на узлах
этот маршрут не создаёт (берутся ссылки тех, кто уже есть в основной подписке пользователя).
"""
import asyncio
import datetime
import json
import logging
from urllib.parse import parse_qsl, unquote, urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from sqlalchemy import select

from app.api_main.routing_profile import DIRECT_DOMAINS
from app.api_main.subs_endpoint import build_vless_links, subscription_headers
from app.apiux.new_client import XUI
from app.apiux.servers import SERVERS, SUB_HIDE, SUB_ORDER, subscription_servers
from app.db.database import AsyncSessionLocal
from app.db.models.user import User
from app.db.models.vpn_clients import Subscription

logger = logging.getLogger(__name__)
auto_router = APIRouter()

PROBE_URL = "https://www.gstatic.com/generate_204"
PROXY_PREFIX = "proxy-"


def vless_to_outbound(link: str, tag: str) -> dict:
    """vless://uuid@host:port?query#label -> outbound Xray (grpc/tcp + reality)."""
    parts = urlsplit(link)
    q = dict(parse_qsl(parts.query, keep_blank_values=True))
    user = {"id": parts.username, "encryption": q.get("encryption", "none")}
    if q.get("flow"):
        user["flow"] = q["flow"]
    stream = {
        "network": q.get("type", "tcp"),
        "security": "reality",
        "realitySettings": {
            "serverName": q.get("sni", ""),
            "fingerprint": q.get("fp", "chrome"),
            "publicKey": q.get("pbk", ""),
            "shortId": q.get("sid", ""),
            "spiderX": unquote(q.get("spx", "")) or "/",
        },
    }
    if stream["network"] == "grpc":
        stream["grpcSettings"] = {"serviceName": q.get("serviceName", ""), "multiMode": False}
    return {
        "tag": tag,
        "protocol": "vless",
        "settings": {"vnext": [{"address": parts.hostname, "port": parts.port, "users": [user]}]},
        "streamSettings": stream,
    }


def order_links(links: list[str]) -> list[str]:
    rank = {label: i for i, label in enumerate(SUB_ORDER)}
    return sorted(links, key=lambda l: rank.get(unquote(l.rsplit("#", 1)[-1]), len(rank)))


def build_auto_config(links: list[str]) -> dict:
    """Один конфиг Xray: все узлы как outbounds + balancer leastPing + observatory."""
    # hy2:// сюда не берём (это не VLESS+Reality: получился бы outbound с пустым ключом и конфиг не запустился бы)
    links = [l for l in links if l.startswith("vless://") and unquote(l.rsplit("#", 1)[-1]) not in SUB_HIDE]
    outbounds = [vless_to_outbound(l, f"{PROXY_PREFIX}{i}") for i, l in enumerate(order_links(links))]
    direct_domains = [f"domain:{d}" for d in DIRECT_DOMAINS] + ["domain:ru", "domain:su", "domain:xn--p1ai"]
    return {
        "remarks": "🌐 Авто (самый быстрый)",
        "log": {"loglevel": "warning"},
        "dns": {"servers": ["https://1.1.1.1/dns-query", "77.88.8.8"], "queryStrategy": "UseIPv4"},
        "inbounds": [
            {"tag": "socks", "port": 10808, "listen": "127.0.0.1", "protocol": "socks",
             "settings": {"auth": "noauth", "udp": True},
             "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]}},
            {"tag": "http", "port": 10809, "listen": "127.0.0.1", "protocol": "http",
             "sniffing": {"enabled": True, "destOverride": ["http", "tls"]}},
        ],
        "outbounds": [*outbounds,
                      {"tag": "direct", "protocol": "freedom"},
                      {"tag": "block", "protocol": "blackhole"}],
        "observatory": {
            "subjectSelector": [PROXY_PREFIX],
            "probeUrl": PROBE_URL,
            "probeInterval": "30s",
            "enableConcurrency": True,
        },
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "balancers": [{
                "tag": "auto",
                "selector": [PROXY_PREFIX],
                "strategy": {"type": "leastPing"},
                "fallbackTag": f"{PROXY_PREFIX}0",  # пока observatory не дал первых замеров
            }],
            "rules": [
                {"type": "field", "ip": ["geoip:private", "geoip:ru"], "outboundTag": "direct"},
                {"type": "field", "domain": direct_domains, "outboundTag": "direct"},
                {"type": "field", "network": "tcp,udp", "balancerTag": "auto"},
            ],
        },
    }


async def _trial_links(token: str):
    """Токен гостя с сайта trial (WebTrial): тот же доступ, что у ссылки /t/<токен>. Только чтение."""
    from app.api_main.trial_endpoint import _client_name, _links_for  # здесь, чтобы не зацепить циклический импорт
    from app.db.models.web_trial import WebTrial
    now = datetime.datetime.utcnow()
    async with AsyncSessionLocal() as session:
        trial = (await session.execute(select(WebTrial).where(WebTrial.token == token))).scalar_one_or_none()
        if trial is None:
            raise HTTPException(status_code=404, detail="User not found")
        if trial.tg_id:  # гость принял условия в боте: теперь это его личная подписка
            user = (await session.execute(select(User).where(User.tg_id == trial.tg_id))).scalar_one_or_none()
            if user and user.accepted_terms and (user.ends_at is None or user.ends_at > now):
                return await _user_links(user.token)
        if trial.ends_at <= now:
            raise HTTPException(status_code=404, detail="Trial expired")
        sub_ids = json.loads(trial.sub_ids or "{}")
        name, ends_at = _client_name(trial), trial.ends_at
    chunks = await asyncio.gather(*(_links_for(n, sid, name, ends_at) for n, sid in sub_ids.items()))
    links = [l for chunk in chunks for l in chunk]
    if not links:
        raise HTTPException(status_code=404, detail="No links")
    return links, ends_at


async def _user_links(token: str):
    """Ссылки пользователя со всех узлов (только чтение) и срок подписки. Токен может быть и гостевым (trial)."""
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(User).where(User.token == token))).scalar_one_or_none()
        if not user:
            return await _trial_links(token)
        ends_at = user.ends_at or datetime.datetime.utcnow()
        links = []
        for server_name, server in subscription_servers().items():
            sub = (await session.execute(select(Subscription).where(
                Subscription.user_id == user.tg_id, Subscription.server_name == server_name))).scalar_one_or_none()
            if not sub:
                continue
            xui = XUI(server)
            try:
                await xui.login()
                links.extend(build_vless_links(await xui.get_inbounds(), sub.sub_id, server_name))
            except Exception:
                logger.exception("auto-sub: узел %s не ответил для %s", server_name, user.tg_id)
            finally:
                await xui.close()
    if not links:
        raise HTTPException(status_code=404, detail="No links: сначала откройте основную подписку")
    return links, ends_at


def _json_response(configs: list[dict], ends_at) -> Response:
    headers = subscription_headers(ends_at)
    for k in ("Subscription-Autoconnect", "Subscription-Autoconnect-Type", "Subscription-Ping-Onopen-Enabled"):
        headers.pop(k, None)  # выбором занимается балансировщик, а не автоподключение Happ
    return Response(json.dumps(configs, ensure_ascii=False), media_type="application/json", headers=headers)


@auto_router.get("/subs-auto/{token}")
async def get_auto_subscription(token: str):
    links, ends_at = await _user_links(token)
    return _json_response([build_auto_config(links)], ends_at)


@auto_router.get("/subs-mix/{token}")
async def get_mix_subscription(token: str):
    """ТЕСТ: JSON-массив для Happ: «Авто» первым, затем каждая vless-ссылка отдельным конфигом (в порядке SUB_ORDER).
    HY2 сюда не попадает (в JSON-конфиге Xray его нет), для HY2 пока основная подписка /subs/<токен>."""
    links, ends_at = await _user_links(token)
    configs = [build_auto_config(links)]
    for l in order_links([l for l in links if l.startswith("vless://")]):
        label = unquote(l.rsplit("#", 1)[-1])
        if label in SUB_HIDE:
            continue
        cfg = build_auto_config([l])
        cfg["remarks"] = label
        configs.append(cfg)
    return _json_response(configs, ends_at)
