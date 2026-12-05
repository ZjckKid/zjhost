import os
import secrets
import string
import sys
import time
import traceback

import requests
import telebot
from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from json_manager import load_json, update_json

load_dotenv()

# Bot helper
def get_bot_username(token):
    """Get Telegram bot username from token using getMe."""
    if not token:
        return None
    try:
        response = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10, proxies={"http": None, "https": None, "all": None})
        response.raise_for_status()
        return response.json().get('result', {}).get('username')
    except Exception as e:
        print(f"Failed to resolve bot username from token: {e}")
        return None

# Конфігурація бота
BOT_TOKEN = os.getenv("ADMIN_TELEGRAM_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_TELEGRAM_ID", "0"))
BOT_USERNAME = get_bot_username(BOT_TOKEN)

bot = telebot.TeleBot(BOT_TOKEN)

# Файли для зберігання даних
ADMIN_CODES_DB = "bot_data/admin_codes.json"

# Створюємо папку якщо не існує
os.makedirs("bot_data", exist_ok=True)

def generate_code():
    """Генерує унікальний 6-значний код"""
    alphabet = string.ascii_uppercase + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(6))

@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    """Привітання"""
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "У вас немає доступу до цього бота.")
        return
    
    response = (
        "🔐 <b>Адмін Бот ZJH</b>\n\n"
        "Цей бот використовується для авторизації в адмін-панелі.\n\n"
        "Коли ви натискаєте кнопку авторизації на сайті, "
        "я надішлю вам код для входу.\n\n"
        "<b>Команди:</b>\n"
        "/cancel - Скасувати останній код\n"
        "/codes - Переглянути активні коди\n"
        "/stats - Статистика кодів\n"
        "/clear - Очистити всі прострочені коди"
    )
    bot.reply_to(message, response, parse_mode="HTML")

@bot.message_handler(commands=['cancel'])
def cancel_code(message):
    """Скасування останнього коду"""
    if message.from_user.id != ADMIN_ID:
        return
    
    def pop_latest(codes):
        now = time.time()
        active = [
            (code, data) for code, data in codes.items()
            if not data.get('used', False) and now - data.get('timestamp', 0) < 600
        ]
        if not active:
            return None
        latest = max(active, key=lambda item: item[1].get('timestamp', 0))[0]
        del codes[latest]
        return latest

    try:
        latest_code = update_json(ADMIN_CODES_DB, pop_latest)

        if latest_code is None:
            bot.reply_to(message, "❌ Немає активних кодів для скасування.", parse_mode="HTML")
            return

        bot.reply_to(
            message,
            f"✅ Код <code>{latest_code}</code> успішно скасовано!",
            parse_mode="HTML"
        )
    except Exception as e:
        bot.reply_to(message, f"❌ Помилка: {str(e)}", parse_mode="HTML")

@bot.message_handler(commands=['codes'])
def list_codes(message):
    """Список активних кодів"""
    if message.from_user.id != ADMIN_ID:
        return
    
    try:
        codes = load_json(ADMIN_CODES_DB)
        
        # Знаходимо активні коди
        active_codes = []
        for code, data in codes.items():
            if not data.get('used', False):
                time_left = 600 - (time.time() - data.get('timestamp', 0))
                if time_left > 0:
                    active_codes.append((code, time_left))
        
        if not active_codes:
            bot.reply_to(message, "📭 Немає активних кодів.", parse_mode="HTML")
            return
        
        response = "🔑 <b>Активні коди:</b>\n\n"
        for code, time_left in sorted(active_codes, key=lambda x: x[1], reverse=True):
            minutes = int(time_left // 60)
            seconds = int(time_left % 60)
            response += f"<code>{code}</code> - залишилось {minutes}:{seconds:02d}\n"
        
        bot.reply_to(message, response, parse_mode="HTML")
        
    except Exception as e:
        bot.reply_to(message, f"❌ Помилка: {str(e)}", parse_mode="HTML")

@bot.message_handler(commands=['stats'])
def show_stats(message):
    """Статистика кодів"""
    if message.from_user.id != ADMIN_ID:
        return
    
    try:
        codes = load_json(ADMIN_CODES_DB)
        
        total_codes = len(codes)
        used_codes = sum(1 for data in codes.values() if data.get('used', False))
        active_codes = sum(1 for code, data in codes.items() 
                          if not data.get('used', False) and 
                          time.time() - data.get('timestamp', 0) < 600)
        expired_codes = sum(1 for code, data in codes.items() 
                           if not data.get('used', False) and 
                           time.time() - data.get('timestamp', 0) >= 600)
        
        response = (
            f"📊 <b>Статистика кодів:</b>\n\n"
            f"🔢 Всього кодів: {total_codes}\n"
            f"✅ Використано: {used_codes}\n"
            f"🔓 Активних: {active_codes}\n"
            f"⏰ Прострочених: {expired_codes}"
        )
        
        bot.reply_to(message, response, parse_mode="HTML")
        
    except Exception as e:
        bot.reply_to(message, f"❌ Помилка: {str(e)}", parse_mode="HTML")

@bot.message_handler(commands=['clear'])
def clear_expired(message):
    """Очищення прострочених кодів"""
    if message.from_user.id != ADMIN_ID:
        return

    def purge(codes):
        now = time.time()
        keep = {
            code: data for code, data in codes.items()
            if not data.get('used', False) and now - data.get('timestamp', 0) < 600
        }
        removed = len(codes) - len(keep)
        codes.clear()
        codes.update(keep)
        return removed, len(keep)

    try:
        removed, left = update_json(ADMIN_CODES_DB, purge)

        bot.reply_to(
            message,
            f"🗑️ Очищено {removed} прострочених/використаних кодів.\n"
            f"📦 Залишилось {left} активних кодів.",
            parse_mode="HTML"
        )
    except Exception as e:
        bot.reply_to(message, f"❌ Помилка: {str(e)}", parse_mode="HTML")

def send_admin_code(user_id):
    """Надсилає код адміністратору"""
    try:
        if user_id != ADMIN_ID:
            return None

        def add(codes):
            new_code = generate_code()
            while new_code in codes:
                new_code = generate_code()
            codes[new_code] = {
                'timestamp': time.time(),
                'used': False,
                'type': 'admin'
            }
            return new_code

        code = update_json(ADMIN_CODES_DB, add)

        message = (
            f"🔐 <b>Код для входу в адмін-панель:</b>\n\n"
            f"<code>{code}</code>\n\n"
            f"⏱ Код дійсний протягом 10 хвилин.\n"
            f"❌ Скасувати: /cancel"
        )

        bot.send_message(ADMIN_ID, message, parse_mode="HTML")
        return code

    except Exception:
        traceback.print_exc()
        return None
    
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    """Обробка всіх інших повідомлень"""
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "⛔ У вас немає доступу до цього бота.")
        return
    
    bot.reply_to(message, 
                "ℹ️ Використовуйте команди для роботи з ботом.\n\n"
                "Доступні команди:\n"
                "/start - Допомога\n"
                "/codes - Активні коди\n"
                "/cancel - Скасувати код\n"
                "/stats - Статистика\n"
                "/clear - Очистити прострочені",
                parse_mode="HTML")

if __name__ == "__main__":
    print("Адмін бот ZJH запущено")
    print(f"Адмін ID: {ADMIN_ID}")
    try:
        bot.infinity_polling()
    except KeyboardInterrupt:
        print("\n\nБот зупинено користувачем")
    except Exception as e:
        print(f"\n\nПомилка: {str(e)}")
