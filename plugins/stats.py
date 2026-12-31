import sys
import os
import time
import asyncio
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from config import ADMINS
from database import db, get_clone_database
from database.clonedb import clone_db, active_moderators
from clone_manager import RUNNING_CLONES
from utils import _admin_ids, short_duration, format_duration

CLONES_PER_PAGE = 8


def _main_admin_filter(_, client, message):
    return (
        not getattr(client, "is_clone", False)
        and bool(message.from_user)
        and message.from_user.id in _admin_ids()
    )

main_admin_only = filters.create(_main_admin_filter)


async def _build_clones_list(page: int = 0):
    clones = await clone_db.get_all_clones()
    # অনলাইন ক্লোনগুলো আগে, তারপর বাকিগুলো
    clones.sort(key=lambda c: (0 if int(c["bot_id"]) in RUNNING_CLONES else 1, (c.get("bot_username") or "").lower()))

    total = len(clones)
    if total == 0:
        return (
            "🤖 <b>Clone Bots Status</b>\n\nNo clone bots found yet.",
            InlineKeyboardMarkup([[InlineKeyboardButton("❌ Close", callback_data="close_data")]]),
        )

    total_pages = max(1, (total + CLONES_PER_PAGE - 1) // CLONES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * CLONES_PER_PAGE
    chunk = clones[start:start + CLONES_PER_PAGE]

    online_count = sum(1 for c in clones if int(c["bot_id"]) in RUNNING_CLONES)
    active_count = sum(1 for c in clones if c.get("status") == "active")

    text = (
        "🤖 <b>All Clone Bots Status</b>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n"
        f"📦 <b>Total:</b> <code>{total}</code>  •  "
        f"🟢 <b>Online:</b> <code>{online_count}</code>  •  "
        f"🔴 <b>Inactive:</b> <code>{total - active_count}</code>\n"
        f"📄 <b>Page:</b> <code>{page + 1}/{total_pages}</code>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n\n"
        "👇 <i>Tap any clone bot below to inspect its full live status:</i>"
    )

    buttons = []
    for c in chunk:
        bid = int(c["bot_id"])
        uname = c.get("bot_username") or str(bid)
        icon = "🟢" if bid in RUNNING_CLONES else ("🟡" if c.get("status") == "active" else "🔴")
        buttons.append([
            InlineKeyboardButton(
                f"{icon} @{uname}",
                callback_data=f"admin_clone_info#{bid}#{page}"
            )
        ])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"admin_clones#{page - 1}"))
    nav.append(InlineKeyboardButton("🔄 Refresh", callback_data=f"admin_clones#{page}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"admin_clones#{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton("📊 Stats", callback_data="admin_back_stats"),
        InlineKeyboardButton("❌ Close", callback_data="close_data"),
    ])
    return text, InlineKeyboardMarkup(buttons)


async def _build_single_clone_status(bot_id: int, back_page: int = 0):
    doc = await clone_db.get_clone(int(bot_id))
    if not doc:
        return None, None

    bid = int(doc["bot_id"])
    uname = doc.get("bot_username") or "Unknown"
    running = RUNNING_CLONES.get(bid)
    cdb = get_clone_database(bid, doc["db_name"])
    owner_uid = int(doc["owner_id"])
    owner_settings = await cdb.get_user(owner_uid)

    users = await cdb.total_users_count()
    links = await cdb.files.count_documents({})
    banned = await cdb.banned_count()
    prem_cnt = await cdb.premium_count()
    mods = len(active_moderators(doc))

    online_txt = "🟢 Online" if running else "🔴 Offline"
    state_txt = "✅ Active" if doc.get("status") == "active" else "⛔ Inactive"
    uptime = short_duration(time.time() - running.started_at) if running and getattr(running, "started_at", None) else "Offline"

    owner_mention = doc.get("owner_mention") or f"<a href='tg://user?id={owner_uid}'>{owner_uid}</a>"
    ad_enabled = owner_settings.get("auto_delete", True)
    ad_time = format_duration(owner_settings.get("auto_delete_time") or 300) if ad_enabled else "OFF"
    fsub_cnt = len(owner_settings.get("fsub_channels") or [])

    text = (
        f"🤖 <b>Clone Status: @{uname}</b>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n"
        f"🆔 <b>Bot ID:</b> <code>{bid}</code>\n"
        f"📡 <b>Connection:</b> {online_txt}  •  {state_txt}\n"
        f"⏱ <b>Uptime:</b> <code>{uptime}</code>\n"
        f"👤 <b>Owner:</b> {owner_mention} (<code>{owner_uid}</code>)\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n"
        f"👥 <b>Total Users:</b> <code>{users}</code>\n"
        f"💎 <b>Premium Users:</b> <code>{prem_cnt}</code>\n"
        f"🔗 <b>Total Links:</b> <code>{links}</code>\n"
        f"🚫 <b>Banned Users:</b> <code>{banned}</code>\n"
        f"👮 <b>Active Moderators:</b> <code>{mods}</code>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n"
        f"📦 <b>Storage Channel:</b> {'Connected ✅' if doc.get('storage_channel') else 'Not Set'}\n"
        f"💎 <b>Permanent Link:</b> {'ON ✅' if owner_settings.get('permanent_link_mode') else 'OFF ❌'}\n"
        f"🔐 <b>Verification:</b> {'ON ✅' if owner_settings.get('verify') else 'OFF ❌'}\n"
        f"🛡 <b>Protect Content:</b> {'ON ✅' if owner_settings.get('protect_content') else 'OFF ❌'}\n"
        f"📢 <b>F-Sub Channels:</b> <code>{fsub_cnt}</code>\n"
        f"🗑 <b>Auto Delete:</b> <code>{ad_time}</code>"
    )

    buttons = [
        [InlineKeyboardButton("🤖 Open Bot", url=f"https://t.me/{uname}")],
        [
            InlineKeyboardButton("🔄 Refresh", callback_data=f"admin_clone_info#{bid}#{back_page}"),
            InlineKeyboardButton("« Back to List", callback_data=f"admin_clones#{back_page}"),
        ],
    ]
    return text, InlineKeyboardMarkup(buttons)


async def _build_stats_message():
    total_users = await db.total_users_count()
    premium_users = await db.premium_count()
    cc = await clone_db.get_clone_counts()

    text = (
        "📊 <b>Bot Statistics</b>\n\n"
        f"👥 <b>Total Users:</b> <code>{total_users}</code>\n"
        f"💎 <b>Premium Users:</b> <code>{premium_users}</code>\n\n"
        "🤖 <b>Clone Bots</b>\n"
        f"├ 📦 <b>Currently cloned:</b> <code>{cc['total']}</code>\n"
        f"├ 🟢 <b>Active:</b> <code>{cc['active']}</code>  (online now: <code>{len(RUNNING_CLONES)}</code>)\n"
        f"├ 🔴 <b>Inactive:</b> <code>{cc['inactive']}</code>\n"
        f"└ 🗑 <b>Deleted:</b> <code>{cc['deleted']}</code>"
    )
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 View Clone Bots Status", callback_data="admin_clones#0")],
    ])
    return text, markup


# ✅ Bot Stats Command
@Client.on_message(filters.private & filters.command("stats") & main_admin_only)
async def bot_stats(client: Client, message: Message):
    text, markup = await _build_stats_message()
    await message.reply_text(
        text=text,
        reply_markup=markup,
        quote=True,
        disable_web_page_preview=True,
    )


# 🤖 Clone Status Command (for Main Bot Owner/Admins)
@Client.on_message(filters.private & filters.command(["clones", "clonestatus"]) & main_admin_only)
async def clones_status_cmd(client: Client, message: Message):
    if len(message.command) > 1:
        arg = message.command[1].strip()
        doc = None
        if arg.lstrip("-").isdigit():
            doc = await clone_db.get_clone(int(arg))
        else:
            doc = await clone_db.get_clone_by_username(arg)
        if not doc:
            return await message.reply_text("❌ Clone bot not found. Send /clones to view all clones.")
        text, markup = await _build_single_clone_status(int(doc["bot_id"]), back_page=0)
        return await message.reply_text(text, reply_markup=markup, disable_web_page_preview=True)

    text, markup = await _build_clones_list(page=0)
    await message.reply_text(text, reply_markup=markup, disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^(admin_clones#|admin_clone_info#|admin_back_stats$)"), group=-1)
async def admin_clone_stats_cb(client: Client, query: CallbackQuery):
    if getattr(client, "is_clone", False) or query.from_user.id not in _admin_ids():
        await query.answer("⚠️ Admins only!", show_alert=True)
        return query.stop_propagation()

    data = query.data
    if data == "admin_back_stats":
        text, markup = await _build_stats_message()
        await query.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        return query.stop_propagation()

    if data.startswith("admin_clones#"):
        page = int(data.split("#", 1)[1])
        text, markup = await _build_clones_list(page=page)
        await query.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        return query.stop_propagation()

    if data.startswith("admin_clone_info#"):
        _, bid_s, page_s = data.split("#")
        text, markup = await _build_single_clone_status(int(bid_s), back_page=int(page_s))
        if not text:
            await query.answer("❌ Clone not found (maybe deleted).", show_alert=True)
            text, markup = await _build_clones_list(page=0)
        await query.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        return query.stop_propagation()


# 🔁 Restart Command
@Client.on_message(filters.private & filters.command("restart") & main_admin_only)
async def restart(client: Client, message: Message):
    msg = await message.reply_text("<i>♻️ Restarting the bot, please wait...</i>")
    await asyncio.sleep(2)
    try:
        await msg.edit("<i>✅ Bot restarted successfully!</i>")
    except Exception:
        pass
    os.execl(sys.executable, sys.executable, *sys.argv)
