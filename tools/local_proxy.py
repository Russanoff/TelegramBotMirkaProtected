"""Запасной вариант без Happ: локальный прокси на Маке через тот же Xray, что используется в daily_probe.

Скачивает конфиг «Авто» (/subs-auto/<токен>: все узлы + балансировщик leastPing, сам выбирает живой и быстрый),
запускает tools/bin/xray и держит локальные прокси: SOCKS 127.0.0.1:20808 и HTTP 127.0.0.1:20809.
HY2 здесь нет (только vless-узлы). Последний рабочий конфиг запоминается в ~/.mirka_proxy.json: если адрес
подписки временно недоступен, берётся он.

Запуск (из папки проекта):
    python3 tools/local_proxy.py "https://subs.mirkaprotected.ru/subs/<токен>"          # прокси на 127.0.0.1:20809
    python3 tools/local_proxy.py "<ссылка подписки>" --system-proxy                      # + включить системный прокси
Остановка: Ctrl+C (системный прокси при этом возвращается в «выключено»).
Опции: --service "Wi-Fi" (какую сетевую службу macOS переключать, по умолчанию Wi-Fi).
"""
import json, os, re, subprocess, sys, urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XRAY = os.path.join(REPO, "tools", "bin", "xray")
CACHE = os.path.expanduser("~/.mirka_proxy.json")
RUNTIME = os.path.expanduser("~/.mirka_proxy_run.json")
SOCKS_PORT, HTTP_PORT = 20808, 20809  # не 10808/10809: эти порты занимает Happ
PRIVATE = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16"]


def auto_url(url: str) -> str:
    """Принимает ссылку подписки (/subs/<токен>) или уже /subs-auto/<токен>; возвращает адрес «Авто»."""
    url = url.strip()
    if "/subs-auto/" in url:
        return url
    if "/subs-mix/" in url:
        return url.replace("/subs-mix/", "/subs-auto/")
    if "/subs/" in url:
        return url.replace("/subs/", "/subs-auto/")
    sys.exit("Не похоже на ссылку подписки: нужен адрес вида https://subs.mirkaprotected.ru/subs/<токен>")


def adapt(cfg: dict) -> dict:
    """Подгонка конфига «Авто» под запуск голым Xray на Маке (без geoip.dat и без DoH, которому нужен рабочий туннель)."""
    cfg = json.loads(json.dumps(cfg))
    cfg["dns"] = {"servers": ["localhost"], "queryStrategy": "UseIPv4"}  # адреса узлов - системным резолвером
    rules = []
    for r in cfg.get("routing", {}).get("rules", []):
        if "ip" in r:
            ips = [i for i in r["ip"] if not i.startswith("geoip:")]
            if "geoip:private" in r["ip"]:
                ips += PRIVATE
            if not ips:
                continue  # правило только про geoip:ru: файла geoip.dat нет, российские сайты - по списку доменов ниже
            r = {**r, "ip": ips}
        rules.append(r)
    cfg["routing"]["rules"] = rules
    cfg["log"] = {"loglevel": "warning"}
    for ib in cfg.get("inbounds", []):
        if ib.get("tag") == "socks":
            ib["port"] = SOCKS_PORT
        elif ib.get("tag") == "http":
            ib["port"] = HTTP_PORT
    return cfg


def fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "MirkaLocalProxy/1"})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read())
    cfg = data[0] if isinstance(data, list) else data
    json.dump(cfg, open(CACHE, "w"), ensure_ascii=False)
    os.chmod(CACHE, 0o600)
    return cfg


def set_system_proxy(service: str, on: bool):
    for kind, port in (("web", HTTP_PORT), ("secureweb", HTTP_PORT)):
        if on:
            subprocess.run(["networksetup", f"-set{kind}proxy", service, "127.0.0.1", str(port)], check=False)
        subprocess.run(["networksetup", f"-set{kind}proxystate", service, "on" if on else "off"], check=False)


def main():
    args = [a for a in sys.argv[1:]]
    if not args or args[0].startswith("--"):
        sys.exit(__doc__)
    url = auto_url(args[0])
    system = "--system-proxy" in args
    service = args[args.index("--service") + 1] if "--service" in args else "Wi-Fi"
    if not os.path.exists(XRAY):
        sys.exit(f"Нет {XRAY}: он нужен (тот же, что для daily_probe).")
    try:
        cfg = fetch(url)
        print("Конфиг «Авто» получен с сервера.")
    except Exception as e:
        if not os.path.exists(CACHE):
            sys.exit(f"Адрес подписки не открылся ({type(e).__name__}), и сохранённого конфига нет.")
        print(f"Адрес подписки недоступен ({type(e).__name__}), беру сохранённый конфиг.")
        cfg = json.load(open(CACHE))
    cfg = adapt(cfg)
    n = len([o for o in cfg["outbounds"] if o.get("tag", "").startswith("proxy-")])
    with open(os.open(RUNTIME, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(cfg, f, ensure_ascii=False)
    print(f"Узлов в выборе: {n}. Прокси: HTTP 127.0.0.1:{HTTP_PORT}, SOCKS 127.0.0.1:{SOCKS_PORT}. Остановка: Ctrl+C.")
    if system:
        set_system_proxy(service, True)
        print(f"Системный прокси включён для «{service}».")
    try:
        subprocess.run([XRAY, "run", "-c", RUNTIME])
    except KeyboardInterrupt:
        pass
    finally:
        if system:
            set_system_proxy(service, False)
            print("Системный прокси выключен.")
        try:
            os.remove(RUNTIME)
        except OSError:
            pass


if __name__ == "__main__":
    main()
