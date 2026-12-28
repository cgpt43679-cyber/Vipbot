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

from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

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
        f"Namaste {user.first_name or 'User'}! Bot active hai aur Firebase se connected hai."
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

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message:
        return
    if OWNER_ID and user.id != OWNER_ID:
        return

    users_data = db.reference("users").get() or {}
    count = len(users_data) if isinstance(users_data, dict) else 0
    await update.message.reply_text(f"Bot Live hai. Total registered users: {count}")

# ---------------- ASYNC BOT RUNNER ----------------
async def run_bot():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))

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
