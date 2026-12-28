import os
import json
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
    return "OK - Bot is running", 200

def run_flask():
    flask_app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ---------------- BOT HANDLERS ----------------
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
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

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or (OWNER_ID and user.id != OWNER_ID):
        return
    users_data = db.reference("users").get() or {}
    count = len(users_data) if isinstance(users_data, dict) else 0
    await update.message.reply_text(f"Bot Live hai. Total registered users: {count}")

# ---------------- MAIN ----------------
def main():
    # Flask ko daemon background thread mein start karo
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    # Telegram bot main thread mein run_polling se chalao
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))

    logger.info("Starting Telegram polling in MainThread...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
