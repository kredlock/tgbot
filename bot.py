"""
Telegram-бот для записи в салон красоты (версия для Render.com).
Запуск: python bot.py
Переменные окружения: BOT_TOKEN, ADMIN_ID, PORT (Render задаёт сам)
"""
import asyncio
import calendar
import os
import sqlite3
from datetime import date as date_type, datetime

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    FSInputFile
)
from aiohttp import web

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ---------- Конфиг ----------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("Переменная окружения BOT_TOKEN не задана")

ADMIN_ID = int(os.getenv("ADMIN_ID", "0").strip())
if not ADMIN_ID:
    raise ValueError("Переменная окружения ADMIN_ID не задана")

DB_FILE = "booking.db"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# ---------- FSM ----------
class Booking(StatesGroup):
    entering_name = State()
    entering_phone = State()

class AdminAdd(StatesGroup):
    waiting_input = State()

class AdminSettings(StatesGroup):
    waiting_days = State()
    waiting_hours = State()

class AdminService(StatesGroup):
    waiting_input = State()

# ---------- БД ----------
DEFAULT_SERVICES = [
    ("Маникюр", "Аппаратный или комбинированный маникюр с покрытием.", 1500, 90, "1"),
    ("Педикюр", "Классический или аппаратный педикюр.", 2000, 120, "2"),
    ("Стрижка", "Женская или мужская стрижка.", 800, 60, "3"),
]

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER, service TEXT, price INTEGER,
        date TEXT, time TEXT, name TEXT, phone TEXT, created_at TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS services (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, description TEXT, price INTEGER, duration INTEGER, photo TEXT)""")
    c.execute("SELECT COUNT(*) FROM services")
    if c.fetchone()[0] == 0:
        for s in DEFAULT_SERVICES:
            c.execute(
                "INSERT INTO services (name, description, price, duration, photo) VALUES (?, ?, ?, ?, ?)", s)
    for k, v in [("work_days", "0,1,2,3,4"), ("work_hours", "8,18")]:
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()

def get_setting(key, default=None):
    conn = sqlite3.connect(DB_FILE)
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row[0] if row else default

def set_setting(key, value):
    conn = sqlite3.connect(DB_FILE)
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    conn.close()

def get_work_days():
    return [int(d) for d in get_setting("work_days", "0,1,2,3,4").split(",")]

def get_work_hours():
    parts = get_setting("work_hours", "8,18").split(",")
    return int(parts[0]), int(parts[1])

def get_services():
    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute(
        "SELECT id, name, description, price, duration, photo FROM services ORDER BY id").fetchall()
    conn.close()
    return rows

def get_service(sid):
    conn = sqlite3.connect(DB_FILE)
    row = conn.execute(
        "SELECT id, name, description, price, duration, photo FROM services WHERE id = ?", (sid,)).fetchone()
    conn.close()
    return row

def add_service(name, desc, price, dur, photo):
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        "INSERT INTO services (name, description, price, duration, photo) VALUES (?, ?, ?, ?, ?)",
        (name, desc, price, dur, photo))
    conn.commit()
    conn.close()

def delete_service(sid):
    conn = sqlite3.connect(DB_FILE)
    conn.execute("DELETE FROM services WHERE id = ?", (sid,))
    conn.commit()
    conn.close()

def add_booking(user_id, service, price, date, time, name, phone):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.execute(
        "INSERT INTO bookings (user_id, service, price, date, time, name, phone, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, service, price, date, time, name, phone, datetime.now().isoformat()))
    bid = cur.lastrowid
    conn.commit()
    conn.close()
    return bid

def get_user_bookings(user_id):
    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute(
        "SELECT id, service, price, date, time, name, phone FROM bookings WHERE user_id = ? ORDER BY date, time",
        (user_id,)).fetchall()
    conn.close()
    return rows

def get_all_bookings():
    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute(
        "SELECT id, user_id, service, price, date, time, name, phone FROM bookings ORDER BY date, time").fetchall()
    conn.close()
    return rows

def delete_booking(bid):
    conn = sqlite3.connect(DB_FILE)
    conn.execute("DELETE FROM bookings WHERE id = ?", (bid,))
    conn.commit()
    conn.close()

def is_slot_busy(date_str, time_str):
    conn = sqlite3.connect(DB_FILE)
    cnt = conn.execute(
        "SELECT COUNT(*) FROM bookings WHERE date = ? AND time = ?", (date_str, time_str)).fetchone()[0]
    conn.close()
    return cnt > 0

def resolve_photo(photo_field):
    if not photo_field:
        return None
    base = str(photo_field).rsplit(".", 1)[0]
    for ext in (".jpg", ".jpeg", ".png", ".JPG", ".JPEG", ".PNG"):
        if os.path.exists(base + ext):
            return base + ext
    if os.path.exists(str(photo_field)):
        return str(photo_field)
    return None

# ---------- Клавиатуры ----------
def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Каталог услуг", callback_data="catalog")],
        [InlineKeyboardButton(text="📅 Мои записи", callback_data="my_bookings")],
    ])

def admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Все записи", callback_data="admin_all")],
        [InlineKeyboardButton(text="➕ Добавить запись", callback_data="admin_add")],
        [InlineKeyboardButton(text="🗑 Удалить запись", callback_data="admin_delete_menu")],
        [InlineKeyboardButton(text="💼 Услуги", callback_data="admin_services")],
        [InlineKeyboardButton(text="⚙️ Настройки", callback_data="admin_settings")],
    ])

def build_calendar(year, month, work_days):
    month_names = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
                   "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
    kb = []
    prev_y, prev_m = (year - 1, 12) if month == 1 else (year, month - 1)
    next_y, next_m = (year + 1, 1) if month == 12 else (year, month + 1)
    kb.append([
        InlineKeyboardButton(text="◀️", callback_data=f"cal_prev_{prev_y}_{prev_m}"),
        InlineKeyboardButton(text=f"{month_names[month-1]} {year}", callback_data="cal_ignore"),
        InlineKeyboardButton(text="▶️", callback_data=f"cal_next_{next_y}_{next_m}"),
    ])
    kb.append([InlineKeyboardButton(text=d, callback_data="cal_ignore")
               for d in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]])
    today = date_type.today()
    for week in calendar.monthcalendar(year, month):
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(text=" ", callback_data="cal_ignore"))
            else:
                d = date_type(year, month, day)
                if d < today or d.weekday() not in work_days:
                    row.append(InlineKeyboardButton(text=f"·{day}", callback_data="cal_ignore"))
                else:
                    row.append(InlineKeyboardButton(
                        text=str(day), callback_data=f"cal_day_{year}_{month}_{day}"))
        kb.append(row)
    kb.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

# ---------- Хендлеры ----------
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Здравствуйте! Я бот для записи в салон красоты.\n\nВыберите действие:",
        reply_markup=main_menu())

async def back_to_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.edit_text("Главное меню:", reply_markup=main_menu())
    except Exception:
        await callback.bot.send_message(callback.from_user.id, "Главное меню:", reply_markup=main_menu())
    await callback.answer()

async def show_catalog(callback: CallbackQuery):
    services = get_services()
    if not services:
        await callback.message.edit_text(
            "Услуги пока не добавлены.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")]
            ]))
        await callback.answer()
        return
    kb = []
    for sid, name, desc, price, dur, photo in services:
        kb.append([InlineKeyboardButton(text=f"{name} — {price}₽", callback_data=f"service_{sid}")])
    kb.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")])
    await callback.message.edit_text(
        "Выберите услугу:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await callback.answer()

async def choose_service(callback: CallbackQuery, state: FSMContext):
    sid = int(callback.data.split("_")[1])
    service = get_service(sid)
    if not service:
        await callback.answer("Услуга не найдена")
        return
    _, name, desc, price, dur, photo = service
    await state.update_data(service_id=sid, service_name=name, service_price=price, service_duration=dur)
    try:
        await callback.message.delete()
    except Exception:
        pass
    photo_path = resolve_photo(photo)
    if photo_path:
        try:
            await callback.bot.send_photo(
                chat_id=callback.from_user.id,
                photo=FSInputFile(photo_path),
                caption=f"<b>{name}</b>\n{desc}\n\n💰 Цена: {price}₽\n⏱ Длительность: {dur} мин",
                parse_mode="HTML"
            )
        except Exception:
            await callback.bot.send_message(
                callback.from_user.id,
                f"{name}\n{desc}\n\n💰 Цена: {price}₽\n⏱ Длительность: {dur} мин"
            )
    else:
        await callback.bot.send_message(
            callback.from_user.id,
            f"{name}\n{desc}\n\n💰 Цена: {price}₽\n⏱ Длительность: {dur} мин"
        )
    today = date_type.today()
    cal_kb = build_calendar(today.year, today.month, get_work_days())
    await callback.bot.send_message(callback.from_user.id, "Выберите дату:", reply_markup=cal_kb)
    await callback.answer()

async def cal_nav(callback: CallbackQuery):
    parts = callback.data.split("_")
    y, m = int(parts[2]), int(parts[3])
    cal_kb = build_calendar(y, m, get_work_days())
    try:
        await callback.message.edit_text("Выберите дату:", reply_markup=cal_kb)
    except Exception:
        pass
    await callback.answer()

async def cal_ignore(callback: CallbackQuery):
    await callback.answer()

async def cal_day(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    y, m, d = int(parts[2]), int(parts[3]), int(parts[4])
    chosen = date_type(y, m, d)
    data = await state.get_data()
    if not data.get("service_id"):
        await callback.answer("Сначала выберите услугу", show_alert=True)
        return
    start_h, end_h = get_work_hours()
    date_str = chosen.strftime("%Y-%m-%d")
    kb, row, any_slot = [], [], False
    for h in range(start_h, end_h):
        t = f"{h:02d}:00"
        if is_slot_busy(date_str, t):
            continue
        any_slot = True
        row.append(InlineKeyboardButton(text=t, callback_data=f"time_{date_str}_{t}"))
        if len(row) == 3:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    if not any_slot:
        await callback.message.edit_text(
            f"На {chosen.strftime('%d.%m.%Y')} нет свободных слотов.\nВыберите другой день.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ К календарю", callback_data="back_to_calendar")],
                [InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")],
            ]))
    else:
        await state.update_data(date=date_str)
        kb.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")])
        await callback.message.edit_text(
            f"Дата: {chosen.strftime('%d.%m.%Y')}\nВыберите время:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await callback.answer()

async def back_to_calendar(callback: CallbackQuery):
    today = date_type.today()
    cal_kb = build_calendar(today.year, today.month, get_work_days())
    try:
        await callback.message.edit_text("Выберите дату:", reply_markup=cal_kb)
    except Exception:
        await callback.bot.send_message(callback.from_user.id, "Выберите дату:", reply_markup=cal_kb)
    await callback.answer()

async def choose_time(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    date_str, time_str = parts[1], parts[2]
    await state.update_data(date=date_str, time=time_str)
    try:
        await callback.message.edit_text("Введите ваше имя:")
    except Exception:
        await callback.bot.send_message(callback.from_user.id, "Введите ваше имя:")
    await state.set_state(Booking.entering_name)
    await callback.answer()

async def enter_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await message.answer("Введите телефон (минимум 10 цифр):")
    await state.set_state(Booking.entering_phone)

async def enter_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 10:
        await message.answer("Телефон слишком короткий. Введите номер ещё раз (минимум 10 цифр):")
        return
    data = await state.get_data()
    service_name = data.get("service_name", "")
    service_price = data.get("service_price", 0)
    date_str = data.get("date", "")
    time_str = data.get("time", "")
    name = data.get("name", "")
    bid = add_booking(message.from_user.id, service_name, service_price, date_str, time_str, name, phone)
    await state.clear()
    await message.answer(
        f"✅ Запись оформлена!\n\n"
        f"Услуга: {service_name}\nДата: {date_str}\nВремя: {time_str}\nИмя: {name}\nТелефон: {phone}",
        reply_markup=main_menu())
    try:
        await message.bot.send_message(
            ADMIN_ID,
            f"🆕 Новая запись №{bid}\n\n"
            f"Услуга: {service_name}\nЦена: {service_price}₽\n"
            f"Дата: {date_str}\nВремя: {time_str}\nИмя: {name}\nТелефон: {phone}")
    except Exception:
        pass

async def my_bookings(callback: CallbackQuery):
    rows = get_user_bookings(callback.from_user.id)
    if not rows:
        await callback.message.edit_text(
            "У вас пока нет записей.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")]
            ]))
        await callback.answer()
        return
    text = "📅 Ваши записи:\n\n"
    kb = []
    for bid, service, price, date_str, time_str, name, phone in rows:
        text += f"№{bid}: {service} — {date_str} {time_str}\n"
        kb.append([InlineKeyboardButton(text=f"❌ Отменить №{bid}", callback_data=f"cancel_{bid}")])
    kb.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")])
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await callback.answer()

async def cancel_booking(callback: CallbackQuery):
    bid = int(callback.data.split("_")[1])
    rows = get_user_bookings(callback.from_user.id)
    if not any(r[0] == bid for r in rows):
        await callback.answer("Запись не найдена")
        return
    delete_booking(bid)
    await callback.answer("Запись отменена")
    rows = get_user_bookings(callback.from_user.id)
    if not rows:
        await callback.message.edit_text(
            "У вас пока нет записей.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")]
            ]))
        return
    text = "📅 Ваши записи:\n\n"
    kb = []
    for bid2, service, price, date_str, time_str, name, phone in rows:
        text += f"№{bid2}: {service} — {date_str} {time_str}\n"
        kb.append([InlineKeyboardButton(text=f"❌ Отменить №{bid2}", callback_data=f"cancel_{bid2}")])
    kb.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="back_to_menu")])
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

# ---------- Админка ----------
async def admin_panel(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await message.answer("Админ-панель:", reply_markup=admin_menu())

async def back_to_admin(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    try:
        await callback.message.edit_text("Админ-панель:", reply_markup=admin_menu())
    except Exception:
        await callback.bot.send_message(callback.from_user.id, "Админ-панель:", reply_markup=admin_menu())
    await callback.answer()

async def admin_all(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    rows = get_all_bookings()
    if not rows:
        text = "Записей нет."
    else:
        text = "📋 Все записи:\n\n"
        for bid, uid, service, price, date_str, time_str, name, phone in rows:
            text += f"№{bid} | {date_str} {time_str} | {service} | {name} | {phone}\n"
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")]]))
    await callback.answer()

async def admin_add_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.message.edit_text(
        "Введите запись в формате:\n"
        "<услуга> | <цена> | <дата ГГГГ-ММ-ДД> | <время ЧЧ:ММ> | <имя> | <телефон>\n\n"
        "Пример: Маникюр | 1500 | 2025-01-15 | 10:00 | Анна | +79991234567")
    await state.set_state(AdminAdd.waiting_input)
    await callback.answer()

async def admin_add_input(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        parts = [p.strip() for p in message.text.split("|")]
        if len(parts) != 6:
            raise ValueError("нужно 6 полей, разделённых |")
        service, price, date_str, time_str, name, phone = parts
        price = int(price)
        digits = "".join(ch for ch in phone if ch.isdigit())
        if len(digits) < 10:
            raise ValueError("телефон слишком короткий")
        bid = add_booking(ADMIN_ID, service, price, date_str, time_str, name, phone)
        await message.answer(f"✅ Запись №{bid} добавлена.")
        await state.clear()
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}\nПопробуйте ещё раз.")

async def _render_delete_menu(message):
    rows = get_all_bookings()
    if not rows:
        await message.edit_text("Записей нет.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")]]))
        return
    kb = []
    for bid, uid, service, price, date_str, time_str, name, phone in rows:
        kb.append([InlineKeyboardButton(
            text=f"🗑 №{bid} {date_str} {time_str} {name}", callback_data=f"admin_del_{bid}")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")])
    await message.edit_text("Выберите запись для удаления:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

async def admin_delete_menu(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await _render_delete_menu(callback.message)
    await callback.answer()

async def admin_delete(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    bid = int(callback.data.split("_")[2])
    delete_booking(bid)
    await callback.answer("Удалено")
    await _render_delete_menu(callback.message)

async def admin_settings(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    days = get_work_days()
    day_names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    days_str = ", ".join(day_names[d] for d in days)
    start_h, end_h = get_work_hours()
    text = f"⚙️ Настройки\n\nРабочие дни: {days_str}\nРабочие часы: {start_h}:00 — {end_h}:00"
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 Рабочие дни", callback_data="set_days")],
        [InlineKeyboardButton(text="⏰ Рабочие часы", callback_data="set_hours")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")],
    ]))
    await callback.answer()

async def set_days_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.message.edit_text(
        "Введите рабочие дни через запятую (0=Пн, 1=Вт, ..., 6=Вс).\nПример: 0,1,2,3,4 — пн–пт.")
    await state.set_state(AdminSettings.waiting_days)
    await callback.answer()

async def set_days_input(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        days = [int(d.strip()) for d in message.text.split(",")]
        if not days or not all(0 <= d <= 6 for d in days):
            raise ValueError("дни должны быть от 0 до 6")
        set_setting("work_days", ",".join(str(d) for d in days))
        await message.answer("✅ Рабочие дни сохранены.")
        await state.clear()
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

async def set_hours_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.message.edit_text(
        "Введите рабочие часы в формате: <начало>,<конец>\nПример: 8,18")
    await state.set_state(AdminSettings.waiting_hours)
    await callback.answer()

async def set_hours_input(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        parts = [int(x.strip()) for x in message.text.split(",")]
        if len(parts) != 2 or not (0 <= parts[0] < parts[1] <= 24):
            raise ValueError("нужно два числа: 0 ≤ начало < конец ≤ 24")
        set_setting("work_hours", f"{parts[0]},{parts[1]}")
        await message.answer("✅ Рабочие часы сохранены.")
        await state.clear()
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

async def _render_services(message):
    services = get_services()
    if not services:
        text = "Услуг пока нет."
    else:
        text = "💼 Услуги:\n\n"
        for sid, name, desc, price, dur, photo in services:
            text += f"№{sid}: {name} — {price}₽, {dur} мин, фото: {photo}\n"
    kb = []
    for sid, *_ in services:
        kb.append([InlineKeyboardButton(text=f"🗑 Удалить №{sid}", callback_data=f"admin_srv_del_{sid}")])
    kb.append([InlineKeyboardButton(text="➕ Добавить услугу", callback_data="admin_srv_add")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")])
    await message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

async def admin_services(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await _render_services(callback.message)
    await callback.answer()

async def admin_srv_add_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.message.edit_text(
        "Введите услугу в формате:\n"
        "<название> | <описание> | <цена> | <длительность мин> | <фото 1-9>\n\n"
        "Пример: Маникюр | Классический | 1500 | 90 | 1")
    await state.set_state(AdminService.waiting_input)
    await callback.answer()

async def admin_srv_add_input(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        parts = [p.strip() for p in message.text.split("|")]
        if len(parts) != 5:
            raise ValueError("нужно 5 полей, разделённых |")
        name, desc, price, dur, photo = parts
        add_service(name, desc, int(price), int(dur), photo)
        await message.answer(f"✅ Услуга «{name}» добавлена.")
        await state.clear()
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

async def admin_srv_del(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    sid = int(callback.data.split("_")[-1])
    delete_service(sid)
    await callback.answer("Удалено")
    await _render_services(callback.message)

# ---------- Веб-сервер для Render ----------
async def health_check(request):
    return web.Response(text="Bot is running")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "8080"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

# ---------- Запуск ----------
async def main():
    init_db()
    dp.message.register(start, Command("start"))
    dp.message.register(admin_panel, Command("admin"))
    dp.callback_query.register(show_catalog, F.data == "catalog")
    dp.callback_query.register(choose_service, F.data.startswith("service_"))
    dp.callback_query.register(cal_nav, F.data.startswith("cal_prev_") | F.data.startswith("cal_next_"))
    dp.callback_query.register(cal_ignore, F.data == "cal_ignore")
    dp.callback_query.register(cal_day, F.data.startswith("cal_day_"))
    dp.callback_query.register(back_to_calendar, F.data == "back_to_calendar")
    dp.callback_query.register(choose_time, F.data.startswith("time_"))
    dp.callback_query.register(my_bookings, F.data == "my_bookings")
    dp.callback_query.register(cancel_booking, F.data.startswith("cancel_"))
    dp.callback_query.register(back_to_menu, F.data == "back_to_menu")
    dp.callback_query.register(back_to_menu, F.data == "back_to_catalog")
    dp.callback_query.register(admin_all, F.data == "admin_all")
    dp.callback_query.register(admin_add_start, F.data == "admin_add")
    dp.callback_query.register(admin_delete_menu, F.data == "admin_delete_menu")
    dp.callback_query.register(admin_delete, F.data.startswith("admin_del_"))
    dp.callback_query.register(admin_settings, F.data == "admin_settings")
    dp.callback_query.register(set_days_start, F.data == "set_days")
    dp.callback_query.register(set_hours_start, F.data == "set_hours")
    dp.callback_query.register(admin_services, F.data == "admin_services")
    dp.callback_query.register(admin_srv_add_start, F.data == "admin_srv_add")
    dp.callback_query.register(admin_srv_del, F.data.startswith("admin_srv_del_"))
    dp.callback_query.register(back_to_admin, F.data == "admin_menu")
    dp.message.register(enter_name, StateFilter(Booking.entering_name))
    dp.message.register(enter_phone, StateFilter(Booking.entering_phone))
    dp.message.register(admin_add_input, StateFilter(AdminAdd.waiting_input))
    dp.message.register(set_days_input, StateFilter(AdminSettings.waiting_days))
    dp.message.register(set_hours_input, StateFilter(AdminSettings.waiting_hours))
    dp.message.register(admin_srv_add_input, StateFilter(AdminService.waiting_input))

    asyncio.create_task(start_web_server())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
