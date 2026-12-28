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

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MessageEntity,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ================= LOGGING =================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ================= ENV CONFIG =================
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

# ================= FIREBASE INIT =================
def init_firebase():
    if not firebase_admin._apps:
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

# ================= FLASK KEEP ALIVE =================
flask_app = Flask(__name__)

@flask_app.route("/")
def home():
    return "OK - Vipbot is running", 200

@flask_app.route("/health")
def health():
    return "OK", 200

def run_flask():
    flask_app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ================= ENTITY HELPERS (PREMIUM EMOJIS) =================
def serialize_entities(entities):
    """Telegram MessageEntity list ko Firebase-safe JSON list me convert karta hai."""
    if not entities:
        return []
    result = []
    for e in entities:
        item = {
            "type": e.type,
            "offset": e.offset,
            "length": e.length,
        }
        if getattr(e, "url", None):
            item["url"] = e.url
        if getattr(e, "language", None):
            item["language"] = e.language
        if getattr(e, "custom_emoji_id", None):
            item["custom_emoji_id"] = str(e.custom_emoji_id)
        result.append(item)
    return result

def deserialize_entities(data):
    """Firebase JSON list ko wapas MessageEntity list me convert karta hai."""
    if not data:
        return None
    entities = []
    for item in data:
        try:
            kwargs = {
                "type": item["type"],
                "offset": int(item["offset"]),
                "length": int(item["length"]),
            }
            if item.get("url"):
                kwargs["url"] = item["url"]
            if item.get("language"):
                kwargs["language"] = item["language"]
            if item.get("custom_emoji_id"):
                kwargs["custom_emoji_id"] = str(item["custom_emoji_id"])
            entities.append(MessageEntity(**kwargs))
        except Exception as err:
            logger.warning("Entity skip hui: %s", err)
    return entities if entities else None

def build_markup(buttons):
    """Stored button list se InlineKeyboardMarkup banata hai."""
    if not buttons:
        return None
    rows = []
    for btn in buttons:
        text = btn.get("text", "").strip()
        url = btn.get("url", "").strip()
        if text and url:
            rows.append([InlineKeyboardButton(text, url=url)])
    return InlineKeyboardMarkup(rows) if rows else None

# ================= DATABASE HELPERS =================
def now_ts():
    return int(datetime.now(timezone.utc).timestamp())

def get_admins():
    data = db.reference("admins").get() or {}
    admin_ids = set()
    if isinstance(data, dict):
        for k, v in data.items():
            if v:
                try:
                    admin_ids.add(int(k))
                except ValueError:
                    pass
    if OWNER_ID:
        admin_ids.add(OWNER_ID)
    return admin_ids

def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID

def is_admin(user_id: int) -> bool:
    return user_id in get_admins()

def save_user(user):
    ref = db.reference(f"users/{user.id}")
    existing = ref.get() or {}
    name = (user.full_name or user.first_name or "User").strip()
    payload = {
        "id": user.id,
        "name": name,
        "username": user.username or "",
        "last_seen": now_ts(),
    }
    if not existing.get("joined_at"):
        payload["joined_at"] = now_ts()
    ref.update(payload)

def get_all_users():
    data = db.reference("users").get() or {}
    users = []
    if isinstance(data, dict):
        for uid, info in data.items():
            try:
                uid_int = int(uid)
            except ValueError:
                continue
            if isinstance(info, dict):
                users.append({
                    "id": uid_int,
                    "name": info.get("name", "User"),
                    "username": info.get("username", ""),
                })
            else:
                users.append({"id": uid_int, "name": "User", "username": ""})
    return sorted(users, key=lambda x: x["name"].lower())

def extract_media_payload(message):
    """Photo, Video, Audio, ya Text message ko Firebase payload me badalta hai."""
    payload = {
        "type": "text",
        "file_id": "",
        "text": "",
        "entities": [],
        "updated_at": now_ts(),
    }
    if message.photo:
        payload["type"] = "photo"
        payload["file_id"] = message.photo[-1].file_id
        payload["text"] = message.caption or ""
        payload["entities"] = serialize_entities(message.caption_entities)
    elif message.video:
        payload["type"] = "video"
        payload["file_id"] = message.video.file_id
        payload["text"] = message.caption or ""
        payload["entities"] = serialize_entities(message.caption_entities)
    elif message.audio:
        payload["type"] = "audio"
        payload["file_id"] = message.audio.file_id
        payload["text"] = message.caption or ""
        payload["entities"] = serialize_entities(message.caption_entities)
    elif message.voice:
        payload["type"] = "voice"
        payload["file_id"] = message.voice.file_id
        payload["text"] = message.caption or ""
        payload["entities"] = serialize_entities(message.caption_entities)
    else:
        payload["type"] = "text"
        payload["text"] = message.text or ""
        payload["entities"] = serialize_entities(message.entities)
    return payload

async def send_stored_payload(bot, chat_id, payload, buttons=None):
    """Saved payload (text/photo/video/audio + premium emojis + URL buttons) bhejta hai."""
    msg_type = payload.get("type", "text")
    file_id = payload.get("file_id", "")
    text = payload.get("text", "")
    entities = deserialize_entities(payload.get("entities"))
    markup = build_markup(buttons if buttons is not None else payload.get("buttons", []))

    if msg_type == "photo" and file_id:
        return await bot.send_photo(
            chat_id=chat_id,
            photo=file_id,
            caption=text or None,
            caption_entities=entities if text else None,
            reply_markup=markup,
        )
    if msg_type == "video" and file_id:
        return await bot.send_video(
            chat_id=chat_id,
            video=file_id,
            caption=text or None,
            caption_entities=entities if text else None,
            reply_markup=markup,
        )
    if msg_type == "audio" and file_id:
        return await bot.send_audio(
            chat_id=chat_id,
            audio=file_id,
            caption=text or None,
            caption_entities=entities if text else None,
            reply_markup=markup,
        )
    if msg_type == "voice" and file_id:
        return await bot.send_voice(
            chat_id=chat_id,
            voice=file_id,
            caption=text or None,
            caption_entities=entities if text else None,
            reply_markup=markup,
        )
    return await bot.send_message(
        chat_id=chat_id,
        text=text or " ",
        entities=entities,
        reply_markup=markup,
    )

async def edit_sent_broadcast_message(bot, chat_id, message_id, new_payload, new_buttons=None):
    """Pehle bheje gaye broadcast message ko text/caption/buttons ke sath edit karta hai."""
    text = new_payload.get("text", "")
    entities = deserialize_entities(new_payload.get("entities"))
    markup = build_markup(new_buttons)

    if new_payload.get("type", "text") == "text":
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text or " ",
            entities=entities,
            reply_markup=markup,
        )
    else:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=text or None,
            caption_entities=entities if text else None,
            reply_markup=markup,
        )

# ================= KEYBOARDS =================
def admin_menu_kb(user_id: int):
    rows = [
        [
            InlineKeyboardButton("👥 Users Count", callback_data="users_count"),
            InlineKeyboardButton("📋 Users List", callback_data="users_list"),
        ],
        [
            InlineKeyboardButton("👋 Welcome Message", callback_data="welcome_menu"),
            InlineKeyboardButton("📢 Broadcast", callback_data="bc_menu"),
        ],
    ]
    if is_owner(user_id):
        rows.append([InlineKeyboardButton("👑 Manage Admins", callback_data="admin_manage")])
    return InlineKeyboardMarkup(rows)

def welcome_menu_kb(has_welcome: bool):
    rows = [
        [InlineKeyboardButton("➕ Set / Edit Welcome", callback_data="welcome_set")],
    ]
    if has_welcome:
        rows.append([
            InlineKeyboardButton("👁 Preview", callback_data="welcome_preview"),
            InlineKeyboardButton("🗑 Delete", callback_data="welcome_delete"),
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="back_admin")])
    return InlineKeyboardMarkup(rows)

def bc_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ New Broadcast", callback_data="bc_new")],
        [InlineKeyboardButton("📝 Edit Last Broadcast", callback_data="bc_edit_last")],
        [InlineKeyboardButton("🗑 Delete Last Broadcast", callback_data="bc_delete_last")],
        [InlineKeyboardButton("⬅️ Back", callback_data="back_admin")],
    ])

def bc_draft_kb():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔗 Add Button", callback_data="bc_add_btn"),
            InlineKeyboardButton("🧹 Clear Buttons", callback_data="bc_clear_btns"),
        ],
        [
            InlineKeyboardButton("🚀 Send Now", callback_data="bc_send"),
            InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel"),
        ],
    ])

# ================= IN-MEMORY ADMIN STATE =================
# admin_states[user_id] = {"action": "...", ...}
admin_states = {}

# ================= COMMAND HANDLERS =================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    save_user(user)

    if is_admin(user.id):
        await update.message.reply_text(
            "Namaste VIPUL BHAI! VIPUL X TRADER bot active hai aur Firebase se connected hai.\n\n"
            "Admin panel kholne ke liye /admin bhejein."
        )
        return

    welcome_data = db.reference("welcome_message").get()
    if welcome_data and (welcome_data.get("text") or welcome_data.get("file_id")):
        try:
            await send_stored_payload(context.bot, user.id, welcome_data)
            return
        except Exception as e:
            logger.error("Welcome send error: %s", e)

    await update.message.reply_text(f"Welcome {user.first_name or 'Dost'}! Bot me aapka swagat hai.")

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not is_admin(user.id):
        await update.message.reply_text("Ye command sirf Admin ke liye hai.")
        return
    admin_states.pop(user.id, None)
    await update.message.reply_text("🛠 Admin Panel:", reply_markup=admin_menu_kb(user.id))

# ================= CALLBACK HANDLER =================
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    data = query.data
    await query.answer()

    if not is_admin(user.id):
        await query.message.reply_text("Access denied.")
        return

    if data == "back_admin":
        admin_states.pop(user.id, None)
        await query.edit_message_text("🛠 Admin Panel:", reply_markup=admin_menu_kb(user.id))
        return

    # --- USERS COUNT ---
    if data == "users_count":
        users = get_all_users()
        await query.edit_message_text(
            f"👥 Total Registered Users: {len(users)}",
            reply_markup=admin_menu_kb(user.id),
        )
        return

    # --- USERS LIST (NAME + ID) ---
    if data == "users_list":
        users = get_all_users()
        if not users:
            await query.edit_message_text(
                "Abhi koi user registered nahi hai.",
                reply_markup=admin_menu_kb(user.id),
            )
            return
        lines = [f"📋 Total Users: {len(users)}\n"]
        for idx, u in enumerate(users, start=1):
            uname = f" (@{u['username']})" if u.get("username") else ""
            lines.append(f"{idx}. {u['name']}{uname} — `{u['id']}`")
        text = "\n".join(lines)
        # Telegram 4096 char limit safe split
        if len(text) <= 4000:
            await query.message.reply_text(text, parse_mode="Markdown")
        else:
            chunk = ""
            for line in lines:
                if len(chunk) + len(line) + 1 > 3900:
                    await query.message.reply_text(chunk, parse_mode="Markdown")
                    chunk = ""
                chunk += line + "\n"
            if chunk:
                await query.message.reply_text(chunk, parse_mode="Markdown")
        return

    # --- WELCOME MENU ---
    if data == "welcome_menu":
        w = db.reference("welcome_message").get()
        has_w = bool(w and (w.get("text") or w.get("file_id")))
        status = "✅ Set hai" if has_w else "❌ Abhi set nahi hai"
        await query.edit_message_text(
            f"👋 Welcome Message Settings\nStatus: {status}",
            reply_markup=welcome_menu_kb(has_w),
        )
        return

    if data == "welcome_set":
        admin_states[user.id] = {"action": "await_welcome"}
        await query.message.reply_text(
            "Apna Welcome Message bhejein (Text, Photo, Video, Audio — Telegram Premium Emojis ke sath).\n\n"
            "Cancel karne ke liye /admin likhein."
        )
        return

    if data == "welcome_preview":
        w = db.reference("welcome_message").get()
        if not w:
            await query.message.reply_text("Koi Welcome Message set nahi hai.")
            return
        await send_stored_payload(context.bot, user.id, w)
        return

    if data == "welcome_delete":
        db.reference("welcome_message").delete()
        await query.edit_message_text(
            "🗑 Welcome Message delete kar diya gaya.",
            reply_markup=welcome_menu_kb(False),
        )
        return

    # --- BROADCAST MENU ---
    if data == "bc_menu":
        await query.edit_message_text("📢 Broadcast Menu:", reply_markup=bc_menu_kb())
        return

    if data == "bc_new":
        admin_states[user.id] = {"action": "await_bc_content", "buttons": []}
        await query.message.reply_text(
            "Broadcast message bhejein (Text, Photo, Video, Audio — Premium Emojis ke sath)."
        )
        return

    if data == "bc_add_btn":
        state = admin_states.get(user.id)
        if not state or not state.get("payload"):
            await query.message.reply_text("Pehle Broadcast message set karein.")
            return
        state["action"] = "await_bc_btn"
        await query.message.reply_text(
            "Button is format me bhejein:\n`Button Name | https://example.com`",
            parse_mode="Markdown",
        )
        return

    if data == "bc_clear_btns":
        state = admin_states.get(user.id)
        if state and state.get("payload"):
            state["buttons"] = []
            state["action"] = "bc_draft"
            await query.message.reply_text(
                "🧹 Saare buttons hata diye gaye.",
                reply_markup=bc_draft_kb(),
            )
        return

    if data == "bc_cancel":
        admin_states.pop(user.id, None)
        await query.message.reply_text("❌ Broadcast cancel kar diya gaya.", reply_markup=admin_menu_kb(user.id))
        return

    if data == "bc_send":
        state = admin_states.get(user.id)
        if not state or not state.get("payload"):
            await query.message.reply_text("Broadcast draft khaali hai.")
            return
        payload = state["payload"]
        buttons = state.get("buttons", [])
        users = get_all_users()
        sent_records = []
        ok = 0
        fail = 0
        await query.message.reply_text(f"🚀 {len(users)} users ko broadcast bheja ja raha hai...")

        for u in users:
            try:
                m = await send_stored_payload(context.bot, u["id"], payload, buttons)
                sent_records.append({"chat_id": u["id"], "message_id": m.message_id})
                ok += 1
                await asyncio.sleep(0.05)
            except Exception as e:
                fail += 1
                logger.warning("Broadcast fail user %s: %s", u["id"], e)

        db.reference("last_broadcast").set({
            "payload": payload,
            "buttons": buttons,
            "sent": sent_records,
            "sent_at": now_ts(),
        })
        admin_states.pop(user.id, None)
        await query.message.reply_text(
            f"✅ Broadcast complete!\nSent: {ok} | Failed: {fail}",
            reply_markup=admin_menu_kb(user.id),
        )
        return

    if data == "bc_edit_last":
        last = db.reference("last_broadcast").get()
        if not last or not last.get("sent"):
            await query.message.reply_text("Edit karne ke liye koi last broadcast nahi mila.")
            return
        admin_states[user.id] = {"action": "await_bc_edit_content"}
        await query.message.reply_text(
            "Updated Broadcast message bhejein (Premium Emojis ke sath). Purane buttons same rahenge."
        )
        return

    if data == "bc_delete_last":
        last = db.reference("last_broadcast").get()
        if not last or not last.get("sent"):
            await query.message.reply_text("Delete karne ke liye koi last broadcast nahi mila.")
            return
        deleted = 0
        for rec in last["sent"]:
            try:
                await context.bot.delete_message(chat_id=rec["chat_id"], message_id=rec["message_id"])
                deleted += 1
                await asyncio.sleep(0.03)
            except Exception:
                pass
        db.reference("last_broadcast").delete()
        await query.message.reply_text(
            f"🗑 Last broadcast delete ho gaya ({deleted} messages hataye gaye).",
            reply_markup=admin_menu_kb(user.id),
        )
        return

    # --- MANAGE ADMINS (OWNER ONLY) ---
    if data == "admin_manage":
        if not is_owner(user.id):
            await query.message.reply_text("Ye feature sirf Main Admin (Owner) ke liye hai.")
            return
        admins = sorted(list(get_admins()))
        txt = "👑 Current Admins:\n" + "\n".join([f"• `{aid}`" for aid in admins])
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Add Admin (ID)", callback_data="admin_add")],
            [InlineKeyboardButton("➖ Remove Admin (ID)", callback_data="admin_remove")],
            [InlineKeyboardButton("⬅️ Back", callback_data="back_admin")],
        ])
        await query.edit_message_text(txt, parse_mode="Markdown", reply_markup=kb)
        return

    if data == "admin_add":
        if not is_owner(user.id):
            return
        admin_states[user.id] = {"action": "await_add_admin"}
        await query.message.reply_text("Jise Admin banana hai uski numerical Telegram User ID bhejein:")
        return

    if data == "admin_remove":
        if not is_owner(user.id):
            return
        admin_states[user.id] = {"action": "await_remove_admin"}
        await query.message.reply_text("Jise Admin se hatana hai uski numerical Telegram User ID bhejein:")
        return

    # --- REPLY TO USER FROM PRIVATE INBOX ---
    if data.startswith("reply_user:"):
        target_id = int(data.split(":", 1)[1])
        admin_states[user.id] = {"action": "await_reply_user", "target_id": target_id}
        await query.message.reply_text(f"User `{target_id}` ko bhejne ke liye apna reply likhein:", parse_mode="Markdown")
        return

# ================= MESSAGE HANDLER =================
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return

    save_user(user)

    # --- ADMIN FLOWS ---
    if is_admin(user.id):
        state = admin_states.get(user.id)
        if not state:
            return
        action = state.get("action")

        if action == "await_welcome":
            payload = extract_media_payload(message)
            db.reference("welcome_message").set(payload)
            admin_states.pop(user.id, None)
            await message.reply_text("✅ Welcome Message save ho gaya!", reply_markup=welcome_menu_kb(True))
            return

        if action == "await_bc_content":
            payload = extract_media_payload(message)
            state["payload"] = payload
            state["action"] = "bc_draft"
            await message.reply_text(
                "📝 Draft ready hai! Niche se Button add karein ya Send Now dabayein:",
                reply_markup=bc_draft_kb(),
            )
            return

        if action == "await_bc_btn":
            raw = (message.text or "").strip()
            if "|" not in raw:
                await message.reply_text("Galat format! Aise bhejein: `Name | https://example.com`", parse_mode="Markdown")
                return
            name, url = [x.strip() for x in raw.split("|", 1)]
            if not name or not (url.startswith("http://") or url.startswith("https://") or url.startswith("tg://")):
                await message.reply_text("Valid button name aur https:// URL bhejein.")
                return
            state.setdefault("buttons", []).append({"text": name, "url": url})
            state["action"] = "bc_draft"
            await message.reply_text(
                f"✅ Button added: {name}\nTotal buttons: {len(state['buttons'])}",
                reply_markup=bc_draft_kb(),
            )
            return

        if action == "await_bc_edit_content":
            last = db.reference("last_broadcast").get()
            if not last or not last.get("sent"):
                admin_states.pop(user.id, None)
                await message.reply_text("Last broadcast nahi mila.")
                return
            new_payload = extract_media_payload(message)
            old_buttons = last.get("buttons", [])
            edited = 0
            for rec in last["sent"]:
                try:
                    await edit_sent_broadcast_message(
                        context.bot,
                        rec["chat_id"],
                        rec["message_id"],
                        new_payload,
                        old_buttons,
                    )
                    edited += 1
                    await asyncio.sleep(0.04)
                except Exception as e:
                    logger.warning("Edit broadcast fail: %s", e)
            db.reference("last_broadcast").update({"payload": new_payload})
            admin_states.pop(user.id, None)
            await message.reply_text(
                f"✅ Last broadcast update ho gaya ({edited} messages edited).",
                reply_markup=admin_menu_kb(user.id),
            )
            return

        if action == "await_add_admin" and is_owner(user.id):
            raw = (message.text or "").strip()
            if not raw.isdigit():
                await message.reply_text("Sirf numerical Telegram User ID bhejein.")
                return
            new_id = int(raw)
            db.reference(f"admins/{new_id}").set(True)
            admin_states.pop(user.id, None)
            await message.reply_text(f"✅ User `{new_id}` ab Admin ban gaya hai!", parse_mode="Markdown", reply_markup=admin_menu_kb(user.id))
            return

        if action == "await_remove_admin" and is_owner(user.id):
            raw = (message.text or "").strip()
            if not raw.isdigit():
                await message.reply_text("Sirf numerical Telegram User ID bhejein.")
                return
            rem_id = int(raw)
            if rem_id == OWNER_ID:
                await message.reply_text("Main Admin (Owner) ko remove nahi kiya ja sakta.")
                return
            db.reference(f"admins/{rem_id}").delete()
            admin_states.pop(user.id, None)
            await message.reply_text(f"🗑 User `{rem_id}` ko Admin se hata diya gaya.", parse_mode="Markdown", reply_markup=admin_menu_kb(user.id))
            return

        if action == "await_reply_user":
            target_id = state.get("target_id")
            payload = extract_media_payload(message)
            try:
                await send_stored_payload(context.bot, target_id, payload)
                await message.reply_text(f"✅ Reply user `{target_id}` ko bhej diya gaya.", parse_mode="Markdown")
            except Exception as e:
                await message.reply_text(f"❌ Reply fail hua: {e}")
            admin_states.pop(user.id, None)
            return
        return

    # --- NORMAL USER -> PRIVATE ADMIN INBOX ---
    admins = get_admins()
    user_label = (
        f"📩 *New User Message*\n"
        f"Name: {user.full_name or user.first_name}\n"
        f"ID: `{user.id}`"
    )
    reply_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("↩️ Reply User", callback_data=f"reply_user:{user.id}")]
    ])
    for aid in admins:
        try:
            await context.bot.send_message(chat_id=aid, text=user_label, parse_mode="Markdown", reply_markup=reply_kb)
            await context.bot.copy_message(chat_id=aid, from_chat_id=user.id, message_id=message.message_id)
        except Exception as e:
            logger.warning("Admin inbox forward fail (%s): %s", aid, e)

# ================= MAIN RUNNER =================
async def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("Starting Telegram application...")
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    logger.info("Telegram polling started cleanly.")

    await stop_event.wait()

    await app.updater.stop()
    await app.stop()
    await app.shutdown()

if __name__ == "__main__":
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    asyncio.run(main())
