import os
import json
import threading
import logging
from typing import Dict, Any

import requests
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ==================== LOGGING ====================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ==================== CONFIG ====================
# Render Environment Variables se automatic utha lega; na mile to neeche default daal sakte ho
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))  # Apna Telegram Numeric User ID daalein
FIREBASE_DB_URL = os.environ.get(
    "FIREBASE_DB_URL",
    "https://YOUR-PROJECT-default-rtdb.firebaseio.com",
).rstrip("/")
FIREBASE_AUTH = os.environ.get("FIREBASE_AUTH", "")  # Agar Database secret/auth hai to daalein, warna blank chhod dein

# ==================== FLASK KEEP-ALIVE (RENDER + UPTIMEROBOT) ====================
flask_app = Flask(__name__)


@flask_app.route("/")
@flask_app.route("/health")
def health_check():
    return "OK - Vipbot is Live!", 200


def run_flask():
    port = int(os.environ.get("PORT", 10000))
    flask_app.run(host="0.0.0.0", port=port, use_reloader=False)


# ==================== FIREBASE HELPERS ====================
def _fb_url(path: str) -> str:
    url = f"{FIREBASE_DB_URL}/{path.lstrip('/')}.json"
    if FIREBASE_AUTH:
        url += f"?auth={FIREBASE_AUTH}"
    return url


def fb_get(path: str) -> Any:
    try:
        r = requests.get(_fb_url(path), timeout=10)
        if r.status_code == 200:
            return r.json()
        logger.error("Firebase GET error %s: %s", r.status_code, r.text)
    except Exception as e:
        logger.error("Firebase GET exception: %s", e)
    return None


def fb_patch(path: str, data: Dict[str, Any]) -> bool:
    try:
        r = requests.patch(_fb_url(path), json=data, timeout=10)
        return r.status_code in (200, 204)
    except Exception as e:
        logger.error("Firebase PATCH exception: %s", e)
    return False


def save_user(user) -> None:
    if not FIREBASE_DB_URL or "YOUR-PROJECT" in FIREBASE_DB_URL:
        return
    uid = str(user.id)
    data = {
        "id": user.id,
        "first_name": user.first_name or "",
        "username": user.username or "",
    }
    fb_patch(f"users/{uid}", data)


def get_all_users() -> Dict[str, Any]:
    data = fb_get("users")
    return data if isinstance(data, dict) else {}


def is_owner_or_admin(user_id: int) -> bool:
    if OWNER_ID and user_id == OWNER_ID:
        return True
    admins = fb_get("admins")
    if isinstance(admins, dict) and str(user_id) in admins:
        return True
    return False


# ==================== KEYBOARDS ====================
def owner_panel_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("📝 Edit Welcome", callback_data="edit_welcome"),
            InlineKeyboardButton("👁 Preview", callback_data="preview_welcome"),
        ],
        [
            InlineKeyboardButton("📢 Broadcast", callback_data="broadcast"),
            InlineKeyboardButton("🗂 Manage Broadcasts", callback_data="manage_broadcasts"),
        ],
        [
            InlineKeyboardButton("👥 Users Count", callback_data="users_count"),
            InlineKeyboardButton("📋 Users List", callback_data="users_list"),
        ],
        [
            InlineKeyboardButton("🛡 Manage Admins", callback_data="manage_admins"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


# ==================== HANDLERS ====================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return

    save_user(user)

    if is_owner_or_admin(user.id):
        await update.message.reply_text(
            "👑 *Owner Panel*\n"
            "• Welcome mein `{user_name}` likho.\n"
            "• Kisi user ko reply karne ke liye likho:\n"
            "`/reply USER_ID aapka message`",
            parse_mode="Markdown",
            reply_markup=owner_panel_keyboard(),
        )
    else:
        welcome = fb_get("settings/welcome") or f"WELCOME, {user.first_name}!"
        welcome = str(welcome).replace("{user_name}", user.first_name or "User")
        await update.message.reply_text(welcome)


async def reply_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Owner/Admin command: /reply <user_id> <message>"""
    user = update.effective_user
    if not user or not is_owner_or_admin(user.id):
        return

    if len(context.args) < 2:
        await update.message.reply_text(
            "❌ Sahi format:\n`/reply USER_ID aapka message`\n\n"
            "Example:\n`/reply 9243604866 Bhai mil jayega, wait karo.`",
            parse_mode="Markdown",
        )
        return

    target_id_str = context.args[0].strip()
    reply_text = " ".join(context.args[1:]).strip()

    try:
        target_id = int(target_id_str)
    except ValueError:
        await update.message.reply_text("❌ USER_ID number mein hona chahiye.")
        return

    try:
        await context.bot.send_message(chat_id=target_id, text=reply_text)
        await update.message.reply_text(f"✅ Message `{target_id}` ko bhej diya gaya.", parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"❌ Bhejne mein error: {e}")


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return

    if not is_owner_or_admin(query.from_user.id):
        await query.answer("Access Denied!", show_alert=True)
        return

    data = query.data
    await query.answer()

    if data == "users_count":
        users = get_all_users()
        await query.message.reply_text(f"👥 Permanent Users: *{len(users)}*", parse_mode="Markdown")

    elif data == "users_list":
        users = get_all_users()
        if not users:
            await query.message.reply_text("ℹ️ Abhi koi user save nahi hai.")
            return

        lines = []
        for idx, (uid, info) in enumerate(users.items(), start=1):
            if isinstance(info, dict):
                name = info.get("first_name") or info.get("username") or "User"
            else:
                name = "User"
            lines.append(f"{idx}. {name} — `{uid}`")

        # Telegram message limit 4096 chars hoti hai, isliye chunks mein bhej rahe hain
        chunk = "📋 *Users List:*\n\n"
        for line in lines:
            if len(chunk) + len(line) + 2 > 3800:
                await query.message.reply_text(chunk, parse_mode="Markdown")
                chunk = ""
            chunk += line + "\n"
        if chunk.strip():
            await query.message.reply_text(chunk, parse_mode="Markdown")

    elif data == "preview_welcome":
        welcome = fb_get("settings/welcome") or "WELCOME, {user_name}!"
        await query.message.reply_text(str(welcome).replace("{user_name}", query.from_user.first_name or "User"))

    elif data in ("edit_welcome", "broadcast", "manage_broadcasts", "manage_admins"):
        await query.message.reply_text(
            f"ℹ️ `{data}` action trigger hua. Apna existing handler yahan rakh sakte ho.",
            parse_mode="Markdown",
        )


async def handle_user_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Normal users ke message Owner ko bhejta hai, aur Owner ke reply ko wapas user ko."""
    msg = update.message
    user = update.effective_user
    if not msg or not user:
        return

    save_user(user)

    # Agar Owner kisi user-message card par swipe-reply kare
    if is_owner_or_admin(user.id) and msg.reply_to_message:
        replied_text = msg.reply_to_message.text or msg.reply_to_message.caption or ""
        if "ID:" in replied_text:
            for line in replied_text.splitlines():
                if line.strip().startswith("ID:"):
                    uid_part = line.split("ID:", 1)[1].strip()
                    if uid_part.isdigit():
                        try:
                            await context.bot.send_message(chat_id=int(uid_part), text=msg.text or "")
                            await msg.reply_text(f"✅ Reply `{uid_part}` ko bhej diya gaya.", parse_mode="Markdown")
                        except Exception as e:
                            await msg.reply_text(f"❌ Reply fail: {e}")
                        return
        return

    # Normal user ka message Owner ko forward-style card mein bhejna
    if OWNER_ID and user.id != OWNER_ID:
        header = (
            f"📩 *User Message*\n"
            f"Name: {user.first_name or 'User'}\n"
            f"ID: `{user.id}`"
        )
        try:
            await context.bot.send_message(chat_id=OWNER_ID, text=header, parse_mode="Markdown")
            await msg.forward(chat_id=OWNER_ID)
        except Exception as e:
            logger.error("Failed to notify owner: %s", e)


# ==================== MAIN ====================
def main():
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        logger.error("BOT_TOKEN missing hai! Render Environment Variables ya code mein BOT_TOKEN set karein.")
        return

    # Flask server background thread mein
    threading.Thread(target=run_flask, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("reply", reply_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_message))

    logger.info("Vipbot polling started...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
