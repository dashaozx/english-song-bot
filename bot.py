import asyncio
import json
import logging
import os
import sqlite3
import random
import re
import subprocess
from typing import Dict

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Message,
)
from aiogram.client.session.aiohttp import AiohttpSession

# --- CONFIG ---
API_TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = "scores.db"
# Необязательные настройки (задаются в Railway -> Variables):
# TEACHER_CHAT_ID - числовой Telegram ID преподавателя, куда приходят ответы "Теперь ты"
# TEACHER_CONTACT_URL - ссылка для кнопки "Написать преподавателю", например https://t.me/username
TEACHER_CHAT_ID = os.getenv("TEACHER_CHAT_ID")
TEACHER_CONTACT_URL = os.getenv("TEACHER_CONTACT_URL")
logging.basicConfig(level=logging.INFO)

dp = Dispatcher()
router = Router()
dp.include_router(router)

# Функция для автоматической нарезки круглого видео "на лету" через FFmpeg
def cut_video_note(input_file: str, output_file: str, start_sec: int, end_sec: int):
    duration = end_sec - start_sec
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_sec),
        "-i", input_file,
        "-t", str(duration),
        "-vf", "crop=in_h:in_h,scale=400:400",
        "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        output_file
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

with open("songs.json", encoding="utf-8") as f:
    SONGS = json.load(f)

main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Play")], [KeyboardButton(text="My score")]],
    resize_keyboard=True
)
next_fragment_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Next")], [KeyboardButton(text="Play"), KeyboardButton(text="My score")]],
    resize_keyboard=True
)
pause_choice_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Continue this song")], [KeyboardButton(text="Choose another song")]],
    resize_keyboard=True
)

current_question: Dict[int, Dict[str, object]] = {}
prep_quiz_progress: Dict[int, int] = {}
prep_semi_progress: Dict[int, int] = {}
prep_memory_progress: Dict[int, int] = {}
prep_situation_progress: Dict[int, int] = {}

NEW_RULES_CHUNK_QUESTIONS = [
    {
        "chunk": "make myself crazy",
        "example": "I make myself crazy when I worry too much.",
        "options": ["Сильно переживать, изводить себя", "Радовать себя", "Злиться на других"],
        "answer": 0,
        "explanation": "make myself crazy — сильно переживать, изводить себя мыслями или тревогами.",
    },
    {
        "chunk": "pick up the phone",
        "example": "Should I pick up the phone?",
        "options": ["Купить телефон", "Ответить на звонок", "Положить трубку"],
        "answer": 1,
        "explanation": "pick up the phone — взять трубку, ответить на звонок.",
    },
    {
        "chunk": "let someone in",
        "example": "Don't let him in again.",
        "options": ["Позволить кому-то войти", "Позвонить кому-то", "Проводить кого-то"],
        "answer": 0,
        "explanation": "let someone in — впустить кого-то. В контексте песни также может подразумеваться эмоционально подпустить человека.",
    },
    {
        "chunk": "kick someone out",
        "example": "You had to kick him out last time.",
        "options": ["Пригласить кого-то", "Попросить кого-то уйти / выгнать", "Помочь кому-то"],
        "answer": 1,
        "explanation": "kick someone out — выгнать кого-то, заставить уйти.",
    },
    {
        "chunk": "get over someone",
        "example": "I need to get over him and move on.",
        "options": ["Познакомиться с кем-то", "Пережить расставание, эмоционально отпустить человека", "Посетить кого-то"],
        "answer": 1,
        "explanation": "get over someone — пережить расставание и эмоционально отпустить человека.",
    },
    {
        "chunk": "keep pushing forward",
        "example": "I'm trying to keep pushing forward.",
        "options": ["Продолжать двигаться вперёд", "Остановиться и подождать", "Вернуться назад"],
        "answer": 0,
        "explanation": "keep pushing forward — продолжать двигаться вперёд, несмотря на трудности.",
    },
    {
        "chunk": "pull someone backwards",
        "example": "This relationship keeps pulling me backwards.",
        "options": ["Помогать кому-то развиваться", "Тянуть кого-то назад", "Идти рядом с кем-то"],
        "answer": 1,
        "explanation": "pull someone backwards — тянуть кого-то назад, мешать двигаться дальше.",
    },
    {
        "chunk": "see the pattern",
        "example": "Now I can see the pattern.",
        "options": ["Смотреть на картинку", "Замечать повторяющуюся ситуацию", "Искать выход из здания"],
        "answer": 1,
        "explanation": "see the pattern — замечать повторяющуюся ситуацию или закономерность.",
    },
]

NEW_RULES_SEMI_QUESTIONS = [
    {
        "situation": "You spend all night worrying about what he thinks and can't stop overthinking.",
        "sentence": "I __________ when I think about him.",
        "options": ["keep pushing forward", "make myself crazy", "kick him out"],
        "answer": 1,
        "chunk": "make myself crazy",
        "explanation": "make myself crazy — изводить себя переживаниями и постоянными мыслями.",
    },
    {
        "situation": "Your ex is calling late at night, but you decide not to answer.",
        "sentence": "I'm not going to __________.",
        "options": ["pick up the phone", "see the pattern", "let him in"],
        "answer": 0,
        "chunk": "pick up the phone",
        "explanation": "pick up the phone — взять трубку, ответить на звонок.",
    },
    {
        "situation": "He wants to come back into your life, but you don't want to give him another chance.",
        "sentence": "I'm not going to __________ again.",
        "options": ["get over him", "kick him out", "let him in"],
        "answer": 2,
        "chunk": "let him in",
        "explanation": "let someone in — впустить кого-то; в этом контексте — снова подпустить человека к себе.",
    },
    {
        "situation": "He refuses to leave your flat, so you tell him to go.",
        "sentence": "I had to __________.",
        "options": ["pull him backwards", "kick him out", "pick up the phone"],
        "answer": 1,
        "chunk": "kick him out",
        "explanation": "kick someone out — выгнать кого-то или заставить уйти.",
    },
    {
        "situation": "It's been six months since the breakup, and you're trying to move on emotionally.",
        "sentence": "I'm still trying to __________.",
        "options": ["get over him", "let him in", "make myself crazy"],
        "answer": 0,
        "chunk": "get over him",
        "explanation": "get over someone — пережить расставание и эмоционально отпустить человека.",
    },
    {
        "situation": "Things are difficult, but you don't want to give up.",
        "sentence": "I'll __________.",
        "options": ["see the pattern", "keep pushing forward", "kick him out"],
        "answer": 1,
        "chunk": "keep pushing forward",
        "explanation": "keep pushing forward — продолжать двигаться вперёд, несмотря на трудности.",
    },
    {
        "situation": "Every time you return to this relationship, you feel that you are not making progress.",
        "sentence": "This relationship seems to __________.",
        "options": ["pull me backwards", "pick up the phone", "get over him"],
        "answer": 0,
        "chunk": "pull me backwards",
        "explanation": "pull someone backwards — тянуть кого-то назад, мешать двигаться дальше.",
    },
    {
        "situation": "You realise that the same thing keeps happening in your relationships.",
        "sentence": "Now I can finally __________.",
        "options": ["let him in", "make myself crazy", "see the pattern"],
        "answer": 2,
        "chunk": "see the pattern",
        "explanation": "see the pattern — замечать повторяющуюся ситуацию или закономерность.",
    },
]


NEW_RULES_MEMORY_QUESTIONS = [
    {
        "clue": "You worry about him all night and can't stop thinking about the situation.",
        "sentence": "I __________ when I think about him.",
        "answers": ["make myself crazy"],
        "display_answer": "make myself crazy",
        "explanation": "make myself crazy — изводить себя переживаниями и постоянными мыслями.",
    },
    {
        "clue": "Your ex calls late at night, but you decide not to answer.",
        "sentence": "I'm not going to __________.",
        "answers": ["pick up the phone"],
        "display_answer": "pick up the phone",
        "explanation": "pick up the phone — взять трубку, ответить на звонок.",
    },
    {
        "clue": "He wants to come back into your life, but you decide not to allow it.",
        "sentence": "I'm not going to __________ again.",
        "answers": ["let him in", "let someone in"],
        "display_answer": "let him in",
        "explanation": "let someone in — впустить кого-то; в этом контексте — снова подпустить человека к себе.",
    },
    {
        "clue": "He refuses to leave your flat, so you tell him to go.",
        "sentence": "I had to __________.",
        "answers": ["kick him out", "kick someone out"],
        "display_answer": "kick him out",
        "explanation": "kick someone out — выгнать кого-то или заставить уйти.",
    },
    {
        "clue": "The relationship is over, and you want to recover emotionally.",
        "sentence": "I'm trying to __________.",
        "answers": ["get over him", "get over someone"],
        "display_answer": "get over him",
        "explanation": "get over someone — пережить расставание и эмоционально отпустить человека.",
    },
    {
        "clue": "Things are difficult, but you don't want to give up.",
        "sentence": "I need to __________.",
        "answers": ["keep pushing forward"],
        "display_answer": "keep pushing forward",
        "explanation": "keep pushing forward — продолжать двигаться вперёд, несмотря на трудности.",
    },
    {
        "clue": "This relationship stops you from making progress and moving on.",
        "sentence": "This relationship seems to __________.",
        "answers": ["pull me backwards", "pull me backward"],
        "display_answer": "pull me backwards",
        "explanation": "pull someone backwards — тянуть кого-то назад, мешать двигаться дальше.",
    },
    {
        "clue": "You realise that the same thing keeps happening again and again.",
        "sentence": "Now I can finally __________.",
        "answers": ["see the pattern"],
        "display_answer": "see the pattern",
        "explanation": "see the pattern — замечать повторяющуюся ситуацию или закономерность.",
    },
]


NEW_RULES_SITUATION_QUESTIONS = [
    {
        "title": "The ex-boyfriend",
        "situation": "Your friend keeps checking her ex-boyfriend's social media. Every time she sees his photos, she feels upset.",
        "prompt": "What would you say to her?",
        "accepted_chunks": ["make yourself crazy", "get over him", "keep pushing forward", "pull someone backwards"],
    },
    {
        "title": "The late-night call",
        "situation": "Your friend's ex keeps calling late at night and asking to come over.",
        "prompt": "What advice would you give your friend?",
        "accepted_chunks": ["pick up the phone", "let him in", "kick him out"],
    },
    {
        "title": "The bad influence",
        "situation": "Your friend is trying to change her life, but someone keeps bringing her back to old habits.",
        "prompt": "How would you describe this situation? What could your friend do?",
        "accepted_chunks": ["pull someone backwards", "keep pushing forward"],
    },
    {
        "title": "The repeated mistake",
        "situation": "Your friend has returned to the same unhappy relationship three times. Now she's thinking about doing it again.",
        "prompt": "What would you say to help your friend see the situation clearly?",
        "accepted_chunks": ["see the pattern", "make yourself crazy", "get over him"],
    },
]


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, score INTEGER NOT NULL DEFAULT 0)")
    cur.execute("""CREATE TABLE IF NOT EXISTS learning_progress (
        user_id INTEGER NOT NULL,
        course_id TEXT NOT NULL,
        stage TEXT NOT NULL,
        completed INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, course_id, stage)
    )""")
    conn.commit()
    conn.close()

def get_user_score(user_id: int) -> int:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT score FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if row is None:
        cur.execute("INSERT INTO users (user_id, score) VALUES (?, 0)", (user_id,))
        conn.commit()
        score = 0
    else:
        score = int(row[0])
    conn.close()
    return score

def add_score(user_id: int, points: int) -> int:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("UPDATE users SET score = score + ? WHERE user_id = ?", (points, user_id))
    conn.commit()
    conn.close()
    return get_user_score(user_id)

def get_song_by_id(song_id: str) -> dict | None:
    return next((s for s in SONGS if s["id"] == song_id), None)


def set_learning_stage_done(user_id: int, stage: str):
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT INTO learning_progress (user_id, course_id, stage, completed) VALUES (?, 'new_rules', ?, 1) "
        "ON CONFLICT(user_id, course_id, stage) DO UPDATE SET completed = 1",
        (user_id, stage),
    )
    conn.commit()
    conn.close()


def get_learning_stage_status(user_id: int) -> dict:
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT stage, completed FROM learning_progress WHERE user_id = ? AND course_id = 'new_rules'",
        (user_id,),
    ).fetchall()
    conn.close()
    return {stage: bool(completed) for stage, completed in rows}


def clear_new_rules_activity(user_id: int):
    prep_quiz_progress.pop(user_id, None)
    prep_semi_progress.pop(user_id, None)
    prep_memory_progress.pop(user_id, None)
    prep_situation_progress.pop(user_id, None)
    active = current_question.get(user_id)
    if active and active.get("song_id") == "new_rules":
        current_question.pop(user_id, None)


async def show_new_rules_learning_path(message: Message, user_id: int):
    status = get_learning_stage_status(user_id)
    stages = [
        ("presentation", "💬 Presentation", "Диалог Anna и Lisa"),
        ("quick", "🧩 QUICK PICK!", "Выбрать значение чанка"),
        ("tricky", "⭐ TRICKY PICK!", "Выбрать чанк по ситуации"),
        ("memory", "🧠 MEMORY CHALLENGE!", "Вспомнить и написать чанк"),
        ("situation", "🎭 SITUATION CHALLENGE!", "Использовать чанк в новой ситуации"),
        ("song", "🎧 Song exercises", "Прежние задания по песне"),
    ]
    rows = []
    for stage, title, description in stages:
        mark = "✅" if status.get(stage) else "▫️"
        rows.append([InlineKeyboardButton(
            text=f"{mark} {title}",
            callback_data=f"path:new_rules:{stage}",
        )])
    rows.append([InlineKeyboardButton(text="⬅️ Back to songs", callback_data="path:new_rules:exit")])
    await message.answer(
        "🎵 <b>NEW RULES — YOUR LEARNING PATH</b>\n\n"
        "Choose what you want to practise. You can return to any stage and try it again.\n\n"
        "✅ — completed  ·  ▫️ — not completed yet",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )

def get_words_keyboard(words: list, selected_indices: list, hint_pos=None, practice_url: str = "") -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for idx, word in enumerate(words):
        if idx in selected_indices:
            order = selected_indices.index(idx) + 1
            label = f"✅{order}"
        else:
            label = f"👉 {word}" if idx == hint_pos else word
        row.append(InlineKeyboardButton(text=label, callback_data=f"word:{idx}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([
        InlineKeyboardButton(text="⬅️ Убрать последнее слово", callback_data="word_undo"),
        InlineKeyboardButton(text="Сбросить всё 🔄", callback_data="word_reset"),
    ])
    buttons.append([InlineKeyboardButton(text="💡 Подсказка", callback_data="hint_word")])
    buttons += practice_rows(practice_url)
    return InlineKeyboardMarkup(inline_keyboard=buttons)

PRACTICE_LABEL = "🎯 Потренируйся: дай отпор бывшему по-английски"

def practice_rows(url: str) -> list:
    """Строка с кнопкой-ссылкой на упражнение (LearningApps). Если url пустой, кнопки нет."""
    if not url:
        return []
    return [[InlineKeyboardButton(text=PRACTICE_LABEL, url=url)]]

def practice_markup(url: str):
    return InlineKeyboardMarkup(inline_keyboard=practice_rows(url)) if url else None

def words_kb(data: dict) -> InlineKeyboardMarkup:
    return get_words_keyboard(
        [data["words_list"][i] for i in data["shuffled_indices"]],
        data["selected_indices"],
        hint_pos=data.get("hint_pos"),
        practice_url=data.get("practice_url", ""),
    )

def gap_kb(practice_url: str = "") -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="💡 Подсказка", callback_data="hint_gap")]]
    rows += practice_rows(practice_url)
    return InlineKeyboardMarkup(inline_keyboard=rows)

def points_for(data: dict, base: int = 10) -> int:
    """Баллы за задание: каждая подсказка снижает награду на 2, минимум 2."""
    return max(2, base - 2 * data.get("hints_used", 0))

async def finish_step(message: Message, user_id: int):
    """Общий переход после шага без видео: к следующему шагу или конец песни."""
    data = current_question.get(user_id)
    if not data:
        return
    song = get_song_by_id(data["song_id"])
    if data["fragment_index"] >= len(song["fragments"]) - 1:
        if data["song_id"] == "new_rules":
            set_learning_stage_done(user_id, "song")
        del current_question[user_id]
        await message.answer("🔥 Песня полностью разобрана! Превосходный результат!", reply_markup=main_kb)
        if TEACHER_CONTACT_URL:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💬 Написать преподавателю", url=TEACHER_CONTACT_URL)]
            ])
            await message.answer("Хочешь разобрать эту песню и грамматику с преподавателем? Напиши мне 👇", reply_markup=kb)
        await show_songs_menu(message, user_id)
    else:
        data["awaiting_next"] = True
        await message.answer("Переходим к следующему шагу?", reply_markup=next_fragment_kb)

async def send_activity(message: Message, user_id: int, fragment: dict):
    """Шаги без видео: выбор варианта (choose) и задание 'Теперь ты' (practice)."""
    kind = fragment.get("type")
    if kind == "choose":
        title = fragment.get("title", "🧠 Выбери правильный вариант")
        buttons = [
            [InlineKeyboardButton(text=opt, callback_data=f"opt:{i}")]
            for i, opt in enumerate(fragment["options"])
        ]
        buttons += practice_rows(fragment.get("practice_url", ""))
        await message.answer(
            f"{title}\n\n{fragment['question']}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    elif kind == "practice":
        text = "✍️ Теперь ты!\n\n" + fragment["prompt_ru"]
        if fragment.get("hint"):
            text += "\n\n💡 " + fragment["hint"]
        await message.answer(text, reply_markup=practice_markup(fragment.get("practice_url", "")))

async def handle_practice(message: Message, user_id: int, data: dict, song: dict, fragment: dict):
    if data.get("done_idx") == data["fragment_index"]:
        return
    answer = (message.text or "").strip()
    if len(answer.split()) < 3:
        return await message.answer("Напиши, пожалуйста, хотя бы пару слов или предложений на английском 🙂")
    data["done_idx"] = data["fragment_index"]
    score = add_score(user_id, fragment.get("points", 15))
    sent = False
    if TEACHER_CHAT_ID:
        u = message.from_user
        who = f"{u.full_name} (@{u.username})" if u.username else f"{u.full_name} (id {u.id})"
        try:
            await message.bot.send_message(
                int(TEACHER_CHAT_ID),
                f"📝 Practice — {song['title']}\nОт: {who}\n\n{answer}",
            )
            sent = True
        except Exception as e:
            logging.warning("Could not send practice answer to teacher: %s", e)
    note = "Ответ отправлен преподавателю на проверку 📨" if sent else "Спасибо за ответ!"
    await message.answer(f"✅ {note}\nТвой счет: {score} ⭐")
    await finish_step(message, user_id)

async def send_prep_memory_question(message: Message, user_id: int):
    question_index = prep_memory_progress.get(user_id, 0)
    question = NEW_RULES_MEMORY_QUESTIONS[question_index]
    await message.answer(
        f"🧠 <b>MEMORY CHALLENGE!</b> · {question_index + 1}/8\n\n"
        f"💭 <i>{question['clue']}</i>\n\n"
        f"<b>{question['sentence']}</b>\n\n"
        "Вспомни выражение и напиши его по-английски. Без списка вариантов 🙂",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")]
        ]),
    )


async def send_prep_situation_question(message: Message, user_id: int):
    question_index = prep_situation_progress.get(user_id, 0)
    question = NEW_RULES_SITUATION_QUESTIONS[question_index]
    await message.answer(
        f"🎭 <b>SITUATION CHALLENGE!</b> · {question_index + 1}/4\n\n"
        f"<b>{question['title']}</b>\n"
        f"{question['situation']}\n\n"
        f"<b>{question['prompt']}</b>\n\n"
        "Write your answer in English. Use at least <b>one</b> suitable chunk from New Rules. "
        "You can write one or two sentences.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")]
        ]),
    )


async def send_prep_quiz_question(message: Message, user_id: int):
    question_index = prep_quiz_progress.get(user_id, 0)
    question = NEW_RULES_CHUNK_QUESTIONS[question_index]
    buttons = [
        [InlineKeyboardButton(text=f"{chr(65 + i)}. {option}", callback_data=f"prepqa:{question_index}:{i}")]
        for i, option in enumerate(question["options"])
    ]
    buttons.append([InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")])
    await message.answer(
        f"🧩 <b>QUICK PICK!</b> · {question_index + 1}/8\n\n"
        f"<b>{question['chunk']}</b>\n"
        f"<i>{question['example']}</i>\n\n"
        "Выбери правильное значение:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def send_prep_semi_question(message: Message, user_id: int):
    question_index = prep_semi_progress.get(user_id, 0)
    question = NEW_RULES_SEMI_QUESTIONS[question_index]
    buttons = [
        [InlineKeyboardButton(text=f"{chr(65 + i)}. {option}", callback_data=f"prepsa:{question_index}:{i}")]
        for i, option in enumerate(question["options"])
    ]
    buttons.append([InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")])
    await message.answer(
        f"⭐ <b>TRICKY PICK!</b> · {question_index + 1}/8\n\n"
        f"<i>{question['situation']}</i>\n\n"
        f"<b>{question['sentence']}</b>\n\n"
        "Выбери выражение, которое лучше всего подходит по смыслу:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@router.callback_query(F.data.startswith("prepqa:"))
async def cb_prep_quiz_answer(cb: CallbackQuery):
    try:
        _, question_index, option_index = cb.data.split(":")
        question_index = int(question_index)
        option_index = int(option_index)
    except (ValueError, TypeError):
        return await cb.answer()

    user_id = cb.from_user.id
    current_index = prep_quiz_progress.get(user_id)
    if current_index != question_index or question_index >= len(NEW_RULES_CHUNK_QUESTIONS):
        return await cb.answer("Это задание уже завершено или устарело.")

    question = NEW_RULES_CHUNK_QUESTIONS[question_index]
    if option_index != question["answer"]:
        return await cb.answer("Не совсем 🙂 Попробуй ещё раз.", show_alert=True)

    next_index = question_index + 1
    prep_quiz_progress[user_id] = next_index
    await cb.answer("Верно! ✅")

    if next_index < len(NEW_RULES_CHUNK_QUESTIONS):
        next_button = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➡️ Следующий вопрос", callback_data=f"prepqn:{next_index}")]
        ])
    else:
        set_learning_stage_done(user_id, "quick")
        next_button = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Back to Learning Path", callback_data="path:new_rules:menu")]
        ])

    try:
        await cb.message.edit_text(
            f"✅ <b>Правильно!</b>\n\n"
            f"<b>{question['chunk']}</b> — {question['options'][question['answer']]}\n\n"
            f"💡 {question['explanation']}",
            parse_mode="HTML",
            reply_markup=next_button,
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("prepqn:"))
async def cb_prep_quiz_next(cb: CallbackQuery):
    try:
        question_index = int(cb.data.split(":", 1)[1])
    except ValueError:
        return await cb.answer()
    user_id = cb.from_user.id
    if prep_quiz_progress.get(user_id) != question_index:
        return await cb.answer()
    await cb.answer()
    await send_prep_quiz_question(cb.message, user_id)


@router.callback_query(F.data == "prepsemi_start:new_rules")
async def cb_prep_semi_start(cb: CallbackQuery):
    prep_semi_progress[cb.from_user.id] = 0
    await cb.answer()
    await send_prep_semi_question(cb.message, cb.from_user.id)


@router.callback_query(F.data.startswith("prepsa:"))
async def cb_prep_semi_answer(cb: CallbackQuery):
    try:
        _, question_index, option_index = cb.data.split(":")
        question_index = int(question_index)
        option_index = int(option_index)
    except (ValueError, TypeError):
        return await cb.answer()

    user_id = cb.from_user.id
    if prep_semi_progress.get(user_id) != question_index or question_index >= len(NEW_RULES_SEMI_QUESTIONS):
        return await cb.answer("Это задание уже завершено или устарело.")

    question = NEW_RULES_SEMI_QUESTIONS[question_index]
    if option_index != question["answer"]:
        return await cb.answer("Не совсем 🙂 Подумай о ситуации и попробуй ещё раз.", show_alert=True)

    next_index = question_index + 1
    prep_semi_progress[user_id] = next_index
    await cb.answer("Верно! ✅")

    if next_index < len(NEW_RULES_SEMI_QUESTIONS):
        next_button = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➡️ Следующий вопрос", callback_data=f"prepsn:{next_index}")]
        ])
    else:
        set_learning_stage_done(user_id, "tricky")
        next_button = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Back to Learning Path", callback_data="path:new_rules:menu")]
        ])

    try:
        await cb.message.edit_text(
            f"✅ <b>Правильно!</b>\n\n"
            f"<b>{question['chunk']}</b>\n"
            f"💡 {question['explanation']}",
            parse_mode="HTML",
            reply_markup=next_button,
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("prepsn:"))
async def cb_prep_semi_next(cb: CallbackQuery):
    try:
        question_index = int(cb.data.split(":", 1)[1])
    except ValueError:
        return await cb.answer()
    user_id = cb.from_user.id
    if prep_semi_progress.get(user_id) != question_index:
        return await cb.answer()
    await cb.answer()
    await send_prep_semi_question(cb.message, user_id)


@router.callback_query(F.data == "prepsemi_done:new_rules")
async def cb_prep_semi_done(cb: CallbackQuery):
    user_id = cb.from_user.id
    await cb.answer()
    prep_semi_progress.pop(user_id, None)
    set_learning_stage_done(user_id, "tricky")
    await show_new_rules_learning_path(cb.message, user_id)


@router.callback_query(F.data == "prepmemory_done:new_rules")
async def cb_prep_memory_done(cb: CallbackQuery):
    user_id = cb.from_user.id
    await cb.answer()
    prep_memory_progress.pop(user_id, None)
    set_learning_stage_done(user_id, "memory")
    await show_new_rules_learning_path(cb.message, user_id)


@router.callback_query(F.data == "prepquiz_done:new_rules")
async def cb_prep_quiz_done(cb: CallbackQuery):
    user_id = cb.from_user.id
    await cb.answer()
    prep_quiz_progress.pop(user_id, None)
    set_learning_stage_done(user_id, "quick")
    await show_new_rules_learning_path(cb.message, user_id)


@router.callback_query(F.data.startswith("opt:"))
async def cb_option(cb: CallbackQuery):
    user_id = cb.from_user.id
    data = current_question.get(user_id)
    if not data:
        return await cb.answer()
    song = get_song_by_id(data["song_id"])
    fragment = song["fragments"][data["fragment_index"]]
    if fragment.get("type") != "choose" or data.get("done_idx") == data["fragment_index"]:
        return await cb.answer()
    chosen = int(cb.data.split(":")[1])
    if chosen != fragment["answer"]:
        return await cb.answer("Не совсем 🙂 Попробуй ещё раз")
    data["done_idx"] = data["fragment_index"]
    score = add_score(user_id, 10)
    explanation = fragment.get("explanation_ru", "")
    try:
        await cb.message.edit_text(
            f"✅ Отлично!\n\n{fragment['question']}\n\nОтвет: {fragment['options'][chosen]}\n"
            f"{explanation}\n\nТвой счет: {score} ⭐",
            reply_markup=practice_markup(fragment.get("practice_url", "")),
        )
    except Exception:
        pass
    await cb.answer()
    await finish_step(cb.message, user_id)

async def send_fragment(message: Message, user_id: int):
    data = current_question.get(user_id)
    if not data:
        return await show_songs_menu(message, user_id)

    song = get_song_by_id(data["song_id"])
    idx = data["fragment_index"]
    fragment = song["fragments"][idx]

    # Сброс подсказок для нового фрагмента
    data["hints_used"] = 0
    data["hint_level"] = 0
    data["hint_pos"] = None
    data["practice_url"] = fragment.get("practice_url", "")

    if fragment.get("type") in ("choose", "practice"):
        if fragment.get("file") and "start" in fragment and "end" in fragment:
            in_path = os.path.join("audio", fragment["file"])
            out_path = os.path.join("audio", f"cut_{data['song_id']}_{idx}.mp4")
            if not os.path.exists(in_path):
                await message.answer(f"⚠️ Базовый файл {fragment['file']} не найден в папке audio")
            else:
                if not os.path.exists(out_path):
                    await message.answer("🔄 Подготавливаю видео-кружочек...")
                    cut_video_note(in_path, out_path, fragment["start"], fragment["end"])
                if os.path.exists(out_path):
                    await message.bot.send_video_note(chat_id=message.chat.id, video_note=FSInputFile(out_path))
                else:
                    await message.answer("⚠️ Ошибка обработки видео.")
        return await send_activity(message, user_id, fragment)

    input_path = os.path.join("audio", fragment["file"])
    if not os.path.exists(input_path):
        return await message.answer(f"⚠️ Базовый файл {fragment['file']} не найден в папке audio")

    if "start" in fragment and "end" in fragment:
        output_filename = f"cut_{data['song_id']}_{idx}.mp4"
        output_path = os.path.join("audio", output_filename)
        
        if not os.path.exists(output_path):
            await message.answer("🔄 Подготавливаю видео-кружочек...")
            cut_video_note(input_path, output_path, fragment["start"], fragment["end"])
        
        target_file = output_path
    else:
        target_file = input_path

    if os.path.exists(target_file):
        await message.bot.send_video_note(chat_id=message.chat.id, video_note=FSInputFile(target_file))
    else:
        await message.answer("⚠️ Ошибка обработки видео.")
        return

    if fragment.get("type") == "word_order":
        full_text = fragment["text"]
        lines = [line.strip() for line in full_text.split("\n") if line.strip()]
        
        # Защита от повторного перемешивания при Reset: берем уже сохраненную строку или выбираем новую
        if "target_line" not in data:
            candidates = [i for i, l in enumerate(lines) if len(l.split()) >= 3] or list(range(len(lines)))
            target_index = random.choice(candidates)
            target_line = lines[target_index]
            data["target_line"] = target_line
            data["target_index"] = target_index
        else:
            target_line = data["target_line"]

        clean_text = target_line.replace(",", "").replace(".", "").replace("(", "").replace(")", "")
        words = clean_text.split()

        indices = list(range(len(words)))
        random.seed(user_id + idx)
        random.shuffle(indices)

        data["target_line"] = target_line
        data["words_list"] = words
        data["shuffled_indices"] = indices
        data["selected_indices"] = []
        data["current_assembled"] = ""
        data["word_order_header"] = "🧩 **Послушай кружочек и собери строчку!** Нажимай на слова по порядку:"

        kb = words_kb(data)
        await message.answer(
            f"{data['word_order_header']}\n\n**Твоя фраза:** (пока пусто)",
            reply_markup=kb,
            parse_mode="Markdown",
        )
    else:
        sent = await message.answer(fragment["text"], reply_markup=gap_kb(data["practice_url"]))
        data["gap_msg_id"] = sent.message_id

@router.callback_query(F.data.startswith("word:"))
async def cb_word_click(cb: CallbackQuery):
    user_id = cb.from_user.id
    if user_id not in current_question:
        return await cb.answer()

    data = current_question[user_id]
    clicked_idx = int(cb.data.split(":")[1])
    
    if clicked_idx in data["selected_indices"]:
        return await cb.answer()

    data["selected_indices"].append(clicked_idx)
    data["hint_pos"] = None
    current_words = [data["words_list"][data["shuffled_indices"][i]] for i in data["selected_indices"]]
    data["current_assembled"] = " ".join(current_words)
    
    song = get_song_by_id(data["song_id"])
    fragment = song["fragments"][data["fragment_index"]]
    
    if len(data["selected_indices"]) == len(data["words_list"]):
        assembled = data["current_assembled"]
        clean_target = (
            data["target_line"]
            .replace(",", "")
            .replace(".", "")
            .replace("(", "")
            .replace(")", "")
        )
        correct = " ".join(clean_target.split())

        if assembled.lower().strip() != correct.lower().strip():
            data["selected_indices"] = []
            data["current_assembled"] = ""

            kb = words_kb(data)
            display_text = (
                f"❌ Неверный порядок, попробуй ещё раз\n\n"
                f"{data['word_order_header']}\n\n"
                f"**Твоя фраза:** (пока пусто)"
            )
            try:
                await cb.message.edit_text(display_text, reply_markup=kb, parse_mode="Markdown")
            except Exception:
                pass
            await cb.answer()
            return

        score = add_score(user_id, points_for(data))
        trans = fragment.get("translation_ru", "")
        # Если перевод построчный (строк столько же, сколько в тексте),
        # показываем перевод именно той строчки, которую собирал игрок.
        text_lines = [l.strip() for l in fragment.get("text", "").split("\n") if l.strip()]
        trans_lines = [l.strip() for l in trans.split("\n") if l.strip()]
        t_idx = data.get("target_index")
        if t_idx is not None and len(trans_lines) == len(text_lines):
            trans = trans_lines[t_idx]

        await cb.message.edit_text(
            f"✅ **Отлично сработано!**\n\n📝 Строчка: *{data['target_line']}*\n\n"
            f"Твой счет: {score} ⭐\nПеревод: {trans}",
            parse_mode="Markdown",
            reply_markup=practice_markup(fragment.get("practice_url", "")),
        )

        # Очищаем сохраненную строку для следующего раунда
        if "target_line" in data:
            del data["target_line"]
        data.pop("target_index", None)

        if data["fragment_index"] >= len(song["fragments"]) - 1:
            if data["song_id"] == "new_rules":
                set_learning_stage_done(user_id, "song")
            del current_question[user_id]
            await cb.message.answer("🔥 **Песня полностью разобрана! Превосходный результат!**", reply_markup=main_kb)
            # ИСПРАВЛЕНО: раньше сюда передавался cb.message, из-за чего
            # get_user_score() считал очки бота, а не игрока, и счёт показывался как 0.
            await show_songs_menu(cb.message, user_id)
        else:
            data["awaiting_next"] = True
            await cb.message.answer("Переходим к следующему фрагменту?", reply_markup=next_fragment_kb)
        await cb.answer()
        return

    display_text = f"{data['word_order_header']}\n\n**Твоя фраза:** {data['current_assembled']}"
    kb = words_kb(data)
    
    try:
        await cb.message.edit_text(display_text, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        pass
    await cb.answer()

@router.callback_query(F.data == "word_reset")
async def cb_word_reset(cb: CallbackQuery):
    user_id = cb.from_user.id
    if user_id not in current_question:
        return await cb.answer()
    
    data = current_question[user_id]
    data["selected_indices"] = []
    data["hint_pos"] = None
    data["current_assembled"] = ""
    
    display_text = f"{data['word_order_header']}\n\n**Твоя фраза:** (пока пусто)"
    kb = words_kb(data)
    
    try:
        await cb.message.edit_text(display_text, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        pass
    await cb.answer("Выбор сброшен 🔄")

@router.callback_query(F.data == "word_undo")
async def cb_word_undo(cb: CallbackQuery):
    user_id = cb.from_user.id
    if user_id not in current_question:
        return await cb.answer()

    data = current_question[user_id]
    if not data.get("selected_indices"):
        return await cb.answer("Пока нечего убирать")

    data["selected_indices"].pop()
    data["hint_pos"] = None
    current_words = [data["words_list"][data["shuffled_indices"][i]] for i in data["selected_indices"]]
    data["current_assembled"] = " ".join(current_words)

    phrase = data["current_assembled"] if data["current_assembled"] else "(пока пусто)"
    display_text = f"{data['word_order_header']}\n\n**Твоя фраза:** {phrase}"
    kb = words_kb(data)

    try:
        await cb.message.edit_text(display_text, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        pass
    await cb.answer("Убрано последнее слово")

@router.callback_query(F.data == "hint_word")
async def cb_hint_word(cb: CallbackQuery):
    """Подсказка в сборке строчки: подсвечивает кнопку со следующим правильным словом."""
    data = current_question.get(cb.from_user.id)
    if not data or data.get("awaiting_next") or not data.get("words_list"):
        return await cb.answer()
    words = data["words_list"]
    selected = data["selected_indices"]
    n = len(selected)
    if n >= len(words):
        return await cb.answer()
    chosen = [words[data["shuffled_indices"][i]].lower() for i in selected]
    if chosen != [w.lower() for w in words[:n]]:
        return await cb.answer(
            "В выбранных словах есть ошибка. Нажми «⬅️ Убрать последнее слово» или «Сбросить всё».",
            show_alert=True,
        )
    target = words[n].lower()
    pos = next(
        (p for p, wi in enumerate(data["shuffled_indices"]) if p not in selected and words[wi].lower() == target),
        None,
    )
    if pos is None:
        return await cb.answer()
    if data.get("hint_pos") == pos:
        return await cb.answer("Подсказка уже на экране 👉")
    data["hint_pos"] = pos
    data["hints_used"] = data.get("hints_used", 0) + 1
    try:
        await cb.message.edit_reply_markup(reply_markup=words_kb(data))
    except Exception:
        pass
    await cb.answer("Подсвечено следующее слово 👉")

@router.callback_query(F.data == "hint_gap")
async def cb_hint_gap(cb: CallbackQuery):
    """Подсказка в задании с пропуском: каждое нажатие открывает ещё одну букву ответа."""
    data = current_question.get(cb.from_user.id)
    if not data or data.get("awaiting_next") or data.get("awaiting_continue"):
        return await cb.answer()
    if data.get("gap_msg_id") != cb.message.message_id:
        return await cb.answer()
    song = get_song_by_id(data["song_id"])
    fragment = song["fragments"][data["fragment_index"]]
    answer = fragment.get("answer")
    if not answer:
        return await cb.answer()
    max_level = len(answer) - 1  # последнюю букву не открываем
    level = data.get("hint_level", 0)
    if max_level < 1:
        return await cb.answer("Слово слишком короткое для подсказки")
    if level >= max_level:
        return await cb.answer("Больше подсказок нет 🙂")
    level += 1
    data["hint_level"] = level
    data["hints_used"] = data.get("hints_used", 0) + 1
    mask = " ".join(list(answer[:level]) + ["_"] * (len(answer) - level))
    text = fragment["text"]
    text = text.replace("___", mask, 1) if "___" in text else f"{text}\n{mask}"
    try:
        await cb.message.edit_text(text, reply_markup=gap_kb(data.get("practice_url", "")))
    except Exception:
        pass
    await cb.answer()

# Flexible matching for New Rules chunks.
# Match the lexical core, not the complete memorised sentence.
# Extra words and object pronouns are allowed where the construction permits them.
NEW_RULES_CHUNK_PATTERNS = {
    "make yourself crazy": (
        r"\b(?:make|makes|making|made)\b"
        r"(?:\s+(?:myself|yourself|himself|herself|itself|ourselves|yourselves|themselves|"
        r"me|you|him|her|us|them|someone|somebody))?"
        r"(?:\s+\w+){0,2}\s+crazy\b"
    ),
    "pick up the phone": (
        r"\bpick(?:s|ed|ing)?\b"
        r"(?:\s+(?:up\s+(?:(?:the|my|your|his|her|our|their)\s+)?phone|"
        r"(?:(?:the|my|your|his|her|our|their)\s+)?phone\s+up))\b"
    ),
    "let him in": (
        r"\blet(?:s|ting)?\b"
        r"(?:\s+(?:(?:me|you|him|her|us|them|someone|somebody|anyone|anybody)|"
        r"(?:my|your|his|her|our|their)\s+\w+))?"
        r"(?:\s+back)?\s+in\b"
    ),
    "kick him out": (
        r"\bkick(?:s|ed|ing)?\b"
        r"(?:\s+(?:(?:me|you|him|her|us|them|someone|somebody|anyone|anybody)|"
        r"(?:my|your|his|her|our|their)\s+\w+))?"
        r"(?:\s+right)?\s+out\b"
    ),
    "get over him": (
        r"\b(?:get|gets|getting|got|gotten)\s+over\s+"
        r"(?:(?:me|you|him|her|us|them|it|someone|somebody)|"
        r"(?:my|your|his|her|our|their)\s+(?:ex|ex-boyfriend|ex-girlfriend|"
        r"relationship|breakup)|(?:the|this|that|an?)\s+"
        r"(?:ex|breakup|relationship|past))\b"
    ),
    "keep pushing forward": (
        r"\b(?:keep|keeps|keeping|kept)\s+(?:on\s+)?push(?:es|ed|ing)?\s+"
        r"(?:(?:me|you|him|her|it|us|them|myself|yourself|himself|herself|"
        r"itself|ourselves|yourselves|themselves|someone|somebody)\s+)?forward\b"
    ),
    "pull someone backwards": (
        r"\bpull(?:s|ed|ing)?\b"
        r"(?:\s+(?:(?:me|you|him|her|us|them|someone|somebody|anyone|anybody)|"
        r"(?:my|your|his|her|our|their)\s+\w+))?"
        r"(?:\s+\w+){0,1}\s+back(?:wards)?\b"
    ),
    "see the pattern": (
        r"\b(?:see|sees|seeing|saw|seen)\b"
        r"(?:\s+(?:(?:the\s+same|the|same|this|that|a)\s+)?patterns?)\b"
    ),
}


def find_matching_new_rules_chunks(answer: str, accepted_chunks: list[str] | None = None) -> list[str]:
    """Find all recognisable New Rules chunks; optionally filter to situation-approved ones."""
    text = " ".join((answer or "").lower().split())
    matched = []
    for chunk, pattern in NEW_RULES_CHUNK_PATTERNS.items():
        if re.search(pattern, text, flags=re.IGNORECASE):
            if accepted_chunks is None or chunk in accepted_chunks:
                matched.append(chunk)
    return matched

async def check_answer(message: Message):
    user_id = message.from_user.id

    # During New Rules Situation Challenge, accept a free response containing
    # at least one chunk appropriate to the current situation.
    if user_id in prep_situation_progress:
        question_index = prep_situation_progress[user_id]
        if question_index >= len(NEW_RULES_SITUATION_QUESTIONS):
            prep_situation_progress.pop(user_id, None)
            return
        question = NEW_RULES_SITUATION_QUESTIONS[question_index]
        answer = (message.text or "").strip()
        # First detect every chunk in the answer, then decide which ones fit this situation.
        all_matched_chunks = find_matching_new_rules_chunks(answer)
        suitable_chunks = [
            chunk for chunk in all_matched_chunks
            if chunk in question["accepted_chunks"]
        ]
        if not suitable_chunks:
            examples = ", ".join(question["accepted_chunks"])
            found_note = (
                "\nЯ заметил(а): " + ", ".join(all_matched_chunks) + ". "
                "Но эти выражения не подходят к данной ситуации.\n"
                if all_matched_chunks else "\nПока не нашёл(ла) знакомый chunk.\n"
            )
            return await message.answer(
                "Хорошая попытка 🙂" + found_note
                + f"Попробуй ещё раз и используй хотя бы один подходящий chunk: <b>{examples}</b>",
                parse_mode="HTML",
            )

        next_index = question_index + 1
        prep_situation_progress[user_id] = next_index
        if next_index < len(NEW_RULES_SITUATION_QUESTIONS):
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➡️ Next situation", callback_data=f"prepsituation_next:{next_index}")],
                [InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")],
            ])
        else:
            set_learning_stage_done(user_id, "situation")
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="↩️ Back to Learning Path", callback_data="path:new_rules:menu")]
            ])
        feedback = (
            "✅ <b>Nice work!</b>\n\n"
            "I found these chunks in your answer:\n"
            + "\n".join(f"• <b>{chunk}</b>" for chunk in all_matched_chunks)
            + "\n\n<b>Suitable for this situation:</b>\n"
            + "\n".join(f"• <b>{chunk}</b>" for chunk in suitable_chunks)
            + "\nYou used suitable expressions in a new situation. That's the goal!"
        )
        return await message.answer(
            feedback,
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    # During New Rules Memory Challenge, check the learner's typed lexical chunk first.
    if user_id in prep_memory_progress:
        question_index = prep_memory_progress[user_id]
        if question_index >= len(NEW_RULES_MEMORY_QUESTIONS):
            prep_memory_progress.pop(user_id, None)
            return
        question = NEW_RULES_MEMORY_QUESTIONS[question_index]
        answer = " ".join((message.text or "").lower().strip().replace(".", "").replace(",", "").split())
        accepted = [" ".join(item.lower().strip().replace(".", "").replace(",", "").split()) for item in question["answers"]]
        if answer not in accepted:
            return await message.answer(
                "Not quite 🙂 Попробуй ещё раз. Вспомни выражение из диалога и напиши его полностью.")

        next_index = question_index + 1
        prep_memory_progress[user_id] = next_index
        if next_index < len(NEW_RULES_MEMORY_QUESTIONS):
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➡️ Следующий вопрос", callback_data=f"prepmemory_next:{next_index}")]
            ])
        else:
            set_learning_stage_done(user_id, "memory")
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="↩️ Back to Learning Path", callback_data="path:new_rules:menu")]
            ])
        return await message.answer(
            f"✅ <b>That's right!</b>\n\n"
            f"<b>{question['display_answer']}</b>\n"
            f"💡 {question['explanation']}",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    if user_id not in current_question or any(current_question[user_id].get(k) for k in ["awaiting_next", "awaiting_continue"]):
        return
    
    data = current_question[user_id]
    song = get_song_by_id(data["song_id"])
    fragment = song["fragments"][data["fragment_index"]]

    ftype = fragment.get("type")
    if ftype == "choose":
        return
    if ftype == "practice":
        return await handle_practice(message, user_id, data, song, fragment)

    # ЗАЩИТА: Если это режим сборки слов, текстовые сообщения тут обрабатывать не нужно!
    if fragment.get("type") == "word_order":
        return

    if message.text.lower().strip() == fragment["answer"].lower().strip():
        score = add_score(user_id, points_for(data))
        trans = fragment.get("translation_ru", "")

        if data["fragment_index"] >= len(song["fragments"]) - 1:
            if data["song_id"] == "new_rules":
                set_learning_stage_done(user_id, "song")
            del current_question[user_id]
            await message.answer(f"✅ Correct! (Total: {score} ⭐)\n\nTranslation: {trans}\n\n🔥 Song Finished!", reply_markup=main_kb)
            return await show_songs_menu(message, user_id)

        if data["song_id"] == "the_beatles_yesterday" and data["fragment_index"] == 4:
            data["awaiting_continue"] = True
            await message.answer(f"✅ Correct! (Total: {score} ⭐)\n\nTranslation: {trans}\n\nPart done! Continue?", reply_markup=pause_choice_kb)
        else:
            data["awaiting_next"] = True
            await message.answer(f"✅ Correct! (Total: {score} ⭐)\n\nTranslation: {trans}", reply_markup=next_fragment_kb)
    else:
        await message.answer(f"❌ Not quite. Correct word: {fragment['answer']}")

async def next_fragment(message: Message):
    uid = message.from_user.id
    if uid in current_question and current_question[uid].get("awaiting_next"):
        current_question[uid].update({"fragment_index": current_question[uid]["fragment_index"] + 1, "awaiting_next": False})
        await send_fragment(message, uid)

async def continue_song(message: Message):
    uid = message.from_user.id
    if uid in current_question and current_question[uid].get("awaiting_continue"):
        current_question[uid].update({"fragment_index": current_question[uid]["fragment_index"] + 1, "awaiting_continue": False})
        await send_fragment(message, uid)

async def cmd_start(message: Message):
    await message.answer("Welcome!", reply_markup=main_kb)
    await show_songs_menu(message, message.from_user.id)

async def show_songs_menu(message: Message, user_id: int | None = None):
    # ИСПРАВЛЕНО: раньше здесь всегда бралось message.from_user.id,
    # а если message приходил из callback-контекста бота (cb.message),
    # это был ID бота, а не игрока — из-за чего счёт всегда показывался как 0.
    # Теперь ID пользователя можно передать явно.
    uid = user_id if user_id is not None else message.from_user.id
    score = get_user_score(uid)
    song_rows = []
    for s in SONGS:
        if "external_url" in s:
            song_rows.append([InlineKeyboardButton(text=s["title"], url=s["external_url"])])
        else:
            song_rows.append([InlineKeyboardButton(text=s["title"], callback_data=f"song:{s['id']}")])
    kb = InlineKeyboardMarkup(
        inline_keyboard=song_rows + [[InlineKeyboardButton(text="Reset Score 🔄", callback_data="reset")]]
    )
    await message.answer(f"Your Total Score: {score} ⭐\nChoose a song:", reply_markup=kb)

async def show_fragments_menu(message: Message, song_id: str):
    song = get_song_by_id(song_id)
    if not song:
        return
    btns = [
        [InlineKeyboardButton(text=str(i + 1), callback_data=f"sel_f:{song_id}:{i}") for i in range(j, min(j + 4, len(song["fragments"])))]
        for j in range(0, len(song["fragments"]), 4)
    ]
    if song_id == "new_rules":
        btns.append([InlineKeyboardButton(text="↩️ Learning Path", callback_data="path:new_rules:menu")])
    await message.answer(f"Choose a fragment for {song['title']}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))

@router.callback_query(F.data.startswith("song:"))
async def cb_song(cb: CallbackQuery):
    await cb.answer()
    song_id = cb.data.split(":")[1]
    song = get_song_by_id(song_id)
    intro = song.get("intro_video_note") if song else None
    if isinstance(intro, str) and intro:
        await cb.message.answer("🎧 Шаг 1: просто послушай кружочек — без заданий.")
        try:
            await cb.message.answer_video_note(video_note=intro)
        except Exception as e:
            await cb.message.answer(f"⚠️ Ошибка отправки кружочка:\n{e}")
    elif isinstance(intro, dict) and "start" in intro and "end" in intro:
        await cb.message.answer("🎧 Шаг 1: просто послушай кружочек — без заданий.")
        input_path = os.path.join("audio", intro["file"])
        output_path = os.path.join("audio", f"cut_{song_id}_intro.mp4")
        if not os.path.exists(input_path):
            await cb.message.answer(f"⚠️ Базовый файл {intro['file']} не найден в папке audio")
        else:
            if not os.path.exists(output_path):
                await cb.message.answer("🔄 Подготавливаю видео-кружочек...")
                cut_video_note(input_path, output_path, intro["start"], intro["end"])
            if os.path.exists(output_path):
                await cb.message.bot.send_video_note(
                    chat_id=cb.message.chat.id,
                    video_note=FSInputFile(output_path),
                )
            else:
                await cb.message.answer("⚠️ Ошибка обработки видео.")
    # Для New Rules пользователь выбирает формат обучения после вступительного видео.
    if song_id == "new_rules":
        mode_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📚 With preparation — с подготовкой", callback_data=f"mode:prep:{song_id}")],
            [InlineKeyboardButton(text="🎧 Without preparation — без подготовки", callback_data=f"mode:direct:{song_id}")],
        ])
        await cb.message.answer(
            "How would you like to practise this song?\n\n"
            "📚 With preparation — learn the useful expressions first.\n"
            "🎧 Without preparation — go straight to the song exercises.",
            reply_markup=mode_kb,
        )
    else:
        await show_fragments_menu(cb.message, song_id)

async def send_new_rules_presentation(message: Message, user_id: int):
    set_learning_stage_done(user_id, "presentation")
    await message.answer(
        "📚 <b>WITH PREPARATION</b>\n"
        "<i>Знакомимся с выражениями в контексте</i>\n\n"
        "💬 <b>Anna & Lisa</b>\n"
        "Прочитай разговор. Обрати внимание на выражения, выделенные жирным.",
        parse_mode="HTML",
    )
    await message.answer(
        "👩 <b>ANNA</b>\n"
        "I can't stop thinking about him. I <b>make myself crazy</b> "
        "every time he doesn't reply to my messages.", parse_mode="HTML")
    await message.answer(
        "👩‍🦰 <b>LISA</b>\n"
        "You need to stop letting him <b>pull you backwards</b>. "
        "You've been trying to <b>keep pushing forward</b>.", parse_mode="HTML")
    await message.answer(
        "👩 <b>ANNA</b>\n"
        "But what if he calls me tonight? Should I <b>pick up the phone</b>?", parse_mode="HTML")
    await message.answer(
        "👩‍🦰 <b>LISA</b>\n"
        "I wouldn't. And don't <b>let him in</b> again. "
        "Remember, you had to <b>kick him out</b> last time!", parse_mode="HTML")
    await message.answer(
        "👩 <b>ANNA</b>\n"
        "You're right. I think I'm finally starting to <b>see the pattern</b>. "
        "I need to <b>get over him</b> and move on.", parse_mode="HTML")
    await message.answer(
        "🎯 <b>TARGET LANGUAGE</b>\n\n"
        "1️⃣ make myself crazy\n2️⃣ pick up the phone\n3️⃣ let someone in\n"
        "4️⃣ kick someone out\n5️⃣ get over someone\n6️⃣ keep pushing forward\n"
        "7️⃣ pull someone backwards\n8️⃣ see the pattern\n\n"
        "💡 Прочитай диалог ещё раз и обрати внимание, как эти выражения используются в речи.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Back to Learning Path", callback_data="path:new_rules:menu")]
        ]),
    )


@router.callback_query(F.data.startswith("path:new_rules:"))
async def cb_new_rules_learning_path(cb: CallbackQuery):
    stage = cb.data.split(":", 2)[2]
    user_id = cb.from_user.id
    await cb.answer()
    if stage in ("menu", "exit"):
        clear_new_rules_activity(user_id)
        if stage == "exit":
            return await show_songs_menu(cb.message, user_id)
        return await show_new_rules_learning_path(cb.message, user_id)
    if stage == "presentation":
        return await send_new_rules_presentation(cb.message, user_id)
    if stage == "quick":
        prep_quiz_progress[user_id] = 0
        return await send_prep_quiz_question(cb.message, user_id)
    if stage == "tricky":
        prep_semi_progress[user_id] = 0
        return await send_prep_semi_question(cb.message, user_id)
    if stage == "memory":
        prep_memory_progress[user_id] = 0
        return await send_prep_memory_question(cb.message, user_id)
    if stage == "situation":
        prep_situation_progress[user_id] = 0
        return await send_prep_situation_question(cb.message, user_id)
    if stage == "song":
        clear_new_rules_activity(user_id)
        return await show_fragments_menu(cb.message, "new_rules")


@router.callback_query(F.data.startswith("mode:"))
async def cb_learning_mode(cb: CallbackQuery):
    _, mode, song_id = cb.data.split(":", 2)
    await cb.answer()
    if mode == "direct":
        await show_fragments_menu(cb.message, song_id)
    elif mode == "prep" and song_id == "new_rules":
        clear_new_rules_activity(cb.from_user.id)
        await show_new_rules_learning_path(cb.message, cb.from_user.id)

@router.callback_query(F.data == "prepquiz_start:new_rules")
async def cb_prep_quiz_start(cb: CallbackQuery):
    prep_quiz_progress[cb.from_user.id] = 0
    await cb.answer()
    await send_prep_quiz_question(cb.message, cb.from_user.id)

@router.callback_query(F.data.startswith("prepmemory_next:"))
async def cb_prep_memory_next(cb: CallbackQuery):
    try:
        question_index = int(cb.data.split(":", 1)[1])
    except ValueError:
        return await cb.answer()
    user_id = cb.from_user.id
    if prep_memory_progress.get(user_id) != question_index:
        return await cb.answer()
    await cb.answer()
    await send_prep_memory_question(cb.message, user_id)


@router.callback_query(F.data.startswith("prepsituation_next:"))
async def cb_prep_situation_next(cb: CallbackQuery):
    try:
        question_index = int(cb.data.split(":", 1)[1])
    except ValueError:
        return await cb.answer()
    user_id = cb.from_user.id
    if prep_situation_progress.get(user_id) != question_index:
        return await cb.answer()
    await cb.answer()
    await send_prep_situation_question(cb.message, user_id)


@router.callback_query(F.data.startswith("prep_song:"))
async def cb_prep_song(cb: CallbackQuery):
    song_id = cb.data.split(":", 1)[1]
    await cb.answer()
    await show_fragments_menu(cb.message, song_id)

@router.message(F.video | F.video_note | F.document)
async def on_video_file_id(message: Message):
    if message.video_note:
        file_id = message.video_note.file_id
        kind = "video_note"
    elif message.video:
        file_id = message.video.file_id
        kind = "video"
    else:
        file_id = message.document.file_id
        kind = "document"
    await message.answer(f"{kind}:\n{file_id}")

@router.callback_query(F.data.startswith("sel_f:"))
async def cb_frag(cb: CallbackQuery):
    _, sid, fidx = cb.data.split(":")
    current_question[cb.from_user.id] = {"song_id": sid, "fragment_index": int(fidx)}
    await cb.answer()
    await send_fragment(cb.message, cb.from_user.id)

@router.callback_query(F.data == "reset")
async def cb_reset(cb: CallbackQuery):
    add_score(cb.from_user.id, -get_user_score(cb.from_user.id))
    await cb.answer("Reset!", show_alert=True)
    # ИСПРАВЛЕНО: передаём cb.from_user.id явно (см. show_songs_menu)
    await show_songs_menu(cb.message, cb.from_user.id)

async def main():
    init_db()
    bot = Bot(token=API_TOKEN, session=AiohttpSession())

    router.message.register(cmd_start, CommandStart())
    router.message.register(on_video_file_id, F.video | F.video_note | F.document)
    router.message.register(next_fragment, F.text == "Next")
    router.message.register(continue_song, F.text == "Continue this song")
    router.message.register(show_songs_menu, F.text.casefold() == "play")
    router.message.register(lambda m: m.answer(f"Score: {get_user_score(m.from_user.id)} ⭐"), F.text == "My score")

    # УДАЛЕНО: здесь раньше стоял рекурсивный вызов asyncio.run(main()),
    # который падал с RuntimeError ("cannot be called from a running event loop")
    # и обрывал регистрацию всех хендлеров ниже (check_answer, cb_word_click,
    # cb_word_reset никогда не регистрировались).

    # ПОСЛЕДНИЙ ХЕНДЛЕР ДЛЯ ТЕКСТА
    router.message.register(check_answer, F.text)

    router.callback_query.register(cb_word_click, F.data.startswith("word:"))
    router.callback_query.register(cb_word_reset, F.data == "word_reset")
    router.callback_query.register(cb_word_undo, F.data == "word_undo")

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
