import asyncio
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
import andro_cfw
andro_cfw.patch()

logging.basicConfig(level=logging.INFO)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Не найден BOT_TOKEN. Проверьте .env")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

SCHEDULE_FILE = Path(__file__).parent / "schedule.json"
DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]


def load_schedule() -> dict:
    if not SCHEDULE_FILE.exists():
        return {}
    try:
        with open(SCHEDULE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        logging.error("schedule.json повреждён")
        return {}


def get_schedule_for_day(day_name: str) -> list:
    return load_schedule().get(day_name, [])


def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Расписание")],
            [KeyboardButton(text="Помощь")],
        ],
        resize_keyboard=True,
    )


@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "Привет! Я бот-расписание. Команды: /today, /tomorrow, /help",
        reply_markup=main_keyboard(),
    )


@dp.message(Command("help"))
async def help_handler(message: Message):
    await message.answer(
        "Я умею:\n"
        "/today — расписание на сегодня\n"
        "/tomorrow — на завтра\n"
        "/help — эта справка"
    )


@dp.message(Command("today"))
async def today_handler(message: Message):
    day_name = DAYS[datetime.now().weekday()]
    lessons = get_schedule_for_day(day_name)
    if not lessons:
        await message.answer(f"{day_name}: пар нет 🎉")
        return
    text = f"Расписание на {day_name}:\n" + "\n".join(f"• {l}" for l in lessons)
    await message.answer(text)


@dp.message(Command("tomorrow"))
async def tomorrow_handler(message: Message):
    tomorrow = datetime.now() + timedelta(days=1)
    day_name = DAYS[tomorrow.weekday()]
    lessons = get_schedule_for_day(day_name)
    if not lessons:
        await message.answer(f"Завтра ({day_name}): пар нет 🎉")
        return
    text = f"Расписание на завтра ({day_name}):\n" + "\n".join(f"• {l}" for l in lessons)
    await message.answer(text)


@dp.message(F.text == "Расписание")
async def schedule_button(message: Message):
    await today_handler(message)


@dp.message(F.text == "Помощь")
async def help_button(message: Message):
    await help_handler(message)


@dp.message(F.text)
async def echo_handler(message: Message):
    await message.answer(f"Ты написал: {message.text}")


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())