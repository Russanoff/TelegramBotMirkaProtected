"""Бот ↔ личный кабинет: подтверждение входа с сайта и кнопка «Личный кабинет» в меню."""
import datetime
import os

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app.api_main.app_api import new_app_code
from app.api_main.cabinet import CABINET_URL, LOGIN_TTL, new_login_nonce
from app.db.database import AsyncSessionLocal
from app.db.models.cabinet import CabinetLogin
from app.db.models.user import User

cabinet_router = Router()


async def _has_account(tg_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        return (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none() is not None


async def send_login_confirm(message: Message, nonce: str):
    """/start login_<nonce>: показать, откуда запрошен вход, и попросить подтвердить."""
    if not await _has_account(message.from_user.id):
        await message.answer("Сначала нажмите /start и примите условия, затем повторите вход на сайте.")
        return
    async with AsyncSessionLocal() as session:
        row = (await session.execute(select(CabinetLogin).where(CabinetLogin.nonce == nonce))).scalar_one_or_none()
    if not row or row.used or row.tg_id is not None or datetime.datetime.utcnow() - row.created_at > LOGIN_TTL:
        await message.answer("Эта ссылка для входа устарела. Откройте сайт и нажмите «Войти через Telegram» ещё раз.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Это я, войти", callback_data=f"cabl_{nonce}")]])
    await message.answer(
        f"Запрос на вход в личный кабинет\n\nIP запроса: {row.ip or 'неизвестен'}\n\n"
        "Подтверждайте, только если вход запросили вы. Если нет, просто проигнорируйте это сообщение.",
        reply_markup=kb)


@cabinet_router.callback_query(F.data.startswith("cabl_"))
async def confirm_login(call: CallbackQuery):
    nonce = call.data[len("cabl_"):]
    async with AsyncSessionLocal() as session:
        row = (await session.execute(select(CabinetLogin).where(CabinetLogin.nonce == nonce))).scalar_one_or_none()
        if (not row or row.used or row.tg_id is not None
                or datetime.datetime.utcnow() - row.created_at > LOGIN_TTL):
            await call.answer("Ссылка устарела", show_alert=True)
            return
        row.tg_id = call.from_user.id
        await session.commit()
    await call.message.edit_text("✅ Вход подтверждён. Вернитесь в браузер: кабинет откроется сам.")
    await call.answer()


@cabinet_router.callback_query(F.data == "cabinet")
async def open_cabinet(call: CallbackQuery):
    nonce = await new_login_nonce(call.from_user.id, None)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="🌐 Открыть кабинет", url=f"{CABINET_URL}/login/{nonce}")]])
    await call.message.answer("Личный кабинет: срок подписки, оплата, история.\nСсылка одноразовая, действует 10 минут.",
                              reply_markup=kb)
    await call.answer()


@cabinet_router.callback_query(F.data == "appcode")
async def app_code(call: CallbackQuery):
    code = await new_app_code(call.from_user.id)
    await call.message.answer(
        f"📱 Вход в приложение\n\nВаш код: {code}\n\nВведите его в приложении МиркаВПН. "
        "Код одноразовый и действует 10 минут.\n\nСкачать приложение: https://cabinet.mirkaprotected.ru/app")
    await call.answer()


@cabinet_router.message(Command("app"))
async def app_code_admin(message: Message):
    """Пока приложение проверяется: код входа выдаётся только админу (кнопки в меню нет)."""
    if str(message.from_user.id) != str(os.getenv("ADMIN_ID")):
        return
    code = await new_app_code(message.from_user.id)
    await message.answer(f"📱 Код для входа в приложение: {code}\nДействует 10 минут.")
