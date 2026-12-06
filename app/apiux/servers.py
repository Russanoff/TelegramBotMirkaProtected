from dotenv import load_dotenv
import os

load_dotenv()

# Узел с "hidden": True в подписку не попадает (клиенты на нём не создаются), но остаётся в админке, /fixnode
# и ежедневной проверке, а его панель служит выходом для пересылок. Порядок ссылок в подписке задаёт SUB_ORDER.
SERVERS = {
    "GE": {
        "name": "🇩🇪Germany",
        "panel_url": "https://germany.mirkaprotected.ru:4525/8yVOxHuJrdItrjVKHG/",
        "username": os.getenv('ADMIN'),
        "password": os.getenv('PASSWORD'),
        "remark": "Germany",
        "sub_base": "https://germany.mirkaprotected.ru:4525:2096/subBbSc/",
        "host": "germany.mirkaprotected.ru",
        # Vision-вход (VLESS TCP + Reality + Vision, SNI - свой домен, dest - панель): gRPC у части провайдеров режется (06.12)
        "vision": {"remark": "Germany-Vision", "label": "🇩🇪Germany2", "suffix": "_V"},
        # Пересылки через Германию (вход на GE, выход в USA/NL/PL; tools/relay_setup.py). Блокировки по IP в РФ
        # «плавают» (12.11 закрыты NL/USA, 13.11 - PL/USA), а GE доступна оба дня: через неё есть путь в каждую страну.
        "extras": [
            {"remark": "GE-USA", "label": "🇺🇸USA(GE)", "suffix": "_GU"},
            {"remark": "GE-NL", "label": "🇳🇱Nederlanden(GE)", "suffix": "_GN"},
            {"remark": "GE-PL", "label": "🇵🇱Poland(GE)", "suffix": "_GP"},
        ],
        # Hysteria2 (QUIC, UDP 443): отдельная служба рядом с Xray (systemd hysteria@hy2), пароль = UUID клиента
        # основного входа, узел сверяет его с базой своей панели (срок, включён). Из Енакиево 14.11: в 3-4 раза быстрее gRPC.
        "hy2": {"port": 443, "label": "🇩🇪Germany-HY2"},
    },
    
    "RU-USA": {
        "name": "🇺🇸Ru-Usa",
        "panel_url": "https://rukas.mirkaprotected.ru:21394/71GHmuywVL0m06LFCf/",
        "username": os.getenv('ADMIN'),
        "password": os.getenv('PASSWORD'),
        "remark": "RuExit",
        "sub_base": "https://rukas.mirkaprotected.ru:2096/subTurNNWWiop/",
        "host": "rukas.mirkaprotected.ru",
        "vision": {"remark": "RuUsa-Vision", "label": "🇺🇸Ru-Usa2", "suffix": "_V"},
    },

    "PL": {
        "name": "🇵🇱Poland",
        "panel_url": "https://89.125.159.161:40184/G7EEoRhzE2XqDTs6Ub/",
        "username": os.getenv('ADMIN'),
        "password": os.getenv('PASSWORD'),
        "remark": "Poland",
        "sub_base": "https://89.125.159.161:2096/sub/",
        # домен вместо IP: при блокировке адреса достаточно поменять A-запись, клиентские ссылки не меняются
        "host": "poland.mirkaprotected.ru",
        "vision": {"remark": "Poland-Vision", "label": "🇵🇱Poland2", "suffix": "_V"},
        # Пересылки: вход на PL, выход в USA/NL. Адреса USA и NL заблокированы в РФ целиком (проверено 12.11.2026
        # из Енакиево и с российского сервера rukas), а PL доступен. Выходы и маршруты - в шаблоне Xray панели PL.
        "extras": [
            {"remark": "PL-USA", "label": "🇺🇸USA(PL)", "suffix": "_U"},
            {"remark": "PL-NL", "label": "🇳🇱Nederlanden(PL)", "suffix": "_N"},
        ],
        # Hysteria2 (QUIC, UDP 443): отдельная служба рядом с Xray (systemd hysteria@hy2), пароль = UUID клиента
        # основного входа (сертификат PL выписан на IP), узел сверяет его с базой своей панели (срок, включён). Из Енакиево 14.11: в 3-4 раза быстрее gRPC.
        "hy2": {"port": 443, "label": "🇵🇱Poland-HY2", "sni": "89.125.159.161"},
    },

    "NL": {
        "name": "🇳🇱Nederlanden",
        "panel_url": "https://panel.mirkaprotected.ru:8443/Tg8fvceLgQdcFALcQ1/",
        "username": os.getenv('ADMIN'),
        "password": os.getenv('PASSWORD'),
        "remark": "Nederlanden",
        "sub_base": "https://panel.mirkaprotected.ru:2096/sub/",
        "host": "panel.mirkaprotected.ru",
        # Второй вход на том же узле: VLESS TCP + Reality + Vision, SNI - свой домен, dest - панель с настоящим
        # сертификатом. Проходит там, где gRPC + Reality режется (проверено владельцем). Клиент в нём создаётся
        # с тем же subId, что и в основном входе (email с суффиксом), ссылка идёт в подписку отдельной строкой.
        "vision": {"remark": "Nederlanden-Vision", "label": "🇳🇱Nederlanden2", "suffix": "_V"},
        # Hysteria2 (QUIC, UDP 443): отдельная служба рядом с Xray (systemd hysteria@hy2), пароль = UUID клиента
        # основного входа, узел сверяет его с базой своей панели (срок, включён). Из Енакиево 14.11: в 3-4 раза быстрее gRPC.
        "hy2": {"port": 443, "label": "🇳🇱Nederlanden-HY2"},
    },

    "USA": {
        "name": "🇺🇸USA",
        "panel_url": "https://usa.mirkaprotected.ru:4343/HpmzDrFUCuQxvKiFdy",
        "username": os.getenv('ADMIN'),
        "password": os.getenv('PASSWORD'),
        "remark": "USA",
        "sub_base": "https://usa.mirkaprotected.ru:2096/suBscRibe/",
        "host": "usa.mirkaprotected.ru",
        # второй («боевой») вход, как на NL: VLESS TCP + Reality + Vision, SNI - свой домен, dest - панель
        "vision": {"remark": "USA-Vision", "label": "🇺🇸USA2", "suffix": "_V"},
        # Hysteria2 (QUIC, UDP 443): отдельная служба рядом с Xray (systemd hysteria@hy2), пароль = UUID клиента
        # основного входа, узел сверяет его с базой своей панели (срок, включён). Из Енакиево 14.11: в 3-4 раза быстрее gRPC.
        "hy2": {"port": 443, "label": "🇺🇸USA-HY2"},
    },

}


# Порядок ссылок в подписке (по названию), сверху самые надёжные. Блокировки по IP в РФ меняются день ото дня
# (замеры tools/daily_probe.py из Енакиево: 12.11 закрыты NL/USA, 13.11 - PL/USA), поэтому в подписке все пути,
# а сверху - через Германию, доступную в оба дня. Названия не из списка идут в конце.
SUB_ORDER = [
    # сверху самые устойчивые по замерам с двух провайдеров 06.12 (HY2 и Vision), gRPC - запасной
    "🇳🇱Nederlanden-HY2", "🇳🇱Nederlanden2", "🇩🇪Germany-HY2", "🇩🇪Germany2", "🇵🇱Poland-HY2", "🇵🇱Poland2",
    "🇺🇸USA-HY2", "🇺🇸USA2", "🇺🇸Ru-Usa2",
    "🇩🇪Germany", "🇺🇸USA(GE)", "🇳🇱Nederlanden(GE)", "🇵🇱Poland(GE)",
    "🇳🇱Nederlanden", "🇵🇱Poland", "🇳🇱Nederlanden(PL)", "🇺🇸USA(PL)",
    "🇺🇸Ru-Usa", "🇺🇸USA",
]

# Ссылки, скрытые из подписки (входы на панелях не трогаем: вернуть можно, убрав строку). Замеры 06.12 с двух провайдеров
# (Планета, Перспектива): все входы через GE и gRPC Ru-Usa не открываются у обоих, при этом Ru-Usa2 (Vision) работает.
SUB_HIDE = {
    "🇩🇪Germany", "🇺🇸USA(GE)", "🇳🇱Nederlanden(GE)", "🇵🇱Poland(GE)", "🇺🇸Ru-Usa",
}


def subscription_servers() -> dict:
    """Узлы, которые выдаются в подписке (без скрытых)."""
    return {k: v for k, v in SERVERS.items() if not v.get("hidden")}
