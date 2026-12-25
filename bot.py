import os, sqlite3, time, logging
from datetime import datetime, timezone
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.constants import ChatMemberStatus
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
DB_PATH = os.getenv("DB_PATH", "bot.db")
CHANNELS = [x.strip() for x in os.getenv("REQUIRED_CHANNELS", "").split(",") if x.strip()]
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("custom-bot")

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            joined_at TEXT, blocked INTEGER DEFAULT 0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS admins(
            user_id INTEGER PRIMARY KEY, role TEXT NOT NULL, added_by INTEGER, added_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, actor INTEGER, action TEXT, target TEXT, created_at TEXT)""")
        c.execute("INSERT OR IGNORE INTO admins(user_id,role,added_by,added_at) VALUES(?,?,?,?)",
                  (OWNER_ID, "owner", OWNER_ID, datetime.now(timezone.utc).isoformat()))

def audit(actor, action, target=""):
    with db() as c:
        c.execute("INSERT INTO audit(actor,action,target,created_at) VALUES(?,?,?,?)",
                  (actor, action, str(target), datetime.now(timezone.utc).isoformat()))

def role_of(uid):
    with db() as c:
        row = c.execute("SELECT role FROM admins WHERE user_id=?", (uid,)).fetchone()
    return row["role"] if row else None

def is_admin(uid):
    return role_of(uid) is not None

def main_keyboard(uid):
    rows = [
        [KeyboardButton("👤 حساب من"), KeyboardButton("🆘 پشتیبانی")],
    ]
    if is_admin(uid):
        rows += [
            [KeyboardButton("📊 آمار"), KeyboardButton("👥 کاربران")],
            [KeyboardButton("📣 پیام همگانی"), KeyboardButton("🛡 مدیریت ادمین‌ها")],
            [KeyboardButton("📢 عضویت اجباری"), KeyboardButton("🧾 گزارش فعالیت")],
        ]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)

def admin_panel():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن مدیر", callback_data="admin_add"),
         InlineKeyboardButton("➖ حذف مدیر", callback_data="admin_remove")],
        [InlineKeyboardButton("📋 فهرست مدیران", callback_data="admin_list")]
    ])

async def subscribed(user_id, context):
    for channel in CHANNELS:
        try:
            member = await context.bot.get_chat_member(channel, user_id)
            if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
                return False
        except Exception:
            log.exception("Could not verify channel membership: %s", channel)
            return False
    return True

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    with db() as c:
        c.execute("""INSERT INTO users(user_id,username,first_name,joined_at)
                     VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                     username=excluded.username, first_name=excluded.first_name""",
                  (u.id, u.username or "", u.first_name or "", datetime.now(timezone.utc).isoformat()))
    if CHANNELS and not await subscribed(u.id, context):
        buttons = [[InlineKeyboardButton("عضویت در کانال", url=f"https://t.me/{x.lstrip('@')}")]
                   for x in CHANNELS if x.startswith("@")]
        buttons.append([InlineKeyboardButton("✅ بررسی عضویت", callback_data="check_join")])
        await update.message.reply_text("برای استفاده از ربات ابتدا در کانال(های) زیر عضو شو:", reply_markup=InlineKeyboardMarkup(buttons))
        return
    await update.message.reply_text("سلام! به ربات خوش آمدی.\nاز منوی زیر استفاده کن.", reply_markup=main_keyboard(u.id))

async def check_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if await subscribed(q.from_user.id, context):
        await q.edit_message_text("عضویت تأیید شد. دستور /start را بزن.")
    else:
        await q.answer("هنوز عضویت شما تأیید نشده است.", show_alert=True)

async def ask_admins(context, text):
    with db() as c:
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM admins").fetchall()]
    for uid in ids:
        try:
            await context.bot.send_message(uid, text)
        except Exception:
            pass

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u, msg = update.effective_user, update.message
    t = (msg.text or "").strip()
    if t == "👤 حساب من":
        await msg.reply_text(f"شناسه تلگرام: {u.id}\nنام کاربری: @{u.username}" if u.username else f"شناسه تلگرام: {u.id}")
    elif t == "🆘 پشتیبانی":
        context.user_data["support_mode"] = True
        await msg.reply_text("پیام خود را بفرست؛ برای مدیران ارسال می‌شود.")
    elif t == "📊 آمار" and is_admin(u.id):
        with db() as c:
            users = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            admins = c.execute("SELECT COUNT(*) n FROM admins").fetchone()["n"]
        await msg.reply_text(f"📊 آمار ربات\n👥 کاربران ثبت‌شده: {users}\n🛡 مدیران: {admins}")
    elif t == "👥 کاربران" and is_admin(u.id):
        with db() as c:
            rows = c.execute("SELECT user_id,first_name,username FROM users ORDER BY joined_at DESC LIMIT 30").fetchall()
        out = "\n".join(f'{r["user_id"]} | {r["first_name"]} | @{r["username"]}' for r in rows) or "هنوز کاربری ثبت نشده."
        await msg.reply_text("آخرین کاربران:\n" + out)
    elif t == "📣 پیام همگانی" and is_admin(u.id):
        context.user_data["state"] = "broadcast"
        await msg.reply_text("متن پیام همگانی را بفرست. برای لغو /cancel را بزن.")
    elif t == "🛡 مدیریت ادمین‌ها" and role_of(u.id) == "owner":
        await msg.reply_text("مدیریت مدیران:", reply_markup=admin_panel())
    elif t == "📢 عضویت اجباری" and role_of(u.id) == "owner":
        await msg.reply_text("کانال‌های اجباری از متغیر REQUIRED_CHANNELS در تنظیمات GitHub تعیین می‌شوند.")
    elif t == "🧾 گزارش فعالیت" and is_admin(u.id):
        with db() as c:
            rows = c.execute("SELECT actor,action,target,created_at FROM audit ORDER BY id DESC LIMIT 15").fetchall()
        await msg.reply_text("\n".join(f'{r["created_at"][:16]} | {r["actor"]} | {r["action"]} | {r["target"]}' for r in rows) or "گزارشی ثبت نشده.")
    elif context.user_data.get("state") == "broadcast" and is_admin(u.id):
        context.user_data.pop("state", None)
        with db() as c:
            ids = [r["user_id"] for r in c.execute("SELECT user_id FROM users WHERE blocked=0").fetchall()]
        sent = 0
        for uid in ids:
            try:
                await context.bot.send_message(uid, t)
                sent += 1
            except Exception:
                with db() as c:
                    c.execute("UPDATE users SET blocked=1 WHERE user_id=?", (uid,))
        audit(u.id, "broadcast", f"sent={sent}")
        await msg.reply_text(f"ارسال تمام شد. موفق: {sent} از {len(ids)}")
    elif context.user_data.get("support_mode"):
        context.user_data.pop("support_mode", None)
        await ask_admins(context, f"🆘 پیام پشتیبانی\nاز: {u.full_name} ({u.id})\n\n{t}\n\nبرای پاسخ: /reply {u.id} متن پاسخ")
        await msg.reply_text("پیام شما برای تیم پشتیبانی ارسال شد.")
    else:
        await msg.reply_text("از دکمه‌های منو استفاده کن یا /start را بزن.", reply_markup=main_keyboard(u.id))

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("عملیات لغو شد.", reply_markup=main_keyboard(update.effective_user.id))

async def reply_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if len(context.args) < 2:
        await update.message.reply_text("فرمت: /reply شناسه_کاربر متن پاسخ")
        return
    try:
        uid = int(context.args[0])
        body = " ".join(context.args[1:])
        await context.bot.send_message(uid, "💬 پاسخ پشتیبانی:\n" + body)
        await update.message.reply_text("پاسخ ارسال شد.")
        audit(update.effective_user.id, "support_reply", uid)
    except Exception as e:
        await update.message.reply_text(f"ارسال ناموفق بود: {e}")

async def admin_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if role_of(q.from_user.id) != "owner":
        await q.answer("فقط مالک اصلی اجازه این کار را دارد.", show_alert=True)
        return
    if q.data == "admin_list":
        with db() as c:
            rows = c.execute("SELECT user_id,role FROM admins ORDER BY role,user_id").fetchall()
        await q.message.reply_text("\n".join(f'{r["user_id"]} — {r["role"]}' for r in rows))
    elif q.data in ("admin_add", "admin_remove"):
        context.user_data["state"] = q.data
        await q.message.reply_text("شناسه عددی تلگرام کاربر را بفرست.")
    elif q.data == "check_join":
        await check_join(update, context)

async def admin_id_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = context.user_data.get("state")
    if state not in ("admin_add", "admin_remove") or role_of(update.effective_user.id) != "owner":
        return False
    try:
        target = int(update.message.text.strip())
        if state == "admin_add":
            with db() as c:
                c.execute("INSERT OR REPLACE INTO admins(user_id,role,added_by,added_at) VALUES(?,?,?,?)",
                          (target, "support", update.effective_user.id, datetime.now(timezone.utc).isoformat()))
            audit(update.effective_user.id, "admin_add", target)
            await update.message.reply_text(f"کاربر {target} به‌عنوان پشتیبان اضافه شد.")
        else:
            if target == OWNER_ID:
                await update.message.reply_text("مالک اصلی قابل حذف نیست.")
            else:
                with db() as c:
                    c.execute("DELETE FROM admins WHERE user_id=?", (target,))
                audit(update.effective_user.id, "admin_remove", target)
                await update.message.reply_text(f"دسترسی مدیر {target} حذف شد.")
    except ValueError:
        await update.message.reply_text("شناسه باید عددی باشد.")
    context.user_data.pop("state", None)
    return True

async def route_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await admin_id_input(update, context):
        return
    await text_handler(update, context)

def main():
    init_db()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("reply", reply_user))
    app.add_handler(CallbackQueryHandler(admin_callbacks))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, route_text))
    log.info("Bot started")
    app.run_polling(drop_pending_updates=False)

if __name__ == "__main__":
    main()
