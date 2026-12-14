import asyncio
import io
import logging
import os
import time
from datetime import timedelta, timezone

import httpx
from aiohttp import web
from telethon import TelegramClient, events
from telethon.sessions import StringSession

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("xuzer")

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION = os.environ["SESSION_STRING"]      # gen_session.py bilan yaratiladi
BOT_TOKEN = os.environ["BOT_TOKEN"]         # @BotFather dan
ADMIN_ID = int(os.environ["ADMIN_ID"])      # faqat shu odam foydalanadi
SB_URL = os.environ["SUPABASE_URL"].rstrip("/")
SB_KEY = os.environ["SUPABASE_KEY"]         # service_role kaliti
MAX_MEDIA = int(os.getenv("MAX_MEDIA_MB", "10")) * 1024 * 1024
TZ = timezone(timedelta(hours=5))           # Toshkent vaqti

user = TelegramClient(StringSession(SESSION), API_ID, API_HASH,
                      connection_retries=-1, retry_delay=5)
bot = TelegramClient(StringSession(), API_ID, API_HASH,
                     connection_retries=-1, retry_delay=5)
http = httpx.AsyncClient(timeout=60)

HDR = {"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}"}
REST = f"{SB_URL}/rest/v1"
STORE = f"{SB_URL}/storage/v1/object/media"

state = {"online_on": True}
last_status = {}  # user_id -> (holat, vaqt)


# ---------------- Supabase ----------------
async def db_insert(row):
    r = await http.post(
        f"{REST}/messages?on_conflict=msg_id",
        headers={**HDR, "Content-Type": "application/json",
                 "Prefer": "resolution=ignore-duplicates"},
        json=row,
    )
    if r.status_code >= 300:
        log.error("insert xato: %s", r.text)


async def db_get(ids):
    if not ids:
        return []
    q = ",".join(str(i) for i in ids)
    r = await http.get(f"{REST}/messages?msg_id=in.({q})&select=*", headers=HDR)
    return r.json() if r.status_code < 300 else []


async def db_set_text(msg_id, text):
    await http.patch(
        f"{REST}/messages?msg_id=eq.{msg_id}",
        headers={**HDR, "Content-Type": "application/json"},
        json={"text": text},
    )


async def load_settings():
    r = await http.get(f"{REST}/settings?key=eq.online_on&select=value", headers=HDR)
    if r.status_code < 300 and r.json():
        state["online_on"] = r.json()[0]["value"] == "1"


async def save_online(flag):
    state["online_on"] = flag
    await http.post(
        f"{REST}/settings?on_conflict=key",
        headers={**HDR, "Content-Type": "application/json",
                 "Prefer": "resolution=merge-duplicates"},
        json={"key": "online_on", "value": "1" if flag else "0"},
    )


async def storage_put(path, data, mime):
    await http.post(
        f"{STORE}/{path}",
        headers={**HDR, "Content-Type": mime or "application/octet-stream",
                 "x-upsert": "true"},
        content=data,
    )


async def storage_get(path):
    r = await http.get(f"{STORE}/{path}", headers=HDR)
    return r.content if r.status_code < 300 else None


# ---------------- Yordamchi ----------------
def full_name(u):
    if not u:
        return "Noma'lum"
    name = " ".join(x for x in [u.first_name, u.last_name] if x) or "Noma'lum"
    return f"{name} (@{u.username})" if u.username else name


def media_kind(m):
    if m.photo:
        return "rasm"
    if m.video_note:
        return "dumaloq video"
    if m.video:
        return "video"
    if m.voice:
        return "ovozli xabar"
    return "fayl"


async def notify(text, data=None, fname=None):
    try:
        if data:
            f = io.BytesIO(data)
            f.name = fname or "file"
            await bot.send_file(ADMIN_ID, f, caption=text[:1000])
        else:
            await bot.send_message(ADMIN_ID, text)
    except Exception:
        log.exception("notify xato")


# ---------------- Userbot hodisalari ----------------
@user.on(events.NewMessage(incoming=True))
async def on_new(ev):
    try:
        if not ev.is_private:
            return
        m = ev.message
        sender = await ev.get_sender()
        if getattr(sender, "bot", False):
            return

        kind = path = None
        if m.media:
            if getattr(m.media, "ttl_seconds", None):
                await notify(f"⏱ {full_name(sender)} bir martalik media yubordi "
                             "(bunday media saqlanmaydi).")
            elif m.file and (m.file.size or 0) <= MAX_MEDIA:
                kind = media_kind(m)
                data = await m.download_media(file=bytes)
                path = f"{m.id}{m.file.ext or ''}"
                await storage_put(path, data, m.file.mime_type)
            else:
                kind = "katta fayl (saqlanmadi)"

        await db_insert({
            "msg_id": m.id,
            "sender_id": m.sender_id,
            "sender_name": full_name(sender),
            "text": m.raw_text or "",
            "media_type": kind,
            "media_path": path,
        })
    except Exception:
        log.exception("on_new xato")


@user.on(events.MessageEdited(incoming=True))
async def on_edit(ev):
    try:
        if not ev.is_private:
            return
        m = ev.message
        rows = await db_get([m.id])
        new = m.raw_text or ""
        if rows:
            r = rows[0]
            old = r.get("text") or ""
            if old == new:
                return
            await db_set_text(m.id, new)
            await notify(f"✏️ Tahrirlandi\n👤 {r['sender_name']}\n\n"
                         f"Eski: {old or '—'}\nYangi: {new or '—'}")
        else:
            sender = await ev.get_sender()
            await notify(f"✏️ Tahrirlandi\n👤 {full_name(sender)}\n\n"
                         f"Yangi: {new or '—'}\n(eski matn saqlanmagan edi)")
            await db_insert({"msg_id": m.id, "sender_id": m.sender_id,
                             "sender_name": full_name(sender), "text": new})
    except Exception:
        log.exception("on_edit xato")


@user.on(events.MessageDeleted())
async def on_delete(ev):
    try:
        # Shaxsiy chatda chat_id kelmaydi, shuning uchun msg_id bo'yicha qidiramiz
        for r in await db_get(ev.deleted_ids):
            when = r["created_at"][:16].replace("T", " ")
            text = (f"🗑 O'chirildi\n👤 {r['sender_name']}\n"
                    f"🕒 Kelgan vaqti (UTC): {when}\n\n{r['text'] or ''}")
            data = await storage_get(r["media_path"]) if r.get("media_path") else None
            if data:
                await notify(text + f"\n[{r['media_type']}]", data, r["media_path"])
            else:
                if r.get("media_type"):
                    text += f"\n[{r['media_type']}]"
                await notify(text)
    except Exception:
        log.exception("on_delete xato")


@user.on(events.UserUpdate())
async def on_status(ev):
    try:
        if not state["online_on"] or ev.online is None:
            return
        holat = "online" if ev.online else "offline"
        now = time.time()
        prev = last_status.get(ev.user_id)
        if prev and prev[0] == holat and now - prev[1] < 60:
            return
        last_status[ev.user_id] = (holat, now)
        u = await ev.get_user()
        if getattr(u, "bot", False):
            return
        t = ""
        if not ev.online and ev.last_seen:
            t = f" (oxirgi: {ev.last_seen.astimezone(TZ):%H:%M})"
        await notify(f"{'🟢' if ev.online else '⚪️'} {full_name(u)} — {holat}{t}")
    except Exception:
        log.exception("on_status xato")


# ---------------- Boshqaruv boti ----------------
@bot.on(events.NewMessage(pattern=r"^/start"))
async def cmd_start(ev):
    if ev.sender_id != ADMIN_ID:
        return
    await ev.reply("xuzer bot ishlayapti ✅\n\n"
                   "/online on — online xabarlarini yoqish\n"
                   "/online off — o'chirish\n"
                   "/stat — holat")


@bot.on(events.NewMessage(pattern=r"^/online\s+(on|off)"))
async def cmd_online(ev):
    if ev.sender_id != ADMIN_ID:
        return
    flag = ev.pattern_match.group(1) == "on"
    await save_online(flag)
    await ev.reply("Online kuzatuv: " + ("yoqildi 🟢" if flag else "o'chirildi ⚪️"))


@bot.on(events.NewMessage(pattern=r"^/stat"))
async def cmd_stat(ev):
    if ev.sender_id != ADMIN_ID:
        return
    r = await http.get(f"{REST}/messages?select=id", headers={**HDR, "Prefer": "count=exact", "Range": "0-0"})
    total = r.headers.get("content-range", "?/?").split("/")[-1]
    await ev.reply(f"Saqlangan xabarlar: {total}\n"
                   f"Online kuzatuv: {'yoqiq' if state['online_on'] else 'o‘chiq'}")


# ---------------- Ishga tushirish ----------------
async def health(_):
    return web.Response(text="ok")


async def keepalive():
    """Render free 15 daqiqa trafik bo'lmasa uxlatadi: o'z URL'imizga ping qilamiz."""
    url = os.getenv("RENDER_EXTERNAL_URL")
    if not url:
        return
    while True:
        await asyncio.sleep(600)
        try:
            await http.get(url)
        except Exception:
            pass


async def main():
    await user.start()
    await bot.start(bot_token=BOT_TOKEN)
    await load_settings()

    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()

    await notify("✅ xuzer bot ishga tushdi")
    await asyncio.gather(user.run_until_disconnected(),
                         bot.run_until_disconnected(),
                         keepalive())


if __name__ == "__main__":
    asyncio.run(main())
