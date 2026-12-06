import asyncio
import logging
from aiogram import Dispatcher, Bot
from app.bot.handlers.start import router as start_router
from app.bot.call_backs.start_callback import start_menu_callback as smc
from app.bot.call_backs.main_menu_callbacks import main_menu_router as mmr
from app.bot.call_backs.config_callbacks import config_callbacks as ccr
from app.db.database import init_db
from app.bot.call_backs.end_subs_callbacks import end_subs_callbacks as esc
from app.bot.call_backs.pay_callbacks import pay_call
from app.api_stars.stars_pay import stars_router
from app.bot.admin.user_count_handler import router_admin
from app.bot.admin.postman import postman_router as postman
from app.bot.admin.reminder import checker_bot
from app.bot.admin.delete    import delete_router as del_router
from app.bot.admin.referral_stats import referral_stats_router
from app.bot.admin.winback import winback_router
from app.bot.admin.fixnode import fixnode_router
from app.bot.admin.errors import errors_router
from app.bot.call_backs.cabinet_callbacks import cabinet_router
from app.bot.admin.menu import admin_menu_router, setup_admin_commands
from app.bot.admin.pay_reconcile import payment_reconciler
from app.apiux.watchdog import node_watchdog
from dotenv import load_dotenv
import os

load_dotenv()

bot = Bot(token=os.getenv("BOT_TOKEN"))
dp = Dispatcher()


async def main():
    await init_db()
    dp.include_router(errors_router)
    dp.include_router(admin_menu_router)
    dp.include_router(router_admin)
    dp.include_router(pay_call)
    dp.include_router(stars_router)
    dp.include_router(esc)
    dp.include_router(cabinet_router)
    dp.include_router(start_router)
    dp.include_router(smc)
    dp.include_router(mmr)
    dp.include_router(ccr)
    dp.include_router(postman)
    dp.include_router(del_router)
    dp.include_router(referral_stats_router)
    dp.include_router(winback_router)
    dp.include_router(fixnode_router)
    asyncio.create_task(setup_admin_commands(bot))  # не задерживает старт, если Telegram отвечает медленно
    asyncio.create_task(checker_bot(bot))
    asyncio.create_task(payment_reconciler(bot))
    asyncio.create_task(node_watchdog(bot))  # контроль узлов: сообщение админу, если узел упал и когда поднялся
    await dp.start_polling(bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stop")
