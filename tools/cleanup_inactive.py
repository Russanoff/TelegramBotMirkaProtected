"""Чистка неактивных: клиенты в панелях узлов и записи в базе бота.

Запуск на сервере бота из папки проекта:
  venv/bin/python tools/cleanup_inactive.py            - только отчёт (ничего не меняет), план -> cleanup_plan.json
  venv/bin/python tools/cleanup_inactive.py --apply    - удалить по плану из cleanup_plan.json (перед этим копия базы)

Кто попадает под удаление:
  trial_unused  - не платил, пробный кончился больше TRIAL_DAYS дней назад и трафика 0 во всех панелях;
  inactive      - подписка кончилась больше INACTIVE_DAYS дней назад и в панелях не был онлайн столько же
                  (если панель не помнит время онлайна - решает только срок).
Гости сайта (WEB_…) - по тем же правилам. Клиенты в панелях без записи в базе (orphan) - только показываются.

Пользователя бота удаляем из users и subscriptions; его платежи остаются (история денег).
Удалённый пользователь при новом /start получит пробный период заново (владелец согласился, 08.12.2026).
"""
import asyncio
import datetime
import json
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.apiux.new_client import XUI  # noqa: E402
from app.apiux.servers import SERVERS  # noqa: E402

TRIAL_DAYS = 14
INACTIVE_DAYS = 60
DB = Path("database.db")
PLAN = Path("cleanup_plan.json")
BASE_RE = re.compile(r"^(TG_\d+|WEB_[A-Za-z0-9_-]{10})")
NOW = datetime.datetime.utcnow()
NOW_MS = NOW.timestamp() * 1000


async def panel_clients():
    """{base_email: {"traffic": байт, "last_online": мс, "items": [(server, inbound_id, email, uuid)]}}, ошибки панелей."""
    res = defaultdict(lambda: {"traffic": 0, "last_online": 0, "items": []})
    errors = {}
    for key, srv in SERVERS.items():
        x = XUI(srv)
        try:
            if not await x.login():
                errors[key] = "не вошёл"
                continue
            for ib in (await x.get_inbounds())["obj"]:
                stats = {s["email"]: s for s in (ib.get("clientStats") or [])}
                proto = ib.get("protocol")
                for c in json.loads(ib["settings"]).get("clients", []):
                    email = c.get("email", "")
                    m = BASE_RE.match(email)
                    base = m.group(1) if m else email
                    s = stats.get(email, {})
                    r = res[base]
                    r["traffic"] += int(s.get("up", 0) or 0) + int(s.get("down", 0) or 0)
                    r["last_online"] = max(r["last_online"], int(s.get("lastOnline", 0) or 0))
                    cid = c.get("id") if proto in ("vless", "vmess") else (c.get("password") or c.get("id"))
                    r["items"].append([key, ib["id"], email, cid])
        except Exception as e:  # noqa: BLE001
            errors[key] = repr(e)[:120]
        finally:
            await x.close()
    return res, errors


def days_ago(dt):
    return (NOW - dt).days if dt else None


def parse_dt(s):
    if not s:
        return None
    return datetime.datetime.fromisoformat(str(s).split("+")[0])


async def report():
    clients, errors = await panel_clients()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    paid = {r[0] for r in con.execute("select distinct user_id from payments where status='succeeded'")}
    plan = {"created": NOW.isoformat(), "users": [], "web": [], "panel": []}
    seen = set()

    def decide(base, ends_at, payer):
        info = clients.get(base)
        traffic = info["traffic"] if info else 0
        lo = info["last_online"] if info else 0
        ended = days_ago(ends_at)
        reason = None
        if ended is not None and ended > TRIAL_DAYS and not payer and traffic == 0:
            reason = "trial_unused"
        elif ended is not None and ended > INACTIVE_DAYS and (lo == 0 or (NOW_MS - lo) / 86400000 > INACTIVE_DAYS):
            reason = "inactive"
        return reason, traffic, lo, ended

    for u in con.execute("select * from users"):
        base = f"TG_{u['tg_id']}"
        seen.add(base)
        reason, traffic, lo, ended = decide(base, parse_dt(u["ends_at"]), u["id"] in paid)
        if reason:
            plan["users"].append({"id": u["id"], "tg_id": u["tg_id"], "reason": reason, "paid": u["id"] in paid,
                                  "ended_days": ended, "traffic_mb": round(traffic / 2**20, 1),
                                  "last_online": datetime.datetime.utcfromtimestamp(lo / 1000).date().isoformat() if lo else None})
            plan["panel"] += clients.get(base, {"items": []})["items"]

    for w in con.execute("select * from web_trials"):
        base = f"WEB_{w['token'][:10]}"
        seen.add(base)
        if w["tg_id"]:  # гость стал пользователем бота - решает запись пользователя
            if f"TG_{w['tg_id']}" not in {f"TG_{u['tg_id']}" for u in plan["users"]}:
                continue
        reason, traffic, lo, ended = decide(base, parse_dt(w["ends_at"]), False)
        if reason:
            plan["web"].append({"id": w["id"], "reason": reason, "ended_days": ended, "traffic_mb": round(traffic / 2**20, 1)})
            plan["panel"] += clients.get(base, {"items": []})["items"]

    orphans = {b: v for b, v in clients.items() if b not in seen and BASE_RE.match(b)}
    others = sorted(b for b in clients if b not in seen and not BASE_RE.match(b))
    PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=1))

    print(f"Панели: ошибки {errors or 'нет'}")
    print(f"Пользователи бота к удалению: {len(plan['users'])} из {con.execute('select count(*) from users').fetchone()[0]}")
    for k in ("trial_unused", "inactive"):
        rows = [u for u in plan["users"] if u["reason"] == k]
        print(f"  {k}: {len(rows)} (из них платили: {sum(u['paid'] for u in rows)})")
    for u in plan["users"]:
        print(f"    tg {u['tg_id']}: {u['reason']}, кончилась {u['ended_days']} дн. назад, трафик {u['traffic_mb']} МБ,"
              f" онлайн {u['last_online']}, платил {u['paid']}")
    print(f"Гости сайта к удалению: {len(plan['web'])} из {con.execute('select count(*) from web_trials').fetchone()[0]}")
    for w in plan["web"]:
        print(f"    web #{w['id']}: {w['reason']}, кончилась {w['ended_days']} дн. назад, трафик {w['traffic_mb']} МБ")
    by_srv = defaultdict(int)
    for it in plan["panel"]:
        by_srv[it[0]] += 1
    print(f"Клиентов в панелях к удалению: {len(plan['panel'])} {dict(by_srv)}")
    print(f"Клиенты в панелях без записи в базе (не трогаю): {len(orphans)} TG/WEB, прочие: {others[:15]}")


async def apply():
    plan = json.loads(PLAN.read_text())
    backup = DB.with_name(f"database.backup-{NOW:%Y%m%d-%H%M%S}.db")
    shutil.copy2(DB, backup)
    print(f"Копия базы: {backup}")
    by_srv = defaultdict(list)
    for key, ib_id, email, cid in plan["panel"]:
        by_srv[key].append((ib_id, email, cid))
    deleted, failed = 0, []
    for key, items in by_srv.items():
        x = XUI(SERVERS[key])
        try:
            await x.login()
            for ib_id, email, cid in items:
                r = await x.client.post(f"/panel/api/inbounds/{ib_id}/delClient/{cid}")
                ok = r.status_code == 200 and r.json().get("success")
                deleted += bool(ok)
                if not ok:
                    failed.append((key, email, r.text[:80]))
        finally:
            await x.close()
    print(f"Панели: удалено {deleted}, ошибок {len(failed)}")
    for f in failed:
        print("   ", f)
    con = sqlite3.connect(DB)
    uids = [u["id"] for u in plan["users"]]
    wids = [w["id"] for w in plan["web"]]
    q = lambda ids: ",".join("?" * len(ids))  # noqa: E731
    if uids:
        con.execute(f"delete from subscriptions where user_id in ({q(uids)})", uids)
        con.execute(f"delete from app_codes where tg_id in (select tg_id from users where id in ({q(uids)}))", uids)
        con.execute(f"delete from users where id in ({q(uids)})", uids)
    if wids:
        con.execute(f"delete from web_trials where id in ({q(wids)})", wids)
    con.commit()
    print(f"База: удалено пользователей {len(uids)}, гостей {len(wids)}")


if __name__ == "__main__":
    asyncio.run(apply() if "--apply" in sys.argv else report())
