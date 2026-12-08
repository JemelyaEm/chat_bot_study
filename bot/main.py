import asyncio
import json
import logging
import os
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

# Подписчики на утренние напоминания и их группы
subscribers: set[int] = set()
user_groups: dict[int, str] = {}


class SetupStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_group = State()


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


def get_groups() -> list[str]:
    return sorted(load_schedule().keys())


def group_exists(group: str) -> bool:
    return group in load_schedule()


def get_schedule_for_group(group: str, day_name: str) -> list:
    return load_schedule().get(group, {}).get(day_name, [])


def get_week_for_group(group: str) -> dict:
    return load_schedule().get(group, {})


# ---------- Клавиатура ----------

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Расписание")],
            [KeyboardButton(text="Помощь")],
        ],
        resize_keyboard=True,
    )


async def get_greeting(state: FSMContext) -> tuple[str, str | None]:
    """Возвращает (приветствие, группа или None)."""
    data = await state.get_data()
    name = data.get("name")
    group = data.get("group")
    greeting = f"Привет, {name}!" if name else "Привет!"
    if group:
        greeting += f" (группа {group})"
    return greeting, group


# ---------- Команды ----------

@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "Привет! Я бот-расписание.\n"
        "Сначала выбери группу: /setup\n"
        "Потом: /today, /tomorrow, /week\n"
        "Напоминания: /subscribe",
        reply_markup=main_keyboard(),
    )


@dp.message(Command("help"))
async def help_handler(message: Message):
    await message.answer(
        "Я умею:\n"
        "/setup — выбрать имя и группу\n"
        "/today — расписание моей группы на сегодня\n"
        "/tomorrow — на завтра\n"
        "/week — на неделю\n"
        "/all — расписание всех групп на неделю\n"
        "/subscribe — утренние напоминания\n"
        "/unsubscribe — отключить напоминания\n"
        "/help — эта справка"
    )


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
        return   # остаёмся в состоянии — пусть попробует снова

    await state.update_data(group=group)
    user_groups[message.from_user.id] = group   # для рассылки

    data = await state.get_data()
    await message.answer(f"Запомнил:\nИмя: {data['name']}\nГруппа: {group}")
    await state.set_state(None)


@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменил.")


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


async def show_all_groups(message: Message):
    """Расписание всех групп на неделю. Компактно: по строке на день."""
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

    # Telegram ограничивает 4096 символов. Если превысили — шлём по группам.
    if len(text) <= 4000:
        await message.answer(text, parse_mode="HTML")
        return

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


# ---------- Кнопки ----------

@dp.message(F.text == "Расписание")
async def schedule_button(message: Message):
    # По ТЗ: кнопка показывает расписание ВСЕХ групп
    await show_all_groups(message)


@dp.message(F.text == "Помощь")
async def help_button(message: Message):
    await help_handler(message)


# ---------- Эхо ----------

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
                await bot.send_message(user_id, "Доброе утро! Выбери группу через /setup, чтобы получать расписание.")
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
