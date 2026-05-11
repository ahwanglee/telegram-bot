import logging
import re
import os
from datetime import datetime, timedelta
from collections import defaultdict, deque
from telegram import Update, ChatPermissions
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    filters, ContextTypes, ChatMemberHandler
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import sqlite3

# ============================================================
# KONFIGURASI — EDIT BAGIAN INI SAJA
# ============================================================
BOT_TOKEN = "8770457992:AAFFDlmNYHrZUOGg03RUmCRvw-TN15lY6WI"

# Kata-kata terlarang (tambah sesukamu)
KATA_TERLARANG = [
    "judi", "slot", "togel", "casino", "porn", "bokep",
    "hack", "hacker", "ddos", "phishing", "scam",
    "forex", "binary", "trading signal", "invest profit",
    "pump", "crypto signal", "saham signal"
]

# Link/domain terlarang
DOMAIN_TERLARANG = [
    "bit.ly", "tinyurl", "t.me/joinchat",
    "binomo", "olymptrade", "iqoption",
    "onlyfans", "xvideos", "pornhub"
]

# Batas pesan per menit (anti-flood)
BATAS_PESAN_PER_MENIT = 8

# Batas warning sebelum auto-ban
BATAS_WARNING = 3

# Pesan sambutan member baru (edit sesukamu)
PESAN_WELCOME = """
👋 Selamat datang {nama}, di grup {grup}!

📋 *Peraturan Grup:*
1. Wajib berumur 21+
2. Dilarang spam & flood
3. Dilarang konten dewasa/porno
4. Dilarang promosi trading & judi
5. Dilarang link berbahaya & hack
6. Hormati sesama member

Selamat bergabung! 🎉
"""

# Jadwal pesan otomatis (edit atau kosongkan list-nya)
JADWAL_PESAN = [
    {
        "jam": "08:00",       # Format HH:MM
        "pesan": "🌅 Selamat pagi semua! Semoga hari ini produktif ya! Hiniq Essential = Liquid pilihan orang dewasa produktif ",
    },
    {
        "jam": "20:00",
        "pesan": "🌙 Selamat malam! Jangan lupa istirahat yang cukup.",
    },
]

# ============================================================
# KODE BOT — TIDAK PERLU DIEDIT
# ============================================================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Database setup
def init_db():
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS warnings (
        user_id INTEGER, chat_id INTEGER, count INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, chat_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS scheduled_chats (
        chat_id INTEGER PRIMARY KEY)""")
    conn.commit()
    conn.close()

def get_warnings(user_id, chat_id):
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("SELECT count FROM warnings WHERE user_id=? AND chat_id=?", (user_id, chat_id))
    row = c.fetchone()
    conn.close()
    return row[0] if row else 0

def add_warning(user_id, chat_id):
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("""INSERT INTO warnings (user_id, chat_id, count) VALUES (?,?,1)
        ON CONFLICT(user_id, chat_id) DO UPDATE SET count=count+1""", (user_id, chat_id))
    conn.commit()
    conn.close()
    return get_warnings(user_id, chat_id)

def reset_warnings(user_id, chat_id):
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("DELETE FROM warnings WHERE user_id=? AND chat_id=?", (user_id, chat_id))
    conn.commit()
    conn.close()

def save_chat(chat_id):
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO scheduled_chats (chat_id) VALUES (?)", (chat_id,))
    conn.commit()
    conn.close()

def get_all_chats():
    conn = sqlite3.connect("bot_data.db")
    c = conn.cursor()
    c.execute("SELECT chat_id FROM scheduled_chats")
    rows = c.fetchall()
    conn.close()
    return [r[0] for r in rows]

# Anti-flood tracker
message_tracker = defaultdict(lambda: deque())

def is_flooding(user_id):
    now = datetime.now()
    satu_menit_lalu = now - timedelta(minutes=1)
    queue = message_tracker[user_id]
    while queue and queue[0] < satu_menit_lalu:
        queue.popleft()
    queue.append(now)
    return len(queue) > BATAS_PESAN_PER_MENIT

def cek_konten_terlarang(teks):
    teks_lower = teks.lower()
    for kata in KATA_TERLARANG:
        if kata in teks_lower:
            return f"kata terlarang: '{kata}'"
    for domain in DOMAIN_TERLARANG:
        if domain in teks_lower:
            return f"link terlarang: '{domain}'"
    # Cek pola link mencurigakan
    if re.search(r'(https?://\S+)', teks):
        links = re.findall(r'https?://(\S+)', teks)
        for link in links:
            for domain in DOMAIN_TERLARANG:
                if domain in link:
                    return f"link berbahaya: '{link}'"
    return None

async def hapus_dan_peringatkan(update: Update, context: ContextTypes.DEFAULT_TYPE, alasan: str):
    user = update.effective_user
    chat = update.effective_chat
    try:
        await update.message.delete()
    except Exception:
        pass
    jumlah_warning = add_warning(user.id, chat.id)
    sisa = BATAS_WARNING - jumlah_warning
    if jumlah_warning >= BATAS_WARNING:
        try:
            await context.bot.ban_chat_member(chat.id, user.id)
            await context.bot.send_message(
                chat.id,
                f"🚫 *{user.first_name}* telah di-ban otomatis setelah {BATAS_WARNING}x pelanggaran.",
                parse_mode="Markdown"
            )
            reset_warnings(user.id, chat.id)
        except Exception as e:
            logger.error(f"Gagal ban: {e}")
    else:
        await context.bot.send_message(
            chat.id,
            f"⚠️ *{user.first_name}*, pesan dihapus karena {alasan}.\n"
            f"Warning: {jumlah_warning}/{BATAS_WARNING} (sisa {sisa} sebelum ban)",
            parse_mode="Markdown"
        )

# Handler: pesan masuk
async def handle_pesan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    user = update.effective_user
    chat = update.effective_chat
    if chat.type == "private":
        return

    # Simpan chat untuk auto-message
    save_chat(chat.id)

    # Lewati admin
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status in ["administrator", "creator"]:
            return
    except Exception:
        pass

    teks = update.message.text or update.message.caption or ""

    # Cek flood
    if is_flooding(user.id):
        await hapus_dan_peringatkan(update, context, "flood/spam")
        return

    # Cek konten terlarang
    if teks:
        alasan = cek_konten_terlarang(teks)
        if alasan:
            await hapus_dan_peringatkan(update, context, alasan)
            return

# Handler: member baru
async def sambut_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.chat_member.new_chat_member.status == "member":
        user = update.chat_member.new_chat_member.user
        chat = update.effective_chat
        save_chat(chat.id)
        pesan = PESAN_WELCOME.format(nama=user.first_name, grup=chat.title)
        await context.bot.send_message(chat.id, pesan, parse_mode="Markdown")

# Perintah admin: /warn
async def cmd_warn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("⚠️ Balas pesan seseorang untuk memberi warning.")
        return
    target = update.message.reply_to_message.from_user
    chat = update.effective_chat
    jumlah = add_warning(target.id, chat.id)
    if jumlah >= BATAS_WARNING:
        await context.bot.ban_chat_member(chat.id, target.id)
        await update.message.reply_text(f"🚫 *{target.first_name}* di-ban (warning ke-{jumlah}).", parse_mode="Markdown")
        reset_warnings(target.id, chat.id)
    else:
        await update.message.reply_text(
            f"⚠️ Warning {jumlah}/{BATAS_WARNING} untuk *{target.first_name}*.", parse_mode="Markdown")

# Perintah admin: /ban
async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("Balas pesan seseorang untuk ban.")
        return
    target = update.message.reply_to_message.from_user
    await context.bot.ban_chat_member(update.effective_chat.id, target.id)
    await update.message.reply_text(f"🚫 *{target.first_name}* telah di-ban.", parse_mode="Markdown")

# Perintah admin: /kick
async def cmd_kick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("Balas pesan seseorang untuk kick.")
        return
    target = update.message.reply_to_message.from_user
    chat = update.effective_chat
    await context.bot.ban_chat_member(chat.id, target.id)
    await context.bot.unban_chat_member(chat.id, target.id)
    await update.message.reply_text(f"👢 *{target.first_name}* telah di-kick.", parse_mode="Markdown")

# Perintah admin: /mute
async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("Balas pesan seseorang untuk mute. Gunakan: /mute [menit]")
        return
    target = update.message.reply_to_message.from_user
    menit = 60
    if context.args:
        try:
            menit = int(context.args[0])
        except ValueError:
            pass
    until = datetime.now() + timedelta(minutes=menit)
    await context.bot.restrict_chat_member(
        update.effective_chat.id, target.id,
        ChatPermissions(can_send_messages=False), until_date=until)
    await update.message.reply_text(
        f"🔇 *{target.first_name}* di-mute selama {menit} menit.", parse_mode="Markdown")

# Perintah admin: /resetwarn
async def cmd_resetwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("Balas pesan seseorang untuk reset warning.")
        return
    target = update.message.reply_to_message.from_user
    reset_warnings(target.id, update.effective_chat.id)
    await update.message.reply_text(f"✅ Warning *{target.first_name}* direset.", parse_mode="Markdown")

# Perintah: /start
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 *Bot Group Manager aktif!*\n\n"
        "Perintah admin:\n"
        "/warn — Beri warning (reply pesan)\n"
        "/ban — Ban member (reply pesan)\n"
        "/kick — Kick member (reply pesan)\n"
        "/mute [menit] — Mute member (reply pesan)\n"
        "/resetwarn — Reset warning member\n\n"
        "Bot berjalan otomatis 24 jam.",
        parse_mode="Markdown"
    )

# Auto-message scheduler
async def kirim_pesan_terjadwal(app, pesan):
    chat_ids = get_all_chats()
    for chat_id in chat_ids:
        try:
            await app.bot.send_message(chat_id, pesan)
        except Exception as e:
            logger.warning(f"Gagal kirim ke {chat_id}: {e}")

def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    # Register handlers
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("warn", cmd_warn))
    app.add_handler(CommandHandler("ban", cmd_ban))
    app.add_handler(CommandHandler("kick", cmd_kick))
    app.add_handler(CommandHandler("mute", cmd_mute))
    app.add_handler(CommandHandler("resetwarn", cmd_resetwarn))
    app.add_handler(MessageHandler(filters.TEXT | filters.CAPTION, handle_pesan))
    app.add_handler(ChatMemberHandler(sambut_member, ChatMemberHandler.CHAT_MEMBER))

    # Setup scheduler
    scheduler = AsyncIOScheduler()
    for jadwal in JADWAL_PESAN:
        jam, menit_str = jadwal["jam"].split(":")
        scheduler.add_job(
            kirim_pesan_terjadwal,
            "cron", hour=int(jam), minute=int(menit_str),
            args=[app, jadwal["pesan"]]
        )
    scheduler.start()

    logger.info("✅ Bot berjalan...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
