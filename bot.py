
import os
from flask import Flask
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardRemove,
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)
import requests
from threading import Thread
import time

PORT = int(os.environ.get("PORT", "8080"))
TOKEN = os.environ.get("TOKEN")
OWNER_ID = int(os.environ.get("OWNER_ID", 0))
FIREBASE_URL = os.environ.get("FIREBASE_URL")

if not TOKEN or not FIREBASE_URL:
    raise RuntimeError("BOT_TOKEN and FIREBASE_DB_URL are required")

app = Flask(__name__)


@app.route("/health")
def health():
    return "OK", 200


def run_flask():
    app.run(host="0.0.0.0", port=PORT)


def keep_alive():
    if not TOKEN:
        return
    url = f"https://api.telegram.org/bot{TOKEN}/getMe"
    try:
        requests.get(url, timeout=5)
    except:
        pass


Thread(target=run_flask, daemon=True).start()

Thread(
    target=lambda: [
        (keep_alive(), time.sleep(300)) for _ in iter(int, 1)
    ],
    daemon=True,
).start()


def fb_get(path):
    r = requests.get(f"{FIREBASE_URL}/{path}.json")
    return r.json()


def fb_set(path, data):
    r = requests.put(f"{FIREBASE_URL}/{path}.json", json=data)
    return r.json()


def fb_delete(path):
    r = requests.delete(f"{FIREBASE_URL}/{path}.json")
    return r.json()


def is_admin(user_id):
    if user_id == OWNER_ID:
        return True
    admins = fb_get("admins") or {}
    return str(user_id) in admins


def get_all_users():
    users = fb_get("users") or {}
    return list(users.values())


def list_to_entities(elements):
    return [e for e in elements if isinstance(e, dict) and "length" in e]


def build_url_keyboard(buttons_data):
    keyboard = []
    for row in buttons_data:
        kb_row = []
        for btn in row:
            kb_row.append(
                InlineKeyboardButton(btn["text"], url=btn["url"])
            )
        keyboard.append(kb_row)
    return InlineKeyboardMarkup(keyboard)


async def save_user(user):
    uid = str(user.id)
    first_name = user.first_name or ""
    last_name = user.last_name or ""
    username = user.username or ""
    fb_set(
        f"users/{uid}",
        {
            "id": user.id,
            "first_name": first_name,
            "last_name": last_name,
            "username": username,
        },
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return

    await save_user(user)

    welcome_data = fb_get("settings/welcome")

    if welcome_data and (
        welcome_data.get("text") or welcome_data.get("photo_file_id")
    ):
        text = welcome_data.get("text", "")
        entities = welcome_data.get("entities", [])
        photo_id = welcome_data.get("photo_file_id", "")

        user_name = user.first_name
        if user.last_name:
            user_name += f" {user.last_name}"

        formatted_text = text.replace("{user_name}", user_name)

        if photo_id:
            await msg.reply_photo(
                photo=photo_id,
                caption=formatted_text,
                caption_entities=list_to_entities(entities),
                parse_mode=ParseMode.HTML,
            )
        else:
            await msg.reply_text(
                formatted_text,
                entities=list_to_entities(entities),
                parse_mode=ParseMode.HTML,
            )
    else:

        await msg.reply_text("👋 Welcome to the Bot!")


async def admins_menu_keyboard(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    user = update.effective_user
    if not user or not is_admin(user.id):
        return

    keyboard = [
        [
            InlineKeyboardButton("➕ Add Admin", callback_data="adm_add"),
            InlineKeyboardButton("➖ Del Admin", callback_data="adm_del"),
        ],
        [
            InlineKeyboardButton("📜 Admins List", callback_data="adm_list"),
            InlineKeyboardButton("👥 Users List", callback_data="adm_users"),
        ],
        [
            InlineKeyboardButton("📢 Broadcast", callback_data="adm_bcast start"),
            InlineKeyboardButton("💬 DMs", callback_data="adm_dms"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


async def admins_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not is_admin(user.id):
        return

    await update.effective_message.reply_text(
        "🛠 <b>Admin Panel</b>\n\nChoose an action:",
        parse_mode=ParseMode.HTML,
        reply_markup=await admins_menu_keyboard(update, context),
    )


async def addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id != OWNER_ID:
        return
    if not context.args:
        await update.effective_message.reply_text(
            "Use: /addadmin <user_id>"
        )
        return
    target_id = context.args[0]
    if not target_id.isdigit():
        return
    fb_set(
        f"admins/{target_id}",
        {"added_by": user.id},
    )
    await update.effective_message.reply_text(
        f"✅ Admin added: <code>{target_id}</code>",
        parse_mode=ParseMode.HTML,
    )


async def deladmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id != OWNER_ID:
        return
    if not context.args:
        await update.effective_message.reply_text(
            "Use: /deladmin <user_id>"
        )
        return
    target_id = context.args[0]
    if not target_id.isdigit():
        return
    fb_delete(f"admins/{target_id}")
    await update.effective_message.reply_text(
        f"❌ Admin removed: <code>{target_id}</code>",
        parse_mode=ParseMode.HTML,
    )


async def reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not is_admin(user.id):
        return
    if len(context.args) < 2:
        await update.effective_message.reply_text(
            "Use: /reply <user_id> <message>"
        )
        return
    target_id = int(context.args[0])
    reply_text = " ".join(context.args[1:])
    try:
        await context.bot.send_message(
            chat_id=target_id, text=reply_text
        )
        await update.effective_message.reply_text(
            f"✅ Reply sent to <code>{target_id}</code>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        await update.effective_message.reply_text(
            f"Failed to send reply: {e}"
        )


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    user = update.effective_user
    if not user or not is_admin(user.id):
        return

    if data == "adm_add":
        context.user_data["state"] = "await_add_admin"
        await query.message.reply_text(
            "✍️ Send the Telegram User ID to add as an admin:\n\nType /cancel to abort.",
            reply_markup=ReplyKeyboardRemove(),
        )

    elif data == "adm_del":
        context.user_data["state"] = "await_del_admin"
        await query.message.reply_text(
            "✍️ Send the Telegram User ID to remove from admins:\n\nType /cancel to abort.",
            reply_markup=ReplyKeyboardRemove(),
        )

    elif data == "adm_list":
        admins = fb_get("admins")
        if not admins:
            await query.message.reply_text(
                "No extra admins configured.",
                reply_markup=await admins_menu_keyboard(update, context),
            )
            return

        text = "👑 <b>Admins List:</b>\n\n"
        if OWNER_ID:
            text += f"Owner ID: <code>{OWNER_ID}</code>\n\n"

        for aid, info in admins.items():
            text += f"▪️ ID: <code>{aid}</code> | Added by: <code>{info.get('added_by', 'Unknown')}</code>\n"

        await query.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=await admins_menu_keyboard(update, context),
        )

    elif data == "adm_users":
        users = get_all_users()
        if not users:
            await query.message.reply_text(
                "No registered users found.",
                reply_markup=await admins_menu_keyboard(update, context),
            )
            return

        text = f"👥 <b>Permanent Users:</b> {len(users)}\n\n"
        for u in users:
            uid = u.get("id")
            first = u.get("first_name", "")
            last = u.get("last_name", "")
            username = u.get("username", "")

            name_str = f"{first} {last}".strip()
            if not name_str:
                name_str = username if username else "No Name"

            text += f"▪️ <a href='tg://user?id={uid}'>{name_str}</a> (ID: <code>{uid}</code>)\n"

        await query.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=await admins_menu_keyboard(update, context),
            disable_web_page_preview=True,
        )

    elif data.startswith("adm_bcast"):
        if data == "adm_bcast start":
            context.user_data["state"] = "await_bcast_text"
            context.user_data["bcast_draft"] = {
                "text": "",
                "entities": [],
                "buttons": [],
            }
            await query.message.reply_text(
                "📢 <b>Broadcast Message Likho</b>\n\n"
                "apna message (Premium Emoji ke saath) bhejo.",
                parse_mode=ParseMode.HTML,
            )


def main():
    if not TOKEN:
        return
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admins_menu))
    app.add_handler(CommandHandler("addadmin", addadmin))
    app.add_handler(CommandHandler("deladmin", deladmin))
    app.add_handler(CommandHandler("reply", reply))
    app.add_handler(CallbackQueryHandler(admin_callback))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

