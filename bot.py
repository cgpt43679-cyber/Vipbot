import os
import json
import time
import logging
import threading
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

# ==================== ENV CONFIG ====================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OWNER_ID = int(os.environ.get("OWNER_ID", "0").strip() or "0")
FIREBASE_DB_URL = os.environ.get("FIREBASE_DB_URL", "").strip()
FIREBASE_CRED_JSON = os.environ.get("FIREBASE_CRED_JSON", "").strip()

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN environment variable missing!")
if not OWNER_ID:
    raise ValueError("OWNER_ID environment variable missing!")
if not FIREBASE_DB_URL or not FIREBASE_CRED_JSON:
    raise ValueError("FIREBASE_DB_URL or FIREBASE_CRED_JSON missing!")

# ==================== FIREBASE INIT ====================
cred_dict = json.loads(FIREBASE_CRED_JSON)
cred = credentials.Certificate(cred_dict)
if not firebase_admin._apps:
    firebase_admin.initialize_app(cred, {"databaseURL": FIREBASE_DB_URL})

ref_users = db.reference("users")
ref_admins = db.reference("admins")
ref_welcome = db.reference("welcome")
ref_broadcasts = db.reference("broadcasts")

# ==================== FLASK KEEP-ALIVE (FOR RENDER) ====================
app_flask = Flask(__name__)

@app_flask.route("/")
def home():
    return "VIPUL X TRADER Bot is Running!", 200

@app_flask.route("/health")
def health():
    return {"status": "ok", "timestamp": int(time.time())}, 200

def run_flask():
    port = int(os.environ.get("PORT", 10000))
    app_flask.run(host="0.0.0.0", port=port, use_reloader=False)

# ==================== HELPER FUNCTIONS ====================
def get_admins() -> set:
    data = ref_admins.get() or {}
    admins = {OWNER_ID}
    for k in data.keys():
        try:
            admins.add(int(k))
        except ValueError:
            pass
    return admins

def is_admin(user_id: int) -> bool:
    return user_id in get_admins()

def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID

def serialize_entities(entities):
    if not entities:
        return []
    out = []
    for e in entities:
        d = {"type": e.type, "offset": e.offset, "length": e.length}
        if e.url:
            d["url"] = e.url
        if e.custom_emoji_id:
            d["custom_emoji_id"] = str(e.custom_emoji_id)
        if e.language:
            d["language"] = e.language
        out.append(d)
    return out

def deserialize_entities(raw_list):
    if not raw_list:
        return None
    out = []
    for item in raw_list:
        kwargs = {
            "type": item["type"],
            "offset": item["offset"],
            "length": item["length"],
        }
        if "url" in item:
            kwargs["url"] = item["url"]
        if "custom_emoji_id" in item:
            kwargs["custom_emoji_id"] = str(item["custom_emoji_id"])
        if "language" in item:
            kwargs["language"] = item["language"]
        out.append(MessageEntity(**kwargs))
    return out

def adjust_entities_for_placeholder(text: str, entities: list, placeholder: str, replacement: str):
    """Replace {user_name} while preserving UTF-16 Telegram entity offsets."""
    if not text or placeholder not in text:
        return text, entities
    idx = text.find(placeholder)
    before_u16 = len(text[:idx].encode("utf-16-le")) // 2
    old_u16 = len(placeholder.encode("utf-16-le")) // 2
    new_u16 = len(replacement.encode("utf-16-le")) // 2
    diff = new_u16 - old_u16

    new_text = text[:idx] + replacement + text[idx + len(placeholder):]
    new_entities = []
    for e in (entities or []):
        e_copy = dict(e)
        if e_copy["offset"] >= before_u16 + old_u16:
            e_copy["offset"] += diff
        elif e_copy["offset"] + e_copy["length"] > before_u16:
            e_copy["length"] = max(1, e_copy["length"] + diff)
        new_entities.append(e_copy)
    return new_text, new_entities

def build_inline_markup(buttons: list):
    if not buttons:
        return None
    rows = [[InlineKeyboardButton(b["text"], url=b["url"])] for b in buttons]
    return InlineKeyboardMarkup(rows)

def panel_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📝 Edit Welcome", callback_data="edit_welcome"),
            InlineKeyboardButton("👁️ Preview", callback_data="preview_welcome"),
        ],
        [
            InlineKeyboardButton("📢 Broadcast", callback_data="start_broadcast"),
            InlineKeyboardButton("🗂️ Manage Broadcasts", callback_data="manage_broadcasts"),
        ],
        [
            InlineKeyboardButton("📊 Users Count", callback_data="users_count"),
            InlineKeyboardButton("📋 Users List", callback_data="users_list"),
        ],
        [
            InlineKeyboardButton("👑 Manage Admins", callback_data="manage_admins"),
        ],
    ])

def draft_keyboard(btn_count: int):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🗑️ Clear Buttons ({btn_count})", callback_data="bc_clear_btns")],
        [InlineKeyboardButton("➕ Add Button", callback_data="bc_add_btn")],
        [
            InlineKeyboardButton("🚀 Send Now", callback_data="bc_send_now"),
            InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel"),
        ],
    ])

async def send_content_to_chat(bot, chat_id: int, data: dict, user_name: str = "User", markup=None):
    text = data.get("text", "") or ""
    entities_raw = data.get("entities") or []

    if "{user_name}" in text:
        text, entities_raw = adjust_entities_for_placeholder(text, entities_raw, "{user_name}", user_name)

    entities = deserialize_entities(entities_raw)
    photo_id = data.get("photo_file_id")
    video_id = data.get("video_file_id")
    audio_id = data.get("audio_file_id")

    if photo_id:
        return await bot.send_photo(
            chat_id=chat_id,
            photo=photo_id,
            caption=text,
            caption_entities=entities,
            reply_markup=markup,
        )
    elif video_id:
        return await bot.send_video(
            chat_id=chat_id,
            video=video_id,
            caption=text,
            caption_entities=entities,
            reply_markup=markup,
        )
    elif audio_id:
        return await bot.send_audio(
            chat_id=chat_id,
            audio=audio_id,
            caption=text,
            caption_entities=entities,
            reply_markup=markup,
        )
    else:
        return await bot.send_message(
            chat_id=chat_id,
            text=text or " ",
            entities=entities,
            reply_markup=markup,
            disable_web_page_preview=True,
        )

async def show_owner_panel(message_or_query, is_callback=False):
    text = (
        "👑 **Owner Panel**\n"
        "• Welcome mein `{user_name}` likho.\n"
        "• Broadcast mein multiple URL buttons add kar sakte ho.\n"
        "• Kisi user ko reply karne ke liye likho:\n"
        "`/reply USER_ID aapka message`"
    )
    if is_callback:
        await message_or_query.message.reply_text(text, parse_mode="Markdown", reply_markup=panel_keyboard())
    else:
        await message_or_query.reply_text(text, parse_mode="Markdown", reply_markup=panel_keyboard())

# ==================== COMMAND HANDLERS ====================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id

    # Save permanent user in Firebase
    ref_users.child(str(user.id)).set({
        "name": user.first_name or "User",
        "username": user.username or "",
        "id": user.id,
        "joined_at": int(time.time()),
    })

    # Send welcome message (photo/video/audio + premium emojis)
    welcome_data = ref_welcome.get()
    if welcome_data:
        try:
            await send_content_to_chat(context.bot, chat_id, welcome_data, user_name=user.first_name or "Bhai")
        except Exception as e:
            logger.error(f"Welcome send error: {e}")

    # Show Owner/Admin panel if authorized
    if is_admin(user.id):
        await show_owner_panel(update.message, is_callback=False)

async def reply_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_admin(user.id):
        return

    if len(context.args) < 2:
        await update.message.reply_text("⚠️ Sahi format: `/reply USER_ID aapka message`", parse_mode="Markdown")
        return

    target_id = context.args[0].strip()
    msg_text = " ".join(context.args[1:]).strip()
    try:
        await context.bot.send_message(chat_id=int(target_id), text=msg_text)
        await update.message.reply_text(f"✅ Message `{target_id}` ko bhej diya gaya.", parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"❌ Error sending to `{target_id}`: {e}", parse_mode="Markdown")

# ==================== CALLBACK QUERY HANDLER ====================
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    data = query.data

    if not is_admin(user.id):
        await query.answer("Sirf Admin use kar sakte hain.", show_alert=True)
        return

    # -------- EDIT WELCOME --------
    if data == "edit_welcome":
        context.user_data["state"] = "await_welcome"
        await query.message.reply_text(
            "📝 **Edit Welcome Mode ON**\n\n"
            "Ab apna Welcome message bhejo:\n"
            "• Photo / Video / Audio + Caption\n"
            "• Ya sirf Text (Telegram Premium emojis ke saath)\n"
            "• Naam ke liye `{user_name}` likh sakte ho.\n\n"
            "Cancel karne ke liye `cancel` bhejo.",
            parse_mode="Markdown",
        )

    # -------- PREVIEW WELCOME --------
    elif data == "preview_welcome":
        welcome_data = ref_welcome.get()
        if not welcome_data:
            await query.message.reply_text("⚠️ Abhi koi Welcome message set nahi hai. Pehle **Edit Welcome** par click karo.", parse_mode="Markdown")
            return
        await send_content_to_chat(context.bot, query.message.chat_id, welcome_data, user_name=user.first_name or "Bhai")

    # -------- START BROADCAST --------
    elif data == "start_broadcast":
        context.user_data["state"] = "await_broadcast"
        context.user_data["bc_draft"] = {"text": "", "entities": [], "buttons": []}
        await query.message.reply_text(
            "📢 **Broadcast Mode ON**\n\n"
            "Ab apna Broadcast message bhejo (Photo / Video / Audio / Text + Premium emojis).\n"
            "Uske baad aap multiple URL buttons add kar paoge.\n\n"
            "Cancel karne ke liye `cancel` bhejo.",
            parse_mode="Markdown",
        )

    # -------- BROADCAST DRAFT CONTROLS --------
    elif data == "bc_add_btn":
        if "bc_draft" not in context.user_data:
            await query.message.reply_text("⚠️ Koi active broadcast draft nahi hai.")
            return
        context.user_data["state"] = "await_bc_btn_text"
        await query.message.reply_text("🔘 Button ka **Naam (Text)** likh kar bhejo:", parse_mode="Markdown")

    elif data == "bc_clear_btns":
        draft = context.user_data.get("bc_draft")
        if not draft:
            await query.message.reply_text("⚠️ Koi active broadcast draft nahi hai.")
            return
        draft["buttons"] = []
        await query.message.reply_text("🗑️ Saare buttons clear ho gaye.")
        await send_content_to_chat(
            context.bot,
            query.message.chat_id,
            draft,
            markup=draft_keyboard(0),
        )

    elif data == "bc_cancel":
        context.user_data.pop("bc_draft", None)
        context.user_data.pop("state", None)
        await query.message.reply_text("❌ Broadcast cancel kar diya gaya.")

    elif data == "bc_send_now":
        draft = context.user_data.get("bc_draft")
        if not draft:
            await query.message.reply_text("⚠️ Koi active broadcast draft nahi hai.")
            return

        users_data = ref_users.get() or {}
        if not users_data:
            await query.message.reply_text("⚠️ Database mein koi user nahi hai.")
            return

        bc_id = f"bc_{int(time.time())}"
        markup = build_inline_markup(draft.get("buttons", []))
        sent_count = 0
        failed_count = 0
        sent_map = {}

        status_msg = await query.message.reply_text(f"🚀 Broadcast shuru ho raha hai ({len(users_data)} users)...")

        for uid_str in users_data.keys():
            try:
                uid = int(uid_str)
                m = await send_content_to_chat(context.bot, uid, draft, markup=markup)
                sent_map[uid_str] = m.message_id
                sent_count += 1
            except Exception as e:
                logger.warning(f"Failed to send broadcast to {uid_str}: {e}")
                failed_count += 1

        # Save broadcast record for Manage Broadcasts (Edit All / Delete All)
        ref_broadcasts.child(bc_id).set({
            "id": bc_id,
            "created_at": int(time.time()),
            "text": draft.get("text", ""),
            "entities": draft.get("entities", []),
            "photo_file_id": draft.get("photo_file_id", ""),
            "video_file_id": draft.get("video_file_id", ""),
            "audio_file_id": draft.get("audio_file_id", ""),
            "buttons": draft.get("buttons", []),
            "sent_count": sent_count,
            "failed_count": failed_count,
            "sent_messages": sent_map,
        })

        context.user_data.pop("bc_draft", None)
        context.user_data.pop("state", None)

        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✏️ Edit All", callback_data=f"mb_edit:{bc_id}"),
                InlineKeyboardButton("🗑️ Delete All", callback_data=f"mb_del:{bc_id}"),
            ]
        ])
        await status_msg.edit_text(
            f"✅ **Sent:** {sent_count} | **Failed:** {failed_count}\n"
            f"ID: `{bc_id}`",
            parse_mode="Markdown",
            reply_markup=kb,
        )

    # -------- MANAGE BROADCASTS --------
    elif data == "manage_broadcasts":
        all_bcs = ref_broadcasts.get() or {}
        if not all_bcs:
            await query.message.reply_text("🗂️ Abhi koi saved broadcast nahi hai.")
            return

        sorted_bcs = sorted(all_bcs.values(), key=lambda x: x.get("created_at", 0), reverse=True)[:10]
        for bc in sorted_bcs:
            bc_id = bc.get("id")
            preview_txt = (bc.get("text") or "[Media Broadcast]")[:60].replace("\n", " ")
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✏️ Edit All", callback_data=f"mb_edit:{bc_id}"),
                    InlineKeyboardButton("🗑️ Delete All", callback_data=f"mb_del:{bc_id}"),
                ]
            ])
            await query.message.reply_text(
                f"🆔 `{bc_id}`\n"
                f"✅ Sent: {bc.get('sent_count', 0)} | ❌ Failed: {bc.get('failed_count', 0)}\n"
                f"💬 {preview_txt}",
                parse_mode="Markdown",
                reply_markup=kb,
            )

    elif data.startswith("mb_del:"):
        bc_id = data.split(":", 1)[1]
        bc = ref_broadcasts.child(bc_id).get()
        if not bc:
            await query.message.reply_text("⚠️ Yeh broadcast record pehle hi delete ho chuka hai.")
            return
        sent_map = bc.get("sent_messages") or {}
        deleted = 0
        for uid_str, mid in sent_map.items():
            try:
                await context.bot.delete_message(chat_id=int(uid_str), message_id=int(mid))
                deleted += 1
            except Exception:
                pass
        ref_broadcasts.child(bc_id).delete()
        await query.message.reply_text(f"🗑️ Broadcast `{bc_id}` delete ho gaya ({deleted} messages deleted).", parse_mode="Markdown")

    elif data.startswith("mb_edit:"):
        bc_id = data.split(":", 1)[1]
        if not ref_broadcasts.child(bc_id).get():
            await query.message.reply_text("⚠️ Broadcast record nahi mila.")
            return
        context.user_data["state"] = "await_edit_bc"
        context.user_data["edit_bc_id"] = bc_id
        await query.message.reply_text(
            f"✏️ **Edit All Mode (`{bc_id}`)**\n\n"
            "Naya text / caption bhejo (premium emojis ke saath). Yeh sabhi users ke message ko update kar dega.",
            parse_mode="Markdown",
        )

    # -------- USERS COUNT --------
    elif data == "users_count":
        users_data = ref_users.get() or {}
        await query.message.reply_text(f"📊 **Permanent Users:** {len(users_data)}", parse_mode="Markdown")

    # -------- USERS LIST --------
    elif data == "users_list":
        users_data = ref_users.get() or {}
        if not users_data:
            await query.message.reply_text("📋 Abhi koi user nahi hai.")
            return
        lines = ["**Users List:**\n"]
        for i, (uid, info) in enumerate(users_data.items(), start=1):
            name = info.get("name", "User") if isinstance(info, dict) else "User"
            lines.append(f"{i}. {name} — `{uid}`")

        chunk = ""
        for line in lines:
            if len(chunk) + len(line) > 3800:
                await query.message.reply_text(chunk, parse_mode="Markdown")
                chunk = ""
            chunk += line + "\n"
        if chunk.strip():
            await query.message.reply_text(chunk, parse_mode="Markdown")

    # -------- MANAGE ADMINS --------
    elif data == "manage_admins":
        admins = get_admins()
        admin_lines = "\n".join([f"• `{aid}`" + (" (Owner)" if aid == OWNER_ID else "") for aid in sorted(admins)])
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("➕ Add Admin", callback_data="adm_add"),
                InlineKeyboardButton("➖ Remove Admin", callback_data="adm_rem"),
            ]
        ])
        await query.message.reply_text(
            f"👑 **Current Admins:**\n{admin_lines}",
            parse_mode="Markdown",
            reply_markup=kb,
        )

    elif data == "adm_add":
        if not is_owner(user.id):
            await query.answer("Sirf Owner naya admin add kar sakta hai.", show_alert=True)
            return
        context.user_data["state"] = "await_add_admin"
        await query.message.reply_text("➕ Jis user ko Admin banana hai, uski **Telegram User ID** bhejo:", parse_mode="Markdown")

    elif data == "adm_rem":
        if not is_owner(user.id):
            await query.answer("Sirf Owner admin hata sakta hai.", show_alert=True)
            return
        context.user_data["state"] = "await_rem_admin"
        await query.message.reply_text("➖ Jis Admin ko hatana hai, uski **Telegram User ID** bhejo:", parse_mode="Markdown")

# ==================== MESSAGE HANDLER ====================
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return

    # Save user if not saved yet
    if not is_admin(user.id):
        ref_users.child(str(user.id)).update({
            "name": user.first_name or "User",
            "username": user.username or "",
            "id": user.id,
        })
        # Forward normal user message to Owner/Admins for Reply System
        header = (
            f"📩 **User Message**\n"
            f"Name: {user.first_name or 'User'}\n"
            f"ID: `{user.id}`"
        )
        if user.username:
            header += f"\nUsername: @{user.username}"
        for admin_id in get_admins():
            try:
                await context.bot.send_message(chat_id=admin_id, text=header, parse_mode="Markdown")
                await msg.forward(chat_id=admin_id)
            except Exception as e:
                logger.warning(f"Forward error to admin {admin_id}: {e}")
        return

    # Admin state machine
    state = context.user_data.get("state")
    raw_text = (msg.text or msg.caption or "").strip()

    if state and raw_text.lower() == "cancel":
        context.user_data.pop("state", None)
        context.user_data.pop("bc_draft", None)
        context.user_data.pop("edit_bc_id", None)
        await msg.reply_text("❌ Cancel kar diya gaya.")
        return

    # 1. SAVE WELCOME MESSAGE
    if state == "await_welcome":
        welcome_payload = {
            "text": msg.caption if (msg.photo or msg.video or msg.audio) else (msg.text or ""),
            "entities": serialize_entities(msg.caption_entities if (msg.photo or msg.video or msg.audio) else msg.entities),
            "photo_file_id": msg.photo[-1].file_id if msg.photo else "",
            "video_file_id": msg.video.file_id if msg.video else "",
            "audio_file_id": msg.audio.file_id if msg.audio else "",
            "updated_at": int(time.time()),
        }
        ref_welcome.set(welcome_payload)
        context.user_data.pop("state", None)
        await msg.reply_text("✅ **Welcome Message save ho gaya!** (Preview button se check kar lo)", parse_mode="Markdown")
        return

    # 2. CAPTURE BROADCAST DRAFT
    elif state == "await_broadcast":
        draft = {
            "text": msg.caption if (msg.photo or msg.video or msg.audio) else (msg.text or ""),
            "entities": serialize_entities(msg.caption_entities if (msg.photo or msg.video or msg.audio) else msg.entities),
            "photo_file_id": msg.photo[-1].file_id if msg.photo else "",
            "video_file_id": msg.video.file_id if msg.video else "",
            "audio_file_id": msg.audio.file_id if msg.audio else "",
            "buttons": [],
        }
        context.user_data["bc_draft"] = draft
        context.user_data.pop("state", None)
        await send_content_to_chat(context.bot, msg.chat_id, draft, markup=draft_keyboard(0))
        return

    # 3. ADD INLINE URL BUTTON (STEP 1: TEXT)
    elif state == "await_bc_btn_text":
        if not raw_text:
            await msg.reply_text("⚠️ Please button ka valid text bhejo.")
            return
        context.user_data["temp_btn_text"] = raw_text
        context.user_data["state"] = "await_bc_btn_url"
        await msg.reply_text("🔗 Ab is button ka **URL Link** (`https://...`) bhejo:", parse_mode="Markdown")
        return

    # 4. ADD INLINE URL BUTTON (STEP 2: URL)
    elif state == "await_bc_btn_url":
        if not (raw_text.startswith("http://") or raw_text.startswith("https://") or raw_text.startswith("tg://")):
            await msg.reply_text("⚠️ Valid link bhejo jo `https://` se start ho.")
            return
        draft = context.user_data.get("bc_draft")
        if not draft:
            context.user_data.pop("state", None)
            await msg.reply_text("⚠️ Broadcast draft expire ho gaya.")
            return
        btn_text = context.user_data.pop("temp_btn_text", "Open")
        draft.setdefault("buttons", []).append({"text": btn_text, "url": raw_text})
        context.user_data.pop("state", None)

        await msg.reply_text(f"✅ **Button added!**\n• {btn_text} -> {raw_text}", parse_mode="Markdown")
        await send_content_to_chat(
            context.bot,
            msg.chat_id,
            draft,
            markup=draft_keyboard(len(draft["buttons"])),
        )
        return

    # 5. EDIT ALL BROADCAST MESSAGES
    elif state == "await_edit_bc":
        bc_id = context.user_data.pop("edit_bc_id", None)
        context.user_data.pop("state", None)
        bc = ref_broadcasts.child(bc_id).get() if bc_id else None
        if not bc:
            await msg.reply_text("⚠️ Broadcast record nahi mila.")
            return

        new_text = msg.caption if (msg.photo or msg.video or msg.audio) else (msg.text or "")
        new_entities = serialize_entities(msg.caption_entities if (msg.photo or msg.video or msg.audio) else msg.entities)
        markup = build_inline_markup(bc.get("buttons", []))
        sent_map = bc.get("sent_messages") or {}
        has_media = bool(bc.get("photo_file_id") or bc.get("video_file_id") or bc.get("audio_file_id"))

        edited = 0
        for uid_str, mid in sent_map.items():
            try:
                if has_media:
                    await context.bot.edit_message_caption(
                        chat_id=int(uid_str),
                        message_id=int(mid),
                        caption=new_text,
                        caption_entities=deserialize_entities(new_entities),
                        reply_markup=markup,
                    )
                else:
                    await context.bot.edit_message_text(
                        chat_id=int(uid_str),
                        message_id=int(mid),
                        text=new_text,
                        entities=deserialize_entities(new_entities),
                        reply_markup=markup,
                        disable_web_page_preview=True,
                    )
                edited += 1
            except Exception:
                pass

        ref_broadcasts.child(bc_id).update({"text": new_text, "entities": new_entities})
        await msg.reply_text(f"✅ Broadcast `{bc_id}` update ho gaya ({edited} messages edited).", parse_mode="Markdown")
        return

    # 6. ADD ADMIN
    elif state == "await_add_admin":
        context.user_data.pop("state", None)
        try:
            new_aid = int(raw_text)
            ref_admins.child(str(new_aid)).set(True)
            await msg.reply_text(f"✅ `{new_aid}` ko Admin bana diya gaya.", parse_mode="Markdown")
        except ValueError:
            await msg.reply_text("⚠️ Sirf numbers wali Telegram ID bhejo.")
        return

    # 7. REMOVE ADMIN
    elif state == "await_rem_admin":
        context.user_data.pop("state", None)
        try:
            rem_aid = int(raw_text)
            if rem_aid == OWNER_ID:
                await msg.reply_text("⚠️ Owner ko remove nahi kiya ja sakta.")
                return
            ref_admins.child(str(rem_aid)).delete()
            await msg.reply_text(f"✅ `{rem_aid}` ko Admin se hata diya gaya.", parse_mode="Markdown")
        except ValueError:
            await msg.reply_text("⚠️ Sirf numbers wali Telegram ID bhejo.")
        return

# ==================== MAIN ====================
def main():
    # Start Flask server in background thread for Render
    threading.Thread(target=run_flask, daemon=True).start()

    application = ApplicationBuilder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(CommandHandler("reply", reply_cmd))
    application.add_handler(CallbackQueryHandler(callback_handler))
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_handler))

    logger.info("Bot polling started...")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
