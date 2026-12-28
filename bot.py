import os
import json
import signal
import asyncio
import logging
import threading
from datetime import datetime, timezone

from flask import Flask
import firebase_admin
from firebase_admin import credentials, db

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ---------------- ENV CONFIG ----------------
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.environ.get("OWNER_ID", "0").strip()
FIREBASE_CRED_JSON = os.environ.get("FIREBASE_CRED_JSON", "").strip()
FIREBASE_DB_URL = os.environ.get(
    "FIREBASE_DB_URL",
    "https://vipulbot-edeef-default-rtdb.firebaseio.com",
).strip()
PORT = int(os.environ.get("PORT", "10000"))

try:
    OWNER_ID = int(OWNER_ID_RAW)
except ValueError:
    OWNER_ID = 0

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable missing hai.")

# ---------------- FIREBASE INIT ----------------
def init_firebase():
    if firebase_admin._apps:
        return
    if FIREBASE_CRED_JSON:
        cred_dict = json.loads(FIREBASE_CRED_JSON)
        cred = credentials.Certificate(cred_dict)
    elif os.path.exists("serviceAccountKey.json"):
        cred = credentials.Certificate("serviceAccountKey.json")
    else:
        raise RuntimeError("FIREBASE_CRED_JSON environment variable missing hai.")

    firebase_admin.initialize_app(cred, {"databaseURL": FIREBASE_DB_URL})
    logger.info("Firebase Realtime Database initialized.")

init_firebase()

# ---------------- FLASK KEEP-ALIVE ----------------
flask_app = Flask(__name__)

@flask_app.route("/")
@flask_app.route("/health")
def health():
    return "OK - Vipbot is running", 200

def run_flask():
    flask_app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ---------------- HELPERS ----------------
def is_owner(user_id: int) -> bool:
    return bool(OWNER_ID and user_id == OWNER_ID)

def admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Users Count", callback_data="admin_count"),
            InlineKeyboardButton("Users List", callback_data="admin_users"),
        ],
        [
            InlineKeyboardButton("Broadcast", callback_data="admin_broadcast"),
            InlineKeyboardButton("Reply User", callback_data="admin_reply"),
        ],
    ])

def get_all_users() -> dict:
    data = db.reference("users").get()
    return data if isinstance(data, dict) else {}

# ---------------- BOT HANDLERS ----------------
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or not update.message:
        return

    user_ref = db.reference(f"users/{user.id}")
    existing = user_ref.get()
    now_iso = datetime.now(timezone.utc).isoformat()

    payload = {
        "id": user.id,
        "username": user.username or "",
        "first_name": user.first_name or "",
        "last_name": user.last_name or "",
        "last_seen": now_iso,
    }
    if not existing:
        payload["joined_at"] = now_iso

    user_ref.update(payload)

    await update.message.reply_text(
        f"Namaste {user.first_name or 'User'}! VIPUL X TRADER bot active hai aur Firebase se connected hai."
    )

    if OWNER_ID and not existing and user.id != OWNER_ID:
        try:
            await context.bot.send_message(
                chat_id=OWNER_ID,
                text=(
                    f"New User Registered:\n"
                    f"Name: {user.first_name or ''}\n"
                    f"Username: @{user.username or 'N/A'}\n"
                    f"ID: {user.id}"
                ),
            )
        except Exception as e:
            logger.warning("Owner notify failed: %s", e)

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not is_owner(user.id):
        return
    await update.message.reply_text("Admin Panel", reply_markup=admin_keyboard())

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not is_owner(user.id):
        return
    users = get_all_users()
    await update.message.reply_text(f"Bot Live hai. Total registered users: {len(users)}")

async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not is_owner(user.id):
        return
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        context.user_data["admin_mode"] = "broadcast"
        await update.message.reply_text("Broadcast message bhejo:")
        return
    await send_broadcast(update, context, text)

async def send_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    users = get_all_users()
    sent, failed = 0, 0
    for uid in users.keys():
        try:
            await context.bot.send_message(chat_id=int(uid), text=text)
            sent += 1
        except Exception:
            failed += 1
    if update.message:
        await update.message.reply_text(f"Broadcast complete. Sent: {sent}, Failed: {failed}")

async def reply_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not is_owner(user.id):
        return
    if len(context.args) < 2:
        context.user_data["admin_mode"] = "reply_wait"
        await update.message.reply_text("Format bhejo: <user_id> <message>")
        return
    target_id = context.args[0].strip()
    msg = " ".join(context.args[1:]).strip()
    try:
        await context.bot.send_message(chat_id=int(target_id), text=msg)
        await update.message.reply_text(f"Reply sent to {target_id}.")
    except Exception as e:
        await update.message.reply_text(f"Reply failed: {e}")

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return
    if not is_owner(query.from_user.id):
        await query.answer("Not authorized.", show_alert=True)
        return

    await query.answer()
    data = query.data

    if data == "admin_count":
        users = get_all_users()
        await query.message.reply_text(
            f"Total registered users: {len(users)}",
            reply_markup=admin_keyboard(),
        )
    elif data == "admin_users":
        users = get_all_users()
        if not users:
            await query.message.reply_text("Koi user nahi mila.", reply_markup=admin_keyboard())
            return
        lines = []
        for uid, info in list(users.items())[:30]:
            info = info if isinstance(info, dict) else {}
            uname = info.get("username") or "N/A"
            fname = info.get("first_name") or ""
            lines.append(f"• {uid} | {fname} (@{uname})")
        await query.message.reply_text("\n".join(lines), reply_markup=admin_keyboard())
    elif data == "admin_broadcast":
        context.user_data["admin_mode"] = "broadcast"
        await query.message.reply_text("Broadcast message type karke bhejo:")
    elif data == "admin_reply":
        context.user_data["admin_mode"] = "reply_wait"
        await query.message.reply_text("Reply bhejne ke liye likho: <user_id> <message>")

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    db.reference(f"users/{user.id}/last_seen").set(datetime.now(timezone.utc).isoformat())

    # Owner admin modes (broadcast / reply)
    if is_owner(user.id):
        mode = context.user_data.get("admin_mode")
        if mode == "broadcast":
            context.user_data["admin_mode"] = None
            await send_broadcast(update, context, text)
            return
        if mode == "reply_wait":
            context.user_data["admin_mode"] = None
            parts = text.split(" ", 1)
            if len(parts) < 2:
                await update.message.reply_text("Format galat hai. Use: <user_id> <message>")
                return
            target_id, msg = parts[0].strip(), parts[1].strip()
            try:
                await context.bot.send_message(chat_id=int(target_id), text=msg)
                await update.message.reply_text(f"Reply sent to {target_id}.")
            except Exception as e:
                await update.message.reply_text(f"Reply failed: {e}")
            return

        # Direct reply if owner replies to a forwarded/logged user message
        if update.message.reply_to_message:
            ref_text = update.message.reply_to_message.text or ""
            for line in ref_text.splitlines():
                if line.startswith("ID:"):
                    target_id = line.split(":", 1)[1].strip()
                    try:
                        await context.bot.send_message(chat_id=int(target_id), text=text)
                        await update.message.reply_text(f"Reply sent to {target_id}.")
                    except Exception as e:
                        await update.message.reply_text(f"Reply failed: {e}")
                    return

    # Normal user message -> forward/log to owner & Firebase inbox
    msg_record = {
        "user_id": user.id,
        "username": user.username or "",
        "first_name": user.first_name or "",
        "text": text,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    db.reference("inbox").push(msg_record)

    if OWNER_ID and user.id != OWNER_ID:
        try:
            await context.bot.send_message(
                chat_id=OWNER_ID,
                text=(
                    f"User Message:\n"
                    f"Name: {user.first_name or ''}\n"
                    f"Username: @{user.username or 'N/A'}\n"
                    f"ID: {user.id}\n"
                    f"Message: {text}"
                ),
            )
        except Exception as e:
            logger.warning("Forward to owner failed: %s", e)

# ---------------- ASYNC BOT RUNNER ----------------
async def run_bot():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("reply", reply_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("Initializing Telegram application...")
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    logger.info("Telegram polling started cleanly.")

    try:
        await stop_event.wait()
    finally:
        logger.info("Shutting down Telegram bot...")
        await app.updater.stop()
        await app.stop()
        await app.shutdown()

def main():
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    asyncio.run(run_bot())

if __name__ == "__main__":
    main()
