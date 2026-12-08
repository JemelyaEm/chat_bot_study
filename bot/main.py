import asyncio
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ---------- Настройки ----------

logging.basicConfig(level=logging.INFO)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Не найден BOT_TOKEN. Проверьте .env")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
scheduler = AsyncIOScheduler()

SCHEDULE_FILE = Path(__file__).parent / "schedule.json"

DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
SHORT_DAYS = {
    "Понедельник": "Пн", "Вторник": "Вт", "Среда": "Ср",
    "Четверг": "Чт", "Пятница": "Пт", "Суббота": "Сб", "Воскресенье": "Вс",
}

ADMIN_IDS = {123456789}   # ← замените на свой user_id (узнать: /myid или @userinfobot)
SAFE_GROUP_RE = re.compile(r"^[A-Za-zА-Яа-я0-9_-]{1,20}$")

subscribers: set[int] = set()
user_groups: dict[int, str] = {}

# ---------- Состояния FSM ----------

class SetupStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_group = State()

class DelGroupStates(StatesGroup):
    waiting_for_confirm = State()

class AddLessonStates(StatesGroup):
    waiting_for_group = State()
    waiting_for_day = State()
    waiting_for_subject = State()

class DelLessonStates(StatesGroup):
    waiting_for_group = State()
    waiting_for_choice = State()

# ---------- Работа с JSON ----------

def load_schedule() -> dict:
    """Возвращает: группа -> день -> список пар."""
    if not SCHEDULE_FILE.exists():
        return {}
    try:
        with open(SCHEDULE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Защита от старого формата (день -> пары)
        if data and all(day in DAYS for day in data.keys()):
            logging.warning("Обнаружен старый формат JSON. Нужна миграция.")
            return {}
        return data
    except json.JSONDecodeError:
        logging.error("schedule.json повреждён")
        return {}

def save_schedule(schedule: dict):
    """Атомарная запись JSON."""
    tmp_fd, tmp_path = tempfile.mkstemp(dir=SCHEDULE_FILE.parent, suffix=".tmp")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            json.dump(schedule, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, SCHEDULE_FILE)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

def get_groups() -> list[str]:
    return sorted(load_schedule().keys())

def group_exists(group: str) -> bool:
    return group in load_schedule()

def get_schedule_for_group(group: str, day_name: str) -> list:
    return load_schedule().get(group, {}).get(day_name, [])

def get_week_for_group(group: str) -> dict:
    return load_schedule().get(group, {})

def is_safe_group_name(group: str) -> bool:
    return bool(SAFE_GROUP_RE.fullmatch(group))

# ---------- Вспомогательное ----------

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Расписание")],
            [KeyboardButton(text="Помощь")],
        ],
        resize_keyboard=True,
    )

async def get_greeting(state: FSMContext) -> tuple[str, str | None]:
    data = await state.get_data()
    name = data.get("name")
    group = data.get("group")
    greeting = f"Привет, {name}!" if name else "Привет!"
    if group:
        greeting += f" (группа {group})"
    return greeting, group

async def show_all_groups(message: Message):
    """Расписание всех групп на неделю, компактно."""
    schedule = load_schedule()
    if not schedule:
        await message.answer("Расписание пока не загружено.")
        return

    lines = ["<b>📅 Расписание всех групп</b>", ""]
    for group in sorted(schedule.keys()):
        lines.append(f"<b>{group}</b>")
        week = schedule.get(group, {})
        has_any = False
        for day in DAYS:
            lessons = week.get(day, [])
            if lessons:
                lines.append(f"{SHORT_DAYS[day]}: " + ", ".join(lessons))
                has_any = True
        if not has_any:
            lines.append("(нет пар)")
        lines.append("")

    text = "\n".join(lines).strip()

    if len(text) <= 4000:
        await message.answer(text, parse_mode="HTML")
        return

    # Если превысили лимит — по одной группе
    for group in sorted(schedule.keys()):
        week = schedule.get(group, {})
        group_lines = [f"<b>{group}</b>"]
        has_any = False
        for day in DAYS:
            lessons = week.get(day, [])
            if lessons:
                group_lines.append(f"{SHORT_DAYS[day]}: " + ", ".join(lessons))
                has_any = True
        if not has_any:
            group_lines.append("(нет пар)")
        await message.answer("\n".join(group_lines), parse_mode="HTML")

# ---------- /start, /help ----------

@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "Привет! Я бот-расписание.\n"
        "Сначала выбери группу: /setup\n"
        "Потом: /today, /tomorrow, /week\n"
        "Все группы: /all\n"
        "Напоминания: /subscribe",
        reply_markup=main_keyboard(),
    )

@dp.message(Command("help"))
async def help_handler(message: Message):
    await message.answer(
        "Я умею:\n"
        "/setup — выбрать имя и группу\n"
        "/today — на сегодня (своя группа)\n"
        "/tomorrow — на завтра\n"
        "/week — на неделю\n"
        "/all — все группы на неделю\n"
        "/subscribe — утренние напоминания\n"
        "/unsubscribe — отключить\n"
        "/help — эта справка\n"
        "\nАдмин-команды: /myid, /list_groups, /add_group, /del_group, /add_lesson, /del_lesson"
    )

# ---------- /setup ----------

@dp.message(Command("setup"))
async def setup_start(message: Message, state: FSMContext):
    await message.answer("Как тебя зовут?")
    await state.set_state(SetupStates.waiting_for_name)

@dp.message(SetupStates.waiting_for_name)
async def process_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    groups = get_groups()
    if groups:
        await message.answer(
            "Какая у тебя группа? Доступны:\n" + "\n".join(f"• {g}" for g in groups)
        )
    else:
        await message.answer("Какая у тебя группа?")
    await state.set_state(SetupStates.waiting_for_group)

@dp.message(SetupStates.waiting_for_group)
async def process_group(message: Message, state: FSMContext):
    group = message.text.strip()
    if not group_exists(group):
        groups = get_groups()
        if groups:
            await message.answer("Такой группы нет. Доступны:\n" + "\n".join(f"• {g}" for g in groups))
        else:
            await message.answer("Расписание пока не загружено.")
        return

    await state.update_data(group=group)
    user_groups[message.from_user.id] = group
    data = await state.get_data()
    await message.answer(f"Запомнил:\nИмя: {data['name']}\nГруппа: {group}")
    await state.set_state(None)

@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменил.")

# ---------- /today, /tomorrow, /week, /all ----------

@dp.message(Command("today"))
async def today_handler(message: Message, state: FSMContext):
    greeting, group = await get_greeting(state)
    if not group:
        await message.answer("Сначала выбери группу через /setup")
        return
    day_name = DAYS[datetime.now().weekday()]
    lessons = get_schedule_for_group(group, day_name)
    if not lessons:
        await message.answer(f"{greeting}\n{day_name}: пар нет 🎉")
        return
    text = f"{greeting}\nРасписание на {day_name}:\n" + "\n".join(f"• {l}" for l in lessons)
    await message.answer(text)

@dp.message(Command("tomorrow"))
async def tomorrow_handler(message: Message, state: FSMContext):
    greeting, group = await get_greeting(state)
    if not group:
        await message.answer("Сначала выбери группу через /setup")
        return
    tomorrow = datetime.now() + timedelta(days=1)
    day_name = DAYS[tomorrow.weekday()]
    lessons = get_schedule_for_group(group, day_name)
    if not lessons:
        await message.answer(f"{greeting}\nЗавтра ({day_name}): пар нет 🎉")
        return
    text = f"{greeting}\nРасписание на завтра ({day_name}):\n" + "\n".join(f"• {l}" for l in lessons)
    await message.answer(text)

@dp.message(Command("week"))
async def week_handler(message: Message, state: FSMContext):
    greeting, group = await get_greeting(state)
    if not group:
        await message.answer("Сначала выбери группу через /setup")
        return
    week = get_week_for_group(group)
    lines = [greeting, "", f"<b>Расписание на неделю ({group}):</b>", ""]
    for day in DAYS:
        lessons = week.get(day, [])
        if lessons:
            lines.append(f"<b>{day}</b>")
            for lesson in lessons:
                lines.append(f"• {lesson}")
        else:
            lines.append(f"<b>{day}</b>: пар нет")
        lines.append("")
    await message.answer("\n".join(lines).strip(), parse_mode="HTML")

@dp.message(Command("all"))
async def all_handler(message: Message):
    await show_all_groups(message)

# ---------- Подписка ----------

@dp.message(Command("subscribe"))
async def subscribe_handler(message: Message):
    subscribers.add(message.from_user.id)
    group = user_groups.get(message.from_user.id)
    if group:
        await message.answer(f"Ок! Буду присылать расписание группы {group} каждое утро в 8:00.")
    else:
        await message.answer("Ок, подписал! Не забудь выбрать группу через /setup.")

@dp.message(Command("unsubscribe"))
async def unsubscribe_handler(message: Message):
    subscribers.discard(message.from_user.id)
    await message.answer("Хорошо, отключил напоминания.")

@dp.message(Command("subscribed"))
async def subscribed_handler(message: Message):
    if message.from_user.id in subscribers:
        group = user_groups.get(message.from_user.id)
        suffix = f" (группа {group})" if group else " (группа не выбрана)"
        await message.answer(f"Ты подписан на утренние напоминания ✅{suffix}")
    else:
        await message.answer("Ты не подписан. Включи через /subscribe")

# ---------- Админ: /myid ----------

@dp.message(Command("myid"))
async def myid_handler(message: Message):
    await message.answer(f"Твой user_id: {message.from_user.id}")

# ---------- Админ: /list_groups ----------

@dp.message(Command("list_groups"))
async def list_groups_handler(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет прав.")
        return
    schedule = load_schedule()
    if not schedule:
        await message.answer("Групп пока нет.")
        return
    lines = ["<b>Группы:</b>"]
    for group in sorted(schedule.keys()):
        total = sum(len(lessons) for lessons in schedule[group].values())
        lines.append(f"• {group} — {total} пар")
    await message.answer("\n".join(lines), parse_mode="HTML")

# ---------- Админ: /add_group ----------

@dp.message(Command("add_group"))
async def add_group_handler(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет прав.")
        return
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Использование: /add_group ИС-23")
        return
    group = args[1].strip()
    if not is_safe_group_name(group):
        await message.answer("Недопустимое имя (буквы, цифры, дефис, до 20 символов).")
        return
    schedule = load_schedule()
    if group in schedule:
        await message.answer(f"Группа {group} уже существует.")
        return
    schedule[group] = {day: [] for day in DAYS}
    save_schedule(schedule)
    await message.answer(f"Создал группу {group}.")

# ---------- Админ: /del_group (с подтверждением) ----------

@dp.message(Command("del_group"))
async def del_group_start(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет прав.")
        return
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Использование: /del_group ИС-23")
        return
    group = args[1].strip()
    schedule = load_schedule()
    if group not in schedule:
        await message.answer(f"Группы {group} нет.")
        return
    await state.update_data(group=group)
    await message.answer(
        f"Удалить группу <b>{group}</b> и все её пары?\nНапиши «да».",
        parse_mode="HTML",
    )
    await state.set_state(DelGroupStates.waiting_for_confirm)

@dp.message(DelGroupStates.waiting_for_confirm)
async def del_group_confirm(message: Message, state: FSMContext):
    data = await state.get_data()
    group = data["group"]
    if message.text.strip().lower() not in ("да", "yes", "+"):
        await message.answer("Отменил.")
        await state.set_state(None)
        return
    schedule = load_schedule()
    schedule.pop(group, None)
    save_schedule(schedule)
    await message.answer(f"Удалил группу {group}.")
    await state.set_state(None)

# ---------- Админ: /add_lesson (группа → день → предмет) ----------

@dp.message(Command("add_lesson"))
async def add_lesson_start(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет прав.")
        return
    groups = get_groups()
    if not groups:
        await message.answer("Сначала создайте группу через /add_group.")
        return
    await message.answer("В какую группу?\n" + "\n".join(f"• {g}" for g in groups))
    await state.set_state(AddLessonStates.waiting_for_group)

@dp.message(AddLessonStates.waiting_for_group)
async def add_lesson_group(message: Message, state: FSMContext):
    group = message.text.strip()
    if not group_exists(group):
        await message.answer("Такой группы нет. Доступны:\n" + "\n".join(f"• {g}" for g in get_groups()))
        return
    await state.update_data(group=group)
    await message.answer("В какой день? " + ", ".join(DAYS))
    await state.set_state(AddLessonStates.waiting_for_day)

@dp.message(AddLessonStates.waiting_for_day)
async def add_lesson_day(message: Message, state: FSMContext):
    day = message.text.strip()
    if day not in DAYS:
        await message.answer("Такого дня нет. Попробуй ещё: " + ", ".join(DAYS))
        return
    await state.update_data(day=day)
    await message.answer("Введи предмет и время, например: Python, 11:00 (ауд. 405)")
    await state.set_state(AddLessonStates.waiting_for_subject)

@dp.message(AddLessonStates.waiting_for_subject)
async def add_lesson_subject(message: Message, state: FSMContext):
    text = message.text.strip()
    if not (1 <= len(text) <= 200):
        await message.answer("Слишком коротко или длинно. Попробуй ещё.")
        return
    data = await state.get_data()
    group, day = data["group"], data["day"]
    schedule = load_schedule()
    schedule.setdefault(group, {}).setdefault(day, []).append(text)
    save_schedule(schedule)
    await message.answer(f"Добавил в {group}, {day}: {text}")
    await state.set_state(None)

# ---------- Админ: /del_lesson (группа → номер) ----------

@dp.message(Command("del_lesson"))
async def del_lesson_start(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("Нет прав.")
        return
    groups = get_groups()
    if not groups:
        await message.answer("Групп пока нет.")
        return
    await message.answer("Из какой группы?\n" + "\n".join(f"• {g}" for g in groups))
    await state.set_state(DelLessonStates.waiting_for_group)

@dp.message(DelLessonStates.waiting_for_group)
async def del_lesson_group(message: Message, state: FSMContext):
    group = message.text.strip()
    if not group_exists(group):
        await message.answer("Такой группы нет. Доступны:\n" + "\n".join(f"• {g}" for g in get_groups()))
        return
    week = get_week_for_group(group)
    lines = [f"<b>Пары группы {group}:</b>"]
    n = 1
    for day in DAYS:
        for lesson in week.get(day, []):
            lines.append(f"{n}. {day}: {lesson}")
            n += 1
    if n == 1:
        await message.answer(f"У группы {group} нет пар.")
        await state.set_state(None)
        return
    await state.update_data(group=group)
    await message.answer("\n".join(lines) + "\n\nВведи номер (или /cancel):", parse_mode="HTML")
    await state.set_state(DelLessonStates.waiting_for_choice)

@dp.message(DelLessonStates.waiting_for_choice)
async def del_lesson_choice(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("Нужно число.")
        return
    idx = int(message.text.strip()) - 1
    data = await state.get_data()
    group = data["group"]
    schedule = load_schedule()
    flat = [(day, lesson) for day in DAYS for lesson in schedule.get(group, {}).get(day, [])]
    if idx < 0 or idx >= len(flat):
        await message.answer("Нет пары с таким номером.")
        return
    day, lesson = flat[idx]
    schedule[group][day].remove(lesson)
    save_schedule(schedule)
    await message.answer(f"Удалил из {group}, {day}: {lesson}")
    await state.set_state(None)

# ---------- Кнопки ----------

@dp.message(F.text == "Расписание")
async def schedule_button(message: Message):
    await show_all_groups(message)

@dp.message(F.text == "Помощь")
async def help_button(message: Message):
    await help_handler(message)

# ---------- Эхо — САМЫМ НИЖНИМ ----------

@dp.message(StateFilter(None), F.text)
async def echo_handler(message: Message):
    await message.answer(f"Ты написал: {message.text}")

# ---------- Рассылка ----------

async def send_daily_schedule():
    if not subscribers:
        logging.info("Нет подписчиков — рассылка пропущена")
        return
    day_name = DAYS[datetime.now().weekday()]
    for user_id in list(subscribers):
        try:
            group = user_groups.get(user_id)
            if not group:
                await bot.send_message(
                    user_id,
                    "Доброе утро! Выбери группу через /setup, чтобы получать расписание."
                )
                continue
            lessons = get_schedule_for_group(group, day_name)
            if not lessons:
                text = f"Доброе утро!\n{day_name}: пар нет 🎉 (группа {group})"
            else:
                text = (
                    f"Доброе утро!\n"
                    f"Расписание на {day_name} (группа {group}):\n"
                    + "\n".join(f"• {l}" for l in lessons)
                )
            await bot.send_message(user_id, text)
        except Exception as e:
            logging.warning(f"Не удалось отправить {user_id}: {e}")
            subscribers.discard(user_id)
            user_groups.pop(user_id, None)

# ---------- Запуск ----------

async def main():
    scheduler.add_job(
        send_daily_schedule,
        "cron",
        hour=8,
        minute=0,
        id="daily_schedule",
        replace_existing=True,
    )
    scheduler.start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
