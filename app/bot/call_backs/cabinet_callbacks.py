"""Бот ↔ личный кабинет: подтверждение входа с сайта и кнопка «Личный кабинет» в меню."""
import datetime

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


APP_URL = f"{CABINET_URL}/app"
MAC_URL = f"{CABINET_URL}/download/mirka-mac.zip"
APP_CHOOSE_TEXT = "📱 Приложение МиркаВПН\n\nВыберите устройство:"
APP_TEXT = (
    "🤖 МиркаВПН для Android\n\n"
    "Одна кнопка: нажали, и VPN включился. Само выбирает быстрый рабочий сервер, сервер можно выбрать и вручную.\n\n"
    "1. Нажмите «Скачать» и установите файл (разрешите установку из этого источника).\n"
    "2. Нажмите «Получить код входа» и введите код в приложении.\n"
    "3. Нажмите большую кнопку в приложении."
)
MAC_TEXT = (
    "💻 МиркаВПН для компьютера\n\n"
    "🍏 Mac (macOS 12 и новее, Intel и Apple M1/M2/M3):\n"
    "1. Нажмите «Скачать для Mac», откройте скачанный архив и перетащите МиркаВПН в «Программы».\n"
    "2. Первый запуск: правой кнопкой по значку → «Открыть» → «Открыть» (приложение не из App Store).\n"
    "3. Mac попросит пароль: приложение один раз ставит службу VPN.\n"
    "4. Нажмите «Получить код входа» и введите код в окне МиркаВПН, затем большую кнопку.\n\n"
    "🪟 Windows: своего приложения пока нет. Установите Happ и добавьте в него ссылку из «🔗 Ссылка VPN»."
)
IOS_TEXT = (
    "🍏 iPhone и iPad\n\n"
    "Своего приложения для iPhone пока нет, оно в работе.\n"
    "Сейчас: установите Happ из App Store, нажмите «🔗 Ссылка VPN», скопируйте ссылку и добавьте её в Happ."
)


def _app_choose_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤖 Android", callback_data="app_android"),
         InlineKeyboardButton(text="🍏 iPhone", callback_data="app_ios"),
         InlineKeyboardButton(text="💻 Компьютер", callback_data="app_pc")],
    ])


def _app_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬇️ Скачать приложение", url=APP_URL)],
        [InlineKeyboardButton(text="🔑 Получить код входа", callback_data="appcode")],
    ])


@cabinet_router.callback_query(F.data == "app")
async def app_info(call: CallbackQuery):
    await call.message.answer(APP_CHOOSE_TEXT, reply_markup=_app_choose_keyboard())
    await call.answer()


@cabinet_router.callback_query(F.data == "app_android")
async def app_android(call: CallbackQuery):
    await call.message.answer(APP_TEXT, reply_markup=_app_keyboard())
    await call.answer()


@cabinet_router.callback_query(F.data == "app_pc")
async def app_pc(call: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬇️ Скачать для Mac", url=MAC_URL)],
        [InlineKeyboardButton(text="🔑 Получить код входа", callback_data="appcode")],
        [InlineKeyboardButton(text="🔗 Ссылка VPN (для Windows)", callback_data="subs")],
    ])
    await call.message.answer(MAC_TEXT, reply_markup=kb)
    await call.answer()


@cabinet_router.callback_query(F.data == "app_ios")
async def app_ios(call: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Ссылка VPN", callback_data="subs")]])
    await call.message.answer(IOS_TEXT, reply_markup=kb)
    await call.answer()


@cabinet_router.callback_query(F.data == "appcode")
async def app_code(call: CallbackQuery):
    if not await _has_account(call.from_user.id):
        await call.answer("Сначала нажмите /start", show_alert=True)
        return
    code = await new_app_code(call.from_user.id)
    await call.message.answer(
        f"🔑 Ваш код входа: {code}\n\nВведите его в приложении МиркаВПН. Код одноразовый и действует 10 минут.")
    await call.answer()


@cabinet_router.message(Command("app"))
async def app_command(message: Message):
    await message.answer(APP_CHOOSE_TEXT, reply_markup=_app_choose_keyboard())
