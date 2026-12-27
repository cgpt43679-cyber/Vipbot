import asyncio
import os
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from flask import Flask
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ================= CONFIG =================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8968616598:AAGhLSdyii63j0-erLVhVxeRivl0DjcyyeU").strip()
OWNER_ID = int(os.environ.get("OWNER_ID", "6054005253").strip() or "6054005253")
FIREBASE_DB_URL = os.environ.get(
    "FIREBASE_DB_URL", "https://vipulbot-edeef-default-rtdb.firebaseio.com"
).strip().rstrip("/")
FIREBASE_DB_SECRET = os.environ.get("FIREBASE_DB_SECRET", "").strip()
PORT = int(os.environ.get("PORT", "10000").strip() or "10000")
SELF_PING_URL = (
    os.environ.get("SELF_PING_URL", "").strip()
    or os.environ.get("RENDER_EXTERNAL_URL", "").strip()
)

# ================= FLASK HEALTH =================
flask_app = Flask(__name__)


@flask_app.route("/")
@flask_app.route("/health")
def health() -> Tuple[str, int]:
    return "OK", 200


def run_flask() -> None:
    flask_app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)


def keep_alive_loop() -> None:
    if not SELF_PING_URL:
        return
    target = SELF_PING_URL.rstrip("/") + "/health"
    while True:
        time.sleep(240)
        try:
            with urllib.request.urlopen(target, timeout=15) as resp:
                resp.read()
        except Exception:
            pass


# ================= FIREBASE REST STORAGE =================
def fb_url(path: str) -> str:
    clean = path.strip("/")
    base = f"{FIREBASE_DB_URL}/{clean}.json"
    if FIREBASE_DB_SECRET:
        return f"{base}?auth={FIREBASE_DB_SECRET}"
    return base


def fb_get(path: str) -> Any:
    r = requests.get(fb_url(path), timeout=15)
    r.raise_for_status()
    return r.json()


def fb_set(path: str, payload: Any) -> None:
    r = requests.put(fb_url(path), json=payload, timeout=15)
    r.raise_for_status()


def fb_patch(path: str, payload: Dict[str, Any]) -> None:
    r = requests.patch(fb_url(path), json=payload, timeout=15)
    r.raise_for_status()


def fb_delete(path: str) -> None:
    r = requests.delete(fb_url(path), timeout=15)
    r.raise_for_status()


# ================= HELPERS =================
def is_valid_url(url: str) -> bool:
    try:
        p = urlparse(url.strip())
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def entities_to_list(entities: Optional[Tuple[MessageEntity, ...]]) -> List[Dict[str, Any]]:
    if not entities:
        return []
    return [e.to_dict() for e in entities]


def list_to_entities(raw: Optional[List[Dict[str, Any]]]) -> Optional[List[MessageEntity]]:
    if not raw:
        return None
    return [MessageEntity.de_json(item, None) for item in raw]


def build_url_keyboard(buttons: Optional[List[Dict[str, str]]]) -> Optional[InlineKeyboardMarkup]:
    if not buttons:
        return None
    rows = []
    for b in buttons:
        name = (b.get("text") or "").strip()
        url = (b.get("url") or "").strip()
        if name and is_valid_url(url):
            rows.append([InlineKeyboardButton(name, url=url)])
    return InlineKeyboardMarkup(rows) if rows else None


def is_owner(user_id: int) -> bool:
    return bool(OWNER_ID and user_id == OWNER_ID)


def is_admin(user_id: int) -> bool:
    if is_owner(user_id):
        return True
    admins = fb_get("admins") or {}
    return str(user_id) in admins


def save_user(user) -> None:
    uid = str(user.id)
    old = fb_get(f"users/{uid}") or {}
    now = int(time.time())
    fb_patch(
        f"users/{uid}",
        {
            "id": user.id,
            "first_name": user.first_name or "",
            "username": user.username or "",
            "first_seen": old.get("first_seen", now),
            "last_seen": now,
        },
    )


def get_all_user_ids() -> List[int]:
    users = fb_get("users") or {}
    ids = []
    for k in users.keys():
        try:
            ids.append(int(k))
        except ValueError:
            pass
    return ids


def get_welcome() -> Dict[str, Any]:
    cfg = fb_get("settings/welcome")
    if isinstance(cfg, dict):
        return cfg
    return {
        "text": "Welcome {user_name}!",
        "entities": [],
        "photo_file_id": None,
    }


def admin_panel_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("✏️ Edit Welcome", callback_data="adm_welcome"),
            InlineKeyboardButton("👁 Preview", callback_data="adm_preview"),
        ],
        [
            InlineKeyboardButton("📣 Broadcast", callback_data="adm_bcast_start"),
            InlineKeyboardButton("📜 Manage Broadcasts", callback_data="adm_bcast_list"),
        ],
        [
            InlineKeyboardButton("📊 Users Count", callback_data="adm_stats"),
        ],
    ]
    if is_owner(user_id):
        rows.append(
            [
                InlineKeyboardButton("👑 Manage Admins", callback_data="adm_manage_admins"),
            ]
        )
    return InlineKeyboardMarkup(rows)


def admins_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("➕ Add Admin", callback_data="adm_add_prompt"),
                InlineKeyboardButton("➖ Remove Admin", callback_data="adm_del_prompt"),
            ],
            [
                InlineKeyboardButton("📋 List Admins", callback_data="adm_list_admins"),
                InlineKeyboardButton("⬅️ Back", callback_data="adm_back"),
            ],
        ]
    )


def bcast_builder_keyboard(buttons: List[Dict[str, str]]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("➕ Add Button", callback_data="bcast_add_btn")],
        [
            InlineKeyboardButton("🚀 Send Now", callback_data="bcast_send"),
            InlineKeyboardButton("❌ Cancel", callback_data="bcast_cancel"),
        ],
    ]
    if buttons:
        rows.insert(
            0,
            [InlineKeyboardButton(f"🗑 Clear Buttons ({len(buttons)})", callback_data="bcast_clear_btns")],
        )
    return InlineKeyboardMarkup(rows)


# ================= COMMANDS =================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    save_user(user)
    cfg = get_welcome()
    name = user.first_name or user.username or f"User {user.id}"
    formatted = (cfg.get("text") or "Welcome {user_name}!").replace("{user_name}", name)
    entities = list_to_entities(cfg.get("entities"))
    photo_id = cfg.get("photo_file_id")

    try:
        if photo_id:
            await context.bot.send_photo(
                chat_id=chat.id,
                photo=photo_id,
                caption=formatted,
                caption_entities=entities,
            )
        else:
            await context.bot.send_message(chat_id=chat.id, text=formatted, entities=entities)
    except Exception:
        if photo_id:
            await context.bot.send_photo(chat_id=chat.id, photo=photo_id, caption=formatted)
        else:
            await context.bot.send_message(chat_id=chat.id, text=formatted)

    if is_admin(user.id):
        role = "Owner" if is_owner(user.id) else "Admin"
        await update.message.reply_text(
            f"<b>{role} Panel</b>\n"
            "• Welcome mein <code>{user_name}</code> likho.\n"
            "• Broadcast mein multiple URL buttons add kar sakte ho.",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_panel_keyboard(user.id),
        )


async def cmd_addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not is_owner(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /addadmin <user_id>")
        return
    uid = context.args[0].strip()
    if not uid.isdigit():
        await update.message.reply_text("Numeric user ID bhejo.")
        return
    fb_set(f"admins/{uid}", {"added_by": OWNER_ID, "added_at": int(time.time())})
    await update.message.reply_text(f"✅ Admin added: <code>{uid}</code>", parse_mode=ParseMode.HTML)


async def cmd_deladmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not is_owner(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: /deladmin <user_id>")
        return
    uid = context.args[0].strip()
    fb_delete(f"admins/{uid}")
    await update.message.reply_text(f"🗑 Admin removed: <code>{uid}</code>", parse_mode=ParseMode.HTML)


# ================= CALLBACKS =================
async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.from_user:
        return
    uid = q.from_user.id
    if not is_admin(uid):
        await q.answer("Admin only.", show_alert=True)
        return

    await q.answer()
    data_cb = q.data or ""

    if data_cb == "adm_back":
        context.user_data.pop("state", None)
        await q.message.edit_text(
            "<b>Admin Panel</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_panel_keyboard(uid),
        )

    elif data_cb == "adm_manage_admins":
        if not is_owner(uid):
            await q.answer("Sirf Owner admins manage kar sakta hai.", show_alert=True)
            return
        await q.message.edit_text(
            "👑 <b>Admin Management</b>\nYahan se apni doosri IDs ko admin bana ya hata sakte ho.",
            parse_mode=ParseMode.HTML,
            reply_markup=admins_menu_keyboard(),
        )

    elif data_cb == "adm_add_prompt":
        if not is_owner(uid):
            await q.answer("Owner only.", show_alert=True)
            return
        context.user_data["state"] = "await_add_admin"
        await q.message.reply_text(
            "➕ Jis user ko admin banana hai uski <b>Numeric Telegram ID</b> bhejo:",
            parse_mode=ParseMode.HTML,
        )

    elif data_cb == "adm_del_prompt":
        if not is_owner(uid):
            await q.answer("Owner only.", show_alert=True)
            return
        context.user_data["state"] = "await_del_admin"
        await q.message.reply_text(
            "➖ Jis admin ko hatana hai uski <b>Numeric Telegram ID</b> bhejo:",
            parse_mode=ParseMode.HTML,
        )

    elif data_cb == "adm_list_admins":
        if not is_owner(uid):
            await q.answer("Owner only.", show_alert=True)
            return
        admins = fb_get("admins") or {}
        lines = [f"👑 Owner: <code>{OWNER_ID}</code>"]
        if admins:
            for aid in admins.keys():
                lines.append(f"• Admin: <code>{aid}</code>")
        else:
            lines.append("• Koi extra admin nahi hai.")
        await q.message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
            reply_markup=admins_menu_keyboard(),
        )

    elif data_cb == "adm_welcome":
        context.user_data["state"] = "await_welcome"
        await q.message.reply_text(
            "✏️ <b>Welcome Message Set Karo</b>\n"
            "Photo + Caption (ya sirf text) bhejo, Premium Emoji ke saath.\n"
            "Naam ke liye <code>{user_name}</code> likho.",
            parse_mode=ParseMode.HTML,
        )

    elif data_cb == "adm_preview":
        cfg = get_welcome()
        text = (cfg.get("text") or "").replace("{user_name}", q.from_user.first_name or "Vipul")
        entities = list_to_entities(cfg.get("entities"))
        photo_id = cfg.get("photo_file_id")
        if photo_id:
            await q.message.reply_photo(photo=photo_id, caption=text, caption_entities=entities)
        else:
            await q.message.reply_text(text=text, entities=entities)

    elif data_cb == "adm_stats":
        total = len(get_all_user_ids())
        await q.message.reply_text(f"📊 Permanent Users: <b>{total}</b>", parse_mode=ParseMode.HTML)

    elif data_cb == "adm_bcast_start":
        context.user_data["state"] = "await_bcast_text"
        context.user_data["bcast_draft"] = {"text": "", "entities": [], "buttons": []}
        await q.message.reply_text(
            "📣 <b>Broadcast Message Likho</b>\n"
            "Apna message (Premium Emoji ke saath) bhejo.",
            parse_mode=ParseMode.HTML,
        )

    elif data_cb == "bcast_add_btn":
        context.user_data["state"] = "await_btn_name"
        await q.message.reply_text("🔘 Button ka <b>Naam</b> likho:", parse_mode=ParseMode.HTML)

    elif data_cb == "bcast_clear_btns":
        draft = context.user_data.get("bcast_draft") or {}
        draft["buttons"] = []
        context.user_data["bcast_draft"] = draft
        await q.message.reply_text("🗑 Buttons clear ho gaye.", reply_markup=bcast_builder_keyboard([]))

    elif data_cb == "bcast_cancel":
        context.user_data.pop("state", None)
        context.user_data.pop("bcast_draft", None)
        await q.message.reply_text("❌ Broadcast cancelled.", reply_markup=admin_panel_keyboard(uid))

    elif data_cb == "bcast_send":
        draft = context.user_data.get("bcast_draft") or {}
        text = draft.get("text") or ""
        if not text:
            await q.message.reply_text("Pehle broadcast message likho.")
            return
        entities = list_to_entities(draft.get("entities"))
        buttons = draft.get("buttons") or []
        markup = build_url_keyboard(buttons)

        user_ids = get_all_user_ids()
        bid = f"bc_{int(time.time())}"
        deliveries: Dict[str, int] = {}
        sent = 0
        failed = 0

        status = await q.message.reply_text(f"⏳ Sending to {len(user_ids)} users...")
        for target_id in user_ids:
            try:
                m = await context.bot.send_message(
                    chat_id=target_id,
                    text=text,
                    entities=entities,
                    reply_markup=markup,
                    disable_web_page_preview=True,
                )
                deliveries[str(target_id)] = m.message_id
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.05)

        fb_set(
            f"broadcasts/{bid}",
            {
                "text": text,
                "entities": draft.get("entities") or [],
                "buttons": buttons,
                "created_at": int(time.time()),
                "deliveries": deliveries,
            },
        )
        context.user_data.pop("state", None)
        context.user_data.pop("bcast_draft", None)

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("✏️ Edit All", callback_data=f"bc_edit:{bid}"),
                    InlineKeyboardButton("🗑 Delete All", callback_data=f"bc_del:{bid}"),
                ]
            ]
        )
        await status.edit_text(
            f"✅ Sent: <b>{sent}</b> | Failed: <b>{failed}</b>\nID: <code>{bid}</code>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )

    elif data_cb == "adm_bcast_list":
        bcasts = fb_get("broadcasts") or {}
        if not bcasts:
            await q.message.reply_text("Koi broadcast nahi mila.")
            return
        for bid in list(bcasts.keys())[-6:][::-1]:
            info = bcasts[bid] or {}
            preview = (info.get("text") or "")[:60]
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✏️ Edit All", callback_data=f"bc_edit:{bid}"),
                        InlineKeyboardButton("🗑 Delete All", callback_data=f"bc_del:{bid}"),
                    ]
                ]
            )
            await q.message.reply_text(
                f"<code>{bid}</code>\n{preview}",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )

    elif data_cb.startswith("bc_edit:"):
        bid = data_cb.split(":", 1)[1]
        context.user_data["state"] = f"edit_bc:{bid}"
        await q.message.reply_text(f"✏️ <code>{bid}</code> ka naya text bhejo:", parse_mode=ParseMode.HTML)

    elif data_cb.startswith("bc_del:"):
        bid = data_cb.split(":", 1)[1]
        deliveries = fb_get(f"broadcasts/{bid}/deliveries") or {}
        deleted = 0
        for chat_id, msg_id in deliveries.items():
            try:
                await context.bot.delete_message(chat_id=int(chat_id), message_id=int(msg_id))
                deleted += 1
            except Exception:
                pass
            await asyncio.sleep(0.04)
        fb_delete(f"broadcasts/{bid}/deliveries")
        await q.message.reply_text(f"🗑 Deleted from {deleted} chats.")


# ================= MESSAGES =================
async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return

    save_user(user)

    if is_admin(user.id):
        state = context.user_data.get("state")

        if state == "await_add_admin" and is_owner(user.id):
            target = (msg.text or "").strip()
            if not target.isdigit():
                await msg.reply_text("Sirf numeric Telegram ID bhejo.")
                return
            fb_set(f"admins/{target}", {"added_by": OWNER_ID, "added_at": int(time.time())})
            context.user_data.pop("state", None)
            await msg.reply_text(
                f"✅ Admin added: <code>{target}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=admins_menu_keyboard(),
            )
            return

        if state == "await_del_admin" and is_owner(user.id):
            target = (msg.text or "").strip()
            fb_delete(f"admins/{target}")
            context.user_data.pop("state", None)
            await msg.reply_text(
                f"🗑 Admin removed: <code>{target}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=admins_menu_keyboard(),
            )
            return

        if state == "await_welcome":
            photo_id = msg.photo[-1].file_id if msg.photo else None
            text = msg.caption if msg.photo else msg.text
            ents = msg.caption_entities if msg.photo else msg.entities
            if not text:
                await msg.reply_text("Photo + Caption ya Text bhejo.")
                return
            fb_set(
                "settings/welcome",
                {
                    "text": text,
                    "entities": entities_to_list(ents),
                    "photo_file_id": photo_id,
                    "updated_at": int(time.time()),
                },
            )
            context.user_data.pop("state", None)
            await msg.reply_text("✅ Welcome saved!", reply_markup=admin_panel_keyboard(user.id))
            return

        if state == "await_bcast_text":
            text = msg.text or msg.caption or ""
            if not text:
                await msg.reply_text("Message text bhejo.")
                return
            ents = msg.entities or msg.caption_entities
            draft = context.user_data.get("bcast_draft") or {"buttons": []}
            draft["text"] = text
            draft["entities"] = entities_to_list(ents)
            context.user_data["bcast_draft"] = draft
            context.user_data["state"] = "bcast_builder"
            await msg.reply_text(
                "Message ready hai. <b>Add Button</b> se links add karo ya <b>Send Now</b> dabao.",
                parse_mode=ParseMode.HTML,
                reply_markup=bcast_builder_keyboard(draft.get("buttons") or []),
            )
            return

        if state == "await_btn_name":
            btn_name = (msg.text or "").strip()
            if not btn_name:
                await msg.reply_text("Button ka naam likho.")
                return
            context.user_data["pending_btn_name"] = btn_name
            context.user_data["state"] = "await_btn_url"
            await msg.reply_text("🔗 Ab button ka <b>URL</b> (https://...) bhejo:", parse_mode=ParseMode.HTML)
            return

        if state == "await_btn_url":
            url = (msg.text or "").strip()
            if not is_valid_url(url):
                await msg.reply_text("Valid http/https URL bhejo.")
                return
            name = context.user_data.pop("pending_btn_name", "Open")
            draft = context.user_data.get("bcast_draft") or {"text": "", "entities": [], "buttons": []}
            draft.setdefault("buttons", []).append({"text": name, "url": url})
            context.user_data["bcast_draft"] = draft
            context.user_data["state"] = "bcast_builder"
            btns_preview = "\n".join(f"• {b['text']} -> {b['url']}" for b in draft["buttons"])
            await msg.reply_text(
                f"✅ Button added!\n{btns_preview}",
                reply_markup=bcast_builder_keyboard(draft["buttons"]),
            )
            return

        if state and state.startswith("edit_bc:"):
            bid = state.split(":", 1)[1]
            new_text = msg.text or msg.caption or ""
            if not new_text:
                await msg.reply_text("Naya text bhejo.")
                return
            new_ents = list_to_entities(entities_to_list(msg.entities or msg.caption_entities))
            bc_info = fb_get(f"broadcasts/{bid}") or {}
            markup = build_url_keyboard(bc_info.get("buttons"))
            deliveries = bc_info.get("deliveries") or {}
            edited = 0
            for chat_id, msg_id in deliveries.items():
                try:
                    await context.bot.edit_message_text(
                        chat_id=int(chat_id),
                        message_id=int(msg_id),
                        text=new_text,
                        entities=new_ents,
                        reply_markup=markup,
                        disable_web_page_preview=True,
                    )
                    edited += 1
                except Exception:
                    pass
                await asyncio.sleep(0.05)
            fb_patch(
                f"broadcasts/{bid}",
                {"text": new_text, "entities": entities_to_list(msg.entities or msg.caption_entities)},
            )
            context.user_data.pop("state", None)
            await msg.reply_text(f"✏️ Updated in {edited} chats.", reply_markup=admin_panel_keyboard(user.id))
            return

    if OWNER_ID and user.id != OWNER_ID:
        header = (
            f"📩 <b>User Message</b>\nName: {user.first_name or '-'}\n"
            f"Username: @{user.username}" if user.username else f"📩 <b>User Message</b>\nName: {user.first_name or '-'}"
        ) + f"\nID: <code>{user.id}</code>"
        await context.bot.send_message(chat_id=OWNER_ID, text=header, parse_mode=ParseMode.HTML)
        await context.bot.copy_message(
            chat_id=OWNER_ID,
            from_chat_id=msg.chat_id,
            message_id=msg.message_id,
        )


def main() -> None:
    if not BOT_TOKEN or not FIREBASE_DB_URL:
        raise RuntimeError("BOT_TOKEN and FIREBASE_DB_URL are required.")
    threading.Thread(target=run_flask, daemon=True).start()
    threading.Thread(target=keep_alive_loop, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("addadmin", cmd_addadmin))
    app.add_handler(CommandHandler("deladmin", cmd_deladmin))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND, on_message))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
