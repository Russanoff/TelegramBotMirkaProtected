"""Постоянный контроль узлов с сервера бота: панель, Xray, порты клиентских входов, диск.

Каждые CHECK_EVERY секунд проверяется каждый узел. Админу уходит сообщение, когда узел не в порядке
FAIL_THRESHOLD проверок подряд (разовые сбои сети не считаются), напоминание каждые REMIND_EVERY секунд,
пока проблема есть, и сообщение, когда узел снова в порядке.

Это проверка САМОГО УЗЛА с сервера бота (за пределами РФ). Блокировки провайдерами РФ она не видит:
их ловит tools/daily_probe.py с Мака владельца.
"""
import asyncio
import logging
import socket
import time
from urllib.parse import urlparse

from app.apiux.new_client import XUI
from app.apiux.servers import SERVERS

logger = logging.getLogger(__name__)

CHECK_EVERY = 300        # секунд между проверками
FAIL_THRESHOLD = 2       # сколько проверок подряд с проблемой до сообщения (~10 минут)
REMIND_EVERY = 3 * 3600  # напоминание, если узел всё ещё не в порядке
DISK_WARN = 90           # % занятого диска
PORT_TIMEOUT = 6
PANEL_TIMEOUT = 40

# Входы, на которые клиенты подключаются напрямую: их порты проверяем
_CLIENT_PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks"}


async def _tcp_ok(host: str, port: int) -> str | None:
    """None, если порт принимает соединение; иначе короткая причина."""
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), PORT_TIMEOUT)
        w.close()
        try:
            await w.wait_closed()
        except Exception:
            pass
        return None
    except asyncio.TimeoutError:
        return "таймаут"
    except socket.gaierror:
        return "DNS не находит адрес"
    except OSError as e:
        return type(e).__name__


def _pct(part: dict | None) -> float | None:
    try:
        total = float(part["total"])
        return float(part["current"]) / total * 100 if total else None
    except (TypeError, KeyError, ValueError):
        return None


async def check_node(key: str, xui_factory=XUI) -> dict:
    """{'key', 'name', 'problems': [str], 'ok': bool}. Не бросает исключений."""
    srv = SERVERS[key]
    problems: list[str] = []
    host = srv.get("host") or urlparse(srv["panel_url"]).hostname
    xui = xui_factory(srv)
    try:
        async def _read():
            await xui.login()
            return await xui.get_inbounds(), await xui.server_status()

        inbounds, status = await asyncio.wait_for(_read(), PANEL_TIMEOUT)
    except Exception as e:
        problems.append(f"панель не отвечает ({type(e).__name__})")
        inbounds, status = None, None
    finally:
        try:
            await xui.close()
        except Exception:
            pass

    if status is not None:
        xray = status.get("xray") or {}
        if xray.get("state") and xray.get("state") != "running":
            problems.append(f"Xray не запущен ({xray.get('state')}: {(xray.get('errorMsg') or '')[:80]})")
        disk = _pct(status.get("disk"))
        if disk is not None and disk >= DISK_WARN:
            problems.append(f"диск занят на {disk:.0f}%")

    if inbounds is not None:
        ports = sorted({
            ib["port"] for ib in inbounds.get("obj", [])
            if ib.get("enable") and ib.get("protocol") in _CLIENT_PROTOCOLS
            and ib.get("listen") in ("", None, "0.0.0.0", "::")
        })
        if not ports:
            problems.append("нет включённых входов для клиентов")
        results = await asyncio.gather(*(_tcp_ok(host, p) for p in ports))
        for p, err in zip(ports, results):
            if err:
                problems.append(f"порт {p} не отвечает ({err})")
    else:
        # панели нет: хотя бы убедимся, жив ли сам сервер (порт панели)
        pu = urlparse(srv["panel_url"])
        err = await _tcp_ok(pu.hostname, pu.port or 443)
        if err:
            problems.append(f"сервер недоступен: порт панели {pu.port or 443} ({err})")

    return {"key": key, "name": srv["name"], "problems": problems, "ok": not problems}


async def check_all() -> list[dict]:
    return list(await asyncio.gather(*(check_node(k) for k in SERVERS)))


def _fmt_duration(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m // 60} ч {m % 60} мин" if m >= 60 else f"{m} мин"


async def node_watchdog(bot, check=check_all, sleep=asyncio.sleep, now=time.time, notify=None, rounds=None) -> None:
    """Бесконечный цикл (rounds - только для тестов). Сообщения админу шлёт notify(text, bot)."""
    if notify is None:
        from app.bot.admin.notify import notify_admin as notify  # импорт здесь: модуль тянет бота
    fails: dict[str, int] = {}
    down_since: dict[str, float] = {}
    last_alert: dict[str, float] = {}
    await sleep(60)  # даём боту спокойно подняться
    n = 0
    while rounds is None or n < rounds:
        n += 1
        try:
            for r in await check():
                k, t = r["key"], now()
                if r["ok"]:
                    fails[k] = 0
                    if k in down_since:
                        await notify(f"🟢 {r['name']}: снова в порядке (не работал {_fmt_duration(t - down_since.pop(k))})", bot)
                        last_alert.pop(k, None)
                    continue
                fails[k] = fails.get(k, 0) + 1
                logger.warning("Узел %s: %s", k, "; ".join(r["problems"]))
                if fails[k] < FAIL_THRESHOLD:
                    continue
                down_since.setdefault(k, t - CHECK_EVERY * (FAIL_THRESHOLD - 1))
                first = k not in last_alert
                if first or t - last_alert[k] >= REMIND_EVERY:
                    last_alert[k] = t
                    head = "🔴" if first else "🔴 (всё ещё)"
                    text = f"{head} {r['name']}: проблема\n• " + "\n• ".join(r["problems"])
                    if not first:
                        text += f"\n\nДлится уже {_fmt_duration(t - down_since[k])}"
                    await notify(text, bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка в контроле узлов")
        await sleep(CHECK_EVERY)
